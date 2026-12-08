"""Phase 3 controller tests: locate → map → click → verify, with safety gates."""

import io
import time
import unittest

from astra.computer_control.vision import VisionObservation, VisualCandidate
from astra.computer_control.vision_controller import VisualController
from astra.perception.privacy import PrivacyGuard
from astra.perception.screen import ScreenFrame

ACTIVE = {
    "address": "0xabc",
    "class": "code",
    "title": "test.py - Code",
    "monitor_id": 0,
}
MONITORS = [
    {"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1, "x": 0, "y": 0, "focused": True},
]


def png_image(width=1920, height=1080, color=(200, 30, 30)):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def make_frame(
    frame_hash="aaa",
    monitor="eDP-1",
    width=1920,
    height=1080,
    age=0.0,
    window_class="code",
    title="test.py - Code",
    image=None,
):
    return ScreenFrame(
        image=image or (b"\x89PNG\r\n\x1a\n" + frame_hash.encode()),
        width=width,
        height=height,
        timestamp=time.time() - age,
        window_class=window_class,
        window_title=title,
        monitor=monitor,
        frame_hash=frame_hash,
        extracted_text="Save Cancel",
    )


class FakeScreen:
    def __init__(self, frames):
        self.privacy_guard = PrivacyGuard()
        self.frames = list(frames)
        self.captures = []

    def get_latest_frame(self, max_age_seconds=None):
        return None

    async def capture_now(self, **kwargs):
        self.captures.append(kwargs)
        return self.frames.pop(0) if self.frames else None

    def perform_ocr(self, image):
        return "Save Cancel"


class FakeVision:
    def __init__(self, observation):
        self.observation = observation
        self.calls = []

    async def locate(self, instruction, image, width, height, ocr_text=""):
        self.calls.append(
            {"instruction": instruction, "width": width, "height": height, "ocr": ocr_text}
        )
        return self.observation

    def status(self):
        return {"available": True, "model": "fake-vision"}


class FakeHyprland:
    def __init__(self, active=None, monitors=None, alternate_active=None):
        self.active = active or dict(ACTIVE)
        self.monitors = MONITORS if monitors is None else monitors
        self.alternate_active = alternate_active
        self.active_calls = 0

    async def get_active_window(self):
        self.active_calls += 1
        if self.alternate_active is not None and self.active_calls > 1:
            return dict(self.alternate_active)
        return dict(self.active)

    async def get_monitors(self):
        return list(self.monitors)


class FakeActuator:
    def __init__(self, error=None):
        self.clicks = []
        self.error = error

    async def click(self, x=None, y=None, button="left", double=False):
        if self.error:
            return {"status": "error", "message": self.error}
        self.clicks.append({"x": x, "y": y, "button": button, "double": double})
        return {"status": "success", "x": x, "y": y, "button": button}

    def capabilities(self):
        return {"hyprland": True, "wtype": True}


def observation(candidates, found=True, confidence=None):
    return VisionObservation(
        found=found,
        confidence=confidence if confidence is not None else max(
            (c.confidence for c in candidates), default=0.0
        ),
        candidates=candidates,
        screenshot_width=1920,
        screenshot_height=1080,
        model="fake-vision",
    )


def candidate(x=100, y=100, width=40, height=20, confidence=0.9, description="gear icon"):
    return VisualCandidate(
        description=description,
        bbox={"x": x, "y": y, "width": width, "height": height},
        confidence=confidence,
        evidence="icon",
    )


def build(frames, obs, hyprland=None, actuator=None, **kwargs):
    screen = FakeScreen(frames)
    vision = FakeVision(obs)
    hypr = hyprland or FakeHyprland()
    act = actuator or FakeActuator()
    controller = VisualController(
        screen_engine=screen,
        vision=vision,
        hyprland=hypr,
        actuator=act,
        privacy=screen.privacy_guard,
        verification_delay=0,
        **kwargs,
    )
    return controller, screen, vision, hypr, act


class TestLocate(unittest.IsolatedAsyncioTestCase):
    async def test_locate_maps_center_to_desktop(self):
        controller, screen, vision, _, _ = build([make_frame()], observation([candidate()]))
        result = await controller.locate("find the gear icon", window="Code")

        self.assertEqual(result["status"], "success")
        self.assertTrue(result["found"])
        self.assertEqual(result["best"]["desktop"]["x"], 120)
        self.assertEqual(result["best"]["desktop"]["y"], 110)
        self.assertEqual(result["monitor"]["name"], "eDP-1")
        self.assertEqual(vision.calls[0]["ocr"], "Save Cancel")
        # A fresh monitor capture is requested through the existing engine.
        self.assertEqual(screen.captures[0]["monitor"], "eDP-1")

    async def test_locate_hidpi_mapping(self):
        monitors = [
            {"name": "eDP-1", "width": 2560, "height": 1440, "scale": 2, "x": 0, "y": 0, "focused": True}
        ]
        controller, _, _, _, _ = build(
            [make_frame(width=2560, height=1440)],
            observation([candidate(x=1260, y=700, width=40, height=40)]),
            hyprland=FakeHyprland(monitors=monitors),
        )
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["best"]["desktop"]["x"], 640)
        self.assertEqual(result["best"]["desktop"]["y"], 360)

    async def test_locate_second_monitor_offset(self):
        monitors = [
            {"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1, "x": 0, "y": 0},
            {"name": "HDMI-A-1", "width": 1920, "height": 1080, "scale": 1, "x": 1920, "y": 0, "focused": True},
        ]
        active = dict(ACTIVE, monitor_id=1)
        controller, _, _, _, _ = build(
            [make_frame(monitor="HDMI-A-1")],
            observation([candidate()]),
            hyprland=FakeHyprland(active=active, monitors=monitors),
        )
        result = await controller.locate("find it")
        self.assertEqual(result["best"]["desktop"]["x"], 2040)
        self.assertEqual(result["best"]["desktop"]["y"], 110)

    async def test_window_mismatch_refuses_and_does_not_capture(self):
        controller, screen, vision, _, _ = build([make_frame()], observation([candidate()]))
        result = await controller.locate("click Save", window="Firefox")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "window_changed")
        self.assertEqual(screen.captures, [])
        self.assertEqual(vision.calls, [])

    async def test_window_change_during_inference_is_detected(self):
        alternate = dict(ACTIVE, address="0xdef", title="Other - Code")
        controller, _, _, _, _ = build(
            [make_frame()],
            observation([candidate()]),
            hyprland=FakeHyprland(alternate_active=alternate),
        )
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "window_changed")
        self.assertTrue(result["retryable"])

    async def test_stale_frame_is_rejected(self):
        controller, _, _, _, _ = build(
            [make_frame(age=30)], observation([candidate()]), max_frame_age=1.5
        )
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "stale_frame")

    async def test_ambiguous_candidates_require_clarification(self):
        obs = observation([candidate(confidence=0.9), candidate(x=300, confidence=0.86)])
        controller, _, _, _, _ = build([make_frame()], obs)
        result = await controller.locate("find the icon")
        self.assertTrue(result["requires_clarification"])
        self.assertIsNone(result["best"])
        self.assertEqual(len(result["candidates"]), 2)

    async def test_low_confidence_requires_clarification(self):
        controller, _, _, _, _ = build(
            [make_frame()], observation([candidate(confidence=0.3)])
        )
        result = await controller.locate("find the icon")
        self.assertTrue(result["requires_clarification"])
        self.assertIsNone(result["best"])

    async def test_stale_analysis_is_revalidated_by_stable_region(self):
        red = png_image()
        controller, _, _, _, _ = build(
            [
                make_frame("old", age=8, image=red),
                make_frame("new", age=0, image=red),
            ],
            observation([candidate()]),
            max_frame_age=1.5,
            max_analysis_age=60,
        )
        result = await controller.locate("find the gear icon")
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["validated_after_inference"])
        self.assertGreater(result["analysis_age_seconds"], 1.5)

    async def test_stale_analysis_with_changed_region_is_rejected(self):
        controller, _, _, _, _ = build(
            [
                make_frame("old", age=8, image=png_image(color=(200, 30, 30))),
                make_frame("new", age=0, image=png_image(color=(30, 30, 200))),
            ],
            observation([candidate()]),
            max_frame_age=1.5,
            max_analysis_age=60,
        )
        result = await controller.locate("find the gear icon")
        self.assertEqual(result["status"], "not_found")
        self.assertTrue(any("screen changed" in reason for reason in result["rejected"]))

    async def test_analysis_older_than_max_is_rejected(self):
        controller, _, _, _, _ = build(
            [make_frame("old", age=120)],
            observation([candidate()]),
            max_frame_age=1.5,
            max_analysis_age=60,
        )
        result = await controller.locate("find the gear icon")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "stale_frame")

    async def test_no_candidates_returns_not_found(self):
        controller, _, _, _, _ = build([make_frame()], observation([], found=False))
        result = await controller.locate("find a unicorn")
        self.assertEqual(result["status"], "not_found")
        self.assertFalse(result["found"])

    async def test_out_of_screenshot_candidates_are_rejected(self):
        bad = candidate(x=1900, y=100, width=100, height=40)
        controller, _, _, _, _ = build([make_frame()], observation([bad]))
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "not_found")
        self.assertTrue(result["rejected"])

    async def test_capture_failure_is_reported(self):
        controller, _, _, _, _ = build([], observation([candidate()]))
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "capture_failed")

    async def test_privacy_blacklisted_window_blocks_capture(self):
        active = dict(ACTIVE, **{"class": "bitwarden", "title": "Vault"})
        controller, screen, vision, _, _ = build(
            [make_frame(window_class="bitwarden", title="Vault")],
            observation([candidate()]),
            hyprland=FakeHyprland(active=active),
        )
        result = await controller.locate("find the password")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "privacy_blocked")
        self.assertEqual(screen.captures, [])
        self.assertEqual(vision.calls, [])

    async def test_no_monitors_is_reported(self):
        controller, _, _, _, _ = build(
            [make_frame()], observation([candidate()]), hyprland=FakeHyprland(monitors=[])
        )
        result = await controller.locate("find it")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "monitor_unavailable")


class TestClickAndVerify(unittest.IsolatedAsyncioTestCase):
    async def test_click_uses_actuator_and_verifies_change(self):
        controller, _, _, _, act = build(
            [make_frame("aaa"), make_frame("bbb")], observation([candidate()])
        )
        result = await controller.click("click the gear icon", window="Code")

        self.assertEqual(result["status"], "success")
        self.assertEqual(act.clicks, [{"x": 120, "y": 110, "button": "left", "double": False}])
        self.assertTrue(result["verification"]["verified"])
        self.assertTrue(result["verification"]["changed"])

    async def test_click_without_visible_change_is_unverified(self):
        controller, _, _, _, act = build(
            [make_frame("aaa"), make_frame("aaa")], observation([candidate()])
        )
        result = await controller.click("click the gear icon", window="Code")
        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["verification"]["verified"])
        self.assertEqual(len(act.clicks), 1)

    async def test_ambiguous_never_clicks(self):
        obs = observation([candidate(confidence=0.9), candidate(x=300, confidence=0.88)])
        controller, _, _, _, act = build([make_frame()], obs)
        result = await controller.click("click the icon", window="Code")
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(act.clicks, [])

    async def test_actuator_failure_is_reported(self):
        controller, _, _, _, act = build(
            [make_frame("aaa")],
            observation([candidate()]),
            actuator=FakeActuator(error="ydotoold is not running"),
        )
        result = await controller.click("click the icon", window="Code")
        self.assertEqual(result["status"], "action_failed")
        self.assertIn("ydotoold", result["message"])

    async def test_action_sent_to_verified_coordinates(self):
        controller, _, _, _, act = build(
            [make_frame("aaa"), make_frame("bbb")],
            observation([candidate(x=1800, y=1000, width=20, height=20)]),
        )
        result = await controller.click("bottom right", window="Code")
        self.assertEqual(result["status"], "success")
        self.assertEqual((act.clicks[0]["x"], act.clicks[0]["y"]), (1810, 1010))
