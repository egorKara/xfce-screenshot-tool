import unittest

from screenshot_tool.errors import HotkeyError
from screenshot_tool.hotkeys import HotkeyManager
from screenshot_tool.shortcuts import DEFAULT_HOTKEYS


class FakeKeybinder:
    def __init__(self):
        self.bound = {}
        self.occupied = set()
        self.raise_on_bind_number = None
        self.bind_calls = 0

    def bind(self, keystring, handler, user_data):
        self.bind_calls += 1
        if self.raise_on_bind_number == self.bind_calls:
            raise RuntimeError("injected bind failure")
        if keystring in self.occupied or keystring in self.bound:
            return False
        self.bound[keystring] = (handler, user_data)
        return True

    def unbind(self, keystring):
        self.bound.pop(keystring, None)


class HotkeyManagerTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeKeybinder()
        self.actions = []
        self.manager = HotkeyManager(self.actions.append, self.backend)

    def test_bind_and_dispatch(self):
        self.manager.apply(DEFAULT_HOTKEYS)
        handler, action = self.backend.bound["<Alt>Print"]
        handler("<Alt>Print", action)
        self.assertEqual(self.actions, ["active"])

    def test_conflict_rolls_back_entire_old_set(self):
        old = self.manager.apply(DEFAULT_HOTKEYS)
        requested = dict(DEFAULT_HOTKEYS)
        requested["active"] = "F12"
        self.backend.occupied.add("F12")
        with self.assertRaises(HotkeyError):
            self.manager.apply(requested)
        self.assertEqual(self.manager.current, old)
        self.assertEqual(set(self.backend.bound), set(old.values()))

    def test_invalid_set_does_not_touch_old_grabs(self):
        old = self.manager.apply(DEFAULT_HOTKEYS)
        requested = dict(DEFAULT_HOTKEYS)
        requested["region"] = "Print"
        with self.assertRaises(HotkeyError):
            self.manager.apply(requested)
        self.assertEqual(self.manager.current, old)
        self.assertEqual(set(self.backend.bound), set(old.values()))

    def test_exception_mid_bind_rolls_back_entire_old_set(self):
        old = self.manager.apply(DEFAULT_HOTKEYS)
        requested = dict(DEFAULT_HOTKEYS)
        requested["active"] = "F19"
        self.backend.bind_calls = 0
        self.backend.raise_on_bind_number = 3
        with self.assertRaises(HotkeyError):
            self.manager.apply(requested)
        self.assertEqual(self.manager.current, old)
        self.assertEqual(set(self.backend.bound), set(old.values()))


if __name__ == "__main__":
    unittest.main()
