import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

from screenshot_tool.app import ScreenshotApplication, notification_handler
from screenshot_tool.config import Settings
from screenshot_tool.destinations import DestinationResult
from screenshot_tool.errors import CaptureError, ConfigError, DestinationError
from screenshot_tool.geometry import Rect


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


class FailingEditor:
    def cleanup(self, _max_age_days):
        raise DestinationError("каталог кэша недоступен")


class EditorCacheCleanupTests(unittest.TestCase):
    def test_cleanup_runs_in_idle_and_never_aborts_startup(self):
        fake = type("FakeApp", (), {})()
        fake.settings = Settings()
        fake.editor = FailingEditor()

        stderr = StringIO()
        with redirect_stderr(stderr):
            keep_alive = ScreenshotApplication._cleanup_editor_cache(fake)

        self.assertFalse(keep_alive)  # GLib.idle_add must not repeat it
        self.assertIn("каталог кэша недоступен", stderr.getvalue())


class SavedCallbackTests(unittest.TestCase):
    def make_app(self, editor_argv=None):
        app = type("FakeApp", (), {})()
        app.settings = Settings(editor_argv=list(editor_argv or []))
        app.notifications = []
        app.errors = []
        app.actions = []
        app._notify = lambda message, actions=(): app._record(message, actions)
        app._record = lambda message, actions: app.actions.append((message, actions))
        app._report_error = lambda title, message: app.errors.append((title, message))
        app._open_folder = mock.Mock()
        app._open_in_editor = mock.Mock()
        return app

    def test_successful_save_offers_the_folder_as_a_button(self):
        app = self.make_app()
        ScreenshotApplication._on_saved(app, "/tmp/shot.png", None)

        self.assertEqual(app.errors, [])
        message, actions = app.actions[0]
        self.assertIn("/tmp/shot.png", message)
        self.assertEqual([label for _id, label, _cb in actions], ["Открыть папку"])
        self.assertEqual(actions[0][0], "open-folder")

    def test_saved_file_offers_the_editor_when_one_is_configured(self):
        app = self.make_app(editor_argv=["gimp", "{file}"])
        ScreenshotApplication._on_saved(app, "/tmp/shot.png", None)

        _message, actions = app.actions[0]
        self.assertEqual([label for _id, label, _cb in actions], ["Открыть папку", "В редактор"])

    def test_folder_button_opens_the_directory_of_the_saved_file(self):
        app = self.make_app()
        ScreenshotApplication._on_saved(app, "/tmp/shots/shot.png", None)
        _message, actions = app.actions[0]

        actions[0][2]()

        self.assertEqual(str(app._open_folder.call_args.args[0]), "/tmp/shots")

    def test_open_folder_uses_the_system_file_manager(self):
        fake_gio = mock.Mock()
        with mock.patch("screenshot_tool.app.Gio", fake_gio):
            ScreenshotApplication._open_folder(Path("/tmp/shots"))

        fake_gio.AppInfo.launch_default_for_uri.assert_called_once_with(
            "file:///tmp/shots", None
        )

    def test_open_folder_failure_only_warns(self):
        fake_gio = mock.Mock()
        fake_gio.AppInfo.launch_default_for_uri.side_effect = RuntimeError("нет файлового менеджера")
        stderr = StringIO()
        with mock.patch("screenshot_tool.app.Gio", fake_gio), redirect_stderr(stderr):
            ScreenshotApplication._open_folder(Path("/tmp/shots"))
        self.assertIn("нет файлового менеджера", stderr.getvalue())

    def test_editor_button_launches_the_configured_command(self):
        app = self.make_app(editor_argv=["gimp", "{file}"])
        ScreenshotApplication._on_saved(app, "/tmp/shot.png", None)
        _message, actions = app.actions[0]

        actions[1][2]()

        self.assertEqual(str(app._open_in_editor.call_args.args[0]), "/tmp/shot.png")

    def test_failed_save_is_reported_as_an_error(self):
        app = self.make_app()
        ScreenshotApplication._on_saved(app, None, DestinationError("нет места"))
        self.assertEqual(app.notifications, [])
        self.assertEqual(app.errors, [("Не удалось сохранить снимок", "нет места")])

    def test_failed_editor_export_is_reported_without_launching(self):
        app = self.make_app()
        app.editor = type("FakeEditor", (), {"launch_prepared": lambda *_a: self.fail("launched")})()
        ScreenshotApplication._on_editor_saved(app, ["gimp", "{file}"], None, DestinationError("нет места"))
        self.assertEqual(app.notifications, [])
        self.assertEqual(app.errors, [("Не удалось отправить снимок", "нет места")])


class DeliverTests(unittest.TestCase):
    def make_app(self, **overrides):
        app = type("FakeApp", (), {})()
        app.settings = Settings(**overrides)
        app.notifications = []
        app.errors = []
        app._notify = lambda message: app.notifications.append(message)
        app._report_error = lambda title, message: app.errors.append((title, message))
        app._on_saved = lambda path, error: None
        app._on_editor_saved = (
            lambda template, path, error: ScreenshotApplication._on_editor_saved(
                app, template, path, error
            )
        )
        return app

    def test_file_destination_hands_the_encode_to_a_worker(self):
        app = self.make_app()
        pixbuf = object()
        with mock.patch("screenshot_tool.app.save_pixbuf_in_background") as background:
            ScreenshotApplication._deliver(app, pixbuf, "file")

        background.assert_called_once()
        args = background.call_args.args
        self.assertIs(args[0], pixbuf)
        self.assertEqual(str(args[1]), app.settings.save_directory)
        self.assertIs(args[3], app._on_saved)
        self.assertEqual(app.notifications, [])

    def test_unknown_destination_is_an_error_not_a_crash(self):
        app = self.make_app()
        ScreenshotApplication._deliver(app, object(), "printer")
        self.assertEqual(app.errors, [("Не удалось отправить снимок", "Неизвестное назначение: printer")])

    def test_editor_destination_validates_before_any_encoding(self):
        app = self.make_app(editor_argv=["gimp", "{file}"])
        background = mock.Mock()

        class BrokenEditor:
            def validate_template(self, _template):
                raise DestinationError("Исполняемый файл редактора не найден: gimp")

        app.editor = BrokenEditor()
        with mock.patch("screenshot_tool.app.run_in_background", background):
            ScreenshotApplication._deliver(app, mock.Mock(), "editor")

        background.assert_not_called()
        self.assertEqual(app.notifications, [])
        self.assertEqual(
            app.errors,
            [("Не удалось отправить снимок", "Исполняемый файл редактора не найден: gimp")],
        )

    def test_editor_export_encodes_in_a_worker_and_launches_after_it(self):
        app = self.make_app(editor_argv=["gimp", "{file}"])
        calls = []

        class FakeEditor:
            def save_copy(self, pixbuf, max_age_days):
                calls.append(("save_copy", max_age_days))
                return "/tmp/editor-1.png"

            def launch_prepared(self, path, template):
                calls.append(("launch", path, list(template)))
                return DestinationResult("Снимок передан в редактор", path), None

        app.editor = FakeEditor()
        pending = {}

        def fake_run(work, on_done, **_kwargs):
            pending.update(work=work, on_done=on_done)

        with mock.patch("screenshot_tool.app.run_in_background", fake_run):
            ScreenshotApplication._export_to_editor(app, mock.Mock(), ["gimp", "{file}"])

        self.assertEqual(calls, [])
        self.assertEqual(pending["work"](), "/tmp/editor-1.png")
        self.assertEqual(calls, [("save_copy", app.settings.editor_temp_max_age_days)])

        pending["on_done"]("/tmp/editor-1.png", None)

        self.assertEqual(calls[-1], ("launch", "/tmp/editor-1.png", ["gimp", "{file}"]))
        self.assertEqual(app.notifications, ["Снимок передан в редактор"])


class DelayTests(unittest.TestCase):
    def make_app(self, delay):
        app = type("FakeApp", (), {})()
        app.settings = Settings(capture_delay_seconds=delay)
        app.notifications = []
        app.errors = []
        app.captured = []
        app._delayed_capture = mock.Mock(return_value=False)
        app.notices = []
        app._pending_capture = None
        app._delay_notice = None
        app._close_notice = ScreenshotApplication._close_notice
        app._schedule_capture = lambda delay, callback, *args: (
            ScreenshotApplication._schedule_capture(app, delay, callback, *args)
        )
        app._cancel_pending_capture = lambda: ScreenshotApplication._cancel_pending_capture(app)
        def notify(message, actions=()):
            notice = mock.Mock()
            app.notifications.append(message)
            app.notices.append((message, actions, notice))
            return notice

        app._notify = notify
        app._report_error = lambda title, message: app.errors.append((title, message))
        app._deliver = lambda pixbuf, destination: app.captured.append((pixbuf, destination))
        app.capturer = type("FakeCapturer", (), {"capture_full": lambda _self: "pixbuf"})()
        return app

    def test_nonzero_delay_defers_the_capture(self):
        app = self.make_app(delay=3)
        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._start_capture(app, "full", "file", None)

        self.assertEqual(app.captured, [])
        self.assertEqual(app.notifications, ["Снимок через 3 с"])
        args = glib.timeout_add.call_args_list[0].args
        self.assertEqual(args[0], 3000)
        self.assertIs(args[1], app._delayed_capture)
        self.assertEqual(args[2:], ("full", "file", None, True))
        self.assertEqual(app._pending_capture, glib.timeout_add.return_value)

    def test_zero_delay_captures_immediately(self):
        app = self.make_app(delay=0)
        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._start_capture(app, "full", "clipboard")

        glib.timeout_add.assert_not_called()
        self.assertEqual(app.captured, [("pixbuf", "clipboard")])

    def test_countdown_notice_is_cancellable_and_closed_before_the_shot(self):
        app = self.make_app(delay=3)
        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._start_capture(app, "full", "file", None)

        message, actions, notice = app.notices[0]
        self.assertEqual(message, "Снимок через 3 с")
        self.assertEqual([(action_id, label) for action_id, label, _cb in actions],
                         [("cancel-capture", "Отменить")])
        self.assertIs(actions[0][2], app._cancel_pending_capture)
        # The bubble has to disappear 400 ms before the frame is read, or a delayed
        # screenshot would photograph its own countdown.
        self.assertEqual(
            [call.args for call in glib.timeout_add.call_args_list],
            [
                (3000, app._delayed_capture, "full", "file", None, True),
                (2600, ScreenshotApplication._close_notice, notice),
            ],
        )

    def test_cancelling_closes_the_countdown_and_drops_the_capture(self):
        app = self.make_app(delay=3)
        notice = mock.Mock()
        app._pending_capture = 11
        app._delay_notice = notice

        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._cancel_pending_capture(app)

        glib.source_remove.assert_called_once_with(11)
        notice.close.assert_called_once()
        self.assertIsNone(app._pending_capture)
        self.assertIsNone(app._delay_notice)
        self.assertEqual(app.captured, [])

    def test_second_press_replaces_the_capture_that_has_not_fired_yet(self):
        app = self.make_app(delay=3)
        app._pending_capture = 7

        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._start_capture(app, "full", "file", None)

        glib.source_remove.assert_called_once_with(7)
        # One capture timer plus the timer that hides the countdown bubble.
        self.assertEqual(glib.timeout_add.call_count, 2)
        self.assertEqual(app.notifications, ["Снимок через 3 с"])

    def test_fired_capture_clears_the_pending_id(self):
        app = self.make_app(delay=0)
        app._pending_capture = 9
        app._start_capture = lambda mode, destination, active_xid=None, **kw: (
            ScreenshotApplication._start_capture(app, mode, destination, active_xid, **kw)
        )

        ScreenshotApplication._delayed_capture(app, "full", "file", None, True)

        self.assertIsNone(app._pending_capture)
        self.assertEqual(app.captured, [("pixbuf", "file")])

    def test_already_delayed_capture_is_not_deferred_again(self):
        app = self.make_app(delay=5)
        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication._start_capture(app, "full", "file", None, delay_applied=True)

        glib.timeout_add.assert_not_called()
        self.assertEqual(app.captured, [("pixbuf", "file")])


class LastRegionTests(unittest.TestCase):
    def make_app(self, region=None):
        app = type("FakeApp", (), {})()
        app.settings = Settings(last_region=region)
        app.notifications = []
        app.errors = []
        app.delivered = []
        app.started = []
        app.hidden = 0
        app.config_store = mock.Mock()
        app._notify = lambda message, actions=(): app.notifications.append(message)
        app._report_error = lambda title, message: app.errors.append((title, message))
        app._deliver = lambda pixbuf, destination: app.delivered.append((pixbuf, destination))
        app._start_capture = lambda mode, destination, active_xid=None, **_kw: app.started.append(
            (mode, destination)
        )
        app._remember_region = lambda selection: None
        app._pending_capture = None
        app._schedule_capture = lambda delay, callback, *args: (
            ScreenshotApplication._schedule_capture(app, delay, callback, *args)
        )
        app._cancel_pending_capture = lambda: ScreenshotApplication._cancel_pending_capture(app)
        app._delayed_last_region = (
            lambda: ScreenshotApplication._delayed_last_region(app)
        )

        def hide():
            app.hidden += 1

        app._hide_own_windows = hide
        return app

    def test_without_a_saved_region_the_user_is_asked_to_select_one(self):
        app = self.make_app()
        ScreenshotApplication.capture_last_region(app)
        self.assertEqual(app.notifications, ["Нет сохранённой области: выделите её мышью"])
        self.assertEqual(app.started, [("region", app.settings.default_destination)])

    def test_saved_region_repeats_without_the_mouse(self):
        app = self.make_app(region=[10, 20, 30, 40])
        app.capturer = mock.Mock()
        app.capturer.snapshot_root.return_value = ("snapshot", Rect(0, 0, 100, 100))
        app.capturer.crop_root_snapshot.return_value = "cropped"

        with mock.patch("screenshot_tool.app.GLib") as glib:
            ScreenshotApplication.capture_last_region(app)

        self.assertEqual(app.hidden, 1)
        glib.timeout_add.assert_called_once_with(120, mock.ANY)

        self.assertFalse(ScreenshotApplication._delayed_last_region(app))
        self.assertEqual(app.capturer.crop_root_snapshot.call_args.args[2], Rect(10, 20, 30, 40))
        self.assertEqual(app.delivered, [("cropped", app.settings.default_destination)])

    def test_vanished_region_falls_back_to_an_interactive_selection(self):
        app = self.make_app(region=[10, 20, 30, 40])
        app.capturer = mock.Mock()
        app.capturer.snapshot_root.return_value = ("snapshot", Rect(0, 0, 100, 100))
        app.capturer.crop_root_snapshot.side_effect = CaptureError("вне экрана")

        ScreenshotApplication._delayed_last_region(app)

        self.assertEqual(len(app.notifications), 1)
        self.assertIn("выделите её заново", app.notifications[0])
        self.assertEqual(app.started, [("region", app.settings.default_destination)])
        self.assertEqual(app.delivered, [])


class RememberRegionTests(unittest.TestCase):
    def make_app(self):
        app = type("FakeApp", (), {})()
        app.settings = Settings()
        app.errors = []
        app.config_store = mock.Mock()
        return app

    def test_selection_is_persisted_and_becomes_the_current_settings(self):
        app = self.make_app()
        ScreenshotApplication._remember_region(app, Rect(1, 2, 3, 4))
        app.config_store.save.assert_called_once()
        self.assertEqual(app.settings.last_region, [1, 2, 3, 4])

    def test_unchanged_selection_is_not_written_again(self):
        app = self.make_app()
        app.settings = Settings(last_region=[1, 2, 3, 4])
        ScreenshotApplication._remember_region(app, Rect(1, 2, 3, 4))
        app.config_store.save.assert_not_called()

    def test_write_failure_is_reported_but_never_breaks_the_capture(self):
        app = self.make_app()
        app.config_store.save.side_effect = ConfigError("нет места")
        stderr = StringIO()
        with redirect_stderr(stderr):
            ScreenshotApplication._remember_region(app, Rect(5, 6, 7, 8))
        self.assertIn("нет места", stderr.getvalue())
        self.assertIsNone(app.settings.last_region)


class NotificationActionTests(unittest.TestCase):
    def test_handler_adapts_a_plain_callback_to_libnotify(self):
        called = []
        handler = notification_handler(lambda: called.append(True))
        handler(object(), "open-folder", None)
        self.assertEqual(called, [True])

    def test_actions_are_registered_and_the_notification_is_kept_alive(self):
        app = type("FakeApp", (), {})()
        app._live_notifications = []
        called = []
        fake_notify = mock.Mock()
        notification = fake_notify.Notification.new.return_value

        with mock.patch("screenshot_tool.app.Notify", fake_notify):
            ScreenshotApplication._notify(
                app, "готово", (("open-folder", "Открыть папку", lambda: called.append(1)),)
            )

        fake_notify.Notification.new.assert_called_once_with(
            "Screenshot Tool", "готово", "camera-photo"
        )
        action_id, label, handler, user_data = notification.add_action.call_args.args
        self.assertEqual((action_id, label, user_data), ("open-folder", "Открыть папку", None))
        notification.show.assert_called_once()
        self.assertEqual(app._live_notifications, [notification])

        handler(notification, "open-folder", None)
        self.assertEqual(called, [1])

    def test_notification_without_actions_is_not_retained(self):
        app = type("FakeApp", (), {})()
        app._live_notifications = []
        fake_notify = mock.Mock()

        with mock.patch("screenshot_tool.app.Notify", fake_notify):
            ScreenshotApplication._notify(app, "готово")

        fake_notify.Notification.new.return_value.add_action.assert_not_called()
        self.assertEqual(app._live_notifications, [])

    def test_libnotify_failure_falls_back_to_stderr(self):
        app = type("FakeApp", (), {})()
        app._live_notifications = []
        fake_notify = mock.Mock()
        fake_notify.Notification.new.side_effect = RuntimeError("нет демона")
        stderr = StringIO()

        with mock.patch("screenshot_tool.app.Notify", fake_notify), redirect_stderr(stderr):
            ScreenshotApplication._notify(app, "снимок сохранён")

        self.assertIn("снимок сохранён", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
