import unittest
from unittest import mock

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from screenshot_tool.config import Settings
from screenshot_tool.errors import HotkeyError
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS
from screenshot_tool.ui import SettingsDialog


class FakeEntry:
    def __init__(self, text=""):
        self.text = text

    def get_text(self):
        return self.text


class FakeCombo:
    def get_active_id(self):
        return "file"


class FakeCheck:
    def get_active(self):
        return False


class FakeSpin:
    def __init__(self, value=0):
        self.value = value

    def get_value(self):
        return self.value


class FakeDialog:
    """Only the widget state that SettingsDialog._on_response reads."""

    settings = Settings()
    editor_entry = FakeEntry("")
    hotkey_entries = {
        action: FakeEntry(shortcut) for action, shortcut in DEFAULT_HOTKEYS.items()
    }
    destination_combo = FakeCombo()
    directory_entry = FakeEntry("/home/user/Pictures/Screenshots")
    ask_filename = FakeCheck()
    delay_spin = FakeSpin()

    def __init__(self, save_callback):
        self._saving = False
        self.save_callback = save_callback
        self.destroyed = 0

    def destroy(self):
        self.destroyed += 1


class SettingsDialogResponseTests(unittest.TestCase):
    def test_successful_save_destroys_the_dialog(self):
        saved = []
        dialog = FakeDialog(lambda candidate, _parent: saved.append(candidate))

        SettingsDialog._on_response(dialog, None, Gtk.ResponseType.OK)

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].hotkeys, DEFAULT_HOTKEYS)
        self.assertEqual(saved[0].capture_delay_seconds, 0)
        self.assertEqual(dialog.destroyed, 1)

    def test_capture_delay_from_the_spin_button_is_saved(self):
        saved = []
        dialog = FakeDialog(lambda candidate, _parent: saved.append(candidate))
        dialog.delay_spin = FakeSpin(5)

        SettingsDialog._on_response(dialog, None, Gtk.ResponseType.OK)

        self.assertEqual(saved[0].capture_delay_seconds, 5)

    def test_cancel_saves_nothing(self):
        saved = []
        dialog = FakeDialog(lambda candidate, _parent: saved.append(candidate))

        SettingsDialog._on_response(dialog, None, Gtk.ResponseType.CANCEL)

        self.assertEqual(saved, [])
        self.assertEqual(dialog.destroyed, 1)

    def test_failed_save_keeps_dialog_open_and_allows_a_retry(self):
        attempts = []

        def failing(_candidate, _parent):
            attempts.append(_candidate)
            raise HotkeyError("клавиши заняты")

        dialog = FakeDialog(failing)
        with mock.patch("screenshot_tool.ui.show_error") as show_error:
            SettingsDialog._on_response(dialog, None, Gtk.ResponseType.OK)

        self.assertEqual(len(attempts), 1)
        self.assertEqual(dialog.destroyed, 0)
        self.assertFalse(dialog._saving)
        show_error.assert_called_once()

        dialog.save_callback = lambda candidate, _parent: attempts.append(candidate)
        SettingsDialog._on_response(dialog, None, Gtk.ResponseType.OK)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(dialog.destroyed, 1)

    def test_second_response_arriving_during_a_save_is_ignored(self):
        saved = []
        dialog = FakeDialog(lambda candidate, _parent: saved.append(candidate))
        dialog._saving = True

        SettingsDialog._on_response(dialog, None, Gtk.ResponseType.OK)

        self.assertEqual(saved, [])
        self.assertEqual(dialog.destroyed, 0)


if __name__ == "__main__":
    unittest.main()
