import unittest
from unittest import mock

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from screenshot_tool.capture import Capturer, crop_pixbuf
from screenshot_tool.errors import CaptureError
from screenshot_tool.geometry import Rect


def pattern_pixbuf():
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 3)
    pixbuf.fill(0x123456FF)
    return pixbuf


class CaptureTests(unittest.TestCase):
    def test_crop_exact_size_and_pixels(self):
        source = pattern_pixbuf()
        cropped = crop_pixbuf(source, Rect(1, 1, 2, 2))
        self.assertEqual((cropped.get_width(), cropped.get_height()), (2, 2))
        self.assertEqual(bytes(cropped.get_pixels())[:3], bytes((0x12, 0x34, 0x56)))

    def test_crop_rejects_partial_out_of_bounds(self):
        with self.assertRaises(CaptureError):
            crop_pixbuf(pattern_pixbuf(), Rect(3, 2, 2, 2))

    def test_root_selection_translates_nonzero_origin(self):
        source = pattern_pixbuf()
        cropped = Capturer.crop_root_snapshot(
            source,
            Rect(-2, -1, 4, 3),
            Rect(-1, 0, 2, 2),
        )
        self.assertEqual((cropped.get_width(), cropped.get_height()), (2, 2))

    def test_zero_area_is_cancelled(self):
        with self.assertRaises(CaptureError):
            Capturer.crop_root_snapshot(pattern_pixbuf(), Rect(0, 0, 4, 3), Rect(1, 1, 0, 2))

    def test_own_window_is_rejected_before_any_pixel_read(self):
        capturer = Capturer(context=None)
        with self.assertRaisesRegex(CaptureError, "окно самой утилиты"):
            capturer.capture_active(42, {42})


class FakeWindowContext:
    """Only the two geometry calls used by capture_active."""

    root = object()

    def window_rect(self, _xid):
        return Rect(10, 20, 30, 40)

    def root_rect(self):
        return Rect(0, 0, 100, 100)


class ActiveCaptureTests(unittest.TestCase):
    def test_active_capture_reads_only_the_window_area(self):
        sentinel = object()
        fake_gdk = mock.Mock()
        fake_gdk.pixbuf_get_from_window.return_value = sentinel
        capturer = Capturer(FakeWindowContext())
        with mock.patch("screenshot_tool.capture.Gdk", fake_gdk):
            result = capturer.capture_active(42, set())
        self.assertIs(result, sentinel)
        fake_gdk.pixbuf_get_from_window.assert_called_once_with(
            FakeWindowContext.root, 10, 20, 30, 40
        )

    def test_active_capture_reports_missing_pixels(self):
        fake_gdk = mock.Mock()
        fake_gdk.pixbuf_get_from_window.return_value = None
        capturer = Capturer(FakeWindowContext())
        with mock.patch("screenshot_tool.capture.Gdk", fake_gdk):
            with self.assertRaisesRegex(CaptureError, "не вернул пиксели"):
                capturer.capture_active(42, set())


if __name__ == "__main__":
    unittest.main()
