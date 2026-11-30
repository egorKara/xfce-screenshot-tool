from __future__ import annotations

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf

from .errors import CaptureError
from .geometry import Rect
from .x11 import X11Context


def crop_pixbuf(pixbuf: GdkPixbuf.Pixbuf, rect: Rect) -> GdkPixbuf.Pixbuf:
    bounds = Rect(0, 0, pixbuf.get_width(), pixbuf.get_height())
    clipped = rect.intersect(bounds)
    if clipped is None or clipped != rect:
        raise CaptureError("Область обрезки выходит за границы снимка")
    return pixbuf.new_subpixbuf(rect.x, rect.y, rect.width, rect.height).copy()


class Capturer:
    def __init__(self, context: X11Context):
        self.context = context

    def snapshot_root(self) -> tuple[GdkPixbuf.Pixbuf, Rect]:
        root_rect = self.context.root_rect()
        pixbuf = Gdk.pixbuf_get_from_window(
            self.context.root,
            root_rect.x,
            root_rect.y,
            root_rect.width,
            root_rect.height,
        )
        if pixbuf is None:
            raise CaptureError("X11 не вернул пиксели корневого окна")
        return pixbuf, root_rect

    def capture_full(self) -> GdkPixbuf.Pixbuf:
        pixbuf, _ = self.snapshot_root()
        return pixbuf

    def capture_active(self, xid: int, own_window_ids: set[int] | None = None) -> GdkPixbuf.Pixbuf:
        if own_window_ids and xid in own_window_ids:
            raise CaptureError("Активно окно самой утилиты; выберите внешнее окно")
        rect = self.context.window_rect(xid)
        # Read only the window area instead of grabbing the whole virtual root and
        # copying a sub-pixbuf out of it: one allocation the size of the window
        # rather than a full-screen buffer plus its copy.
        local = rect.relative_to(self.context.root_rect())
        pixbuf = Gdk.pixbuf_get_from_window(
            self.context.root, local.x, local.y, local.width, local.height
        )
        if pixbuf is None:
            raise CaptureError("X11 не вернул пиксели выбранного окна")
        return pixbuf

    @staticmethod
    def crop_root_snapshot(
        snapshot: GdkPixbuf.Pixbuf, root_rect: Rect, selection: Rect
    ) -> GdkPixbuf.Pixbuf:
        clipped = selection.intersect(root_rect)
        if clipped is None or clipped.is_empty:
            raise CaptureError("Выбрана пустая область")
        return crop_pixbuf(snapshot, clipped.relative_to(root_rect))
