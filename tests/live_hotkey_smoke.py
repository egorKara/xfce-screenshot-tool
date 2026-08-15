#!/usr/bin/env python3
"""Live XGrabKey/XTest checks, including reversible XFCE Print takeover."""

from __future__ import annotations

import ctypes
import ctypes.util
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Keybinder", "3.0")
from gi.repository import Gdk, GLib, Gtk, Keybinder

from screenshot_tool.errors import HotkeyError
from screenshot_tool.hotkeys import HotkeyManager
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS
from screenshot_tool.xfce import XfceShortcutManager, property_path
from screenshot_tool.x11_hotkeys import X11HotkeyBackend


def pump_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    context = GLib.MainContext.default()
    while not predicate():
        if time.monotonic() >= deadline:
            raise TimeoutError("hotkey event timed out")
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


class XTestSender:
    def __init__(self):
        x11_name = ctypes.util.find_library("X11")
        xtst_name = ctypes.util.find_library("Xtst")
        if not x11_name or not xtst_name:
            raise RuntimeError("libX11/libXtst are required for live hotkey smoke")
        self.x11 = ctypes.CDLL(x11_name)
        self.xtst = ctypes.CDLL(xtst_name)
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_uint
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.xtst.XTestFakeKeyEvent.restype = ctypes.c_int
        self.xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.xtst.XTestFakeMotionEvent.restype = ctypes.c_int
        self.xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.xtst.XTestFakeButtonEvent.restype = ctypes.c_int
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("XOpenDisplay failed")

    def _keycode(self, keyval: int) -> int:
        keycode = int(self.x11.XKeysymToKeycode(self.display, keyval))
        if keycode == 0:
            raise RuntimeError(f"No keycode for keysym {keyval:#x}")
        return keycode

    def send(self, keyval: int, modifiers=()):
        modifier_codes = [self._keycode(item) for item in modifiers]
        keycode = self._keycode(keyval)
        for code in modifier_codes:
            assert self.xtst.XTestFakeKeyEvent(self.display, code, 1, 0)
            self.x11.XSync(self.display, 0)
            time.sleep(0.02)
        assert self.xtst.XTestFakeKeyEvent(self.display, keycode, 1, 0)
        assert self.xtst.XTestFakeKeyEvent(self.display, keycode, 0, 0)
        self.x11.XSync(self.display, 0)
        for code in reversed(modifier_codes):
            assert self.xtst.XTestFakeKeyEvent(self.display, code, 0, 0)
            self.x11.XSync(self.display, 0)
        self.x11.XFlush(self.display)
        self.x11.XSync(self.display, 0)

    def move(self, x: int, y: int):
        assert self.xtst.XTestFakeMotionEvent(self.display, -1, x, y, 0)
        self.x11.XSync(self.display, 0)

    def drag(self, start: tuple[int, int], end: tuple[int, int]):
        self.move(*start)
        assert self.xtst.XTestFakeButtonEvent(self.display, 1, 1, 0)
        self.x11.XSync(self.display, 0)
        assert self.xtst.XTestFakeMotionEvent(self.display, -1, end[0], end[1], 40)
        self.x11.XSync(self.display, 0)
        assert self.xtst.XTestFakeButtonEvent(self.display, 1, 0, 0)
        self.x11.XSync(self.display, 0)

    def click(self, point: tuple[int, int]):
        self.move(*point)
        assert self.xtst.XTestFakeButtonEvent(self.display, 1, 1, 0)
        assert self.xtst.XTestFakeButtonEvent(self.display, 1, 0, 0)
        self.x11.XSync(self.display, 0)
        self.x11.XFlush(self.display)
        self.x11.XSync(self.display, 0)


def external_conflict_test(backend: X11HotkeyBackend):
    child_code = r'''
import gi
gi.require_version("Keybinder", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Keybinder
Gtk.init([])
Keybinder.init()
chosen = None
for candidate in ("F13", "F14", "F15", "F16", "F17", "F18", "F19", "F20"):
    if Keybinder.bind(candidate, lambda *_args: None, None):
        chosen = candidate
        break
if chosen is None:
    print("BIND_FAILED", flush=True)
    raise SystemExit(3)
print("READY", chosen, flush=True)
GLib.MainLoop().run()
'''
    child = subprocess.Popen(
        [sys.executable, "-c", child_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = child.stdout.readline().strip().split()
        assert len(ready) == 2 and ready[0] == "READY", (ready, child.stderr.read())
        assert not backend.bind(ready[1], lambda *_args: None, None)
        return ready[1]
    finally:
        child.terminate()
        child.wait(timeout=3)


def print_takeover_test(sender: XTestSender, backend: X11HotkeyBackend):
    manager = XfceShortcutManager()
    paths = [property_path(shortcut) for shortcut in DEFAULT_HOTKEYS.values()]
    before = {path: manager.get(path) for path in paths}
    if manager.has_active_takeover():
        raise RuntimeError("Refusing to disturb an already active takeover cycle")

    actions = []
    menu = Gtk.Window(title="Screenshot Tool hotkey probe")
    menu.set_default_size(240, 100)

    def dispatch(action):
        actions.append(action)
        if action == "menu":
            menu.show_all()
            menu.present()

    hotkeys = HotkeyManager(dispatch, backend)
    manager.takeover(DEFAULT_HOTKEYS)
    try:
        deadline = time.monotonic() + 3
        while True:
            try:
                hotkeys.apply(DEFAULT_HOTKEYS)
                break
            except HotkeyError:
                if time.monotonic() >= deadline:
                    raise
                while GLib.MainContext.default().pending():
                    GLib.MainContext.default().iteration(False)
                time.sleep(0.05)

        cases = (
            (Gdk.KEY_Print, (Gdk.KEY_Alt_L,), "active"),
            (Gdk.KEY_Print, (Gdk.KEY_Shift_L,), "region"),
            (Gdk.KEY_Print, (Gdk.KEY_Control_L,), "full"),
            (Gdk.KEY_Print, (), "menu"),
        )
        ready_at = time.monotonic() + 0.25
        pump_until(lambda: time.monotonic() >= ready_at, timeout=1)
        for index, (keyval, modifiers, expected) in enumerate(cases, start=1):
            sender.send(keyval, modifiers)
            try:
                pump_until(lambda: len(actions) >= index)
            except TimeoutError as exc:
                raise AssertionError(
                    f"expected action {expected!r} at step {index}; received {actions!r}"
                ) from exc
            assert actions[-1] == expected, actions
        assert menu.get_visible()
    finally:
        hotkeys.clear()
        menu.destroy()
        conflicts = manager.restore()
        assert not conflicts, conflicts

    after = {path: manager.get(path) for path in paths}
    assert after == before, (before, after)
    print("LIVE_PRINT_RESTORE_OK", actions)


def main() -> int:
    Gtk.init([])
    backend = X11HotkeyBackend()
    try:
        conflict_key = external_conflict_test(backend)
        sender = XTestSender()
        print_takeover_test(sender, backend)
        print(f"LIVE_HOTKEY_OK external_conflict={conflict_key} mappings=4")
    finally:
        backend.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
