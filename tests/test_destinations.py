import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from screenshot_tool.destinations import (
    EditorExporter,
    render_editor_argv,
    save_pixbuf_atomic,
)
from screenshot_tool.errors import DestinationError


def solid_pixbuf(color=0xD12A34FF, width=5, height=4):
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    pixbuf.fill(color)
    return pixbuf


class FileDestinationTests(unittest.TestCase):
    def test_png_round_trip_private_mode_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            first = save_pixbuf_atomic(solid_pixbuf(), directory, "shot.png")
            second = save_pixbuf_atomic(solid_pixbuf(0x112233FF), directory, "shot.png")
            self.assertEqual(first.name, "shot.png")
            self.assertEqual(second.name, "shot-1.png")
            self.assertEqual(os.stat(first).st_mode & 0o777, 0o600)
            loaded = GdkPixbuf.Pixbuf.new_from_file(str(first))
            self.assertEqual((loaded.get_width(), loaded.get_height()), (5, 4))
            self.assertEqual(bytes(loaded.get_pixels())[:3], bytes((0xD1, 0x2A, 0x34)))
            self.assertFalse(any(path.name.startswith(".screenshot-") for path in directory.iterdir()))

    def test_existing_symlink_is_not_followed_or_replaced(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            victim = directory / "victim"
            victim.write_text("safe", encoding="utf-8")
            (directory / "shot.png").symlink_to(victim)
            result = save_pixbuf_atomic(solid_pixbuf(), directory, "shot.png")
            self.assertEqual(result.name, "shot-1.png")
            self.assertEqual(victim.read_text(encoding="utf-8"), "safe")
            self.assertTrue((directory / "shot.png").is_symlink())

    def test_unwritable_temp_creation_is_destination_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch(
                "screenshot_tool.destinations.tempfile.mkstemp",
                side_effect=PermissionError("read only"),
            ):
                with self.assertRaisesRegex(DestinationError, "временный PNG"):
                    save_pixbuf_atomic(solid_pixbuf(), Path(temp_dir), "shot.png")


class EditorDestinationTests(unittest.TestCase):
    def test_placeholder_is_literal_not_shell_expansion(self):
        path = Path("/tmp/a;touch SHOULD_NOT_EXIST.png")
        self.assertEqual(
            render_editor_argv(["editor", "--file={file}"], path),
            ["editor", f"--file={path}"],
        )

    def test_missing_placeholder_fails(self):
        with self.assertRaises(DestinationError):
            render_editor_argv(["editor"], Path("x.png"))

    def test_helper_receives_private_png_and_file_survives_exit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir) / "cache"
            received = Path(temp_dir) / "received.txt"
            exporter = EditorExporter(directory)
            helper_code = (
                "import pathlib,sys; "
                "pathlib.Path(sys.argv[2]).write_text(sys.argv[1], encoding='utf-8')"
            )
            result, process = exporter.launch(
                solid_pixbuf(),
                [sys.executable, "-c", helper_code, "{file}", str(received)],
            )
            self.assertEqual(process.wait(timeout=5), 0)
            self.assertEqual(Path(received.read_text(encoding="utf-8")), result.path)
            self.assertTrue(result.path.exists())
            self.assertEqual(os.stat(result.path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(directory).st_mode & 0o777, 0o700)

    def test_template_without_placeholder_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            exporter = EditorExporter(Path(temp_dir) / "cache")
            with self.assertRaisesRegex(DestinationError, r"\{file\}"):
                exporter.validate_template(["editor"])

    def test_missing_executable_is_rejected_before_any_file_is_written(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache = Path(temp_dir) / "cache"
            exporter = EditorExporter(cache)
            with self.assertRaisesRegex(DestinationError, "не найден"):
                exporter.validate_template(["/nonexistent/editor", "{file}"])
            self.assertFalse(cache.exists())

    def test_prepared_png_can_be_launched_after_the_upload(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir) / "cache"
            received = Path(temp_dir) / "received.txt"
            exporter = EditorExporter(directory)
            helper_code = (
                "import pathlib,sys; "
                "pathlib.Path(sys.argv[2]).write_text(sys.argv[1], encoding='utf-8')"
            )
            template = [sys.executable, "-c", helper_code, "{file}", str(received)]

            exporter.validate_template(template)
            path = exporter.save_copy(solid_pixbuf())
            result, process = exporter.launch_prepared(path, template)

            self.assertEqual(process.wait(timeout=5), 0)
            self.assertEqual(Path(received.read_text(encoding="utf-8")), path)
            self.assertEqual(result.path, path)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_cleanup_removes_only_expired_managed_regular_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            exporter = EditorExporter(directory, clock=lambda: 1_000_000)
            expired = directory / "editor-old.png"
            unrelated = directory / "notes.txt"
            target = directory / "target"
            link = directory / "editor-link.png"
            expired.write_bytes(b"png")
            unrelated.write_text("keep", encoding="utf-8")
            target.write_text("keep", encoding="utf-8")
            link.symlink_to(target)
            os.utime(expired, (1, 1))
            os.utime(unrelated, (1, 1))
            removed = exporter.cleanup(max_age_days=1)
            self.assertEqual(removed, [expired])
            self.assertFalse(expired.exists())
            self.assertTrue(unrelated.exists())
            self.assertTrue(link.is_symlink())
            self.assertTrue(target.exists())

    def test_editor_cache_path_that_is_a_file_is_actionable_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_file = Path(temp_dir) / "cache"
            cache_file.write_text("not a directory", encoding="utf-8")
            with self.assertRaisesRegex(DestinationError, "приватный каталог"):
                EditorExporter(cache_file).cleanup(7)


if __name__ == "__main__":
    unittest.main()
