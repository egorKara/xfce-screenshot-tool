from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from collections.abc import Callable

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gtk

from .background import run_in_background
from .config import default_cache_dir
from .errors import DestinationError


# gdk-pixbuf's saver registry is not documented as thread-safe, so every encode in
# this process is serialized; the clipboard's own GTK-side serialization is not
# covered by this lock.
_SAVE_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class DestinationResult:
    message: str
    path: Path | None = None


def timestamped_name(now: datetime | None = None) -> str:
    current = now or datetime.now()
    return current.strftime("Screenshot_%Y-%m-%d_%H-%M-%S.png")


def _candidate_name(preferred_name: str, attempt: int) -> str:
    clean = Path(preferred_name).name
    if not clean.lower().endswith(".png"):
        clean += ".png"
    if attempt == 0:
        return clean
    stem = clean[:-4]
    return f"{stem}-{attempt}.png"


def save_pixbuf_atomic(
    pixbuf: GdkPixbuf.Pixbuf,
    directory: Path,
    preferred_name: str | None = None,
) -> Path:
    directory = Path(directory).expanduser()
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise DestinationError(f"Не удалось создать каталог {directory}: {exc}") from exc
    if not directory.is_dir():
        raise DestinationError(f"Путь сохранения не является каталогом: {directory}")

    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=".screenshot-", suffix=".png", dir=directory
        )
    except OSError as exc:
        raise DestinationError(f"Не удалось создать временный PNG в {directory}: {exc}") from exc
    temp_path = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        os.close(fd)
        fd = -1
        try:
            with _SAVE_LOCK:
                pixbuf.savev(str(temp_path), "png", [], [])
        except Exception as exc:
            raise DestinationError(f"Не удалось сформировать PNG: {exc}") from exc
        os.chmod(temp_path, 0o600, follow_symlinks=False)
        sync_fd = os.open(temp_path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(sync_fd)
        finally:
            os.close(sync_fd)

        base_name = preferred_name or timestamped_name()
        for attempt in range(1_000):
            final_path = directory / _candidate_name(base_name, attempt)
            try:
                os.link(temp_path, final_path, follow_symlinks=False)
            except FileExistsError:
                continue
            except OSError as exc:
                raise DestinationError(f"Не удалось сохранить {final_path}: {exc}") from exc
            os.unlink(temp_path)
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            return final_path
        raise DestinationError("Не удалось подобрать свободное имя PNG после 1000 попыток")
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def save_pixbuf_in_background(
    pixbuf: GdkPixbuf.Pixbuf,
    directory: Path,
    preferred_name: str | None,
    on_done: Callable[[Path | None, Exception | None], None],
) -> threading.Thread:
    """Encode and write the PNG on a worker thread.

    The pixbuf is copied first (a cheap memory copy) so that the worker owns its pixels
    exclusively and no GTK-side operation can touch them while they are being encoded.
    """
    snapshot = pixbuf.copy()
    return run_in_background(
        lambda: save_pixbuf_atomic(snapshot, directory, preferred_name),
        on_done,
        name="screenshot-tool-save",
    )


def copy_to_clipboard(
    pixbuf: GdkPixbuf.Pixbuf, clipboard: Gtk.Clipboard | None = None
) -> DestinationResult:
    target = clipboard or Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    if target is None:
        raise DestinationError("Буфер обмена X11 недоступен")
    try:
        target.set_image(pixbuf)
        target.store()
    except Exception as exc:
        raise DestinationError(f"Не удалось записать изображение в буфер: {exc}") from exc
    return DestinationResult("Снимок скопирован в буфер обмена")


def render_editor_argv(template: list[str], image_path: Path) -> list[str]:
    if not template or not all(isinstance(part, str) and part for part in template):
        raise DestinationError("Команда редактора не настроена")
    if not any("{file}" in part for part in template):
        raise DestinationError("Команда редактора должна содержать {file}")
    return [part.replace("{file}", str(image_path)) for part in template]


class EditorExporter:
    FILE_PREFIX = "editor-"
    FILE_SUFFIX = ".png"

    def __init__(
        self,
        directory: Path | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.directory = directory or default_cache_dir() / "editor"
        self.clock = clock

    def _ensure_directory(self) -> None:
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.directory.is_dir():
                raise NotADirectoryError(self.directory)
            os.chmod(self.directory, 0o700)
        except OSError as exc:
            raise DestinationError(
                f"Не удалось подготовить приватный каталог редактора {self.directory}: {exc}"
            ) from exc

    def cleanup(self, max_age_days: int) -> list[Path]:
        self._ensure_directory()
        cutoff = self.clock() - max_age_days * 86_400
        removed: list[Path] = []
        try:
            paths = list(self.directory.iterdir())
        except OSError as exc:
            raise DestinationError(f"Не удалось прочитать кэш редактора: {exc}") from exc
        for path in paths:
            if not (path.name.startswith(self.FILE_PREFIX) and path.name.endswith(self.FILE_SUFFIX)):
                continue
            try:
                stat = path.lstat()
            except FileNotFoundError:
                continue
            if not path.is_file() or path.is_symlink() or stat.st_mtime >= cutoff:
                continue
            try:
                path.unlink()
                removed.append(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise DestinationError(f"Не удалось очистить {path}: {exc}") from exc
        return removed

    @staticmethod
    def _resolve_executable(executable: str) -> str:
        resolved = executable if os.path.isabs(executable) else shutil.which(executable)
        if not resolved or not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
            raise DestinationError(f"Исполняемый файл редактора не найден: {executable}")
        return resolved

    def validate_template(self, template: list[str]) -> None:
        """Fail on a broken template or a missing executable before any encoding."""
        argv = render_editor_argv(
            template, Path(f"{self.FILE_PREFIX}placeholder{self.FILE_SUFFIX}")
        )
        self._resolve_executable(argv[0])

    def save_copy(self, pixbuf: GdkPixbuf.Pixbuf, max_age_days: int = 7) -> Path:
        """Clean the cache and write the PNG; safe to call from a worker thread."""
        self.cleanup(max_age_days)
        self._ensure_directory()
        return save_pixbuf_atomic(
            pixbuf,
            self.directory,
            preferred_name=f"{self.FILE_PREFIX}{int(self.clock())}{self.FILE_SUFFIX}",
        )

    def launch_prepared(
        self, path: Path, template: list[str]
    ) -> tuple[DestinationResult, subprocess.Popen[bytes]]:
        argv = render_editor_argv(template, path)
        argv[0] = self._resolve_executable(argv[0])
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
                shell=False,
            )
        except OSError as exc:
            raise DestinationError(f"Не удалось запустить редактор: {exc}") from exc
        return DestinationResult("Снимок передан в редактор", path), process

    def launch(
        self,
        pixbuf: GdkPixbuf.Pixbuf,
        template: list[str],
        max_age_days: int = 7,
    ) -> tuple[DestinationResult, subprocess.Popen[bytes]]:
        """Synchronous convenience path: validate, save, spawn."""
        self.validate_template(template)
        path = self.save_copy(pixbuf, max_age_days)
        return self.launch_prepared(path, template)
