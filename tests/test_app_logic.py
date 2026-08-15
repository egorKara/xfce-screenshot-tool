import unittest

from screenshot_tool.config import Settings
from screenshot_tool.app import ScreenshotApplication


class FakeContext:
    def __init__(self, active, own):
        self.active = active
        self.own = own

    def active_window_id(self):
        return self.active

    def own_window_ids(self):
        return set(self.own)


class AppLogicTests(unittest.TestCase):
    def test_own_active_window_does_not_reuse_stale_cached_xid(self):
        fake = type("FakeApp", (), {})()
        fake.context = FakeContext(active=42, own={42})
        fake.cached_active_xid = 7
        result = ScreenshotApplication.remember_active_window(fake)
        self.assertIsNone(result)
        self.assertIsNone(fake.cached_active_xid)

    def test_external_active_window_replaces_cache(self):
        fake = type("FakeApp", (), {})()
        fake.context = FakeContext(active=42, own=set())
        fake.cached_active_xid = 7
        self.assertEqual(ScreenshotApplication.remember_active_window(fake), 42)
        self.assertEqual(fake.cached_active_xid, 42)

    def test_menu_selection_is_persisted_without_changing_hotkey_destination(self):
        saved = []
        fake = type("FakeApp", (), {})()
        fake.settings = Settings(default_destination="file")
        fake.config_store = type("Store", (), {"save": lambda _self, value: saved.append(value)})()
        fake._report_error = lambda *_args: self.fail("unexpected config error")

        ScreenshotApplication.save_menu_selection(fake, "region", "clipboard")

        self.assertEqual(fake.settings.menu_mode, "region")
        self.assertEqual(fake.settings.menu_destination, "clipboard")
        self.assertEqual(fake.settings.default_destination, "file")
        self.assertEqual(saved, [fake.settings])


if __name__ == "__main__":
    unittest.main()
