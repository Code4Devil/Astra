"""
OAuth 2.0 Authentication Manager for Google Calendar Integration in Astra 2.0.

Manages credentials discovery, browser-based user authorization flow,
token persistence, and automatic token refresh.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from astra.config.xdg import get_config_dir, get_data_dir

logger = logging.getLogger("astra.integrations.calendar.auth")

SCOPES: List[str] = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]

DEFAULT_CREDENTIALS_FILENAME = "google_calendar_credentials.json"
DEFAULT_TOKEN_FILENAME = "google_calendar_token.json"


class GoogleCalendarAuth:
    """
    Manages OAuth 2.0 lifecycle for Google Calendar API.
    """

    def __init__(
        self,
        credentials_path: Optional[Path] = None,
        token_path: Optional[Path] = None,
        scopes: Optional[List[str]] = None,
    ) -> None:
        self.config_dir = get_config_dir()
        self.data_dir = get_data_dir()
        self.scopes = scopes or SCOPES

        self._explicit_token_path = token_path is not None

        # Discover credentials path
        self.credentials_path = credentials_path or self._find_credentials_path()
        self.token_path = token_path or (self.data_dir / DEFAULT_TOKEN_FILENAME)

    def _find_credentials_path(self) -> Path:
        """Finds OAuth client credentials in standard Astra config locations."""
        candidates = [
            self.config_dir / DEFAULT_CREDENTIALS_FILENAME,
            self.config_dir / "google_credentials.json",
            self.config_dir / "credentials.json",
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                return c
        return candidates[0]

    def is_configured(self) -> bool:
        """Checks if OAuth 2.0 client credentials file is present."""
        return self.credentials_path.exists() and self.credentials_path.is_file()

    def is_authenticated(self) -> bool:
        """Checks if a valid or refreshable token is present."""
        creds = self.get_credentials()
        return creds is not None and (creds.valid or creds.refresh_token is not None)

    def get_credentials(self) -> Optional[Any]:
        """
        Loads cached Google OAuth2 Credentials, automatically refreshing expired tokens.
        Returns google.oauth2.credentials.Credentials or None.
        """
        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
        except ImportError:
            logger.error("google-auth library not installed in runtime environment.")
            return None

        creds = None
        if self._explicit_token_path:
            candidate_paths = [self.token_path]
        else:
            candidate_paths = [
                self.token_path,
                self.config_dir / DEFAULT_TOKEN_FILENAME,
            ]
        for path in candidate_paths:
            if path.exists():
                try:
                    creds = Credentials.from_authorized_user_file(str(path), self.scopes)
                    if creds:
                        break
                except Exception as e:
                    logger.warning("Failed loading cached token from %s: %s", path, e)

        if creds:
            if creds.valid:
                return creds
            if creds.expired and creds.refresh_token:
                try:
                    logger.info("Google Calendar token expired. Refreshing token...")
                    creds.refresh(Request())
                    self.save_credentials(creds)
                    return creds
                except Exception as ref_err:
                    logger.error("Failed refreshing Google token: %s", ref_err)
                    return None

        return None

    def save_credentials(self, creds: Any) -> None:
        """Saves authorized user credentials to token_path and config directory backup."""
        try:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
            os.chmod(self.token_path, 0o600)
            logger.info("Saved Google Calendar token to %s", self.token_path)
            
            # Also sync to config_dir for high resilience across environments
            cfg_token = self.config_dir / DEFAULT_TOKEN_FILENAME
            if cfg_token != self.token_path:
                cfg_token.parent.mkdir(parents=True, exist_ok=True)
                cfg_token.write_text(creds.to_json(), encoding="utf-8")
                os.chmod(cfg_token, 0o600)
        except Exception as e:
            logger.error("Failed saving Google Calendar token: %s", e)

    async def start_auth_flow(self, port: int = 8088) -> Dict[str, Any]:
        """
        Runs browser-based OAuth 2.0 flow using InstalledAppFlow in a background thread.
        Spawns local server on `port` and captures the authorization code.
        """
        if not self.is_configured():
            return {
                "status": "error",
                "message": (
                    f"Google Calendar OAuth credentials not found at '{self.credentials_path}'. "
                    "Please download OAuth client ID credentials (Desktop app) from Google Cloud Console "
                    f"and place it at '{self.credentials_path}'."
                ),
            }

        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError:
            return {
                "status": "error",
                "message": "google-auth-oauthlib is not installed.",
            }

        def _run_flow() -> Any:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(self.credentials_path),
                self.scopes,
            )
            # Opens default browser (e.g. Zen / Chrome / Firefox)
            return flow.run_local_server(
                port=port,
                prompt="consent",
                success_message="Astra is now authorized to access your Google Calendar! You can close this tab.",
            )

        loop = asyncio.get_running_loop()
        try:
            logger.info("Starting Google OAuth 2.0 local server flow on port %d...", port)
            creds = await loop.run_in_executor(None, _run_flow)
            if creds:
                self.save_credentials(creds)
                return {
                    "status": "success",
                    "message": "Google Calendar authorization completed successfully.",
                }
            return {"status": "error", "message": "Failed to obtain valid credentials."}
        except Exception as e:
            logger.error("OAuth 2.0 flow failed: %s", e)
            return {"status": "error", "message": str(e)}

    def revoke(self) -> Dict[str, Any]:
        """Removes local token file to log out from Google Calendar."""
        if self.token_path.exists():
            try:
                self.token_path.unlink()
                logger.info("Removed Google Calendar token: %s", self.token_path)
                return {"status": "success", "message": "Google Calendar authorization revoked."}
            except Exception as e:
                return {"status": "error", "message": f"Could not remove token: {e}"}
        return {"status": "success", "message": "No active authorization found."}
