import unittest
from unittest import mock

from screenshot_tool.capture import Capturer
from screenshot_tool.geometry import Rect
from screenshot_tool.ui import RegionSelector, logical_screen_extent


class RecordingContext:
    """Cairo stand-in that records the drawing calls of the overlay."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def record(*args):
            self.calls.append((name,) + args)

        return record

    def names(self):
        return [call[0] for call in self.calls]


class FakeArea:
    def __init__(self, width=200, height=120):
        self.full_redraws = 0
        self.areas = []
        self.width = width
        self.height = height

    def get_allocated_width(self):
        return self.width

    def get_allocated_height(self):
        return self.height

    def queue_draw(self):
        self.full_redraws += 1

    def queue_draw_area(self, x, y, width, height):
        self.areas.append((x, y, width, height))


class OverlayHarness:
    """Bypasses Gtk.Window.__init__: only the geometry state the methods read."""

    root_rect = Rect(0, 0, 200, 120)
    snapshot = None
    snapshot_surface = None
    logical_width = 200
    logical_height = 120
    pixel_width = 200
    pixel_height = 120
    BORDER_MARGIN = RegionSelector.BORDER_MARGIN
    BANNER = RegionSelector.BANNER
    _current_rect = RegionSelector._current_rect
    _paint_dim = RegionSelector._paint_dim
    _logical_size = RegionSelector._logical_size
    _scale_factors = RegionSelector._scale_factors
    _clamp = RegionSelector._clamp

    def __init__(self, start=None, end=None, area=None):
        self.start = start
        self.end = end
        self._last_rect = None
        self.area = area or FakeArea()


class PaintDimTests(unittest.TestCase):
    def test_without_selection_the_whole_surface_is_dimmed_once(self):
        cr = RecordingContext()
        RegionSelector._paint_dim(OverlayHarness(), cr, None)
        self.assertEqual(cr.names(), ["set_source_rgba", "paint"])

    def test_dim_never_covers_the_selected_area(self):
        cr = RecordingContext()
        selection = Rect(10, 20, 30, 40)
        RegionSelector._paint_dim(OverlayHarness(), cr, selection)

        rectangles = [call for call in cr.calls if call[0] == "rectangle"]
        self.assertEqual(len(rectangles), 4)
        self.assertIn("fill", cr.names())
        self.assertNotIn("paint", cr.names())
        for _, x, y, width, height in rectangles:
            self.assertTrue(
                width == 0
                or height == 0
                or x + width <= selection.x
                or x >= selection.right
                or y + height <= selection.y
                or y >= selection.bottom,
                f"rectangle overlaps the selection: {(x, y, width, height)}",
            )

    def test_full_screen_selection_produces_no_dim_at_all(self):
        cr = RecordingContext()
        RegionSelector._paint_dim(OverlayHarness(), cr, Rect(0, 0, 200, 120))
        for _, _x, _y, width, height in (c for c in cr.calls if c[0] == "rectangle"):
            self.assertEqual(width * height, 0)


class SnapshotSurfaceTests(unittest.TestCase):
    def test_surface_is_converted_once_from_the_snapshot(self):
        fake_gdk = mock.Mock()
        fake_gdk.cairo_surface_create_from_pixbuf.return_value = "surface"
        selector = OverlayHarness()
        selector.snapshot = "pixbuf"

        with mock.patch("screenshot_tool.ui.Gdk", fake_gdk):
            surface = RegionSelector._create_snapshot_surface(selector)

        self.assertEqual(surface, "surface")
        fake_gdk.cairo_surface_create_from_pixbuf.assert_called_once_with(
            "pixbuf", 1, None
        )

    def test_draw_uses_the_preconverted_surface_and_never_the_pixbuf(self):
        cr = RecordingContext()
        selector = OverlayHarness()
        selector.snapshot = "pixbuf"
        selector.snapshot_surface = "surface"
        fake_gdk = mock.Mock()

        with mock.patch("screenshot_tool.ui.Gdk", fake_gdk):
            RegionSelector._draw(selector, None, cr)

        fake_gdk.cairo_set_source_pixbuf.assert_not_called()
        self.assertIn(("set_source_surface", "surface", 0, 0), cr.calls)
        self.assertIn("paint", cr.names())

    def test_unscaled_display_draws_the_snapshot_one_to_one(self):
        cr = RecordingContext()
        selector = OverlayHarness()
        selector.snapshot_surface = "surface"

        RegionSelector._draw(selector, None, cr)

        self.assertEqual(cr.calls[0], ("save",))
        self.assertEqual(cr.calls[1], ("scale", 1.0, 1.0))
        self.assertEqual(cr.calls[2], ("set_source_surface", "surface", 0, 0))

    def test_scaled_display_paints_the_snapshot_through_the_scale(self):
        cr = RecordingContext()
        selector = OverlayHarness(area=FakeArea(1920, 1080))
        selector.pixel_width, selector.pixel_height = 3840, 2160
        selector.logical_width, selector.logical_height = 1920, 1080
        selector.snapshot_surface = "surface"

        RegionSelector._draw(selector, None, cr)

        self.assertEqual(cr.calls[1], ("scale", 2.0, 2.0))


class RefreshTests(unittest.TestCase):
    def test_first_selection_needs_one_full_repaint(self):
        selector = OverlayHarness((0, 0), (10, 10))
        RegionSelector._refresh(selector)
        self.assertEqual(selector.area.full_redraws, 1)
        self.assertEqual(selector.area.areas, [])
        self.assertEqual(selector._last_rect, Rect(0, 0, 10, 10))

    def test_growing_selection_repaints_old_band_new_band_and_banner(self):
        selector = OverlayHarness((0, 0), (10, 10))
        RegionSelector._refresh(selector)
        selector.area.full_redraws = 0
        selector.area.areas.clear()

        selector.end = (50, 50)
        RegionSelector._refresh(selector)

        self.assertEqual(selector.area.full_redraws, 0)
        margin = RegionSelector.BORDER_MARGIN
        self.assertEqual(
            selector.area.areas,
            [
                (-margin, -margin, 10 + 2 * margin, 10 + 2 * margin),
                (-margin, -margin, 50 + 2 * margin, 50 + 2 * margin),
                (
                    RegionSelector.BANNER.x,
                    RegionSelector.BANNER.y,
                    RegionSelector.BANNER.width,
                    RegionSelector.BANNER.height,
                ),
            ],
        )

    def test_unchanged_pointer_position_is_not_repainted(self):
        selector = OverlayHarness((0, 0), (10, 10))
        RegionSelector._refresh(selector)
        selector.area.full_redraws = 0
        selector.area.areas.clear()

        RegionSelector._refresh(selector)

        self.assertEqual(selector.area.full_redraws, 0)
        self.assertEqual(selector.area.areas, [])

    def test_collapsing_to_zero_area_falls_back_to_a_full_repaint(self):
        selector = OverlayHarness((0, 0), (10, 10))
        RegionSelector._refresh(selector)
        selector.area.full_redraws = 0

        selector.end = (0, 0)
        RegionSelector._refresh(selector)

        self.assertEqual(selector.area.full_redraws, 1)
        self.assertIsNone(selector._last_rect)


class LogicalExtentTests(unittest.TestCase):
    @staticmethod
    def display_with(*rects):
        monitors = []
        for rect in rects:
            monitor = mock.Mock()
            monitor.get_geometry.return_value = mock.Mock(x=rect[0], y=rect[1], width=rect[2], height=rect[3])
            monitors.append(monitor)
        display = mock.Mock()
        display.get_n_monitors.return_value = len(monitors)
        display.get_monitor.side_effect = monitors
        return display

    def test_extent_is_the_bounding_box_of_all_monitors(self):
        display = self.display_with((0, 0, 1920, 1080), (1920, 0, 1280, 1024))
        self.assertEqual(logical_screen_extent(display), (3200, 1080))

    def test_scaled_monitors_report_logical_points(self):
        # 4K at 200 % next to a full-HD screen: GTK reports 1920x1080 and 1920x1080.
        display = self.display_with((0, 0, 1920, 1080), (1920, 0, 1920, 1080))
        self.assertEqual(logical_screen_extent(display), (3840, 1080))

    def test_no_monitors_or_broken_display_yields_none(self):
        self.assertIsNone(logical_screen_extent(self.display_with()))
        broken = mock.Mock()
        broken.get_n_monitors.side_effect = RuntimeError("нет дисплея")
        self.assertIsNone(logical_screen_extent(broken))


class ScaleTests(unittest.TestCase):
    def test_fractional_scale_is_taken_from_the_allocated_widget(self):
        selector = OverlayHarness(area=FakeArea(1536, 864))
        selector.pixel_width, selector.pixel_height = 3840, 2160
        self.assertEqual(RegionSelector._scale_factors(selector), (2.5, 2.5))

    def test_before_the_first_allocation_the_logical_size_is_used(self):
        selector = OverlayHarness(area=FakeArea(1, 1))
        selector.pixel_width, selector.pixel_height = 3840, 2160
        selector.logical_width, selector.logical_height = 1920, 1080
        self.assertEqual(RegionSelector._scale_factors(selector), (2.0, 2.0))

    def test_clamp_uses_logical_points_not_snapshot_pixels(self):
        selector = OverlayHarness(area=FakeArea(1920, 1080))
        selector.pixel_width, selector.pixel_height = 3840, 2160
        selector.logical_width, selector.logical_height = 1920, 1080
        self.assertEqual(RegionSelector._clamp(selector, 5000, 5000), (1920, 1080))
        self.assertEqual(RegionSelector._clamp(selector, -5, 7), (0, 7))


class AcceptTests(unittest.TestCase):
    class AcceptHarness(OverlayHarness):
        root_rect = Rect(100, 50, 200, 120)
        _release_grab = lambda self: None  # noqa: E731 - stand-in for the real grab

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.finished = False
            self.selection = None
            self.destroyed = 0
            self.selected = []
            self.cancelled = 0
            self.selected_callback = self.selected.append
            self.cancel_callback = lambda: setattr(self, "cancelled", self.cancelled + 1)

        def destroy(self):
            self.destroyed += 1

    def test_unscaled_selection_maps_to_root_coordinates(self):
        selector = self.AcceptHarness(start=(0, 0), end=(10, 10))
        RegionSelector._accept(selector)
        self.assertEqual(selector.selected, [Rect(100, 50, 10, 10)])
        self.assertEqual(selector.destroyed, 1)

    def test_scaled_selection_is_converted_to_physical_pixels(self):
        selector = self.AcceptHarness(
            start=(10, 20), end=(110, 220), area=FakeArea(1920, 1080)
        )
        selector.pixel_width, selector.pixel_height = 3840, 2160
        selector.logical_width, selector.logical_height = 1920, 1080

        RegionSelector._accept(selector)

        self.assertEqual(selector.selected, [Rect(120, 90, 200, 400)])

    def test_rounded_selection_keeps_positive_size(self):
        selector = self.AcceptHarness(start=(0, 0), end=(1, 1), area=FakeArea(1920, 1080))
        selector.pixel_width, selector.pixel_height = 3840, 2160
        selector.logical_width, selector.logical_height = 1920, 1080

        RegionSelector._accept(selector)

        rect = selector.selected[0]
        self.assertGreaterEqual(rect.width, 1)
        self.assertGreaterEqual(rect.height, 1)
        self.assertEqual(rect.width, 2)


class HiDpiFlowTests(unittest.TestCase):
    """Overlay coordinates end to end: logical drag -> root pixels -> cropped pixbuf."""

    class FakePixbuf:
        def __init__(self, width, height):
            self.width = width
            self.height = height

        def get_width(self):
            return self.width

        def get_height(self):
            return self.height

        def new_subpixbuf(self, x, y, width, height):
            box = (x, y, width, height)

            class Sub:
                def copy(self):
                    return box

            return Sub()

    def crop_through_overlay(self, physical, logical, drag):
        snapshot = self.FakePixbuf(*physical)
        root_rect = Rect(0, 0, *physical)
        selector = AcceptTests.AcceptHarness(
            start=drag[0], end=drag[1], area=FakeArea(*logical)
        )
        selector.root_rect = root_rect
        selector.pixel_width, selector.pixel_height = physical
        selector.logical_width, selector.logical_height = logical
        RegionSelector._accept(selector)
        return Capturer.crop_root_snapshot(snapshot, root_rect, selector.selected[0])

    def test_unscaled_selection_is_cropped_one_to_one(self):
        crop = self.crop_through_overlay((1920, 1080), (1920, 1080), ((100, 100), (500, 400)))
        self.assertEqual(crop, (100, 100, 400, 300))

    def test_double_scale_selection_lands_on_the_same_place(self):
        crop = self.crop_through_overlay((3840, 2160), (1920, 1080), ((100, 100), (500, 400)))
        self.assertEqual(crop, (200, 200, 800, 600))

    def test_fractional_scale_selection_is_rounded_to_pixels(self):
        crop = self.crop_through_overlay((2880, 1620), (1920, 1080), ((100, 100), (500, 400)))
        self.assertEqual(crop, (150, 150, 600, 450))


if __name__ == "__main__":
    unittest.main()
