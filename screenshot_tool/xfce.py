from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from collections.abc import Callable

from .config import default_config_dir
from .errors import XfceIntegrationError
from .shortcuts import normalize_bindings


CHANNEL = "xfce4-keyboard-shortcuts"
CUSTOM_PREFIX = "/commands/custom/"
COMMAND_TIMEOUT_SECONDS = 5


@dataclass(frozen=True, slots=True)
class PropertyState:
    exists: bool
    value: str | None = None


Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            text=True,
            capture_output=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # A missing/broken xfconf-query must stay a user-facing, recoverable error
        # instead of escaping as OSError and aborting the whole application.
        raise XfceIntegrationError(
            f"Не удалось выполнить {argv[0] if argv else 'xfconf-query'}: {exc}"
        ) from exc


def property_path(shortcut: str) -> str:
    return f"{CUSTOM_PREFIX}{shortcut}"


def parse_property_list(output: str, prefix: str = CUSTOM_PREFIX) -> dict[str, str]:
    """Parse `xfconf-query -c <channel> -l -v` output into ``{path: value}``.

    The tool pads the property column for alignment and prints the value verbatim, so
    values such as ``xfce4-screenshooter -f`` keep their spaces. Property paths never
    contain whitespace, therefore splitting on the first whitespace run is unambiguous.
    """
    properties: dict[str, str] = {}
    for line in output.splitlines():
        text = line.strip()
        if not text.startswith(prefix):
            continue
        parts = text.split(None, 1)
        if len(parts) != 2:
            # Empty string values are printed as the padded path only.
            if parts[0].startswith(prefix):
                properties[parts[0]] = ""
            continue
        properties[parts[0]] = parts[1]
    return properties


class XfceShortcutManager:
    def __init__(self, backup_path: Path | None = None, runner: Runner = _default_runner):
        self.backup_path = backup_path or default_config_dir() / "xfce-takeover.json"
        self.runner = runner

    @staticmethod
    def _base_args(path: str) -> list[str]:
        return ["xfconf-query", "-c", CHANNEL, "-p", path]

    @staticmethod
    def _list_args() -> list[str]:
        return ["xfconf-query", "-c", CHANNEL, "-l", "-v"]

    def list_properties(self) -> dict[str, str]:
        """Read every custom shortcut of the channel in a single xfconf-query call."""
        result = self.runner(self._list_args())
        if result.returncode != 0:
            raise XfceIntegrationError(
                f"Не удалось прочитать настройки XFCE: {result.stderr.strip()}"
            )
        return parse_property_list(result.stdout)

    def get(self, path: str) -> PropertyState:
        """Single-property read; costs one channel listing (still one process)."""
        listing = self.list_properties()
        if path in listing:
            return PropertyState(True, listing[path])
        return PropertyState(False, None)

    def _reset(self, path: str) -> None:
        result = self.runner(self._base_args(path) + ["-r"])
        if result.returncode != 0:
            raise XfceIntegrationError(
                f"Не удалось освободить {path}: {result.stderr.strip()}"
            )

    def _set(self, path: str, value: str, create: bool = False) -> None:
        """Write a string property without an extra read of its current state.

        `xfconf-query --set` creates the property when it is missing; the legacy
        `-n/--create` flag is passed only for pre-4.16 builds that still require it.
        """
        args = self._base_args(path)
        if create:
            args += ["-n"]
        args += ["-t", "string", "-s", value]
        result = self.runner(args)
        if result.returncode != 0:
            raise XfceIntegrationError(
                f"Не удалось восстановить {path}: {result.stderr.strip()}"
            )

    def detect_conflicts(self, bindings: dict[str, str]) -> dict[str, PropertyState]:
        normalized = normalize_bindings(bindings)
        existing = self.list_properties()
        conflicts: dict[str, PropertyState] = {}
        for shortcut in normalized.values():
            path = property_path(shortcut)
            if path in existing:
                conflicts[path] = PropertyState(True, existing[path])
        return conflicts

    def _load_backup(self) -> dict | None:
        if not self.backup_path.exists():
            return None
        try:
            with self.backup_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise XfceIntegrationError(f"Повреждена резервная копия XFCE: {exc}") from exc
        if not isinstance(data, dict) or data.get("version") != 1:
            raise XfceIntegrationError("Неизвестный формат резервной копии XFCE")
        return data

    def _save_backup(self, data: dict) -> None:
        self.backup_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.backup_path.parent, 0o700)
        fd, temp_name = tempfile.mkstemp(
            prefix=".xfce-takeover-", suffix=".json", dir=self.backup_path.parent
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.backup_path)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise

    def has_active_takeover(self) -> bool:
        backup = self._load_backup()
        return bool(backup and backup.get("active"))

    def takeover(self, bindings: dict[str, str]) -> dict[str, PropertyState]:
        existing_backup = self._load_backup()
        if existing_backup and existing_backup.get("active"):
            raise XfceIntegrationError("Уже существует активный цикл takeover")
        normalized = normalize_bindings(bindings)
        current = self.list_properties()
        states: dict[str, PropertyState] = {}
        entries: dict[str, dict] = {}
        for shortcut in normalized.values():
            path = property_path(shortcut)
            state = (
                PropertyState(True, current[path])
                if path in current
                else PropertyState(False, None)
            )
            states[path] = state
            entries[path] = {
                "before": asdict(state),
                "applied": asdict(PropertyState(False, None)),
            }
        backup = {
            "version": 1,
            "active": True,
            "created_at": int(time.time()),
            "entries": entries,
        }
        self._save_backup(backup)
        changed: list[str] = []
        try:
            for path, state in states.items():
                if state.exists:
                    self._reset(path)
                    changed.append(path)
            if changed:
                remaining = self.list_properties()
                leftover = [path for path in changed if path in remaining]
                if leftover:
                    raise XfceIntegrationError(
                        "XFCE не освободил сочетание " + ", ".join(leftover)
                    )
        except Exception:
            try:
                remaining = self.list_properties()
            except XfceIntegrationError:
                remaining = {}
            for path in reversed(changed):
                before = states[path]
                if before.exists and before.value is not None and path not in remaining:
                    self._set(path, before.value, create=True)
            backup["active"] = False
            backup["rolled_back"] = True
            self._save_backup(backup)
            raise
        return states

    def restore(self) -> list[str]:
        backup = self._load_backup()
        if not backup or not backup.get("active"):
            return []
        current = self.list_properties()
        conflicts: list[str] = []
        for path, entry in backup.get("entries", {}).items():
            applied = PropertyState(**entry["applied"])
            before = PropertyState(**entry["before"])
            now = (
                PropertyState(True, current[path])
                if path in current
                else PropertyState(False, None)
            )
            if now != applied:
                conflicts.append(path)
                continue
            if before.exists and before.value is not None:
                self._set(path, before.value, create=not now.exists)
        backup["active"] = False
        backup["restored_at"] = int(time.time())
        backup["restore_conflicts"] = conflicts
        self._save_backup(backup)
        return conflicts
