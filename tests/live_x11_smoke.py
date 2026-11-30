#!/usr/bin/env python3
"""Deterministic live checks against the current X11 desktop.

This script never changes XFCE settings. It opens one undecorated color probe,
captures it through the production backend, and uses a separate process for
clipboard readback.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GdkX11, Gtk

from screenshot_tool.capture import Capturer
from screenshot_tool.destinations import EditorExporter, copy_to_clipboard, save_pixbuf_atomic
from screenshot_tool.geometry import Rect
from screenshot_tool.ui import RegionSelector
from screenshot_tool.x11 import X11Context
from live_hotkey_smoke import XTestSender


PROBE_WIDTH = 320
PROBE_HEIGHT = 240
COLORS = {
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
}


def pixel(pixbuf, x: int, y: int) -> tuple[int, int, int]:
    assert 0 <= x < pixbuf.get_width()
    assert 0 <= y < pixbuf.get_height()
    channels = pixbuf.get_n_channels()
    offset = y * pixbuf.get_rowstride() + x * channels
    data = bytes(pixbuf.get_pixels())
    return tuple(data[offset : offset + 3])


def assert_color(actual, expected, tolerance=3):
    assert all(
        abs(left - right) <= tolerance for left, right in zip(actual, expected, strict=True)
    ), (
        actual,
        expected,
    )


def draw_probe(_widget, cr):
    quadrants = (
        (0, 0, 160, 120, (1, 0, 0)),
        (160, 0, 160, 120, (0, 1, 0)),
        (0, 120, 160, 120, (0, 0, 1)),
        (160, 120, 160, 120, (1, 1, 0)),
    )
    for x, y, width, height, color in quadrants:
        cr.set_source_rgb(*color)
        cr.rectangle(x, y, width, height)
        cr.fill()
    return True


def pump_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise TimeoutError("live X11 smoke timed out")
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def clipboard_readback(pixbuf, point):
    copy_to_clipboard(pixbuf)
    child_code = r'''
import gi, sys
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk
p = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_image()
if p is None:
    raise SystemExit("NO_IMAGE")
x, y = int(sys.argv[1]), int(sys.argv[2])
i = y * p.get_rowstride() + x * p.get_n_channels()
rgb = tuple(bytes(p.get_pixels())[i:i+3])
print(p.get_width(), p.get_height(), *rgb)
'''
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(point[0]), str(point[1])],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    pump_until(lambda: child.poll() is not None)
    stdout, stderr = child.communicate(timeout=1)
    assert child.returncode == 0, stderr
    return tuple(int(item) for item in stdout.split())


def selector_case(snapshot, root_rect, driver, start=None, end=None, key=None):
    selected = []
    cancelled = []
    selector = RegionSelector(
        snapshot,
        root_rect,
        selected.append,
        lambda: cancelled.append(True),
    )
    selector.show_all()
    selector.present()
    pump_until(lambda: selector.get_window() is not None)
    ready_at = time.monotonic() + 0.12
    pump_until(lambda: time.monotonic() >= ready_at, timeout=1)
    if start is not None and end is not None:
        if start == end:
            driver.click(start)
        else:
            driver.drag(start, end)
    elif key is not None:
        driver.send(key)
    pump_until(lambda: bool(selected) or bool(cancelled))
    return selected, cancelled


def main() -> int:
    context = X11Context()
    capturer = Capturer(context)
    window = Gtk.Window(title="Screenshot Tool color probe")
    window.set_decorated(False)
    window.set_keep_above(True)
    window.set_default_size(PROBE_WIDTH, PROBE_HEIGHT)
    window.set_resizable(False)
    area = Gtk.DrawingArea()
    area.set_size_request(PROBE_WIDTH, PROBE_HEIGHT)
    area.connect("draw", draw_probe)
    window.add(area)
    window.move(100, 100)
    window.show_all()
    window.present()
    pump_until(lambda: window.get_window() is not None)
    for _ in range(30):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)

    probe_xid = int(GdkX11.X11Window.get_xid(window.get_window()))
    active_xid = context.active_window_id()
    assert active_xid == probe_xid, (hex(active_xid), hex(probe_xid))
    frame = context.window_rect(active_xid)

    full = capturer.capture_full()
    assert (full.get_width(), full.get_height()) == (
        context.root_rect().width,
        context.root_rect().height,
    )
    controls = (
        (80, 60, COLORS["red"]),
        (240, 60, COLORS["green"]),
        (80, 180, COLORS["blue"]),
        (240, 180, COLORS["yellow"]),
    )
    for x, y, expected in controls:
        assert_color(pixel(full, frame.x + x, frame.y + y), expected)

    active = capturer.capture_active(active_xid, set())
    assert (active.get_width(), active.get_height()) == (frame.width, frame.height)
    for x, y, expected in controls:
        assert_color(pixel(active, x, y), expected)

    root_snapshot, root_rect = capturer.snapshot_root()
    region = capturer.crop_root_snapshot(
        root_snapshot,
        root_rect,
        Rect(frame.x + 20, frame.y + 20, 100, 80),
    )
    assert (region.get_width(), region.get_height()) == (100, 80)
    assert_color(pixel(region, 50, 40), COLORS["red"])

    captures = {
        "full": (full, (frame.x + 80, frame.y + 60), COLORS["red"]),
        "active": (active, (80, 60), COLORS["red"]),
        "region": (region, (50, 40), COLORS["red"]),
    }
    clipboard_values = {}
    for name, (pixbuf, point, expected) in captures.items():
        values = clipboard_readback(pixbuf, point)
        assert values[:2] == (pixbuf.get_width(), pixbuf.get_height()), (name, values)
        assert_color(values[2:], expected)
        clipboard_values[name] = values[:2]

    with tempfile.TemporaryDirectory(prefix="screenshot-tool-live-") as temp_dir:
        root = Path(temp_dir)
        exporter = EditorExporter(root / "editor")
        for name, (pixbuf, point, expected) in captures.items():
            saved = save_pixbuf_atomic(pixbuf, root / "files", f"{name}.png")
            loaded = GdkPixbuf.Pixbuf.new_from_file(str(saved))
            assert (loaded.get_width(), loaded.get_height()) == (
                pixbuf.get_width(),
                pixbuf.get_height(),
            )
            assert_color(pixel(loaded, *point), expected)
            result, process = exporter.launch(
                pixbuf,
                [sys.executable, "-c", "import pathlib,sys; assert pathlib.Path(sys.argv[1]).is_file()", "{file}"],
            )
            assert process.wait(timeout=3) == 0
            editor_loaded = GdkPixbuf.Pixbuf.new_from_file(str(result.path))
            assert_color(pixel(editor_loaded, *point), expected)

    driver = XTestSender()
    forward_start = (frame.x + 20, frame.y + 20)
    forward_end = (frame.x + 120, frame.y + 100)
    selected, cancelled = selector_case(
        root_snapshot, root_rect, driver, forward_start, forward_end
    )
    assert not cancelled and selected == [Rect(*forward_start, 100, 80)], (selected, cancelled)
    overlay_safe = capturer.crop_root_snapshot(root_snapshot, root_rect, selected[0])
    assert_color(pixel(overlay_safe, 50, 40), COLORS["red"])

    reverse_start = (frame.x + 140, frame.y + 110)
    reverse_end = (frame.x + 40, frame.y + 30)
    selected, cancelled = selector_case(
        root_snapshot, root_rect, driver, reverse_start, reverse_end
    )
    assert not cancelled and selected == [Rect(*reverse_end, 100, 80)], (selected, cancelled)

    selected, cancelled = selector_case(
        root_snapshot, root_rect, driver, (50, 50), (50, 50)
    )
    assert not selected and cancelled, (selected, cancelled)

    selected, cancelled = selector_case(
        root_snapshot, root_rect, driver, key=Gdk.KEY_Escape
    )
    assert not selected and cancelled, (selected, cancelled)

    boundary_start = (root_rect.x, root_rect.y)
    boundary_end = (root_rect.right - 1, root_rect.bottom - 1)
    selected, cancelled = selector_case(
        root_snapshot, root_rect, driver, boundary_start, boundary_end
    )
    assert not cancelled
    assert selected == [Rect(root_rect.x, root_rect.y, root_rect.width - 1, root_rect.height - 1)]

    window.destroy()
    decorated = Gtk.Window(title="Screenshot Tool decorated probe")
    decorated.set_keep_above(True)
    decorated.set_default_size(260, 180)
    decorated.set_resizable(False)
    decorated_area = Gtk.DrawingArea()
    decorated_area.set_size_request(260, 180)

    def draw_decorated(_widget, cr):
        cr.set_source_rgb(0.75, 0.1, 0.85)
        cr.paint()
        return True

    decorated_area.connect("draw", draw_decorated)
    decorated.add(decorated_area)
    decorated.move(500, 350)
    decorated.show_all()
    decorated.present()
    pump_until(lambda: decorated.get_window() is not None)
    focus_ready = time.monotonic() + 0.25
    pump_until(lambda: time.monotonic() >= focus_ready, timeout=1)
    decorated_xid = int(GdkX11.X11Window.get_xid(decorated.get_window()))
    assert context.active_window_id() == decorated_xid
    decorated_frame = context.window_rect(decorated_xid)
    assert decorated_frame.width >= 260 and decorated_frame.height >= 180
    assert decorated_frame.width > 260 or decorated_frame.height > 180, decorated_frame
    _ok, client_x, client_y = decorated.get_window().get_origin()
    content_point = (
        client_x - decorated_frame.x + 130,
        client_y - decorated_frame.y + 90,
    )
    decorated_capture = None

    def decorated_content_ready():
        nonlocal decorated_capture
        decorated_capture = capturer.capture_active(decorated_xid, set())
        actual = pixel(decorated_capture, *content_point)
        return all(
            abs(left - right) <= 4 for left, right in zip(actual, (191, 26, 217), strict=True)
        )

    pump_until(decorated_content_ready, timeout=3)
    print(
        "DECORATED_GEOMETRY",
        decorated_frame,
        "client_origin",
        (client_x, client_y),
        "content_point",
        content_point,
    )
    assert decorated_capture is not None
    assert_color(pixel(decorated_capture, *content_point), (191, 26, 217), tolerance=4)

    clipped_window = Gtk.Window(type=Gtk.WindowType.POPUP)
    clipped_window.set_decorated(False)
    clipped_window.set_default_size(100, 80)
    clipped_window.move(-40, -30)
    clipped_window.show_all()
    pump_until(lambda: clipped_window.get_window() is not None)
    clipped_xid = int(GdkX11.X11Window.get_xid(clipped_window.get_window()))
    clipped_rect = context.window_rect(clipped_xid)
    assert clipped_rect == Rect(0, 0, 60, 50), clipped_rect
    clipped_window.destroy()

    decorated.destroy()
    while Gtk.events_pending():
        Gtk.main_iteration_do(False)
    print(
        "LIVE_X11_OK",
        f"root={full.get_width()}x{full.get_height()}",
        f"active={active.get_width()}x{active.get_height()}",
        "region=100x80",
        f"clipboard_modes={len(clipboard_values)}",
        "destinations=9",
        "selector=release-forward,release-reverse,zero,escape,boundary",
        f"decorated={decorated_frame.width}x{decorated_frame.height}",
        "clipped=60x50",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
