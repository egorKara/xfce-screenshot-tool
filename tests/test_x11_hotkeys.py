import unittest

from screenshot_tool.errors import HotkeyError
from screenshot_tool.x11_hotkeys import (
    LOCK_MASK,
    MOD1_MASK,
    MOD2_MASK,
    MOD4_MASK,
    MOD5_MASK,
    X11HotkeyBackend,
    lock_combinations,
)


class X11HotkeyHelpersTests(unittest.TestCase):
    def test_all_lock_combinations_are_generated(self):
        self.assertEqual(
            lock_combinations({LOCK_MASK, MOD2_MASK, MOD5_MASK}),
            (0, 2, 16, 18, 128, 130, 144, 146),
        )

    def test_duplicate_or_zero_masks_do_not_duplicate_variants(self):
        self.assertEqual(lock_combinations({0, LOCK_MASK, LOCK_MASK}), (0, LOCK_MASK))

    def test_raw_modifier_that_is_numlock_is_rejected(self):
        backend = object.__new__(X11HotkeyBackend)
        backend.lock_masks = {LOCK_MASK, MOD2_MASK}
        backend._keycode_for = lambda _keyval: 191
        backend._mask_for_keysym = lambda keyval, fallback=0: {
            0xFFE9: MOD1_MASK,
            0xFFEB: MOD4_MASK,
            0xFFE7: MOD1_MASK,
            0xFFED: MOD4_MASK,
        }.get(keyval, fallback)
        with self.assertRaisesRegex(HotkeyError, "lock-модификатором"):
            backend._parse("<Mod2>F13")


if __name__ == "__main__":
    unittest.main()
