"""Visual fallback: locate a control in a screenshot and verify the action.

Responsibilities are deliberately split:

* ``perception.screen`` owns capture, OCR, privacy and screen context.
* ``LocalVisionProvider`` only localizes (returns candidates in pixels).
* ``coordinates`` maps pixels to validated desktop coordinates.
* ``actuators.screen_control`` is the only component that injects input.
* This controller composes them, enforces freshness/window checks, and
  verifies the result. It never reports success for a click alone.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from astra.actuators.screen_control import ScreenControlActuator
from astra.computer_control.coordinates import (
    CoordinateError,
    MonitorGeometry,
    ScreenMapper,
    map_bbox,
)
from astra.computer_control.vision import (
    LocalVisionProvider,
    VisionObservation,
    VisionPrivacyError,
)
from astra.desktop.hyprland_ipc import HyprlandIPC
from astra.perception.privacy import PrivacyGuard
from astra.perception.screen import ScreenCaptureEngine, ScreenFrame

logger = logging.getLogger("astra.computer_control.vision_controller")


class VisualController:
    """Locate visually, map safely, click through the existing actuator, verify."""

    def __init__(
        self,
        screen_engine: ScreenCaptureEngine,
        vision: Optional[LocalVisionProvider] = None,
        hyprland: Optional[HyprlandIPC] = None,
        actuator: Optional[ScreenControlActuator] = None,
        privacy: Optional[PrivacyGuard] = None,
        max_frame_age: float = 1.5,
        max_analysis_age: float = 60.0,
        min_confidence: float = 0.55,
        verification_delay: float = 0.45,
    ) -> None:
        self.screen = screen_engine
        self.vision = vision or LocalVisionProvider()
        self.hyprland = hyprland or HyprlandIPC()
        self.actuator = actuator or ScreenControlActuator()
        self.privacy = privacy or screen_engine.privacy_guard
        self.max_frame_age = max_frame_age
        # Local vision models can take tens of seconds on one frame; the
        # screenshot may be old, but its target region is re-checked against a
        # fresh capture before any coordinate is used.
        self.max_analysis_age = max_analysis_age
        self.min_confidence = min_confidence
        self.verification_delay = verification_delay

    # ------------------------------------------------------------------
    # Capability / status
    # ------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        vision_status = self.vision.status()
        return {
            "vision": vision_status,
            "input": self.actuator.capabilities(),
            "max_frame_age_seconds": self.max_frame_age,
            "min_confidence": self.min_confidence,
        }

    # ------------------------------------------------------------------
    # Locate
    # ------------------------------------------------------------------

    async def locate(
        self,
        instruction: str,
        window: Optional[str] = None,
        monitor: Optional[str] = None,
        min_confidence: Optional[float] = None,
        include_ocr: bool = True,
    ) -> Dict[str, Any]:
        """Finds candidates for a natural-language target, in desktop coordinates."""
        instruction = (instruction or "").strip()
        if not instruction:
            return self._error("invalid_target", "A target description is required.")

        threshold = self.min_confidence if min_confidence is None else min_confidence
        try:
            active = await self.hyprland.get_active_window()
            monitors = await self.hyprland.get_monitors()
        except Exception as exc:
            return self._error("window_query_failed", f"Could not read Hyprland state: {exc}")

        mapper = ScreenMapper.from_hyprctl(monitors)
        selected = self._select_monitor(mapper, active, monitor)
        if selected is None:
            return self._error(
                "monitor_unavailable",
                "No monitor geometry available for visual control.",
            )

        window_error = self._check_window(active, window)
        if window_error:
            return self._error("window_changed", window_error, monitor=selected.to_dict())

        frame, capture_error = await self._fresh_frame(selected, active)
        if frame is None:
            protected = bool(
                active
                and self.privacy.is_blacklisted(
                    active.get("class", ""), active.get("title", "")
                )
            )
            return self._error(
                "privacy_blocked" if protected else "capture_failed",
                capture_error or "Could not capture a screenshot.",
                monitor=selected.to_dict(),
            )

        if frame.window_class and self.privacy.is_blacklisted(
            frame.window_class, frame.window_title
        ):
            return self._error(
                "privacy_blocked",
                "The active window is privacy-protected; visual analysis is disabled.",
            )

        ocr_text = ""
        if include_ocr:
            ocr_text = frame.extracted_text or ""
            if not ocr_text:
                try:
                    raw = await asyncio.to_thread(self.screen.perform_ocr, frame.image)
                    ocr_text = self.privacy.redact_sensitive_text(raw or "")
                except Exception:
                    ocr_text = ""

        try:
            observation = await self.vision.locate(
                instruction,
                frame.image,
                frame.width,
                frame.height,
                ocr_text=ocr_text,
            )
        except VisionPrivacyError as exc:
            return self._error("privacy_blocked", str(exc))
        except Exception as exc:
            return self._error(
                "vision_unavailable",
                str(exc),
                hint=self.vision.status().get("hint"),
            )

        # The UI may have changed while the model was thinking; never use a
        # coordinate from a frame that is no longer representative.
        latest_active = await self._safe_active_window()
        if self._window_identity(active) != self._window_identity(latest_active):
            return self._error(
                "window_changed",
                "The active window changed during visual analysis; retry.",
                retryable=True,
            )
        analysis_age = frame.age()
        if analysis_age > self.max_analysis_age:
            return self._error(
                "stale_frame",
                "The screenshot became too old during visual analysis; retry.",
                retryable=True,
            )

        # If inference outlived the frame's freshness budget, re-capture and
        # confirm each candidate's region is unchanged before mapping it.
        stability_frame: Optional[ScreenFrame] = None
        if analysis_age > self.max_frame_age:
            stability_frame, stability_error = await self._fresh_frame(
                selected, active, force=True
            )
            if stability_frame is None:
                return self._error(
                    "stale_frame",
                    stability_error
                    or "Could not re-capture the screen after visual analysis.",
                    retryable=True,
                )

        candidates: List[Dict[str, Any]] = []
        rejected: List[str] = list(observation.rejected)
        for candidate in observation.candidates:
            if stability_frame is not None:
                ratio = self._region_change_ratio(
                    frame.image, stability_frame.image, candidate.bbox
                )
                if ratio is None or ratio > 0.01:
                    rejected.append(
                        f"{candidate.description!r}: screen changed after analysis "
                        f"({ratio if ratio is not None else 'unreadable'})"
                    )
                    continue
            try:
                mapped = map_bbox(
                    candidate.bbox, frame.width, frame.height, selected
                )
            except CoordinateError as exc:
                rejected.append(f"{candidate.description!r}: {exc}")
                continue
            candidate.desktop = mapped["desktop"]
            entry = candidate.to_dict()
            entry["screenshot"] = mapped["screenshot"]
            entry["meets_threshold"] = candidate.confidence >= threshold
            candidates.append(entry)

        if not candidates:
            return {
                "status": "not_found",
                "found": False,
                "instruction": instruction,
                "monitor": selected.to_dict(),
                "frame": frame.to_dict(),
                "observation": observation.to_dict(),
                "candidates": [],
                "rejected": rejected,
                "requires_clarification": False,
                "message": "The target was not located in the current screenshot.",
            }

        candidates.sort(key=lambda c: c["confidence"], reverse=True)
        top = candidates[0]
        ambiguous = observation.ambiguous or any(c["ambiguous"] for c in candidates)
        best = None
        if (
            not ambiguous
            and top["confidence"] >= threshold
            and top.get("desktop")
        ):
            best = top
        requires_clarification = ambiguous or (
            top["confidence"] < threshold and len(candidates) > 0
        )

        result = {
            "status": "success",
            "found": True,
            "instruction": instruction,
            "monitor": selected.to_dict(),
            "frame": frame.to_dict(),
            "observation": observation.to_dict(),
            "candidates": candidates,
            "best": best,
            "analysis_age_seconds": round(analysis_age, 2),
            "validated_after_inference": stability_frame is not None,
            "requires_clarification": requires_clarification,
            "rejected": rejected,
            "threshold": threshold,
        }
        if requires_clarification:
            result["message"] = (
                "Multiple or low-confidence matches; ask the user before acting."
            )
        return result

    # ------------------------------------------------------------------
    # Act + verify
    # ------------------------------------------------------------------

    async def click(
        self,
        instruction: str,
        window: Optional[str] = None,
        monitor: Optional[str] = None,
        min_confidence: Optional[float] = None,
        expect_change: bool = True,
        click_type: str = "single",
    ) -> Dict[str, Any]:
        """Locates the best candidate, clicks it, and verifies the screen changed."""
        located = await self.locate(
            instruction,
            window=window,
            monitor=monitor,
            min_confidence=min_confidence,
        )
        if located.get("status") != "success":
            return located
        if located.get("requires_clarification") or not located.get("best"):
            return {
                **located,
                "status": "needs_clarification",
                "message": located.get("message")
                or "The target is ambiguous or below the confidence threshold; nothing was clicked.",
            }

        best = located["best"]
        target = best["desktop"]
        before_frame = located["frame"]
        actuator_result = await self.actuator.click(
            x=int(target["x"]),
            y=int(target["y"]),
            button="left",
            double=click_type == "double",
        )
        if actuator_result.get("status") != "success":
            return {
                **located,
                "status": "action_failed",
                "action": actuator_result,
                "message": actuator_result.get("message")
                or "The input controller rejected the click.",
            }

        verification = await self.verify_change(
            before_hash=before_frame.get("frame_hash", ""),
            expected_change=expect_change,
            monitor=located["monitor"]["name"],
            window=window,
        )
        verified = verification.get("verified")
        status = "success" if verified else "unverified"
        logger.info(
            "visual_click %s",
            json.dumps(
                {
                    "instruction": instruction,
                    "target": best.get("description"),
                    "desktop": target,
                    "confidence": best.get("confidence"),
                    "verified": verified,
                },
                default=str,
            ),
        )
        return {
            **located,
            "status": status,
            "action": actuator_result,
            "verification": verification,
            "message": (
                "Click sent and the screen changed as expected."
                if verified
                else "Click was sent but the expected screen change was not observed."
            ),
        }

    async def verify_change(
        self,
        before_hash: str,
        expected_change: bool = True,
        monitor: Optional[str] = None,
        window: Optional[str] = None,
        delay: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Captures a fresh frame and checks whether the UI changed."""
        await asyncio.sleep(self.verification_delay if delay is None else delay)
        active = await self._safe_active_window()
        if window and self._check_window(active, window):
            return {
                "verified": False,
                "reason": "window_changed",
                "message": self._check_window(active, window) or "",
            }
        monitors = await self.hyprland.get_monitors()
        mapper = ScreenMapper.from_hyprctl(monitors)
        selected = self._select_monitor(mapper, active, monitor)
        if selected is None:
            return {"verified": False, "reason": "monitor_unavailable"}

        frame, error = await self._fresh_frame(selected, active, force=True)
        if frame is None:
            return {
                "verified": False,
                "reason": "capture_failed",
                "message": error or "",
            }
        changed = frame.frame_hash != before_hash
        verified = changed if expected_change else not changed
        result = {
            "verified": verified,
            "changed": changed,
            "before_hash": before_hash,
            "after_hash": frame.frame_hash,
            "after_frame_age_seconds": round(frame.age(), 3),
            "monitor": selected.name,
        }
        if not verified:
            result["reason"] = "no_visible_change" if expected_change else "unexpected_change"
            result["message"] = (
                "The screen did not change after the action."
                if expected_change
                else "The screen changed although no change was expected."
            )
        return result

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _region_change_ratio(
        before_png: bytes, after_png: bytes, bbox: Dict[str, Any], padding: int = 6
    ) -> Optional[float]:
        """Fraction of changed pixels inside a candidate bbox.

        Returns ``None`` when either image cannot be decoded or the crops have
        different sizes, which callers treat as unsafe.
        """
        try:
            import io

            import numpy as np
            from PIL import Image

            before = Image.open(io.BytesIO(before_png)).convert("RGB")
            after = Image.open(io.BytesIO(after_png)).convert("RGB")
            left = max(0, int(bbox["x"]) - padding)
            top = max(0, int(bbox["y"]) - padding)
            right = min(before.width, int(bbox["x"] + bbox["width"]) + padding)
            bottom = min(before.height, int(bbox["y"] + bbox["height"]) + padding)
            if right <= left or bottom <= top:
                return None
            crop_before = before.crop((left, top, right, bottom))
            crop_after = after.crop((left, top, right, bottom))
            if crop_before.size != crop_after.size:
                return None
            a = np.asarray(crop_before, dtype=np.int16)
            b = np.asarray(crop_after, dtype=np.int16)
            diff = np.abs(a - b).max(axis=2)
            return float((diff > 12).mean())
        except Exception:
            return None

    def _select_monitor(
        self,
        mapper: ScreenMapper,
        active: Optional[Dict[str, Any]],
        monitor: Optional[str],
    ) -> Optional[MonitorGeometry]:
        if monitor:
            return mapper.by_name(monitor) or mapper.focused()
        if active and active.get("monitor_id") is not None:
            selected = mapper.by_id(active.get("monitor_id"))
            if selected is not None:
                return selected
        return mapper.focused()

    async def _fresh_frame(
        self,
        monitor: MonitorGeometry,
        active: Optional[Dict[str, Any]],
        force: bool = False,
    ) -> tuple[Optional[ScreenFrame], Optional[str]]:
        if not force:
            cached = self.screen.get_latest_frame(self.max_frame_age)
            if (
                cached is not None
                and cached.monitor == monitor.name
                and cached.window_title == ((active or {}).get("title") or "")
            ):
                return cached, None

        window_class = (active or {}).get("class", "") or ""
        window_title = (active or {}).get("title", "") or ""
        if self.privacy.is_blacklisted(window_class, window_title):
            return None, "The active window is privacy-protected."
        try:
            frame = await self.screen.capture_now(
                window_class=window_class,
                window_title=window_title,
                monitor=monitor.name,
                monitor_geometry=monitor.to_dict(),
                force_ocr=True,
            )
        except Exception as exc:
            return None, f"Screenshot capture failed: {exc}"
        if frame is None:
            return None, "grim did not return a screenshot (is grim installed?)."
        return frame, None

    async def _safe_active_window(self) -> Optional[Dict[str, Any]]:
        try:
            return await self.hyprland.get_active_window()
        except Exception:
            return None

    @staticmethod
    def _window_identity(window: Optional[Dict[str, Any]]) -> tuple:
        if not window:
            return ()
        return (window.get("address"), window.get("class"), window.get("title"))

    def _check_window(
        self, active: Optional[Dict[str, Any]], expected: Optional[str]
    ) -> Optional[str]:
        if not expected:
            return None
        if not active:
            return "No active window to match against."
        needle = expected.lower().strip()
        haystack = f"{active.get('class', '')} {active.get('title', '')}".lower()
        if needle not in haystack:
            return (
                f"Active window is '{active.get('title') or active.get('class')}', "
                f"not '{expected}'."
            )
        return None

    @staticmethod
    def _error(
        reason: str,
        message: str,
        monitor: Optional[Dict[str, Any]] = None,
        retryable: bool = False,
        hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "status": "error",
            "reason": reason,
            "message": message,
            "retryable": retryable,
        }
        if monitor:
            result["monitor"] = monitor
        if hint:
            result["hint"] = hint
        return result
