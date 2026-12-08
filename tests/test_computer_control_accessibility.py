"""Phase 2 tests for AT-SPI semantic control using fake accessibility trees."""

import unittest
from unittest.mock import patch

from astra.computer_control.accessibility import (
    AccessibilityController,
    AccessibilityUnavailable,
    ElementRef,
)


class FakeStateSet:
    def __init__(self, states):
        self.states = {state.replace("_", "-").lower() for state in states}

    def contains(self, state_type):
        nick = getattr(state_type, "value_nick", str(state_type)).lower()
        return nick in self.states


class FakeText:
    def __init__(self, text=""):
        self.text = text

    def get_text(self, start, end):
        return self.text


class FakeEditable:
    def __init__(self, node):
        self.node = node

    def set_text_contents(self, text):
        self.node.text = text
        return True


class FakeAction:
    def __init__(self, node, names):
        self.node = node
        self.names = names

    def get_n_actions(self):
        return len(self.names)

    def get_action_name(self, index):
        return self.names[index]

    def do_action(self, index):
        self.node.invoked.append(self.names[index])
        return True


class FakeNode:
    def __init__(
        self,
        name,
        role,
        children=None,
        states=None,
        actions=None,
        text=None,
        editable=False,
        pid=4242,
    ):
        self.name = name
        self.role = role
        self.children = list(children or [])
        self.states = FakeStateSet(states or ["ENABLED", "VISIBLE", "SHOWING", "SENSITIVE"])
        self.actions = FakeAction(self, list(actions or []))
        self.text = text
        self.editable = editable
        self.pid = pid
        self.invoked = []

    def get_name(self):
        return self.name

    def get_description(self):
        return ""

    def get_role_name(self):
        return self.role

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, index):
        return self.children[index]

    def get_state_set(self):
        return self.states

    def get_action_iface(self):
        return self.actions if self.actions.names else None

    def get_editable_text_iface(self):
        return FakeEditable(self) if self.editable else None

    def get_text_iface(self):
        return FakeText(self.text) if self.text is not None else None

    def get_component_iface(self):
        return None

    def get_process_id(self):
        return self.pid

    def get_extents(self, coord_type):
        return True, 10, 20, 100, 30


def build_tree():
    button = FakeNode("Save", "push button", actions=["click", "press"])
    entry = FakeNode("Name", "entry", text="", editable=True)
    checkbox = FakeNode("Enable", "check box", actions=["toggle"], states=["ENABLED", "CHECKED"])
    label = FakeNode("Status: ready", "label")
    frame = FakeNode("Test Window", "frame", children=[button, entry, checkbox, label])
    app = FakeNode("Test App", "application", children=[frame])
    return app, button, entry, checkbox, frame


class TestAccessibilityController(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app, self.button, self.entry, self.checkbox, self.frame = build_tree()
        self.controller = AccessibilityController(desktop_root=FakeNode(
            "desktop", "desktop frame", children=[self.app]
        ))

    def test_available_and_status(self):
        self.assertTrue(self.controller.available())
        status = self.controller.status()
        self.assertTrue(status["available"])
        self.assertEqual(status["applications"][0]["name"], "Test App")
        self.assertEqual(status["applications"][0]["pid"], 4242)

    async def test_list_applications(self):
        result = await self.controller.list_applications()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["count"], 1)

    async def test_snapshot_structure(self):
        result = await self.controller.snapshot(app="Test App")
        self.assertEqual(result["status"], "success")
        roles = [node["role"] for node in result["nodes"]]
        self.assertIn("frame", roles)
        self.assertIn("push button", roles)
        save = next(node for node in result["nodes"] if node["name"] == "Save")
        self.assertEqual(save["actions"], ["click", "press"])
        self.assertTrue(save["states"]["enabled"])
        self.assertEqual(save["bounds"], {"x": 10, "y": 20, "width": 100, "height": 30})
        self.assertIn("ref", save)

    async def test_snapshot_truncation_is_reported(self):
        result = await self.controller.snapshot(app="Test App", max_nodes=2)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["count"], 2)

    async def test_snapshot_window_filter_and_missing_window(self):
        result = await self.controller.snapshot(app="Test App", window="Test")
        self.assertEqual(result["status"], "success")
        self.assertTrue(any(node["name"] == "Save" for node in result["nodes"]))

        missing = await self.controller.snapshot(app="Test App", window="Nope")
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["reason"], "window_not_found")

    async def test_find_by_role_alias_and_name(self):
        result = await self.controller.find(role="button", name="Save", app="Test App")
        self.assertTrue(result["found"])
        self.assertEqual(len(result["matches"]), 1)
        match = result["matches"][0]
        self.assertEqual(match["role"], "push button")
        self.assertEqual(match["name"], "Save")

    async def test_find_checkbox_alias(self):
        result = await self.controller.find(role="checkbox", app="Test App")
        self.assertTrue(result["found"])
        self.assertEqual(result["matches"][0]["name"], "Enable")

    async def test_find_missing_returns_hint_for_vision_fallback(self):
        result = await self.controller.find(role="button", name="Delete", app="Test App")
        self.assertFalse(result["found"])
        self.assertIn("vision", result["hint"])

    async def test_find_requires_action(self):
        result = await self.controller.find(app="Test App", require_action=True)
        names = {match["name"] for match in result["matches"]}
        self.assertEqual(names, {"Save", "Enable"})

    async def test_invoke_default_preferred_action(self):
        found = await self.controller.find(role="button", name="Save", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        result = await self.controller.invoke(ref)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["action"], "click")
        self.assertEqual(self.button.invoked, ["click"])

    async def test_invoke_named_action(self):
        found = await self.controller.find(role="button", name="Save", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        result = await self.controller.invoke(ref, action="press")
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.button.invoked, ["press"])

    async def test_invoke_unknown_action_reports_available(self):
        found = await self.controller.find(role="button", name="Save", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        result = await self.controller.invoke(ref, action="explode")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "action_not_found")
        self.assertIn("click", result["message"])

    async def test_set_text_and_read_back(self):
        found = await self.controller.find(role="textfield", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        written = await self.controller.set_text(ref, "Hello Astra")
        self.assertEqual(written["status"], "success")
        self.assertEqual(self.entry.text, "Hello Astra")
        read = await self.controller.get_text(ref)
        self.assertEqual(read["text"], "Hello Astra")

    async def test_set_text_on_non_editable_is_rejected(self):
        found = await self.controller.find(role="button", name="Save", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        result = await self.controller.set_text(ref, "nope")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "not_editable")

    async def test_stale_reference_is_detected(self):
        found = await self.controller.find(role="button", name="Save", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        self.button.name = "Cancel"
        result = await self.controller.invoke(ref)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "stale_element")
        self.assertEqual(self.button.invoked, [])

    async def test_stale_path_is_detected(self):
        ref = ElementRef(app="Test App", pid=4242, path=(0, 99), role="push button", name="Ghost")
        result = await self.controller.invoke(ref)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "stale_element")

    async def test_unknown_app_lists_available_apps(self):
        result = await self.controller.snapshot(app="NoSuchApp")
        self.assertEqual(result["status"], "error")
        self.assertIn("Test App", result["message"])

    async def test_element_info(self):
        found = await self.controller.find(role="checkbox", app="Test App")
        ref = ElementRef.from_dict(found["matches"][0]["ref"])
        result = await self.controller.element_info(ref)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["element"]["states"]["checked"])


class TestUnavailableBackend(unittest.IsolatedAsyncioTestCase):
    async def test_methods_report_unavailable_instead_of_raising(self):
        controller = AccessibilityController()
        with patch(
            "astra.computer_control.accessibility._load_atspi",
            side_effect=AccessibilityUnavailable("no typelib"),
        ):
            self.assertFalse(controller.available())
            result = await controller.snapshot(app="Test App")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "unavailable")
