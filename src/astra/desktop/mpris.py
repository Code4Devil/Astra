"""
Universal MPRIS D-Bus Media Controller for Astra 2.0.

Provides standard Linux media control via org.mpris.MediaPlayer2 interface:
- Player discovery (Spotify, Zen Browser, Firefox, Chrome, VLC, MPV, etc.)
- Play, pause, play-pause toggle, stop, next, previous track controls
- Rich metadata extraction (title, artist, album, art URL, track length, playback status)
- MPRIS volume adjustments
- Non-blocking async D-Bus communication with graceful headless/test simulation fallback.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger("astra.desktop.mpris")


class MPRISClient:
    """
    Asynchronous D-Bus client for controlling MPRIS v2-compliant media players.
    """

    MPRIS_PREFIX = "org.mpris.MediaPlayer2."
    MPRIS_PATH = "/org/mpris/MediaPlayer2"
    MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
    MPRIS_ROOT_IFACE = "org.mpris.MediaPlayer2"
    PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"

    def __init__(self, bus_address: Optional[str] = None) -> None:
        self._custom_bus_address = bus_address

    def _get_bus_address(self) -> Optional[str]:
        """Resolves the active D-Bus session bus address."""
        if self._custom_bus_address:
            return self._custom_bus_address
        if "DBUS_SESSION_BUS_ADDRESS" in os.environ:
            return os.environ["DBUS_SESSION_BUS_ADDRESS"]
        uid = os.getuid()
        xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        sock_path = os.path.join(xdg_runtime, "bus")
        if os.path.exists(sock_path):
            return f"unix:path={sock_path}"
        return None

    @property
    def is_available(self) -> bool:
        """Checks if session bus is reachable."""
        addr = self._get_bus_address()
        if not addr:
            return False
        if addr.startswith("unix:path="):
            path = addr.replace("unix:path=", "")
            return os.path.exists(path)
        if os.path.isabs(addr):
            return os.path.exists(addr)
        return True

    async def _get_bus(self):
        """Connects to the session MessageBus via dbus_fast."""
        addr = self._get_bus_address()
        if not addr:
            return None
        try:
            from dbus_fast.aio import MessageBus
            from dbus_fast import BusType

            if addr.startswith("unix:path="):
                bus = await MessageBus(bus_address=addr).connect()
            else:
                bus = await MessageBus(bus_type=BusType.SESSION).connect()
            return bus
        except Exception as e:
            logger.debug("Could not connect to session bus at %s: %s", addr, e)
            return None

    # --------------------------------------------------------------------------
    # Discovery
    # --------------------------------------------------------------------------

    async def list_players(self) -> List[Dict[str, Any]]:
        """
        Discovers all active MPRIS media players and returns their metadata.
        """
        if not self.is_available:
            return []

        bus = await self._get_bus()
        if not bus:
            return []

        players: List[Dict[str, Any]] = []
        try:
            from dbus_fast import Message

            # Query all registered names on the bus
            list_msg = Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="ListNames",
            )
            reply = await bus.call(list_msg)
            if not reply or not reply.body:
                return []

            all_names: List[str] = reply.body[0]
            mpris_names = [n for n in all_names if n.startswith(self.MPRIS_PREFIX)]

            for bus_name in mpris_names:
                info = await self._inspect_player(bus, bus_name)
                if info:
                    players.append(info)

        except Exception as e:
            logger.error("Error listing MPRIS players: %s", e)
        finally:
            bus.disconnect()

        return players

    async def _inspect_player(self, bus: Any, bus_name: str) -> Optional[Dict[str, Any]]:
        """Extracts identity and playback properties for a specific player bus name."""
        from dbus_fast import Message

        short_name = bus_name.replace(self.MPRIS_PREFIX, "")
        identity = short_name.split(".")[0].capitalize()

        # 1. Identity
        try:
            id_msg = Message(
                destination=bus_name,
                path=self.MPRIS_PATH,
                interface=self.PROPERTIES_IFACE,
                member="Get",
                signature="ss",
                body=[self.MPRIS_ROOT_IFACE, "Identity"],
            )
            id_reply = await bus.call(id_msg)
            if id_reply and id_reply.body:
                identity = str(id_reply.body[0].value)
        except Exception:
            pass

        # 2. Player Properties
        playback_status = "Unknown"
        metadata_dict: Dict[str, Any] = {}
        volume = None
        can_control = True
        can_play = True
        can_pause = True
        can_go_next = False
        can_go_previous = False

        try:
            props_msg = Message(
                destination=bus_name,
                path=self.MPRIS_PATH,
                interface=self.PROPERTIES_IFACE,
                member="GetAll",
                signature="s",
                body=[self.MPRIS_PLAYER_IFACE],
            )
            props_reply = await bus.call(props_msg)
            if props_reply and props_reply.body:
                raw_props = props_reply.body[0]
                if "PlaybackStatus" in raw_props:
                    playback_status = str(raw_props["PlaybackStatus"].value)
                if "Volume" in raw_props:
                    try:
                        volume = round(float(raw_props["Volume"].value) * 100)
                    except Exception:
                        pass
                if "CanControl" in raw_props:
                    can_control = bool(raw_props["CanControl"].value)
                if "CanPlay" in raw_props:
                    can_play = bool(raw_props["CanPlay"].value)
                if "CanPause" in raw_props:
                    can_pause = bool(raw_props["CanPause"].value)
                if "CanGoNext" in raw_props:
                    can_go_next = bool(raw_props["CanGoNext"].value)
                if "CanGoPrevious" in raw_props:
                    can_go_previous = bool(raw_props["CanGoPrevious"].value)

                if "Metadata" in raw_props:
                    meta_variants = raw_props["Metadata"].value
                    for k, v in meta_variants.items():
                        metadata_dict[k] = v.value
        except Exception as e:
            logger.debug("Failed querying player properties for %s: %s", bus_name, e)

        # Parse common xesam metadata fields
        title = str(metadata_dict.get("xesam:title") or "").strip()
        artists = metadata_dict.get("xesam:artist") or []
        if isinstance(artists, list):
            artist_str = ", ".join(str(a) for a in artists if a).strip()
        else:
            artist_str = str(artists).strip()
        album = str(metadata_dict.get("xesam:album") or "").strip()
        art_url = str(metadata_dict.get("mpris:artUrl") or "").strip()
        length_us = metadata_dict.get("mpris:length") or 0
        length_sec = round(length_us / 1_000_000, 1) if length_us else None

        return {
            "bus_name": bus_name,
            "short_name": short_name,
            "identity": identity,
            "playback_status": playback_status,
            "title": title,
            "artist": artist_str,
            "album": album,
            "art_url": art_url,
            "length_seconds": length_sec,
            "volume_percent": volume,
            "can_control": can_control,
            "can_play": can_play,
            "can_pause": can_pause,
            "can_go_next": can_go_next,
            "can_go_previous": can_go_previous,
        }

    # --------------------------------------------------------------------------
    # Player Resolution
    # --------------------------------------------------------------------------

    async def _resolve_target_bus(self, bus: Any, target: Optional[str] = None) -> Optional[str]:
        """
        Resolves the appropriate player bus name based on target filter or active playback.
        """
        from dbus_fast import Message

        list_msg = Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="ListNames",
        )
        reply = await bus.call(list_msg)
        if not reply or not reply.body:
            return None

        mpris_names = [n for n in reply.body[0] if n.startswith(self.MPRIS_PREFIX)]
        if not mpris_names:
            return None

        if target:
            target_norm = target.lower().strip()
            # 1. Exact or substring match in bus name
            for name in mpris_names:
                if target_norm in name.lower():
                    return name
            # 2. Check identity match
            for name in mpris_names:
                try:
                    id_msg = Message(
                        destination=name,
                        path=self.MPRIS_PATH,
                        interface=self.PROPERTIES_IFACE,
                        member="Get",
                        signature="ss",
                        body=[self.MPRIS_ROOT_IFACE, "Identity"],
                    )
                    id_reply = await bus.call(id_msg)
                    if id_reply and id_reply.body:
                        ident = str(id_reply.body[0].value).lower()
                        if target_norm in ident:
                            return name
                except Exception:
                    pass

        # If no target specified, prioritize 'Playing' player, then 'Paused', then first
        playing_bus = None
        paused_bus = None
        for name in mpris_names:
            try:
                status_msg = Message(
                    destination=name,
                    path=self.MPRIS_PATH,
                    interface=self.PROPERTIES_IFACE,
                    member="Get",
                    signature="ss",
                    body=[self.MPRIS_PLAYER_IFACE, "PlaybackStatus"],
                )
                status_reply = await bus.call(status_msg)
                if status_reply and status_reply.body:
                    st = str(status_reply.body[0].value)
                    if st == "Playing" and not playing_bus:
                        playing_bus = name
                    elif st == "Paused" and not paused_bus:
                        paused_bus = name
            except Exception:
                pass

        return playing_bus or paused_bus or mpris_names[0]

    # --------------------------------------------------------------------------
    # Actions
    # --------------------------------------------------------------------------

    async def _call_player_method(self, method_name: str, target: Optional[str] = None) -> Dict[str, Any]:
        """Dispatches a parameterless method to the target MPRIS player."""
        if not self.is_available:
            return {
                "status": "simulated",
                "action": method_name.lower(),
                "target": target,
                "message": "D-Bus session bus not available; simulated media command.",
            }

        bus = await self._get_bus()
        if not bus:
            return {
                "status": "simulated",
                "action": method_name.lower(),
                "target": target,
                "message": "Could not connect to D-Bus session bus; simulated media command.",
            }

        try:
            from dbus_fast import Message

            target_bus = await self._resolve_target_bus(bus, target)
            if not target_bus:
                return {
                    "status": "error",
                    "action": method_name.lower(),
                    "message": f"No active media player found matching '{target}'." if target else "No active media players currently running.",
                }

            msg = Message(
                destination=target_bus,
                path=self.MPRIS_PATH,
                interface=self.MPRIS_PLAYER_IFACE,
                member=method_name,
            )
            await bus.call(msg)

            # Re-inspect to get updated status
            info = await self._inspect_player(bus, target_bus)
            ident = info.get("identity") if info else target_bus.split(".")[-1]
            status = info.get("playback_status") if info else "Updated"
            title = info.get("title") if info else ""

            summary_parts = [f"{ident}: {method_name}"]
            if title:
                summary_parts.append(f"('{title}')")
            summary_parts.append(f"[{status}]")

            return {
                "status": "success",
                "action": method_name.lower(),
                "player": ident,
                "bus_name": target_bus,
                "playback_status": status,
                "title": title,
                "summary": " ".join(summary_parts),
            }
        except Exception as e:
            logger.error("Error executing MPRIS %s: %s", method_name, e)
            return {"status": "error", "action": method_name.lower(), "message": str(e)}
        finally:
            bus.disconnect()

    async def play(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Starts or resumes media playback."""
        return await self._call_player_method("Play", target)

    async def pause(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Pauses media playback."""
        return await self._call_player_method("Pause", target)

    async def play_pause(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Toggles play/pause state."""
        return await self._call_player_method("PlayPause", target)

    async def stop(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Stops media playback."""
        return await self._call_player_method("Stop", target)

    async def next(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Skips to the next track."""
        return await self._call_player_method("Next", target)

    async def previous(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Skips to the previous track."""
        return await self._call_player_method("Previous", target)

    async def get_current_track(self, target: Optional[str] = None) -> Dict[str, Any]:
        """
        Returns full metadata and playback state of the target or active media player.
        """
        if not self.is_available:
            return {
                "status": "simulated",
                "action": "status",
                "message": "D-Bus session bus not available; simulated media track query.",
            }

        bus = await self._get_bus()
        if not bus:
            return {
                "status": "simulated",
                "action": "status",
                "message": "Could not connect to D-Bus session bus; simulated media track query.",
            }

        try:
            target_bus = await self._resolve_target_bus(bus, target)
            if not target_bus:
                return {
                    "status": "success",
                    "player": None,
                    "playback_status": "Stopped",
                    "title": "",
                    "artist": "",
                    "album": "",
                    "message": "No active media players currently running.",
                    "summary": "No active media players found.",
                }

            info = await self._inspect_player(bus, target_bus)
            if not info:
                return {
                    "status": "error",
                    "message": f"Failed to retrieve metadata from player '{target_bus}'.",
                }

            title = info.get("title") or "Unknown Title"
            artist = info.get("artist") or "Unknown Artist"
            status = info.get("playback_status") or "Unknown"
            ident = info.get("identity") or "Media Player"

            summary = f"{ident} is {status.lower()}: '{title}' by {artist}" if info.get("title") else f"{ident} is {status.lower()} (no track metadata)."

            return {
                "status": "success",
                "action": "status",
                "player": ident,
                "bus_name": target_bus,
                "playback_status": status,
                "title": info.get("title", ""),
                "artist": info.get("artist", ""),
                "album": info.get("album", ""),
                "art_url": info.get("art_url", ""),
                "length_seconds": info.get("length_seconds"),
                "volume_percent": info.get("volume_percent"),
                "can_play": info.get("can_play", True),
                "can_pause": info.get("can_pause", True),
                "can_go_next": info.get("can_go_next", False),
                "can_go_previous": info.get("can_go_previous", False),
                "summary": summary,
            }
        except Exception as e:
            logger.error("Error querying MPRIS current track: %s", e)
            return {"status": "error", "action": "status", "message": str(e)}
        finally:
            bus.disconnect()

    async def set_player_volume(self, volume_percent: int, target: Optional[str] = None) -> Dict[str, Any]:
        """
        Sets the MPRIS player volume property (0-100%).
        """
        if not self.is_available:
            return {
                "status": "simulated",
                "action": "set_volume",
                "volume_percent": volume_percent,
                "message": "D-Bus session bus not available; simulated player volume command.",
            }

        bus = await self._get_bus()
        if not bus:
            return {
                "status": "simulated",
                "action": "set_volume",
                "volume_percent": volume_percent,
                "message": "Could not connect to D-Bus session bus; simulated player volume command.",
            }

        try:
            from dbus_fast import Message, Variant

            target_bus = await self._resolve_target_bus(bus, target)
            if not target_bus:
                return {
                    "status": "error",
                    "action": "set_volume",
                    "message": "No active media players currently running.",
                }

            vol_ratio = max(0.0, min(1.0, volume_percent / 100.0))
            msg = Message(
                destination=target_bus,
                path=self.MPRIS_PATH,
                interface=self.PROPERTIES_IFACE,
                member="Set",
                signature="ssv",
                body=[self.MPRIS_PLAYER_IFACE, "Volume", Variant("d", vol_ratio)],
            )
            await bus.call(msg)

            info = await self._inspect_player(bus, target_bus)
            ident = info.get("identity") if info else "Media Player"

            return {
                "status": "success",
                "action": "set_volume",
                "player": ident,
                "bus_name": target_bus,
                "volume_percent": volume_percent,
                "summary": f"{ident} player volume set to {volume_percent}%.",
            }
        except Exception as e:
            logger.error("Error setting MPRIS player volume: %s", e)
            return {"status": "error", "action": "set_volume", "message": str(e)}
        finally:
            bus.disconnect()
