import threading
import unittest

from screenshot_tool.background import run_in_background


class FakeIdle:
    """Records idle callbacks; ``run()`` plays the part of the main loop."""

    def __init__(self):
        self.scheduled = []

    def __call__(self, function, *args):
        self.scheduled.append((function, args))
        return len(self.scheduled)

    def run(self):
        for function, args in self.scheduled:
            function(*args)
        self.scheduled.clear()


class BackgroundTests(unittest.TestCase):
    def test_result_is_delivered_through_the_main_loop(self):
        idle = FakeIdle()
        received: list[tuple[object, object]] = []

        thread = run_in_background(
            lambda: 42, lambda result, error: received.append((result, error)), idle_add=idle
        )
        thread.join(timeout=5)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(idle.scheduled), 1)
        idle.run()
        self.assertEqual(received, [(42, None)])

    def test_failures_are_delivered_instead_of_escaping_the_thread(self):
        idle = FakeIdle()
        received = []

        def boom():
            raise ValueError("nope")

        thread = run_in_background(
            boom, lambda result, error: received.append((result, error)), idle_add=idle
        )
        thread.join(timeout=5)
        idle.run()

        self.assertEqual(len(received), 1)
        result, error = received[0]
        self.assertIsNone(result)
        self.assertIsInstance(error, ValueError)

    def test_work_runs_off_the_calling_thread(self):
        idle = FakeIdle()
        seen = []

        thread = run_in_background(
            lambda: seen.append(threading.current_thread()),
            lambda _result, _error: None,
            idle_add=idle,
        )
        thread.join(timeout=5)

        self.assertEqual(len(seen), 1)
        self.assertIsNot(seen[0], threading.main_thread())
        self.assertTrue(thread.daemon)
        idle.run()

    def test_idle_callback_is_one_shot(self):
        idle = FakeIdle()
        thread = run_in_background(lambda: None, lambda _r, _e: None, idle_add=idle)
        thread.join(timeout=5)

        function, args = idle.scheduled[0]
        self.assertFalse(function(*args))


if __name__ == "__main__":
    unittest.main()
