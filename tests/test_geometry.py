import unittest

from screenshot_tool.geometry import Rect, rect_from_points


class GeometryTests(unittest.TestCase):
    def test_reverse_drag_is_normalized(self):
        self.assertEqual(rect_from_points(20, 30, 5, 7), Rect(5, 7, 15, 23))

    def test_intersection_clips_every_edge(self):
        self.assertEqual(
            Rect(-10, -20, 50, 60).intersect(Rect(0, 0, 20, 20)),
            Rect(0, 0, 20, 20),
        )

    def test_empty_intersection_returns_none(self):
        self.assertIsNone(Rect(0, 0, 10, 10).intersect(Rect(10, 0, 1, 1)))

    def test_relative_coordinates_keep_size(self):
        self.assertEqual(
            Rect(110, 220, 30, 40).relative_to(Rect(100, 200, 500, 400)),
            Rect(10, 20, 30, 40),
        )


if __name__ == "__main__":
    unittest.main()
