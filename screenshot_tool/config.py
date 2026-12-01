from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .shortcuts import DEFAULT_HOTKEYS, normalize_bindings


CONFIG_VERSION = 1
CAPTURE_MODES = ("full", "active", "region")
DESTINATIONS = ("file", "clipboard", "editor")
MAX_CAPTURE_DELAY = 30


def default_config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "screenshot-tool"


def default_cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "screenshot-tool"


def default_save_dir() -> Path:
    return Path.home() / "Pictures" / "Screenshots"


@dataclass(slots=True)
class Settings:
    version: int = CONFIG_VERSION
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    default_destination: str = "file"
    menu_mode: str = "full"
    menu_destination: str = "file"
    save_directory: str = field(default_factory=lambda: str(default_save_dir()))
    ask_filename: bool = False
    editor_argv: list[str] = field(default_factory=list)
    editor_temp_max_age_days: int = 7
    capture_delay_seconds: int = 0
    # Last interactive selection as [x, y, width, height] in root coordinates, so a
    # repeated capture of the same area needs no mouse work.
    last_region: list[int] | None = None

    def validate(self) -> Settings:
        if self.version != CONFIG_VERSION:
            raise ConfigError(
                f"Неподдерживаемая версия настроек: {self.version}; ожидалась {CONFIG_VERSION}"
            )
        try:
            self.hotkeys = normalize_bindings(self.hotkeys)
        except Exception as exc:
            raise ConfigError(str(exc)) from exc
        if self.default_destination not in DESTINATIONS:
            raise ConfigError(f"Неизвестное назначение: {self.default_destination}")
        if self.menu_mode not in CAPTURE_MODES:
            raise ConfigError(f"Неизвестный режим главного меню: {self.menu_mode}")
        if self.menu_destination not in DESTINATIONS:
            raise ConfigError(f"Неизвестное назначение главного меню: {self.menu_destination}")
        if not isinstance(self.save_directory, str) or not self.save_directory.strip():
            raise ConfigError("Каталог снимков не задан")
        self.save_directory = str(Path(self.save_directory).expanduser())
        if not isinstance(self.ask_filename, bool):
            raise ConfigError("ask_filename должен быть логическим значением")
        if not isinstance(self.editor_argv, list) or not all(
            isinstance(item, str) and item for item in self.editor_argv
        ):
            raise ConfigError("Команда редактора должна быть списком непустых аргументов")
        if self.editor_argv and not any("{file}" in item for item in self.editor_argv):
            raise ConfigError("Команда редактора должна содержать {file}")
        if not isinstance(self.editor_temp_max_age_days, int) or not (
            1 <= self.editor_temp_max_age_days <= 365
        ):
            raise ConfigError("Срок хранения файлов редактора должен быть от 1 до 365 дней")
        if (
            not isinstance(self.capture_delay_seconds, int)
            or isinstance(self.capture_delay_seconds, bool)
            or not 0 <= self.capture_delay_seconds <= MAX_CAPTURE_DELAY
        ):
            raise ConfigError(
                f"Задержка перед снимком должна быть от 0 до {MAX_CAPTURE_DELAY} секунд"
            )
        if self.last_region is not None:
            region = self.last_region
            if (
                not isinstance(region, list)
                or len(region) != 4
                or not all(isinstance(value, int) and not isinstance(value, bool) for value in region)
            ):
                raise ConfigError("Последняя область должна быть списком из четырёх целых чисел")
            if region[2] <= 0 or region[3] <= 0:
                raise ConfigError("Последняя область должна иметь положительные ширину и высоту")
        return self

    @classmethod
    def from_mapping(cls, raw: dict[str, Any]) -> Settings:
        if not isinstance(raw, dict):
            raise ConfigError("Корень файла настроек должен быть объектом JSON")
        raw = dict(raw)
        allowed = set(cls.__dataclass_fields__)
        unknown = sorted(set(raw) - allowed)
        if unknown:
            raise ConfigError(f"Неизвестные поля настроек: {', '.join(unknown)}")
        # Version-1 files written before menu selection persistence used the
        # hotkey destination for the main menu as well.
        if "menu_destination" not in raw and "default_destination" in raw:
            raw["menu_destination"] = raw["default_destination"]
        try:
            return cls(**raw).validate()
        except TypeError as exc:
            raise ConfigError(f"Неверная структура настроек: {exc}") from exc


class ConfigStore:
    def __init__(self, path: Path | None = None):
        self.path = path or default_config_dir() / "settings.json"
        # Identity of the payload this process last committed: writing byte-identical
        # settings again would only cost two fsyncs ("Сохранить" without changes).
        self._written: bytes | None = None
        self._stamp: tuple[int, int, int] | None = None

    @staticmethod
    def serialize(settings: Settings) -> bytes:
        text = json.dumps(
            asdict(settings), ensure_ascii=False, indent=2, sort_keys=True
        )
        return (text + "\n").encode("utf-8")

    def _file_stamp(self) -> tuple[int, int, int] | None:
        try:
            stat = os.stat(self.path)
        except FileNotFoundError:
            return None
        return (stat.st_ino, stat.st_mtime_ns, stat.st_size)

    def load(self) -> Settings:
        if not self.path.exists():
            return Settings().validate()
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Не удалось прочитать {self.path}: {exc}") from exc
        return Settings.from_mapping(raw)

    def save(self, settings: Settings) -> None:
        settings.validate()
        payload = self.serialize(settings)
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(self.path.parent, 0o700)
        except OSError as exc:
            raise ConfigError(f"Не удалось подготовить {self.path}: {exc}") from exc
        if payload == self._written and self._file_stamp() == self._stamp:
            return
        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=".settings-", suffix=".json", dir=self.path.parent
            )
        except OSError as exc:
            raise ConfigError(f"Не удалось подготовить {self.path}: {exc}") from exc
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
            directory_fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            self._written = payload
            self._stamp = self._file_stamp()
        except Exception as exc:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            if isinstance(exc, ConfigError):
                raise
            raise ConfigError(f"Не удалось сохранить {self.path}: {exc}") from exc
