import unittest

from screenshot_tool.errors import CaptureError
from screenshot_tool.x11 import X11Context


class EmptyScreen:
    def get_active_window(self):
        return None


class X11LogicTests(unittest.TestCase):
    def test_missing_active_window_is_an_error(self):
        context = object.__new__(X11Context)
        context.screen = EmptyScreen()
        with self.assertRaisesRegex(CaptureError, "не сообщил активное окно"):
            context.active_window_id()


if __name__ == "__main__":
    unittest.main()
