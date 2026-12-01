from __future__ import annotations

import dataclasses
import os
import sys
from collections.abc import Callable
import time
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gdk, Gio, GLib, Gtk, Notify

from .background import run_in_background
from .capture import Capturer
from .config import ConfigStore, Settings
from .destinations import (
    EditorExporter,
    copy_to_clipboard,
    save_pixbuf_in_background,
    timestamped_name,
)
from .errors import (
    ConfigError,
    DestinationError,
    HotkeyError,
    ScreenshotToolError,
)
from .geometry import Rect
from .hotkeys import HotkeyManager
from .ui import MainWindow, RegionSelector, SettingsDialog, show_error
from .xdisplay import x11_display_reachable
from .xfce import XfceShortcutManager
from .x11 import X11Context
from .x11_hotkeys import X11HotkeyBackend


APPLICATION_ID = "io.github.local.ScreenshotTool"


def notification_handler(callback: Callable[[], None]):
    """Adapt a plain callback to libnotify's ``(notification, action, user_data)``."""

    def handle(_notification, _action, _user_data):
        callback()

    return handle


class ScreenshotApplication(Gtk.Application):
    def __init__(self):
        super().__init__(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.settings = Settings()
        self.config_store = ConfigStore()
        self.xfce = XfceShortcutManager()
        self.editor = EditorExporter()
        self.context = None
        self.capturer = None
        self.hotkeys = None
        self.hotkey_backend = None
        self.main_window = None
        self.selector = None
        self.status_icon = None
        self.tray_menu = None
        self.cached_active_xid: int | None = None
        self.hotkey_error: str | None = None
        self.takeover_prompted = False
        self.startup_error: str | None = None
        self.held = False
        self.notify_initialized = False
        self.takeover_deadline = 0.0
        # libnotify requires the notification object to outlive show(), otherwise the
        # action buttons lose their callback storage.
        self._live_notifications: list[object] = []
        self.last_region_item = None
        self._pending_capture: int | None = None
        self._delay_notice = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        try:
            Notify.init("Screenshot Tool")
            self.notify_initialized = True
            self.settings = self.config_store.load()
            self.context = X11Context()
            self.capturer = Capturer(self.context)
            self.hotkey_backend = X11HotkeyBackend()
            self.hotkeys = HotkeyManager(self.dispatch_action, self.hotkey_backend)
            self.main_window = MainWindow(
                self,
                self.capture_from_menu,
                self.open_settings,
                self.save_menu_selection,
                self.settings.menu_mode,
                self.settings.menu_destination,
            )
            self._create_status_icon()
            self._try_initial_hotkeys()
            self.hold()
            self.held = True
            # Housekeeping (an age scan of the editor cache) must not delay the tray
            # icon or abort startup when the cache directory is unreadable.
            GLib.idle_add(self._cleanup_editor_cache)
        except Exception as exc:
            # Configuration, X11, notification and hotkey failures all end up here:
            # the application stays in the tray-less degraded state and reports why.
            self.startup_error = str(exc)
            self._cleanup_runtime()

    def _cleanup_editor_cache(self) -> bool:
        try:
            self.editor.cleanup(self.settings.editor_temp_max_age_days)
        except ScreenshotToolError as exc:
            print(f"Screenshot Tool: {exc}", file=sys.stderr)
        return False

    def _try_initial_hotkeys(self) -> None:
        try:
            conflicts = self.xfce.detect_conflicts(self.settings.hotkeys)
            if conflicts and not self.xfce.has_active_takeover():
                self.hotkey_error = "Сочетания PrintScreen заняты настройками XFCE"
                return
            self.hotkeys.apply(self.settings.hotkeys)
            self.hotkey_error = None
        except ScreenshotToolError as exc:
            self.hotkey_error = str(exc)

    def _create_status_icon(self) -> None:
        self.status_icon = Gtk.StatusIcon.new_from_icon_name("camera-photo-symbolic")
        self.status_icon.set_title("Screenshot Tool")
        self.status_icon.set_tooltip_text("Снимок экрана")
        self.status_icon.set_visible(True)
        self.status_icon.connect("activate", lambda _icon: self.dispatch_action("menu"))
        self.status_icon.connect("popup-menu", self._popup_tray_menu)

    def _build_tray_menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()

        def add(label: str, callback) -> Gtk.MenuItem:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", callback)
            menu.append(item)
            return item

        add("Сделать снимок…", lambda _item: self.dispatch_action("menu"))
        self.last_region_item = add(
            "Повторить последнюю область", lambda _item: self.dispatch_action("region-last")
        )
        self.last_region_item.set_sensitive(self.settings.last_region is not None)
        add("Настройки…", lambda _item: self.open_settings())
        add("Включить горячие клавиши…", lambda _item: self.prompt_takeover(force=True))
        add("Восстановить клавиши XFCE", lambda _item: self.restore_xfce_shortcuts())
        menu.append(Gtk.SeparatorMenuItem())
        add("Выход", lambda _item: self.quit_cleanly())
        menu.show_all()
        return menu

    def _popup_tray_menu(self, _icon, button: int, activate_time: int) -> None:
        # Build once: the popup is stateless and rebuilding it on every right-click
        # also created a fresh set of closures each time.
        if self.tray_menu is None:
            self.tray_menu = self._build_tray_menu()
        if self.last_region_item is not None:
            self.last_region_item.set_sensitive(self.settings.last_region is not None)
        self.tray_menu.popup(None, None, None, None, button, activate_time)

    def do_activate(self) -> None:
        if self.startup_error:
            print(f"Screenshot Tool: {self.startup_error}", file=sys.stderr)
            self.quit()
            return
        self.dispatch_action("menu")

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        arguments = [
            arg.decode("utf-8", errors="replace") if isinstance(arg, bytes) else str(arg)
            for arg in command_line.get_arguments()
        ]
        args = arguments[1:]
        if self.startup_error:
            command_line.printerr_literal(f"Screenshot Tool: {self.startup_error}\n")
            return 1
        action = "menu"
        if "--daemon" in args:
            action = "daemon"
        elif "--settings" in args:
            action = "settings"
        elif "--restore-shortcuts" in args:
            action = "restore"
        elif "--quit" in args:
            action = "quit"
        elif "--action" in args:
            index = args.index("--action")
            if index + 1 >= len(args) or args[index + 1] not in (
                "menu",
                "active",
                "region",
                "full",
                "region-last",
            ):
                command_line.printerr_literal(
                    "--action: ожидалось menu, active, region, full или region-last\n"
                )
                return 2
            action = args[index + 1]
        elif args and args != ["--menu"]:
            command_line.printerr_literal(f"Неизвестные аргументы: {' '.join(args)}\n")
            return 2
        self._dispatch_command(action)
        return 0

    def _dispatch_command(self, action: str) -> bool:
        if action == "daemon":
            return False
        if action == "settings":
            self.open_settings()
        elif action == "restore":
            self.restore_xfce_shortcuts()
        elif action == "quit":
            self.quit_cleanly()
        else:
            self.dispatch_action(action)
        return False

    def remember_active_window(self) -> int | None:
        try:
            xid = self.context.active_window_id()
            if xid in self.context.own_window_ids():
                self.cached_active_xid = None
                return None
            self.cached_active_xid = xid
        except ScreenshotToolError:
            self.cached_active_xid = None
        return self.cached_active_xid

    def dispatch_action(self, action: str) -> None:
        if action == "menu":
            self.remember_active_window()
            self.prompt_takeover()
            self.main_window.present_for_capture(
                self.settings.menu_mode, self.settings.menu_destination
            )
            return
        if action == "region-last":
            self.capture_last_region()
            return
        active_xid = self.remember_active_window() if action == "active" else None
        self._start_capture(action, self.settings.default_destination, active_xid)

    def _schedule_capture(self, delay_ms: int, callback, *args) -> None:
        """Schedule a capture, replacing one that has not fired yet.

        Pressing Print twice used to queue two captures: the second one then caught the
        first one's notification in the frame.
        """
        self._cancel_pending_capture()
        self._pending_capture = GLib.timeout_add(delay_ms, callback, *args)

    def _cancel_pending_capture(self) -> None:
        if self._pending_capture is None:
            return
        try:
            GLib.source_remove(self._pending_capture)
        except Exception:
            pass
        self._pending_capture = None
        notice, self._delay_notice = self._delay_notice, None
        if notice is not None:
            self._close_notice(notice)

    @staticmethod
    def _close_notice(notice) -> None:
        try:
            notice.close()
        except Exception:
            pass

    def _hide_own_windows(self) -> None:
        if self.main_window is not None:
            self.main_window.hide()
        Gdk.Display.get_default().flush()

    def capture_from_menu(self, mode: str, destination: str) -> None:
        active_xid = self.cached_active_xid if mode == "active" else None
        self._hide_own_windows()
        self._schedule_capture(120, self._delayed_capture, mode, destination, active_xid)

    def capture_last_region(self) -> None:
        """Repeat the last interactive selection without touching the mouse."""
        if self.settings.last_region is None:
            self._notify("Нет сохранённой области: выделите её мышью")
            self._start_capture("region", self.settings.default_destination)
            return
        self._hide_own_windows()
        self._schedule_capture(120, self._delayed_last_region)

    def _delayed_last_region(self) -> bool:
        self._pending_capture = None
        region = self.settings.last_region
        if region is None:
            return False
        try:
            snapshot, root_rect = self.capturer.snapshot_root()
            pixbuf = self.capturer.crop_root_snapshot(snapshot, root_rect, Rect(*region))
        except ScreenshotToolError as exc:
            # Monitors get unplugged and layouts change: fall back to a fresh selection
            # instead of failing a hotkey the user cannot fix any other way.
            self._notify(f"Сохранённая область недоступна ({exc}); выделите её заново")
            self._start_capture("region", self.settings.default_destination)
            return False
        self._deliver(pixbuf, self.settings.default_destination)
        return False

    def save_menu_selection(self, mode: str, destination: str) -> None:
        if (mode, destination) == (
            self.settings.menu_mode,
            self.settings.menu_destination,
        ):
            return
        candidate = dataclasses.replace(
            self.settings,
            menu_mode=mode,
            menu_destination=destination,
        ).validate()
        try:
            self.config_store.save(candidate)
        except ConfigError as exc:
            self._report_error("Выбор меню не сохранён", str(exc))
            return
        self.settings = candidate

    def _delayed_capture(
        self,
        mode: str,
        destination: str,
        active_xid: int | None,
        delay_applied: bool = False,
    ) -> bool:
        self._pending_capture = None
        self._start_capture(mode, destination, active_xid, delay_applied=delay_applied)
        return False

    def _start_capture(
        self,
        mode: str,
        destination: str,
        active_xid: int | None = None,
        *,
        delay_applied: bool = False,
    ) -> None:
        delay = self.settings.capture_delay_seconds
        if delay > 0 and not delay_applied:
            # The countdown bubble must be gone before the frame is read, otherwise a
            # three-second delay would photograph its own notification.
            notice = self._notify(
                f"Снимок через {delay} с",
                (("cancel-capture", "Отменить", self._cancel_pending_capture),),
            )
            self._delay_notice = notice
            self._schedule_capture(
                delay * 1000, self._delayed_capture, mode, destination, active_xid, True
            )
            if notice is not None:
                GLib.timeout_add(max(delay * 1000 - 400, 0), self._close_notice, notice)
            return
        try:
            if mode == "full":
                self._deliver(self.capturer.capture_full(), destination)
            elif mode == "active":
                if active_xid is None:
                    raise ScreenshotToolError("Нет сохранённого внешнего активного окна")
                self._deliver(
                    self.capturer.capture_active(active_xid, self.context.own_window_ids()),
                    destination,
                )
            elif mode == "region":
                snapshot, root_rect = self.capturer.snapshot_root()
                self.selector = RegionSelector(
                    snapshot,
                    root_rect,
                    lambda selection: self._finish_region(
                        snapshot, root_rect, selection, destination
                    ),
                    lambda: self._notify("Выбор области отменён"),
                )
                self.add_window(self.selector)
                self.selector.show_all()
                self.selector.present()
            else:
                raise ScreenshotToolError(f"Неизвестный режим захвата: {mode}")
        except ScreenshotToolError as exc:
            self._report_error("Снимок не сделан", str(exc))

    def _finish_region(self, snapshot, root_rect, selection, destination: str) -> None:
        try:
            pixbuf = self.capturer.crop_root_snapshot(snapshot, root_rect, selection)
            self._remember_region(selection)
            self._deliver(pixbuf, destination)
        except ScreenshotToolError as exc:
            self._report_error("Снимок не сделан", str(exc))
        finally:
            self.selector = None

    def _remember_region(self, selection: Rect) -> None:
        values = [selection.x, selection.y, selection.width, selection.height]
        if self.settings.last_region == values:
            return
        try:
            candidate = dataclasses.replace(self.settings, last_region=values).validate()
            self.config_store.save(candidate)
        except ScreenshotToolError as exc:
            # A failed write must never cost the user the screenshot they just took.
            print(f"Screenshot Tool: {exc}", file=sys.stderr)
            return
        self.settings = candidate

    def _deliver(self, pixbuf, destination: str) -> None:
        try:
            if destination == "file":
                if self.settings.ask_filename:
                    self._choose_filename_and_save(pixbuf)
                    return
                # Encoding a 4K PNG takes hundreds of milliseconds, so it must not
                # run on the GTK main loop; the worker reports back through an idle
                # callback.
                save_pixbuf_in_background(
                    pixbuf,
                    Path(self.settings.save_directory),
                    timestamped_name(),
                    self._on_saved,
                )
            elif destination == "clipboard":
                result = copy_to_clipboard(pixbuf)
                self._notify(result.message)
            elif destination == "editor":
                template = list(self.settings.editor_argv)
                # Fail before spending an encode on an editor that cannot start.
                self.editor.validate_template(template)
                self._export_to_editor(pixbuf, template)
            else:
                raise DestinationError(f"Неизвестное назначение: {destination}")
        except ScreenshotToolError as exc:
            self._report_error("Не удалось отправить снимок", str(exc))

    def _export_to_editor(self, pixbuf, template: list[str]) -> None:
        exporter = self.editor
        max_age_days = self.settings.editor_temp_max_age_days
        snapshot = pixbuf.copy()
        run_in_background(
            lambda: exporter.save_copy(snapshot, max_age_days),
            lambda path, error: self._on_editor_saved(template, path, error),
            name="screenshot-tool-editor",
        )

    def _on_saved(self, path, error: Exception | None) -> None:
        if error is not None:
            self._report_error("Не удалось сохранить снимок", str(error))
            return
        saved = Path(path)
        actions: list[tuple[str, str, Callable[[], None]]] = [
            ("open-folder", "Открыть папку", lambda: self._open_folder(saved.parent))
        ]
        if self.settings.editor_argv:
            actions.append(("edit", "В редактор", lambda: self._open_in_editor(saved)))
        self._notify(f"Снимок сохранён: {saved}", tuple(actions))

    @staticmethod
    def _open_folder(directory: Path) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(str(directory.resolve().as_uri()), None)
        except Exception as exc:
            print(f"Screenshot Tool: не удалось открыть {directory}: {exc}", file=sys.stderr)

    def _open_in_editor(self, path: Path) -> None:
        try:
            self.editor.launch_prepared(path, self.settings.editor_argv)
        except ScreenshotToolError as exc:
            self._report_error("Не удалось открыть редактор", str(exc))

    def _on_editor_saved(
        self, template: list[str], path, error: Exception | None
    ) -> None:
        if error is not None:
            self._report_error("Не удалось отправить снимок", str(error))
            return
        try:
            result, _process = self.editor.launch_prepared(path, template)
        except ScreenshotToolError as exc:
            self._report_error("Не удалось отправить снимок", str(exc))
            return
        self._notify(result.message)

    def _choose_filename_and_save(self, pixbuf) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Сохранить снимок",
            transient_for=self.main_window,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            "Отмена", Gtk.ResponseType.CANCEL, "Сохранить", Gtk.ResponseType.OK
        )
        dialog.set_current_folder(self.settings.save_directory)
        dialog.set_current_name(timestamped_name())
        png_filter = Gtk.FileFilter()
        png_filter.set_name("PNG")
        png_filter.add_mime_type("image/png")
        dialog.add_filter(png_filter)
        response = dialog.run()
        selected = Path(dialog.get_filename()) if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if selected is None:
            self._notify("Сохранение отменено")
            return
        # Same off-thread encode as the default destination: choosing a file name
        # must not buy the user another 400 ms of frozen UI.
        save_pixbuf_in_background(pixbuf, selected.parent, selected.name, self._on_saved)

    def open_settings(self) -> None:
        self.main_window.show_all()
        dialog = SettingsDialog(self.main_window, self.settings, self.save_settings)
        dialog.present()

    def save_settings(self, candidate: Settings, parent: Gtk.Window) -> None:
        old_settings = self.settings
        if candidate.hotkeys == old_settings.hotkeys:
            self.config_store.save(candidate)
            self.settings = candidate
            self._notify("Настройки сохранены")
            return
        old_grabs = dict(self.hotkeys.current)
        old_takeover = self.xfce.has_active_takeover()
        new_takeover = False
        old_restore_completed = False
        old_restore_conflicts: list[str] = []
        try:
            self.hotkeys.clear()
            if old_takeover:
                old_restore_conflicts = self.xfce.restore()
                old_restore_completed = True
                if old_restore_conflicts:
                    raise HotkeyError(
                        "Новые пользовательские привязки XFCE сохранены; автоматический "
                        "rollback без повторного согласия невозможен"
                    )
            conflicts = self.xfce.detect_conflicts(candidate.hotkeys)
            if conflicts:
                if not self._confirm_takeover(conflicts, parent):
                    raise HotkeyError("Переназначение отменено: сочетания остались у XFCE")
                self.xfce.takeover(candidate.hotkeys)
                new_takeover = True
            self._apply_hotkeys_with_retry(candidate.hotkeys)
            self.config_store.save(candidate)
            self.settings = candidate
            self.hotkey_error = None
            self._notify("Настройки сохранены")
        except Exception as exc:
            self.hotkeys.clear()
            if new_takeover:
                try:
                    self.xfce.restore()
                except ScreenshotToolError:
                    pass
            try:
                if old_takeover and old_restore_completed and not old_restore_conflicts:
                    self.xfce.takeover(old_settings.hotkeys)
                    self._apply_hotkeys_with_retry(old_settings.hotkeys)
                elif not old_restore_completed and old_grabs:
                    self._apply_hotkeys_with_retry(old_grabs)
            except Exception as rollback_exc:
                self.hotkey_error = f"{exc}; rollback: {rollback_exc}"
                raise HotkeyError(self.hotkey_error) from exc
            raise

    def _apply_hotkeys_with_retry(
        self, bindings: dict[str, str], timeout_seconds: float = 3.0
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        last_error: HotkeyError | None = None
        while time.monotonic() < deadline:
            try:
                self.hotkeys.apply(bindings)
                return
            except HotkeyError as exc:
                last_error = exc
                context = GLib.MainContext.default()
                while context.pending():
                    context.iteration(False)
                time.sleep(0.05)
        raise last_error or HotkeyError("Не удалось зарегистрировать горячие клавиши")

    def _confirm_takeover(self, conflicts, parent: Gtk.Window | None) -> bool:
        details = "\n".join(
            f"• {path.removeprefix('/commands/custom/')} → {state.value}"
            for path, state in conflicts.items()
        )
        dialog = Gtk.MessageDialog(
            transient_for=parent,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Освободить сочетания PrintScreen в XFCE?",
        )
        dialog.format_secondary_text(
            f"Сейчас их удерживают команды:\n{details}\n\n"
            "Исходные значения будут сохранены и восстановлены при удалении."
        )
        dialog.add_button("Оставить как есть", Gtk.ResponseType.CANCEL)
        dialog.add_button("Освободить", Gtk.ResponseType.OK)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def prompt_takeover(self, force: bool = False) -> None:
        if not self.hotkey_error and not force:
            return
        if self.takeover_prompted and not force:
            return
        self.takeover_prompted = True
        try:
            conflicts = self.xfce.detect_conflicts(self.settings.hotkeys)
            if not conflicts:
                self._apply_hotkeys_with_retry(self.settings.hotkeys)
                self.hotkey_error = None
                return
            if not self._confirm_takeover(conflicts, self.main_window):
                return
            self.xfce.takeover(self.settings.hotkeys)
            self.takeover_deadline = time.monotonic() + 3.0
            GLib.timeout_add(50, self._finish_takeover)
        except ScreenshotToolError as exc:
            self._report_error("Горячие клавиши не включены", str(exc))

    def _finish_takeover(self) -> bool:
        try:
            self.hotkeys.apply(self.settings.hotkeys)
            self.hotkey_error = None
            self._notify("Горячие клавиши включены")
        except ScreenshotToolError as exc:
            if time.monotonic() < self.takeover_deadline:
                GLib.timeout_add(100, self._finish_takeover)
                return False
            try:
                self.xfce.restore()
            except ScreenshotToolError as restore_exc:
                self._report_error("Не удалось восстановить XFCE", str(restore_exc))
            self._report_error("Горячие клавиши не включены", str(exc))
        return False

    def restore_xfce_shortcuts(self) -> None:
        try:
            self.hotkeys.clear()
            conflicts = self.xfce.restore()
            self.hotkey_error = "Горячие клавиши отключены"
            if conflicts:
                self._notify(
                    "Новые пользовательские назначения сохранены; не затронуты: "
                    + ", ".join(conflicts)
                )
            else:
                self._notify("Исходные сочетания XFCE восстановлены")
        except ScreenshotToolError as exc:
            self._report_error("Не удалось восстановить XFCE", str(exc))

    def _notify(
        self, message: str, actions: tuple[tuple[str, str, Callable[[], None]], ...] = ()
    ):
        """Show a notification; returns it, because libnotify drops action handlers
        unless the object stays alive."""
        try:
            notification = Notify.Notification.new("Screenshot Tool", message, "camera-photo")
        except Exception:
            print(message, file=sys.stderr)
            return None
        for action_id, label, callback in actions:
            try:
                notification.add_action(action_id, label, notification_handler(callback), None)
            except Exception:
                # Not every notification daemon implements actions; the plain
                # message is still worth showing.
                continue
        try:
            notification.show()
        except Exception:
            print(message, file=sys.stderr)
            return None
        if actions:
            self._live_notifications.append(notification)
            del self._live_notifications[:-8]
        return notification

    def _report_error(self, title: str, message: str) -> None:
        if self.main_window and self.main_window.get_visible():
            show_error(self.main_window, title, message)
        else:
            self._notify(f"{title}: {message}")

    def quit_cleanly(self) -> None:
        self._cleanup_runtime()
        self.quit()

    def _cleanup_runtime(self) -> None:
        if self.hotkeys:
            self.hotkeys.clear()
        if self.hotkey_backend:
            self.hotkey_backend.close()
            self.hotkey_backend = None
        if self.status_icon:
            self.status_icon.set_visible(False)
            self.status_icon = None
        if self.notify_initialized:
            Notify.uninit()
            self.notify_initialized = False
        if self.held:
            self.release()
            self.held = False

    def do_shutdown(self) -> None:
        self._cleanup_runtime()
        Gtk.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        print("Screenshot Tool: Wayland не поддерживается; войдите в XFCE/X11", file=sys.stderr)
        return 1
    if not os.environ.get("DISPLAY"):
        print("Screenshot Tool: переменная DISPLAY не задана; нужен сеанс XFCE/X11", file=sys.stderr)
        return 1
    display = os.environ["DISPLAY"]
    if not x11_display_reachable(display):
        # The socket probe is only advisory, so a negative answer is confirmed with
        # GDK before refusing to start. A working display pays microseconds here
        # instead of the 5-15 ms a full Gdk.Display.open() costs on every launch.
        probe = Gdk.Display.open(display)
        if probe is None:
            print(
                f"Screenshot Tool: дисплей {display} недоступен; проверьте XAUTHORITY",
                file=sys.stderr,
            )
            return 1
        probe.close()
    application = ScreenshotApplication()
    try:
        return application.run(argv or sys.argv)
    except ScreenshotToolError as exc:
        print(f"Screenshot Tool: {exc}", file=sys.stderr)
        return 1
