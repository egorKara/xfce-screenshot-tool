import subprocess
import tempfile
import unittest
from pathlib import Path

from screenshot_tool.shortcuts import DEFAULT_HOTKEYS
from screenshot_tool.xfce import XfceShortcutManager, property_path


class FakeXfconf:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def __call__(self, argv):
        path = argv[argv.index("-p") + 1]
        if "-r" in argv:
            if path not in self.values:
                return subprocess.CompletedProcess(argv, 1, "", "does not exist")
            del self.values[path]
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "-s" in argv:
            self.values[path] = argv[argv.index("-s") + 1]
            return subprocess.CompletedProcess(argv, 0, "", "")
        if path in self.values:
            return subprocess.CompletedProcess(argv, 0, self.values[path] + "\n", "")
        return subprocess.CompletedProcess(argv, 1, "", "Property does not exist")


class XfceShortcutTests(unittest.TestCase):
    def make_manager(self, fake, directory):
        return XfceShortcutManager(Path(directory) / "backup.json", fake)

    def test_takeover_and_restore_exact_values(self):
        menu_path = property_path("Print")
        fake = FakeXfconf({menu_path: "old-command"})
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            manager.takeover(DEFAULT_HOTKEYS)
            self.assertNotIn(menu_path, fake.values)
            self.assertEqual(manager.restore(), [])
            self.assertEqual(fake.values[menu_path], "old-command")
            self.assertFalse(manager.has_active_takeover())

    def test_user_change_after_takeover_is_preserved(self):
        menu_path = property_path("Print")
        fake = FakeXfconf({menu_path: "old-command"})
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            manager.takeover(DEFAULT_HOTKEYS)
            fake.values[menu_path] = "new-user-command"
            conflicts = manager.restore()
            self.assertEqual(conflicts, [menu_path])
            self.assertEqual(fake.values[menu_path], "new-user-command")

    def test_second_cycle_uses_fresh_backup(self):
        menu_path = property_path("Print")
        fake = FakeXfconf({menu_path: "first-command"})
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            manager.takeover(DEFAULT_HOTKEYS)
            manager.restore()
            fake.values[menu_path] = "second-command"
            manager.takeover(DEFAULT_HOTKEYS)
            manager.restore()
            self.assertEqual(fake.values[menu_path], "second-command")

    def test_declining_is_read_only(self):
        menu_path = property_path("Print")
        fake = FakeXfconf({menu_path: "old-command"})
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            conflicts = manager.detect_conflicts(DEFAULT_HOTKEYS)
            self.assertIn(menu_path, conflicts)
            self.assertEqual(fake.values[menu_path], "old-command")


if __name__ == "__main__":
    unittest.main()
