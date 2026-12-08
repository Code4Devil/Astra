"""Phase 3 tests for structured vision output validation and local provider."""

import json
import unittest
from unittest.mock import patch

from astra.computer_control.vision import (
    LocalVisionProvider,
    VisionError,
    VisionPrivacyError,
    parse_vision_response,
)


def response(candidates, found=True, confidence=0.9, notes=""):
    return json.dumps(
        {
            "found": found,
            "confidence": confidence,
            "candidates": candidates,
            "notes": notes,
        }
    )


def candidate(x=10, y=20, width=80, height=30, confidence=0.9, description="Save"):
    return {
        "description": description,
        "bbox": {"x": x, "y": y, "width": width, "height": height},
        "confidence": confidence,
        "evidence": "blue button labelled Save",
        "ambiguous": False,
    }


class TestVisionParsing(unittest.TestCase):
    def test_valid_response(self):
        observation = parse_vision_response(
            response([candidate()]), 1920, 1080, model="qwen3.5:4b"
        )
        self.assertTrue(observation.found)
        self.assertEqual(len(observation.candidates), 1)
        self.assertEqual(observation.candidates[0].description, "Save")
        self.assertEqual(observation.candidates[0].bbox["width"], 80)
        self.assertEqual(observation.coordinate_space, "screenshot_pixels")
        self.assertFalse(observation.ambiguous)

    def test_fenced_json_is_accepted(self):
        content = "```json\n" + response([candidate()]) + "\n```"
        observation = parse_vision_response(content, 1920, 1080)
        self.assertTrue(observation.found)

    def test_invalid_json_raises(self):
        with self.assertRaises(VisionError):
            parse_vision_response("I think it is near the top left.", 1920, 1080)

    def test_candidates_outside_screenshot_are_rejected(self):
        bad = [
            candidate(x=-10),
            candidate(x=1900, width=100),
            candidate(y=1070, height=50),
        ]
        observation = parse_vision_response(response(bad), 1920, 1080)
        self.assertEqual(observation.candidates, [])
        self.assertEqual(len(observation.rejected), 3)
        self.assertFalse(observation.found)

    def test_out_of_range_confidence_is_rejected(self):
        observation = parse_vision_response(
            response([candidate(confidence=1.5), candidate(confidence=-0.2)]), 1920, 1080
        )
        self.assertEqual(observation.candidates, [])
        self.assertEqual(len(observation.rejected), 2)

    def test_zero_sized_bbox_is_rejected(self):
        observation = parse_vision_response(
            response([candidate(width=0), candidate(height=0)]), 1920, 1080
        )
        self.assertEqual(observation.candidates, [])
        self.assertEqual(len(observation.rejected), 2)

    def test_multiple_close_candidates_are_ambiguous(self):
        observation = parse_vision_response(
            response([candidate(confidence=0.9), candidate(x=200, confidence=0.85)]),
            1920,
            1080,
        )
        self.assertEqual(len(observation.candidates), 2)
        self.assertTrue(observation.ambiguous)

    def test_clear_winner_is_not_ambiguous(self):
        observation = parse_vision_response(
            response([candidate(confidence=0.9), candidate(x=200, confidence=0.4)]),
            1920,
            1080,
        )
        self.assertFalse(observation.ambiguous)

    def test_found_false_with_no_candidates(self):
        observation = parse_vision_response(
            json.dumps({"found": False, "confidence": 0.0, "candidates": []}), 1920, 1080
        )
        self.assertFalse(observation.found)
        self.assertEqual(observation.candidates, [])

    def test_found_claimed_without_candidates_is_not_found(self):
        observation = parse_vision_response(
            json.dumps({"found": True, "confidence": 0.9, "candidates": []}), 1920, 1080
        )
        self.assertFalse(observation.found)

    def test_flat_bbox_shape_is_tolerated(self):
        content = json.dumps(
            {
                "found": True,
                "bbox": {"x": 5, "y": 6, "width": 10, "height": 10},
                "confidence": 0.8,
            }
        )
        observation = parse_vision_response(content, 100, 100)
        self.assertEqual(len(observation.candidates), 1)
        self.assertEqual(observation.candidates[0].bbox["x"], 5)

    def test_candidate_list_must_be_list(self):
        with self.assertRaises(VisionError):
            parse_vision_response('{"found": true, "candidates": "nope"}', 100, 100)


class TestLocalVisionProvider(unittest.IsolatedAsyncioTestCase):
    async def test_locate_sends_screenshot_and_parses(self):
        provider = LocalVisionProvider(base_url="http://127.0.0.1:11434", model="qwen3.5:4b")
        calls = {}

        def fake_request(prompt, image_b64, model):
            calls["prompt"] = prompt
            calls["image"] = image_b64
            calls["model"] = model
            return response([candidate()])

        with patch.object(provider, "detect_model", return_value="qwen3.5:4b"), \
                patch.object(provider, "_request", side_effect=fake_request):
            observation = await provider.locate(
                "Find the Save button",
                b"\x89PNG\r\n\x1a\nfake",
                1920,
                1080,
                ocr_text="Save",
            )

        self.assertTrue(observation.found)
        self.assertEqual(observation.model, "qwen3.5:4b")
        self.assertEqual(calls["model"], "qwen3.5:4b")
        self.assertIn("Find the Save button", calls["prompt"])
        self.assertIn("1920x1080", calls["prompt"])
        self.assertTrue(calls["image"])

    async def test_remote_provider_refused_without_authorization(self):
        provider = LocalVisionProvider(base_url="https://example.com/v1", model="qwen3.5:4b")
        with patch.object(provider, "detect_model", return_value="qwen3.5:4b"):
            with self.assertRaises(VisionPrivacyError):
                await provider.locate("click it", b"png", 100, 100)

    async def test_no_vision_model_raises(self):
        provider = LocalVisionProvider(base_url="http://127.0.0.1:11434")
        with patch.object(provider, "detect_model", return_value=None):
            with self.assertRaises(VisionError):
                await provider.locate("click it", b"png", 100, 100)

    async def test_invalid_model_json_raises(self):
        provider = LocalVisionProvider(base_url="http://127.0.0.1:11434", model="qwen3.5:4b")
        with patch.object(provider, "detect_model", return_value="qwen3.5:4b"), \
                patch.object(provider, "_request", return_value="not json at all"):
            with self.assertRaises(VisionError):
                await provider.locate("click it", b"png", 100, 100)

    def test_status_reports_hint_when_unavailable(self):
        provider = LocalVisionProvider(base_url="http://127.0.0.1:11434")
        with patch.object(provider, "detect_model", return_value=None):
            status = provider.status()
        self.assertFalse(status["available"])
        self.assertIn("ollama pull", status["hint"])
