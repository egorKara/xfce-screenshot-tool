import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from screenshot_tool.config import ConfigStore, Settings
from screenshot_tool.errors import ConfigError, HotkeyError
from screenshot_tool.shortcuts import (
    DEFAULT_HOTKEYS,
    normalize_bindings,
    normalize_shortcut,
    split_shortcut,
)


class ShortcutTests(unittest.TestCase):
    def test_defaults_are_distinct_without_a_display(self):
        self.assertEqual(normalize_bindings(DEFAULT_HOTKEYS), DEFAULT_HOTKEYS)

    def test_aliases_and_order_are_canonical(self):
        self.assertEqual(normalize_shortcut("<shift><ctrl>print"), "<Primary><Shift>Print")

    def test_duplicate_binding_is_rejected(self):
        duplicate = dict(DEFAULT_HOTKEYS)
        duplicate["active"] = "Print"
        with self.assertRaises(HotkeyError):
            normalize_bindings(duplicate)

    def test_split_shortcut_separates_modifiers_from_key(self):
        self.assertEqual(split_shortcut("<Primary><Shift>Print"), (["Primary", "Shift"], "Print"))
        self.assertEqual(split_shortcut("Print"), ([], "Print"))
        self.assertEqual(split_shortcut("  <Alt>F12  "), (["Alt"], "F12"))

    def test_unterminated_modifier_is_rejected(self):
        with self.assertRaisesRegex(HotkeyError, "Некорректное сочетание"):
            normalize_shortcut("<Alt Print")

    def test_invalid_modifier_is_rejected(self):
        with self.assertRaises(HotkeyError):
            normalize_shortcut("<Banana>Print")


class ConfigTests(unittest.TestCase):
    def test_round_trip_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "private" / "settings.json"
            store = ConfigStore(path)
            settings = Settings(
                default_destination="clipboard",
                menu_mode="region",
                menu_destination="editor",
                editor_argv=["gimp", "{file}"],
            )
            store.save(settings)
            self.assertEqual(store.load(), settings.validate())
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)

    def test_invalid_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "settings.json"
            path.write_text('{"default_destination":"nowhere"}', encoding="utf-8")
            before = path.read_bytes()
            with self.assertRaises(ConfigError):
                ConfigStore(path).load()
            self.assertEqual(path.read_bytes(), before)

    def test_editor_requires_file_placeholder(self):
        with self.assertRaises(ConfigError):
            Settings(editor_argv=["gimp"]).validate()

    def test_unknown_keys_are_rejected(self):
        with self.assertRaises(ConfigError):
            Settings.from_mapping({"version": 1, "surprise": True})

    def test_old_config_inherits_hotkey_destination_for_menu(self):
        settings = Settings.from_mapping(
            {"version": 1, "default_destination": "clipboard"}
        )
        self.assertEqual(settings.menu_destination, "clipboard")

    def test_invalid_menu_selection_is_rejected(self):
        with self.assertRaises(ConfigError):
            Settings(menu_mode="window").validate()
        with self.assertRaises(ConfigError):
            Settings(menu_destination="printer").validate()

    def test_save_io_error_is_actionable_config_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConfigStore(Path(temp_dir) / "settings.json")
            with mock.patch(
                "screenshot_tool.config.tempfile.mkstemp",
                side_effect=PermissionError("read only"),
            ):
                with self.assertRaisesRegex(ConfigError, "Не удалось подготовить"):
                    store.save(Settings())


if __name__ == "__main__":
    unittest.main()
