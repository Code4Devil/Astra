"""Phase 3 coordinate-mapping tests (scale, offsets, negative, rotation)."""

import unittest

from astra.computer_control.coordinates import (
    CoordinateError,
    MonitorGeometry,
    ScreenMapper,
    map_bbox,
    map_point,
)


def monitor(**kwargs):
    base = dict(name="eDP-1", width=1920, height=1080, scale=1.0, x=0, y=0, transform=0)
    base.update(kwargs)
    return MonitorGeometry(**base)


class TestPointMapping(unittest.TestCase):
    def test_scale_one_center(self):
        point = map_point(960, 540, 1920, 1080, monitor())
        self.assertEqual((point.x, point.y), (960, 540))
        self.assertEqual(point.monitor, "eDP-1")

    def test_corners_are_inclusive(self):
        bottom_right = map_point(1920, 1080, 1920, 1080, monitor())
        self.assertEqual((bottom_right.x, bottom_right.y), (1920, 1080))
        top_left = map_point(0, 0, 1920, 1080, monitor())
        self.assertEqual((top_left.x, top_left.y), (0, 0))

    def test_scale_two_divides_pixels(self):
        hidpi = monitor(width=2560, height=1440, scale=2.0)
        center = map_point(1280, 720, 2560, 1440, hidpi)
        self.assertEqual((center.x, center.y), (640, 360))
        self.assertEqual((hidpi.logical_width, hidpi.logical_height), (1280, 720))

    def test_fractional_scale(self):
        scaled = monitor(scale=1.5)
        self.assertEqual((scaled.logical_width, scaled.logical_height), (1280, 720))
        point = map_point(960, 540, 1920, 1080, scaled)
        self.assertEqual((point.x, point.y), (640, 360))

    def test_second_monitor_offset(self):
        right = monitor(name="HDMI-A-1", x=1920)
        point = map_point(0, 0, 1920, 1080, right)
        self.assertEqual((point.x, point.y), (1920, 0))
        center = map_point(960, 540, 1920, 1080, right)
        self.assertEqual((center.x, center.y), (2880, 540))

    def test_negative_desktop_coordinates(self):
        left = monitor(name="DP-1", x=-1920)
        center = map_point(960, 540, 1920, 1080, left)
        self.assertEqual((center.x, center.y), (-960, 540))

    def test_scaled_monitor_offset(self):
        right = monitor(name="DP-2", width=2560, height=1440, scale=2.0, x=1280)
        center = map_point(1280, 720, 2560, 1440, right)
        self.assertEqual((center.x, center.y), (1920, 360))

    def test_rotated_monitor_swaps_logical_axes(self):
        rotated = monitor(transform=1)
        self.assertEqual((rotated.logical_width, rotated.logical_height), (1080, 1920))
        center = map_point(540, 960, 1080, 1920, rotated)
        self.assertEqual((center.x, center.y), (540, 960))
        corner = map_point(0, 0, 1080, 1920, rotated)
        self.assertTrue(rotated.contains(corner.x, corner.y))

    def test_rotated_270_stays_inside(self):
        rotated = monitor(transform=3)
        for px, py in ((0, 0), (1080, 1920), (540, 960)):
            point = map_point(px, py, 1080, 1920, rotated)
            self.assertTrue(rotated.contains(point.x, point.y))

    def test_flipped_transform_stays_inside(self):
        flipped = monitor(transform=2)
        point = map_point(0, 0, 1920, 1080, flipped)
        self.assertTrue(flipped.contains(point.x, point.y))

    def test_out_of_screenshot_rejected(self):
        with self.assertRaises(CoordinateError):
            map_point(2000, 10, 1920, 1080, monitor())
        with self.assertRaises(CoordinateError):
            map_point(10, -5, 1920, 1080, monitor())

    def test_invalid_dimensions_rejected(self):
        with self.assertRaises(CoordinateError):
            map_point(10, 10, 0, 0, monitor())
        with self.assertRaises(CoordinateError):
            map_point(10, 10, 100, 100, monitor(width=0, height=0))

    def test_bbox_maps_center(self):
        mapped = map_bbox({"x": 900, "y": 500, "width": 120, "height": 80}, 1920, 1080, monitor())
        self.assertEqual(mapped["desktop"]["x"], 960)
        self.assertEqual(mapped["desktop"]["y"], 540)
        self.assertEqual(mapped["screenshot"]["width"], 120)

    def test_bbox_outside_screenshot_rejected(self):
        with self.assertRaises(CoordinateError):
            map_bbox({"x": 1900, "y": 0, "width": 100, "height": 10}, 1920, 1080, monitor())
        with self.assertRaises(CoordinateError):
            map_bbox({"x": 10, "y": 10, "width": 0, "height": 10}, 1920, 1080, monitor())
        with self.assertRaises(CoordinateError):
            map_bbox({"x": "nope"}, 1920, 1080, monitor())


class TestScreenMapper(unittest.TestCase):
    def setUp(self):
        self.mapper = ScreenMapper.from_hyprctl(
            [
                {"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1, "x": 0, "y": 0, "focused": True},
                {"name": "HDMI-A-1", "width": 1920, "height": 1080, "scale": 1, "x": 1920, "y": 0, "id": 1},
            ]
        )

    def test_lookup_and_focused(self):
        self.assertEqual(self.mapper.by_name("HDMI-A-1").x, 1920)
        self.assertEqual(self.mapper.focused().name, "eDP-1")
        self.assertEqual(self.mapper.by_id(1).name, "HDMI-A-1")
        self.assertIsNone(self.mapper.by_name("missing"))

    def test_map_uses_named_monitor(self):
        point = self.mapper.map(0, 0, 1920, 1080, monitor_name="HDMI-A-1")
        self.assertEqual((point.x, point.y), (1920, 0))

    def test_unknown_monitor_rejected(self):
        with self.assertRaises(CoordinateError):
            self.mapper.map(10, 10, 1920, 1080, monitor_name="nope")

    def test_empty_layout_rejected(self):
        empty = ScreenMapper([])
        with self.assertRaises(CoordinateError):
            empty.map(10, 10, 100, 100)
