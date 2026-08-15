from __future__ import annotations

import os
from collections.abc import Iterable

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkX11, Gtk

from .errors import CaptureError, PlatformError
from .geometry import Rect


class X11Context:
    def __init__(self):
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            raise PlatformError("Wayland пока не поддерживается; войдите в сеанс XFCE/X11")
        self.display = Gdk.Display.get_default()
        if self.display is None:
            raise PlatformError("Нет доступного графического дисплея X11")
        if not isinstance(self.display, GdkX11.X11Display):
            raise PlatformError("Текущий дисплей не является X11")
        self.screen = Gdk.Screen.get_default()
        self.root = Gdk.get_default_root_window()
        if self.screen is None or self.root is None:
            raise PlatformError("Не удалось получить корневое окно X11")

    def root_rect(self) -> Rect:
        geometry = self.root.get_geometry()
        return Rect(
            int(geometry.x),
            int(geometry.y),
            int(geometry.width),
            int(geometry.height),
        )

    def active_window_id(self) -> int:
        window = self.screen.get_active_window()
        if window is None:
            raise CaptureError("Оконный менеджер не сообщил активное окно")
        try:
            xid = int(GdkX11.X11Window.get_xid(window))
        except (TypeError, AttributeError) as exc:
            raise CaptureError("Не удалось определить XID активного окна") from exc
        if xid <= 0:
            raise CaptureError("Активное окно имеет некорректный XID")
        return xid

    def own_window_ids(self, windows: Iterable[Gtk.Window] | None = None) -> set[int]:
        result: set[int] = set()
        for window in windows or Gtk.Window.list_toplevels():
            gdk_window = window.get_window()
            if gdk_window is None:
                continue
            try:
                result.add(int(GdkX11.X11Window.get_xid(gdk_window)))
            except (TypeError, AttributeError):
                continue
        return result

    def window_rect(self, xid: int) -> Rect:
        if xid <= 0:
            raise CaptureError("Некорректный XID окна")
        window = GdkX11.X11Window.foreign_new_for_display(self.display, xid)
        if window is None:
            raise CaptureError("Активное окно уже закрыто")
        try:
            frame = window.get_frame_extents()
        except Exception as exc:
            raise CaptureError("Не удалось получить геометрию активного окна") from exc
        rect = Rect(int(frame.x), int(frame.y), int(frame.width), int(frame.height))
        clipped = rect.intersect(self.root_rect())
        if clipped is None or clipped.is_empty:
            raise CaptureError("Активное окно находится вне видимой области")
        return clipped
