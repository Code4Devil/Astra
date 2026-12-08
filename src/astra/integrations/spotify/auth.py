"""
Spotify Web API authentication (Authorization Code + PKCE) for Astra 2.0.

Provides a one-time localhost login flow that stores a refresh token, so Astra
can search tracks, start playback, like songs, and queue tracks on the user's
real Spotify account without embedding the password anywhere.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import time
from typing import Any, Dict, Optional, Tuple
import urllib.parse
import webbrowser

import httpx

from astra.config.settings import SpotifySettings, get_settings
from astra.config.xdg import get_config_dir

logger = logging.getLogger("astra.integrations.spotify.auth")

DEFAULT_SCOPES = [
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "user-library-modify",
]


class SpotifyAuth:
    """Handles OAuth PKCE login, refresh tokens, and access token caching."""

    AUTH_URL = "https://accounts.spotify.com/authorize"
    TOKEN_URL = "https://accounts.spotify.com/api/token"

    def __init__(self, settings: Optional[SpotifySettings] = None) -> None:
        self.settings = settings or get_settings().spotify

    # -------------------------------------------------------------------------
    # Token persistence
    # -------------------------------------------------------------------------

    @property
    def token_path(self) -> Path:
        """Returns the path of the stored refresh/access token file."""
        if self.settings.token_path:
            return Path(self.settings.token_path).expanduser()
        return get_config_dir() / "spotify_token.json"

    def load_tokens(self) -> Dict[str, Any]:
        """Reads stored tokens, returning an empty dict when absent or corrupt."""
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as e:
            logger.warning("Could not read Spotify token file: %s", e)
            return {}

    def save_tokens(self, tokens: Dict[str, Any]) -> None:
        """Persists tokens with owner-only permissions."""
        try:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
            try:
                os.chmod(self.token_path, 0o600)
            except OSError:
                pass
        except Exception as e:
            logger.error("Could not save Spotify tokens: %s", e)

    def logout(self) -> bool:
        """Deletes the stored Spotify tokens."""
        try:
            self.token_path.unlink()
            return True
        except FileNotFoundError:
            return False
        except Exception as e:
            logger.warning("Could not delete Spotify token file: %s", e)
            return False

    def is_authenticated(self) -> bool:
        """True when a refresh token is stored for the user's Spotify account."""
        return bool(self.load_tokens().get("refresh_token"))

    @property
    def client_id(self) -> Optional[str]:
        """Returns the configured Spotify application client ID."""
        return (
            self.settings.client_id
            or os.getenv("ASTRA_SPOTIFY_CLIENT_ID")
            or os.getenv("SPOTIFY_CLIENT_ID")
        )

    # -------------------------------------------------------------------------
    # PKCE helpers
    # -------------------------------------------------------------------------

    @staticmethod
    def _pkce_pair() -> Tuple[str, str]:
        """Returns a (verifier, S256 challenge) pair."""
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        return verifier, challenge

    def build_authorization_url(
        self,
        verifier: str,
        challenge: str,
        state: str,
    ) -> str:
        """Builds the accounts.spotify.com authorization URL for the configured app."""
        client_id = self.client_id
        if not client_id:
            raise RuntimeError(
                "No Spotify client ID configured. Create a free app at "
                "https://developer.spotify.com/dashboard, add the redirect URI "
                f"'{self.settings.redirect_uri}', then set spotify.client_id in "
                "~/.config/astra/config.yaml or ASTRA_SPOTIFY_CLIENT_ID."
            )
        scopes = " ".join(self.settings.scopes or DEFAULT_SCOPES)
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": self.settings.redirect_uri,
            "scope": scopes,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
            "state": state,
        }
        return f"{self.AUTH_URL}?{urllib.parse.urlencode(params)}"

    # -------------------------------------------------------------------------
    # Token exchange and refresh
    # -------------------------------------------------------------------------

    async def exchange_code(self, code: str, verifier: str) -> Dict[str, Any]:
        """Exchanges an authorization code for an access + refresh token."""
        client_id = self.client_id
        if not client_id:
            return {"status": "error", "message": "Missing Spotify client ID."}

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.settings.redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as http:
                resp = await http.post(self.TOKEN_URL, data=data)
            if resp.status_code >= 400:
                return {
                    "status": "error",
                    "message": f"Spotify rejected the login code ({resp.status_code}): {resp.text[:300]}",
                }
            payload = resp.json()
        except Exception as e:
            return {"status": "error", "message": f"Spotify token exchange failed: {e}"}

        payload["expires_at"] = time.time() + float(payload.get("expires_in", 3600)) - 30
        self.save_tokens(payload)
        logger.info("Spotify account linked successfully.")
        return {"status": "success", "message": "Spotify account linked.", "scope": payload.get("scope", "")}

    async def get_access_token(self, force_refresh: bool = False) -> Optional[str]:
        """Returns a valid access token, refreshing it from the refresh token as needed."""
        tokens = self.load_tokens()
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            return None

        if (
            not force_refresh
            and tokens.get("access_token")
            and float(tokens.get("expires_at", 0) or 0) > time.time() + 30
        ):
            return str(tokens["access_token"])

        client_id = self.client_id
        if not client_id:
            logger.warning("Spotify client ID is missing; cannot refresh the access token.")
            return None

        try:
            async with httpx.AsyncClient(timeout=20.0) as http:
                resp = await http.post(
                    self.TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                        "client_id": client_id,
                    },
                )
            if resp.status_code >= 400:
                logger.warning(
                    "Spotify refresh failed (%s): %s", resp.status_code, resp.text[:200]
                )
                return None
            payload = resp.json()
        except Exception as e:
            logger.warning("Spotify refresh request failed: %s", e)
            return None

        payload["refresh_token"] = payload.get("refresh_token") or refresh_token
        payload["expires_at"] = time.time() + float(payload.get("expires_in", 3600)) - 30
        self.save_tokens(payload)
        return str(payload.get("access_token") or "") or None

    # -------------------------------------------------------------------------
    # Interactive login
    # -------------------------------------------------------------------------

    async def login(self, timeout_seconds: float = 300.0, open_browser: bool = True) -> Dict[str, Any]:
        """
        Runs the full Authorization Code + PKCE flow.

        Starts a one-shot loopback callback server on the configured redirect URI,
        opens the authorization page, waits for Spotify to redirect back with the
        code, then exchanges it for a long-lived refresh token.
        """
        if not self.client_id:
            return {
                "status": "error",
                "message": (
                    "No Spotify client ID configured. Create a free app at "
                    "https://developer.spotify.com/dashboard, add the redirect URI "
                    f"'{self.settings.redirect_uri}', then run this again with "
                    "ASTRA_SPOTIFY_CLIENT_ID set or spotify.client_id in config.yaml."
                ),
            }

        redirect = urllib.parse.urlparse(self.settings.redirect_uri)
        host = redirect.hostname or "127.0.0.1"
        port = redirect.port or 8888
        callback_path = redirect.path or "/callback"

        verifier, challenge = self._pkce_pair()
        state = secrets.token_urlsafe(16)
        url = self.build_authorization_url(verifier, challenge, state)

        loop = asyncio.get_running_loop()
        code_future: asyncio.Future[str] = loop.create_future()

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                request_line = (await reader.readline()).decode("latin-1").strip()
                while True:
                    line = await reader.readline()
                    if line in (b"\r\n", b"\n", b""):
                        break
                parts = request_line.split(" ")
                target = parts[1] if len(parts) >= 2 else "/"
                parsed = urllib.parse.urlparse(target)
                params = urllib.parse.parse_qs(parsed.query)

                if parsed.path == callback_path and "code" in params:
                    returned_state = (params.get("state") or [""])[0]
                    if returned_state and returned_state != state:
                        body = "<h2>Astra: state mismatch. Login was not completed.</h2>"
                    elif not code_future.done():
                        code_future.set_result(params["code"][0])
                        body = "<h2>Astra is connected to Spotify. You can close this tab.</h2>"
                    else:
                        body = "<h2>Astra is already connected. You can close this tab.</h2>"
                elif "error" in params:
                    if not code_future.done():
                        code_future.set_exception(
                            RuntimeError(params["error"][0])
                        )
                    body = "<h2>Astra: Spotify login was cancelled.</h2>"
                else:
                    body = "<h2>Astra: waiting for Spotify login.</h2>"

                encoded = body.encode("utf-8")
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                    b"Content-Length: " + str(len(encoded)).encode() + b"\r\n\r\n" + encoded
                )
                await writer.drain()
            except Exception as e:
                logger.debug("Spotify callback handler error: %s", e)
            finally:
                try:
                    writer.close()
                except Exception:
                    pass

        try:
            server = await asyncio.start_server(handle, host, port)
        except Exception as e:
            return {
                "status": "error",
                "message": f"Could not listen on {host}:{port} for the Spotify callback: {e}",
            }

        print("Open this URL in your browser to link Spotify:")
        print(url)
        print(
            f"\nWaiting for the Spotify callback on http://{host}:{port}{callback_path} "
            f"(timeout {int(timeout_seconds)}s)..."
        )
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass

        try:
            code = await asyncio.wait_for(code_future, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            return {"status": "error", "message": "Spotify login timed out before the callback arrived."}
        except RuntimeError as e:
            return {"status": "error", "message": f"Spotify login failed: {e}"}
        finally:
            server.close()
            try:
                await server.wait_closed()
            except Exception:
                pass

        return await self.exchange_code(code, verifier)
