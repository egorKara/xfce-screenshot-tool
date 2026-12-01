from __future__ import annotations

import dataclasses
import shlex
from collections.abc import Callable

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk

from .config import CAPTURE_MODES, DESTINATIONS, MAX_CAPTURE_DELAY, Settings
from .errors import ScreenshotToolError
from .geometry import Rect, rect_from_points


MODE_LABELS = {
    "full": "Весь экран",
    "active": "Активное окно",
    "region": "Выбранная область",
}
DESTINATION_LABELS = {
    "file": "Файл PNG",
    "clipboard": "Буфер обмена",
    "editor": "Редактор",
}
ACTION_LABELS = {
    "menu": "Главное меню",
    "active": "Активное окно",
    "region": "Выбор области",
    "full": "Весь экран",
}


def show_error(parent: Gtk.Window | None, title: str, message: str) -> None:
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text=title,
    )
    dialog.format_secondary_text(message)
    dialog.run()
    dialog.destroy()


class MainWindow(Gtk.ApplicationWindow):
    def __init__(
        self,
        application: Gtk.Application,
        capture_callback: Callable[[str, str], None],
        settings_callback: Callable[[], None],
        selection_callback: Callable[[str, str], None],
        initial_mode: str,
        initial_destination: str,
    ):
        super().__init__(application=application, title="Снимок экрана")
        self.capture_callback = capture_callback
        self.settings_callback = settings_callback
        self.selection_callback = selection_callback
        self.set_default_size(440, 360)
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("delete-event", self._on_delete)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        outer.set_border_width(20)
        self.add(outer)

        title = Gtk.Label()
        title.set_markup("<span size='x-large' weight='bold'>Снимок экрана</span>")
        title.set_xalign(0)
        outer.pack_start(title, False, False, 0)

        modes_frame = Gtk.Frame(label="Что захватить")
        modes_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        modes_box.set_border_width(10)
        modes_frame.add(modes_box)
        outer.pack_start(modes_frame, False, False, 0)
        self.mode_buttons: dict[str, Gtk.RadioButton] = {}
        group = None
        for mode in CAPTURE_MODES:
            button = Gtk.RadioButton.new_with_label_from_widget(group, MODE_LABELS[mode])
            if group is None:
                group = button
            modes_box.pack_start(button, False, False, 0)
            self.mode_buttons[mode] = button

        destination_frame = Gtk.Frame(label="Куда отправить")
        destination_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        destination_box.set_border_width(10)
        destination_frame.add(destination_box)
        outer.pack_start(destination_frame, False, False, 0)
        self.destination_buttons: dict[str, Gtk.RadioButton] = {}
        destination_group = None
        for destination in DESTINATIONS:
            button = Gtk.RadioButton.new_with_label_from_widget(
                destination_group, DESTINATION_LABELS[destination]
            )
            if destination_group is None:
                destination_group = button
            destination_box.pack_start(button, False, False, 0)
            self.destination_buttons[destination] = button

        self.mode_buttons[initial_mode].set_active(True)
        self.destination_buttons[initial_destination].set_active(True)
        for button in self.mode_buttons.values():
            button.connect("toggled", self._on_selection_changed)
        for button in self.destination_buttons.values():
            button.connect("toggled", self._on_selection_changed)

        controls = Gtk.ButtonBox(orientation=Gtk.Orientation.HORIZONTAL)
        controls.set_layout(Gtk.ButtonBoxStyle.END)
        controls.set_spacing(8)
        settings_button = Gtk.Button.new_with_label("Настройки")
        settings_button.connect("clicked", lambda _button: self.settings_callback())
        capture_button = Gtk.Button.new_with_label("Сделать снимок")
        capture_button.get_style_context().add_class("suggested-action")
        capture_button.connect("clicked", self._on_capture)
        controls.add(settings_button)
        controls.add(capture_button)
        outer.pack_start(controls, False, False, 0)

    def _on_delete(self, *_args) -> bool:
        self.hide()
        return True

    def _on_capture(self, _button: Gtk.Button) -> None:
        self.capture_callback(self.selected_mode(), self.selected_destination())

    def selected_mode(self) -> str:
        return next(name for name, button in self.mode_buttons.items() if button.get_active())

    def selected_destination(self) -> str:
        return next(
            name for name, button in self.destination_buttons.items() if button.get_active()
        )

    def _on_selection_changed(self, button: Gtk.RadioButton) -> None:
        if button.get_active():
            self.selection_callback(self.selected_mode(), self.selected_destination())

    def present_for_capture(self, mode: str, destination: str) -> None:
        self.mode_buttons[mode].set_active(True)
        self.destination_buttons[destination].set_active(True)
        self.show_all()
        self.present()


class SettingsDialog(Gtk.Dialog):
    def __init__(
        self,
        parent: Gtk.Window,
        settings: Settings,
        save_callback: Callable[[Settings, Gtk.Window], None],
    ):
        super().__init__(
            title="Настройки Screenshot Tool",
            transient_for=parent,
            modal=True,
            destroy_with_parent=True,
        )
        self.settings = settings
        self.save_callback = save_callback
        # Saving may block for a few seconds (hotkey re-registration retries run the
        # main loop); a second response arriving meanwhile must not re-enter it.
        self._saving = False
        self.add_button("Отмена", Gtk.ResponseType.CANCEL)
        self.add_button("Сохранить", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.set_default_size(580, 520)

        content = self.get_content_area()
        content.set_border_width(16)
        content.set_spacing(12)
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        content.pack_start(grid, True, True, 0)

        heading = Gtk.Label()
        heading.set_markup("<b>Глобальные сочетания клавиш</b>")
        heading.set_xalign(0)
        grid.attach(heading, 0, 0, 2, 1)
        self.hotkey_entries: dict[str, Gtk.Entry] = {}
        for row, action in enumerate(("menu", "active", "region", "full"), start=1):
            label = Gtk.Label(label=ACTION_LABELS[action], xalign=0)
            entry = Gtk.Entry(text=settings.hotkeys[action])
            entry.set_placeholder_text("Например: <Alt>Print")
            grid.attach(label, 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            self.hotkey_entries[action] = entry

        row = 5
        grid.attach(Gtk.Separator(), 0, row, 2, 1)
        row += 1
        label = Gtk.Label(label="Каталог снимков", xalign=0)
        self.directory_entry = Gtk.Entry(text=settings.save_directory)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(self.directory_entry, 1, row, 1, 1)
        row += 1
        self.ask_filename = Gtk.CheckButton(label="Каждый раз спрашивать имя файла")
        self.ask_filename.set_active(settings.ask_filename)
        grid.attach(self.ask_filename, 1, row, 1, 1)
        row += 1
        label = Gtk.Label(label="Задержка перед снимком", xalign=0)
        self.delay_spin = Gtk.SpinButton.new_with_range(0, MAX_CAPTURE_DELAY, 1)
        self.delay_spin.set_value(settings.capture_delay_seconds)
        self.delay_spin.set_tooltip_text(
            "Секунды до снимка: успевает открыться меню, тултип или подсказка"
        )
        grid.attach(label, 0, row, 1, 1)
        grid.attach(self.delay_spin, 1, row, 1, 1)
        row += 1
        label = Gtk.Label(label="Назначение горячих клавиш", xalign=0)
        self.destination_combo = Gtk.ComboBoxText()
        for destination in DESTINATIONS:
            self.destination_combo.append(destination, DESTINATION_LABELS[destination])
        self.destination_combo.set_active_id(settings.default_destination)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(self.destination_combo, 1, row, 1, 1)
        row += 1
        label = Gtk.Label(label="Команда редактора", xalign=0)
        self.editor_entry = Gtk.Entry(text=shlex.join(settings.editor_argv))
        self.editor_entry.set_placeholder_text("gimp {file}")
        self.editor_entry.set_tooltip_text(
            "Команда разбирается на argv без shell; обязательна подстановка {file}"
        )
        grid.attach(label, 0, row, 1, 1)
        grid.attach(self.editor_entry, 1, row, 1, 1)
        row += 1
        hint = Gtk.Label(
            label="{file} — безопасная подстановка пути к временному PNG. "
            "Файлы старше семи дней удаляются автоматически.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        hint.get_style_context().add_class("dim-label")
        grid.attach(hint, 0, row, 2, 1)

        self.connect("response", self._on_response)
        self.show_all()

    def _on_response(self, _dialog: Gtk.Dialog, response: int) -> None:
        if self._saving:
            return
        if response != Gtk.ResponseType.OK:
            self.destroy()
            return
        self._saving = True
        try:
            editor_text = self.editor_entry.get_text().strip()
            editor_argv = shlex.split(editor_text) if editor_text else []
            candidate = dataclasses.replace(
                self.settings,
                hotkeys={
                    action: entry.get_text() for action, entry in self.hotkey_entries.items()
                },
                default_destination=self.destination_combo.get_active_id(),
                save_directory=self.directory_entry.get_text(),
                ask_filename=self.ask_filename.get_active(),
                capture_delay_seconds=int(self.delay_spin.get_value()),
                editor_argv=editor_argv,
            ).validate()
            self.save_callback(candidate, self)
        except (ScreenshotToolError, ValueError) as exc:
            self._saving = False
            show_error(self, "Настройки не сохранены", str(exc))
            return
        self.destroy()


def logical_screen_extent(display) -> tuple[int, int] | None:
    """Bounding box of all monitors in logical (device-independent) points.

    GTK window geometry is expressed in logical points, while the root pixbuf is in
    physical pixels; on a scaled display the two differ by the scale factor. The
    extent is measured from the monitors rather than from the pixbuf so that the
    overlay also lands correctly with fractional and per-monitor scaling.
    """
    try:
        count = display.get_n_monitors()
    except Exception:
        return None
    width = height = 0
    for index in range(count):
        monitor = display.get_monitor(index)
        if monitor is None:
            continue
        geometry = monitor.get_geometry()
        width = max(width, geometry.x + geometry.width)
        height = max(height, geometry.y + geometry.height)
    if width <= 0 or height <= 0:
        return None
    return width, height


class RegionSelector(Gtk.Window):
    BANNER = Rect(20, 20, 600, 62)
    BORDER_MARGIN = 4

    def __init__(
        self,
        snapshot,
        root_rect: Rect,
        selected_callback: Callable[[Rect], None],
        cancel_callback: Callable[[], None],
    ):
        # POPUP is override-redirect on X11. A managed TOPLEVEL is shifted below
        # XFCE panels by work-area constraints, corrupting root coordinates.
        super().__init__(type=Gtk.WindowType.POPUP)
        self.snapshot = snapshot
        # Gdk.cairo_set_source_pixbuf() allocates a fresh surface and copies every
        # pixel on each call, so converting the snapshot once keeps a full-screen
        # copy out of every motion event.
        self.snapshot_surface = self._create_snapshot_surface()
        self.root_rect = root_rect
        self.selected_callback = selected_callback
        self.cancel_callback = cancel_callback
        # Physical pixels of the snapshot: the pointer reports logical points, so the
        # ratio between the two is what converts a selection back to pixels.
        self.pixel_width = int(snapshot.get_width())
        self.pixel_height = int(snapshot.get_height())
        extent = logical_screen_extent(self.get_display())
        if extent is None:
            self.logical_width, self.logical_height = root_rect.width, root_rect.height
        else:
            self.logical_width, self.logical_height = extent
        self.start: tuple[int, int] | None = None
        self.end: tuple[int, int] | None = None
        self.selection: Rect | None = None
        self.dragging = False
        self.finished = False
        self.seat = None
        self._last_rect: Rect | None = None

        self.set_title("Выбор области")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(True)
        self.set_resizable(False)
        self.set_type_hint(Gdk.WindowTypeHint.SPLASHSCREEN)
        # The overlay starts at the top-left of the screen and is sized in logical
        # points; the scale factors are derived from what is actually allocated.
        self.move(0, 0)
        self.set_default_size(self.logical_width, self.logical_height)
        self.resize(self.logical_width, self.logical_height)

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self.logical_width, self.logical_height)
        self.area.set_can_focus(True)
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        self.add(self.area)
        self.area.connect("draw", self._draw)
        self.area.connect("button-press-event", self._button_press)
        self.area.connect("button-release-event", self._button_release)
        self.area.connect("motion-notify-event", self._motion)
        self.connect("key-press-event", self._key_press)
        self.connect("map-event", self._on_map)
        self.connect("destroy", self._on_destroy)

    def _create_snapshot_surface(self):
        return Gdk.cairo_surface_create_from_pixbuf(self.snapshot, 1, None)

    def _logical_size(self) -> tuple[int, int]:
        """Size of the overlay in logical points, as it is on screen right now."""
        width = getattr(self.area, "get_allocated_width", lambda: 0)()
        height = getattr(self.area, "get_allocated_height", lambda: 0)()
        if width < 2 or height < 2:
            width, height = self.logical_width, self.logical_height
        return max(1, int(width)), max(1, int(height))

    def _scale_factors(self) -> tuple[float, float]:
        """Physical pixels per logical point, per axis.

        Gdk's single scale factor is wrong as soon as two monitors have different
        DPI; the allocated size always describes what is really on screen.
        """
        width, height = self._logical_size()
        return self.pixel_width / width, self.pixel_height / height

    def _clamp(self, x: float, y: float) -> tuple[int, int]:
        width, height = self._logical_size()
        return (
            max(0, min(width, int(round(x)))),
            max(0, min(height, int(round(y)))),
        )

    def _current_rect(self) -> Rect | None:
        if self.start is None or self.end is None:
            return None
        rect = rect_from_points(*self.start, *self.end)
        return None if rect.is_empty else rect

    def _refresh(self) -> None:
        """Repaint only the area whose appearance changed."""
        rect = self._current_rect()
        if rect == self._last_rect:
            return
        previous = self._last_rect
        self._last_rect = rect
        for area in (previous, rect):
            if area is None:
                self.area.queue_draw()
                return
            margin = self.BORDER_MARGIN
            self.area.queue_draw_area(
                area.x - margin,
                area.y - margin,
                area.width + 2 * margin,
                area.height + 2 * margin,
            )
        banner = self.BANNER
        self.area.queue_draw_area(banner.x, banner.y, banner.width, banner.height)

    def _paint_dim(self, cr, rect: Rect | None) -> None:
        """Dim everything outside the selection without repainting the snapshot twice."""
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.48)
        if rect is None:
            cr.paint()
            return
        width, height = self._logical_size()
        cr.rectangle(0, 0, width, max(0, rect.y))
        cr.rectangle(0, rect.bottom, width, max(0, height - rect.bottom))
        cr.rectangle(0, rect.y, max(0, rect.x), rect.height)
        cr.rectangle(rect.right, rect.y, max(0, width - rect.right), rect.height)
        cr.fill()

    def _draw(self, _area: Gtk.DrawingArea, cr) -> bool:
        # The snapshot is painted through a scaled transform so that its physical
        # pixels fill the logical window; everything drawn afterwards (dim, border,
        # banner) stays in logical points and keeps crisp text.
        scale_x, scale_y = self._scale_factors()
        cr.save()
        cr.scale(scale_x, scale_y)
        cr.set_source_surface(self.snapshot_surface, 0, 0)
        cr.paint()
        cr.restore()
        rect = self._current_rect()
        self._paint_dim(cr, rect)
        if rect is not None:
            cr.set_line_width(2.0)
            cr.set_source_rgb(0.15, 0.65, 1.0)
            cr.rectangle(rect.x + 1, rect.y + 1, max(0, rect.width - 2), max(0, rect.height - 2))
            cr.stroke()

        banner = self.BANNER
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.78)
        cr.rectangle(banner.x, banner.y, banner.width, banner.height)
        cr.fill()
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.select_font_face("Sans", 0, 0)
        cr.set_font_size(17)
        cr.move_to(38, 47)
        cr.show_text("Выделите область и отпустите кнопку; Esc — отмена")
        if rect is not None:
            cr.set_font_size(14)
            cr.move_to(38, 70)
            cr.show_text(f"{rect.width} × {rect.height}")
        return True

    def _button_press(self, _widget, event) -> bool:
        if event.button != 1:
            return False
        self.start = self._clamp(event.x, event.y)
        self.end = self.start
        self.selection = None
        self.dragging = True
        self._refresh()
        return True

    def _motion(self, _widget, event) -> bool:
        if not self.dragging:
            return False
        self.end = self._clamp(event.x, event.y)
        self._refresh()
        return True

    def _button_release(self, _widget, event) -> bool:
        if event.button != 1 or not self.dragging:
            return False
        self.end = self._clamp(event.x, event.y)
        self.dragging = False
        self.selection = self._current_rect()
        if self.selection is None:
            self._cancel()
        else:
            self._accept()
        return True

    def _key_press(self, _widget, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self._cancel()
            return True
        return False

    def _on_map(self, *_args) -> bool:
        self.area.grab_focus()
        try:
            self.seat = self.get_display().get_default_seat()
            self.seat.grab(
                self.get_window(),
                Gdk.SeatCapabilities.POINTER | Gdk.SeatCapabilities.KEYBOARD,
                True,
                None,
                None,
                None,
                None,
            )
        except Exception:
            self.seat = None
        return False

    def _release_grab(self) -> None:
        if self.seat is not None:
            try:
                self.seat.ungrab()
            except Exception:
                pass
            self.seat = None

    def _accept(self) -> None:
        rect = self.selection or self._current_rect()
        if rect is None or rect.is_empty:
            self._cancel()
            return
        self.finished = True
        self._release_grab()
        scale_x, scale_y = self._scale_factors()
        left = int(round(rect.x * scale_x))
        top = int(round(rect.y * scale_y))
        right = int(round(rect.right * scale_x))
        bottom = int(round(rect.bottom * scale_y))
        absolute = Rect(
            left + self.root_rect.x,
            top + self.root_rect.y,
            max(1, right - left),
            max(1, bottom - top),
        )
        self.destroy()
        self.selected_callback(absolute)

    def _cancel(self) -> None:
        if self.finished:
            return
        self.finished = True
        self._release_grab()
        self.destroy()
        self.cancel_callback()

    def _on_destroy(self, *_args) -> None:
        self.snapshot_surface = None
        self._release_grab()
        if not self.finished:
            self.finished = True
            self.cancel_callback()
