import unittest

from screenshot_tool.app import ScreenshotApplication


class FakeCommandLine:
    def __init__(self, argv):
        self._argv = argv
        self.errors = []

    def get_arguments(self):
        return list(self._argv)

    def printerr_literal(self, text):
        self.errors.append(text)


class FakeApp:
    """Only the state that do_command_line touches."""

    def __init__(self, startup_error=None):
        self.startup_error = startup_error
        self.actions = []

    def _dispatch_command(self, action):
        self.actions.append(action)
        return False


def run_cli(argv, startup_error=None):
    app = FakeApp(startup_error)
    command_line = FakeCommandLine(argv)
    code = ScreenshotApplication.do_command_line(app, command_line)
    return app, command_line, code


class CommandLineTests(unittest.TestCase):
    def test_no_arguments_open_the_menu(self):
        app, _command_line, code = run_cli(["screenshot-tool"])
        self.assertEqual(code, 0)
        self.assertEqual(app.actions, ["menu"])

    def test_explicit_menu_flag(self):
        app, _command_line, code = run_cli(["screenshot-tool", "--menu"])
        self.assertEqual(code, 0)
        self.assertEqual(app.actions, ["menu"])

    def test_simple_flags(self):
        for flag, expected in (
            ("--daemon", "daemon"),
            ("--settings", "settings"),
            ("--restore-shortcuts", "restore"),
            ("--quit", "quit"),
        ):
            with self.subTest(flag=flag):
                app, _command_line, code = run_cli(["screenshot-tool", flag])
                self.assertEqual(code, 0)
                self.assertEqual(app.actions, [expected])

    def test_action_flag_accepts_known_modes(self):
        for mode in ("menu", "active", "region", "full", "region-last"):
            with self.subTest(mode=mode):
                app, _command_line, code = run_cli(["screenshot-tool", "--action", mode])
                self.assertEqual(code, 0)
                self.assertEqual(app.actions, [mode])

    def test_action_flag_rejects_unknown_mode(self):
        app, command_line, code = run_cli(["screenshot-tool", "--action", "window"])
        self.assertEqual(code, 2)
        self.assertEqual(app.actions, [])
        self.assertIn("region-last", command_line.errors[0])

    def test_action_flag_without_value_is_an_error(self):
        app, command_line, code = run_cli(["screenshot-tool", "--action"])
        self.assertEqual(code, 2)
        self.assertEqual(app.actions, [])
        self.assertTrue(command_line.errors)

    def test_unknown_arguments_are_reported(self):
        app, command_line, code = run_cli(["screenshot-tool", "--nope"])
        self.assertEqual(code, 2)
        self.assertEqual(app.actions, [])
        self.assertIn("--nope", command_line.errors[0])

    def test_startup_failure_is_reported_instead_of_running_the_action(self):
        app, command_line, code = run_cli(["screenshot-tool", "--menu"], "нет дисплея")
        self.assertEqual(code, 1)
        self.assertEqual(app.actions, [])
        self.assertIn("нет дисплея", command_line.errors[0])


if __name__ == "__main__":
    unittest.main()
