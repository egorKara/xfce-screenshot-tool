import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from screenshot_tool.config import ConfigStore, Settings
from screenshot_tool.errors import ConfigError
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS


class ConfigStoreTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "nested" / "settings.json"
        self.store = ConfigStore(self.path)
        self.settings = Settings().validate()

    def test_save_creates_a_private_file_with_canonical_json(self):
        self.store.save(self.settings)

        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.path.parent).st_mode & 0o777, 0o700)
        self.assertEqual(self.path.read_bytes(), ConfigStore.serialize(self.settings))
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            json.loads(ConfigStore.serialize(self.settings).decode("utf-8")),
        )

    def test_round_trip_through_load(self):
        self.store.save(self.settings)
        self.assertEqual(ConfigStore(self.path).load(), self.settings)

    def test_rewriting_identical_settings_does_not_touch_the_file(self):
        self.store.save(self.settings)
        before = os.stat(self.path)

        self.store.save(replace(self.settings))

        after = os.stat(self.path)
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))

    def test_changed_settings_are_rewritten(self):
        self.store.save(self.settings)
        changed = replace(self.settings, menu_destination="clipboard")
        if changed == self.settings:  # pragma: no cover - guard against future defaults
            changed = replace(self.settings, ask_filename=not self.settings.ask_filename)
        self.store.save(changed)
        self.assertEqual(ConfigStore(self.path).load(), changed)

    def test_identical_settings_are_rewritten_after_an_external_change(self):
        self.store.save(self.settings)
        self.path.write_text("{}\n", encoding="utf-8")

        self.store.save(replace(self.settings))

        self.assertEqual(ConfigStore(self.path).load(), self.settings)

    def test_serialize_is_stable_and_sorted(self):
        first = ConfigStore.serialize(self.settings)
        second = ConfigStore.serialize(replace(self.settings))
        self.assertEqual(first, second)
        self.assertTrue(first.endswith(b"\n"))
        keys = list(json.loads(first.decode("utf-8")))
        self.assertEqual(keys, sorted(keys))


class NewFieldTests(unittest.TestCase):
    def test_defaults_keep_the_old_behaviour(self):
        settings = Settings().validate()
        self.assertEqual(settings.capture_delay_seconds, 0)
        self.assertIsNone(settings.last_region)

    def test_settings_written_by_an_older_version_still_load(self):
        raw = {
            "version": 1,
            "hotkeys": dict(DEFAULT_HOTKEYS),
            "default_destination": "file",
            "menu_mode": "full",
            "menu_destination": "file",
            "save_directory": "/home/user/Pictures/Screenshots",
            "ask_filename": False,
            "editor_argv": [],
            "editor_temp_max_age_days": 7,
        }
        settings = Settings.from_mapping(raw)
        self.assertEqual(settings.capture_delay_seconds, 0)
        self.assertIsNone(settings.last_region)

    def test_delay_is_bounded_and_typed(self):
        for delay in (-1, 31, 1.5, True, "3"):
            with self.subTest(delay=delay):
                with self.assertRaisesRegex(ConfigError, "Задержка"):
                    Settings(capture_delay_seconds=delay).validate()

    def test_last_region_must_be_four_positive_integers(self):
        for region in ([1, 2, 3], [1, 2, 3, 4, 5], [1, 2, 0, 4], [1, 2, 3, -4],
                       ["1", 2, 3, 4], "1234", 12):
            with self.subTest(region=region):
                with self.assertRaisesRegex(ConfigError, "область"):
                    Settings(last_region=region).validate()

    def test_valid_delay_and_region_survive_a_round_trip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "settings.json"
            settings = Settings(capture_delay_seconds=5, last_region=[10, 20, 30, 40]).validate()
            ConfigStore(path).save(settings)
            self.assertEqual(ConfigStore(path).load(), settings)


if __name__ == "__main__":
    unittest.main()
