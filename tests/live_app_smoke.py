#!/usr/bin/env python3
"""End-to-end smoke for the production Gtk.Application path on live XFCE/X11."""

from __future__ import annotations

import os
import stat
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
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib

import screenshot_tool.app as app_module
from screenshot_tool.config import ConfigStore, Settings
from screenshot_tool.destinations import EditorExporter
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS
from screenshot_tool.xfce import XfceShortcutManager, property_path
from tests.live_hotkey_smoke import XTestSender


class FlakyX11HotkeyBackend(app_module.X11HotkeyBackend):
    """Force the production post-XFCE retry path before real XGrabKey calls."""

    failures_left = 2

    def bind(self, keystring, handler, user_data):
        if type(self).failures_left:
            type(self).failures_left -= 1
            return False
        return super().bind(keystring, handler, user_data)


def main() -> int:
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        raise RuntimeError("DBUS_SESSION_BUS_ADDRESS is required")

    manager = XfceShortcutManager()
    paths = [property_path(shortcut) for shortcut in DEFAULT_HOTKEYS.values()]
    before = {path: manager.get(path) for path in paths}
    if manager.has_active_takeover():
        raise RuntimeError("Refusing to disturb an already active takeover cycle")

    with tempfile.TemporaryDirectory(prefix="screenshot-tool-app-") as temp_name:
        temp = Path(temp_name)
        output = temp / "output"
        config_path = temp / "settings.json"
        expected = Settings(
            default_destination="file",
            menu_mode="active",
            menu_destination="clipboard",
            save_directory=str(output),
            ask_filename=False,
        ).validate()
        store = ConfigStore(config_path)
        store.save(expected)

        app_module.X11HotkeyBackend = FlakyX11HotkeyBackend
        application = app_module.ScreenshotApplication()
        application.config_store = store
        application.editor = EditorExporter(temp / "editor")
        application._confirm_takeover = lambda _conflicts, _parent: True
        notices: list[str] = []
        errors: list[str] = []
        application._notify = lambda message, actions=(): notices.append(message)
        application._report_error = lambda title, message: errors.append(f"{title}: {message}")

        sender = XTestSender()
        phase = 0
        baseline_files: set[Path] = set()
        remote: subprocess.Popen[str] | None = None
        captured_path: Path | None = None
        started = time.monotonic()

        def fail(message: str) -> None:
            errors.append(message)
            application.quit_cleanly()

        def tick() -> bool:
            nonlocal phase, baseline_files, remote, captured_path
            try:
                if time.monotonic() - started > 15:
                    fail(f"live application timeout in phase {phase}")
                    return False

                if phase == 0:
                    if not application.hotkeys or application.hotkeys.current != expected.hotkeys:
                        return True
                    if FlakyX11HotkeyBackend.failures_left != 0:
                        return True
                    if not application.main_window.get_visible():
                        return True
                    assert application.main_window.selected_mode() == "active"
                    assert application.main_window.selected_destination() == "clipboard"
                    application.main_window.mode_buttons["region"].set_active(True)
                    application.main_window.destination_buttons["file"].set_active(True)
                    persisted = store.load()
                    assert persisted.menu_mode == "region"
                    assert persisted.menu_destination == "file"
                    assert persisted.default_destination == "file"
                    application.main_window.hide()
                    sender.send(Gdk.KEY_Print)
                    phase = 1
                    return True

                if phase == 1:
                    if not application.main_window.get_visible():
                        return True
                    assert application.main_window.selected_mode() == "region"
                    assert application.main_window.selected_destination() == "file"
                    application.main_window.hide()
                    baseline_files = set(output.glob("*.png")) if output.exists() else set()
                    sender.send(Gdk.KEY_Print, (Gdk.KEY_Control_L,))
                    phase = 2
                    return True

                if phase == 2:
                    created = set(output.glob("*.png")) - baseline_files if output.exists() else set()
                    if not created:
                        return True
                    assert len(created) == 1, created
                    captured_path = created.pop()
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(captured_path))
                    root = Gdk.get_default_root_window()
                    assert root is not None
                    assert (pixbuf.get_width(), pixbuf.get_height()) == (
                        root.get_width(),
                        root.get_height(),
                    )
                    assert stat.S_IMODE(captured_path.stat().st_mode) == 0o600
                    persisted = store.load()
                    assert persisted.default_destination == "file"
                    assert persisted.menu_mode == "region"
                    assert persisted.menu_destination == "file"
                    assert persisted.save_directory == str(output)
                    remote = subprocess.Popen(
                        [sys.executable, "-m", "screenshot_tool", "--daemon"],
                        cwd=PROJECT_ROOT,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        env=os.environ.copy(),
                    )
                    phase = 3
                    return True

                if phase == 3:
                    assert remote is not None
                    status = remote.poll()
                    if status is None:
                        return True
                    stdout, stderr = remote.communicate()
                    assert status == 0, (status, stdout, stderr)
                    application.quit_cleanly()
                    phase = 4
                    return False
            except Exception as exc:
                fail(f"phase {phase}: {type(exc).__name__}: {exc}")
                return False
            return True

        GLib.timeout_add(50, tick)
        try:
            status_code = application.run(["screenshot-tool", "--menu"])
        finally:
            if remote is not None and remote.poll() is None:
                remote.terminate()
                remote.wait(timeout=3)
            conflicts = manager.restore()

        after = {path: manager.get(path) for path in paths}
        assert not conflicts, conflicts
        assert after == before, (before, after)
        assert status_code == 0, status_code
        assert phase == 4, (phase, errors)
        assert not errors, errors
        assert captured_path is not None
        assert any("Горячие клавиши включены" in notice for notice in notices), notices

        restart_errors: list[str] = []
        restart_verified = False
        restart_started = time.monotonic()
        restarted = app_module.ScreenshotApplication()
        restarted.config_store = store
        restarted.editor = EditorExporter(temp / "editor-restarted")
        restarted._confirm_takeover = lambda _conflicts, _parent: False
        restarted._notify = lambda _message, actions=(): None
        restarted._report_error = (
            lambda title, message: restart_errors.append(f"{title}: {message}")
        )

        def verify_restart() -> bool:
            nonlocal restart_verified
            try:
                if time.monotonic() - restart_started > 5:
                    raise TimeoutError("restart menu did not appear")
                if not restarted.main_window or not restarted.main_window.get_visible():
                    return True
                assert restarted.main_window.selected_mode() == "region"
                assert restarted.main_window.selected_destination() == "file"
                restart_verified = True
                restarted.quit_cleanly()
                return False
            except Exception as exc:
                restart_errors.append(f"{type(exc).__name__}: {exc}")
                restarted.quit_cleanly()
                return False

        GLib.timeout_add(50, verify_restart)
        restart_status = restarted.run(["screenshot-tool", "--menu"])
        assert restart_status == 0, restart_status
        assert restart_verified, restart_errors
        assert not restart_errors, restart_errors
        print(
            "LIVE_APP_OK",
            "print_menu=1",
            "persisted_full_file=1",
            "menu_selection_persisted=1",
            "restart_selection=1",
            "takeover_retries=2",
            "second_instance=remote",
            "xfce_restore=exact",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
