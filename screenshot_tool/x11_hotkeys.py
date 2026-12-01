from __future__ import annotations

import ctypes
import ctypes.util
import itertools
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gdk, GLib

from .errors import HotkeyError
from .shortcuts import normalize_shortcut, split_shortcut


KEY_PRESS = 2
MAPPING_NOTIFY = 34
GRAB_MODE_ASYNC = 1
BAD_ACCESS = 10

SHIFT_MASK = 1 << 0
LOCK_MASK = 1 << 1
CONTROL_MASK = 1 << 2
MOD1_MASK = 1 << 3
MOD2_MASK = 1 << 4
MOD3_MASK = 1 << 5
MOD4_MASK = 1 << 6
MOD5_MASK = 1 << 7
CORE_MODIFIER_MASK = 0xFF


class XErrorEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("resourceid", ctypes.c_ulong),
        ("serial", ctypes.c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


class XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", XKeyEvent), ("pad", ctypes.c_long * 24)]


class XModifierKeymap(ctypes.Structure):
    _fields_ = [
        ("max_keypermod", ctypes.c_int),
        ("modifiermap", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def lock_combinations(lock_masks: set[int]) -> tuple[int, ...]:
    masks = sorted(mask for mask in lock_masks if mask)
    values = {0}
    for count in range(1, len(masks) + 1):
        for group in itertools.combinations(masks, count):
            combined = 0
            for mask in group:
                combined |= mask
            values.add(combined)
    return tuple(sorted(values))


class X11HotkeyBackend:
    """XGrabKey backend on a dedicated Xlib connection.

    It never consumes events from GDK's connection. BadAccess is collected with
    an XSync-scoped error trap, and the Xlib fd is integrated into GLib.
    """

    ErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(XErrorEvent))

    def __init__(self):
        library_name = ctypes.util.find_library("X11")
        if not library_name:
            raise HotkeyError("Системная библиотека libX11 не найдена")
        self.xlib = ctypes.CDLL(library_name)
        self._declare_functions()
        self.display = self.xlib.XOpenDisplay(None)
        if not self.display:
            raise HotkeyError("Не удалось открыть отдельное X11-соединение для горячих клавиш")
        self.root = int(self.xlib.XDefaultRootWindow(self.display))
        self.fd = int(self.xlib.XConnectionNumber(self.display))
        self.bindings: dict[
            str, tuple[int, int, tuple[int, ...], Callable[..., None], Any]
        ] = {}
        self.event_index: dict[tuple[int, int], str] = {}
        self._errors: list[int] = []
        self._error_callback = self.ErrorHandler(self._record_error)
        # XGetModifierMapping is a server round trip; cache it and drop the cache
        # only when the server reports a mapping change.
        self._modifier_map_cache: dict[int, int] | None = None
        self.lock_masks = self._detect_lock_masks()
        self.watch_id = GLib.io_add_watch(
            self.fd,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_x11_io,
        )

    def _declare_functions(self) -> None:
        self.xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.xlib.XOpenDisplay.restype = ctypes.c_void_p
        self.xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        self.xlib.XConnectionNumber.argtypes = [ctypes.c_void_p]
        self.xlib.XConnectionNumber.restype = ctypes.c_int
        self.xlib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.xlib.XKeysymToKeycode.restype = ctypes.c_uint
        self.xlib.XGrabKey.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        self.xlib.XUngrabKey.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
        ]
        self.xlib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.xlib.XPending.argtypes = [ctypes.c_void_p]
        self.xlib.XPending.restype = ctypes.c_int
        self.xlib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(XEvent)]
        self.xlib.XGetModifierMapping.argtypes = [ctypes.c_void_p]
        self.xlib.XGetModifierMapping.restype = ctypes.POINTER(XModifierKeymap)
        self.xlib.XFreeModifiermap.argtypes = [ctypes.POINTER(XModifierKeymap)]
        self.xlib.XSetErrorHandler.argtypes = [self.ErrorHandler]
        self.xlib.XSetErrorHandler.restype = self.ErrorHandler

    def _record_error(self, _display, event_ptr) -> int:
        if event_ptr:
            self._errors.append(int(event_ptr.contents.error_code))
        return 0

    def _keycode_for(self, keyval: int) -> int:
        keycode = int(self.xlib.XKeysymToKeycode(self.display, keyval))
        if keycode == 0:
            raise HotkeyError(f"X11 не знает keycode для keysym {keyval:#x}")
        return keycode

    def _modifier_map(self) -> dict[int, int]:
        if self._modifier_map_cache is not None:
            return self._modifier_map_cache
        pointer = self.xlib.XGetModifierMapping(self.display)
        if not pointer:
            raise HotkeyError("X11 не вернул карту модификаторов")
        try:
            mapping = pointer.contents
            result: dict[int, int] = {}
            masks = (
                SHIFT_MASK,
                LOCK_MASK,
                CONTROL_MASK,
                MOD1_MASK,
                MOD2_MASK,
                MOD3_MASK,
                MOD4_MASK,
                MOD5_MASK,
            )
            for index, mask in enumerate(masks):
                for offset in range(mapping.max_keypermod):
                    keycode = int(mapping.modifiermap[index * mapping.max_keypermod + offset])
                    if keycode:
                        result[keycode] = mask
            self._modifier_map_cache = result
            return result
        finally:
            self.xlib.XFreeModifiermap(pointer)

    def _mask_for_keysym(self, keyval: int, fallback: int = 0) -> int:
        return self._modifier_map().get(self._keycode_for(keyval), fallback)

    def _detect_lock_masks(self) -> set[int]:
        modifier_map = self._modifier_map()
        masks = {LOCK_MASK}
        for keyval in (Gdk.KEY_Num_Lock, Gdk.KEY_Scroll_Lock):
            try:
                mask = modifier_map.get(self._keycode_for(keyval), 0)
            except HotkeyError:
                mask = 0
            if mask:
                masks.add(mask)
        return masks

    def _parse(self, keystring: str) -> tuple[str, int, int]:
        normalized = normalize_shortcut(keystring)
        modifiers, key_name = split_shortcut(normalized)
        keyval = Gdk.keyval_from_name(key_name)
        if keyval in (0, Gdk.KEY_VoidSymbol):
            raise HotkeyError(f"Неизвестная X11-клавиша: {key_name}")
        dynamic = {
            "Alt": self._mask_for_keysym(Gdk.KEY_Alt_L, MOD1_MASK),
            "Super": self._mask_for_keysym(Gdk.KEY_Super_L, MOD4_MASK),
            "Meta": self._mask_for_keysym(Gdk.KEY_Meta_L, MOD1_MASK),
            "Hyper": self._mask_for_keysym(Gdk.KEY_Hyper_L, MOD4_MASK),
        }
        fixed = {
            "Primary": CONTROL_MASK,
            "Shift": SHIFT_MASK,
            "Mod1": MOD1_MASK,
            "Mod2": MOD2_MASK,
            "Mod3": MOD3_MASK,
            "Mod4": MOD4_MASK,
            "Mod5": MOD5_MASK,
        }
        mask = 0
        for modifier in modifiers:
            if modifier in fixed:
                modifier_mask = fixed[modifier]
            elif modifier in dynamic:
                modifier_mask = dynamic[modifier]
            else:
                raise HotkeyError(f"Неподдерживаемый X11-модификатор: {modifier}")
            if modifier.startswith("Mod") and modifier_mask in self.lock_masks:
                raise HotkeyError(
                    f"<{modifier}> занят lock-модификатором в текущей X11-карте"
                )
            mask |= modifier_mask
        return normalized, self._keycode_for(keyval), mask

    def bind(self, keystring: str, handler: Callable[..., None], user_data: Any) -> bool:
        normalized, keycode, modifiers = self._parse(keystring)
        if normalized in self.bindings:
            return False
        requested_masks = {
            mask
            for mask in (
                SHIFT_MASK,
                LOCK_MASK,
                CONTROL_MASK,
                MOD1_MASK,
                MOD2_MASK,
                MOD3_MASK,
                MOD4_MASK,
                MOD5_MASK,
            )
            if modifiers & mask
        }
        variants = lock_combinations(self.lock_masks - requested_masks)
        if any((keycode, modifiers | locks) in self.event_index for locks in variants):
            return False
        self._errors = []
        old_handler = self.xlib.XSetErrorHandler(self._error_callback)
        try:
            for locks in variants:
                self.xlib.XGrabKey(
                    self.display,
                    keycode,
                    modifiers | locks,
                    self.root,
                    0,
                    GRAB_MODE_ASYNC,
                    GRAB_MODE_ASYNC,
                )
            self.xlib.XSync(self.display, 0)
        finally:
            self.xlib.XSetErrorHandler(old_handler)
        if self._errors:
            for locks in variants:
                self.xlib.XUngrabKey(self.display, keycode, modifiers | locks, self.root)
            self.xlib.XSync(self.display, 0)
            return False
        self.bindings[normalized] = (keycode, modifiers, variants, handler, user_data)
        for locks in variants:
            self.event_index[(keycode, modifiers | locks)] = normalized
        return True

    def unbind(self, keystring: str) -> None:
        try:
            normalized = normalize_shortcut(keystring)
        except HotkeyError:
            return
        binding = self.bindings.pop(normalized, None)
        if binding is None:
            return
        keycode, modifiers, variants, _handler, _user_data = binding
        for locks in variants:
            self.event_index.pop((keycode, modifiers | locks), None)
            self.xlib.XUngrabKey(self.display, keycode, modifiers | locks, self.root)
        self.xlib.XSync(self.display, 0)

    def _on_x11_io(self, _fd: int, condition: GLib.IOCondition) -> bool:
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            return False
        event = XEvent()
        while self.display and self.xlib.XPending(self.display):
            self.xlib.XNextEvent(self.display, ctypes.byref(event))
            if event.type == MAPPING_NOTIFY:
                self._modifier_map_cache = None
                continue
            if event.type != KEY_PRESS:
                continue
            keycode = int(event.xkey.keycode)
            state = int(event.xkey.state) & CORE_MODIFIER_MASK
            normalized = self.event_index.get((keycode, state))
            if normalized is None:
                continue
            binding = self.bindings.get(normalized)
            if binding is None:
                continue
            _code, _mods, _variants, handler, user_data = binding
            handler(normalized, user_data)
            # A handler may rebind or shut the backend down; never touch a closed display.
        return bool(self.display)

    def close(self) -> None:
        if not self.display:
            return
        for keystring in list(self.bindings):
            self.unbind(keystring)
        if self.watch_id:
            GLib.source_remove(self.watch_id)
            self.watch_id = 0
        self.xlib.XCloseDisplay(self.display)
        self.display = None
        self._modifier_map_cache = None
