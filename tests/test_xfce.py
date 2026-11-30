import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from screenshot_tool.errors import XfceIntegrationError
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS
from screenshot_tool.xfce import (
    XfceShortcutManager,
    parse_property_list,
    property_path,
)


class FakeXfconf:
    """Minimal xfconf-query stand-in for the two commands the manager may issue."""

    def __init__(self, values=None):
        self.values = dict(values or {})
        self.calls = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if "-l" in argv:
            width = max((len(path) for path in self.values), default=0) + 2
            output = "".join(
                f"{path.ljust(width)}{value}\n" for path, value in sorted(self.values.items())
            )
            if not output:
                output = 'Channel "xfce4-keyboard-shortcuts" contains no properties.\n'
            return subprocess.CompletedProcess(argv, 0, output, "")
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


class ParsePropertyListTests(unittest.TestCase):
    def test_padded_output_and_values_with_spaces(self):
        output = (
            "/commands/custom/Print                 xfce4-screenshooter -f\n"
            "/commands/custom/<Alt>Print            xfce4-screenshooter -w\n"
            "/commands/custom/empty                 \n"
            "/xfwm4/custom/<Alt>F4                  close_window_key\n"
            'Channel "xfce4-keyboard-shortcuts" contains no properties.\n'
        )
        self.assertEqual(
            parse_property_list(output),
            {
                "/commands/custom/Print": "xfce4-screenshooter -f",
                "/commands/custom/<Alt>Print": "xfce4-screenshooter -w",
                "/commands/custom/empty": "",
            },
        )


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

    def test_detect_conflicts_reads_channel_once(self):
        fake = FakeXfconf(
            {
                property_path("Print"): "a",
                property_path("<Alt>Print"): "b",
                property_path("<Shift>Print"): "c",
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            conflicts = manager.detect_conflicts(DEFAULT_HOTKEYS)
        self.assertEqual(len(conflicts), 3)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("-l", fake.calls[0])

    def test_takeover_stays_within_a_fixed_number_of_calls(self):
        fake = FakeXfconf(
            {
                property_path("Print"): "a",
                property_path("<Alt>Print"): "b",
                property_path("<Shift>Print"): "c",
            }
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            manager.takeover(DEFAULT_HOTKEYS)
        # one listing + three resets + one verification listing
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(fake.values, {})

    def test_restore_does_not_read_before_writing(self):
        menu_path = property_path("Print")
        fake = FakeXfconf({menu_path: "old-command"})
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = self.make_manager(fake, temp_dir)
            manager.takeover(DEFAULT_HOTKEYS)
            fake.calls.clear()
            manager.restore()
        self.assertEqual(len(fake.calls), 2)  # one listing + one write
        self.assertIn("-s", fake.calls[1])
        self.assertNotIn("-r", fake.calls[1])

    def test_missing_xfconf_query_is_a_user_facing_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = XfceShortcutManager(Path(temp_dir) / "backup.json")
            with mock.patch(
                "screenshot_tool.xfce.subprocess.run",
                side_effect=FileNotFoundError("xfconf-query"),
            ):
                with self.assertRaisesRegex(XfceIntegrationError, "xfconf-query"):
                    manager.detect_conflicts(DEFAULT_HOTKEYS)


if __name__ == "__main__":
    unittest.main()
