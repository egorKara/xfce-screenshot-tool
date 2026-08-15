from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .config import default_config_dir
from .errors import XfceIntegrationError
from .shortcuts import normalize_bindings


CHANNEL = "xfce4-keyboard-shortcuts"
CUSTOM_PREFIX = "/commands/custom/"


@dataclass(frozen=True, slots=True)
class PropertyState:
    exists: bool
    value: str | None = None


Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=5,
        check=False,
    )


def property_path(shortcut: str) -> str:
    return f"{CUSTOM_PREFIX}{shortcut}"


class XfceShortcutManager:
    def __init__(self, backup_path: Path | None = None, runner: Runner = _default_runner):
        self.backup_path = backup_path or default_config_dir() / "xfce-takeover.json"
        self.runner = runner

    @staticmethod
    def _base_args(path: str) -> list[str]:
        return ["xfconf-query", "-c", CHANNEL, "-p", path]

    def get(self, path: str) -> PropertyState:
        result = self.runner(self._base_args(path))
        if result.returncode == 0:
            return PropertyState(True, result.stdout.rstrip("\n"))
        stderr = result.stderr.lower()
        if "does not exist" in stderr or "not exist" in stderr or result.returncode == 1:
            return PropertyState(False, None)
        raise XfceIntegrationError(
            f"Не удалось прочитать настройку XFCE {path}: {result.stderr.strip()}"
        )

    def _reset(self, path: str) -> None:
        result = self.runner(self._base_args(path) + ["-r"])
        if result.returncode != 0:
            raise XfceIntegrationError(
                f"Не удалось освободить {path}: {result.stderr.strip()}"
            )

    def _set(self, path: str, value: str) -> None:
        current = self.get(path)
        args = self._base_args(path)
        if not current.exists:
            args += ["-n", "-t", "string"]
        args += ["-s", value]
        result = self.runner(args)
        if result.returncode != 0:
            raise XfceIntegrationError(
                f"Не удалось восстановить {path}: {result.stderr.strip()}"
            )

    def detect_conflicts(self, bindings: dict[str, str]) -> dict[str, PropertyState]:
        normalized = normalize_bindings(bindings)
        conflicts: dict[str, PropertyState] = {}
        for shortcut in normalized.values():
            path = property_path(shortcut)
            state = self.get(path)
            if state.exists:
                conflicts[path] = state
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
        existing = self._load_backup()
        if existing and existing.get("active"):
            raise XfceIntegrationError("Уже существует активный цикл takeover")
        normalized = normalize_bindings(bindings)
        entries: dict[str, dict] = {}
        states: dict[str, PropertyState] = {}
        for shortcut in normalized.values():
            path = property_path(shortcut)
            state = self.get(path)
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
                if self.get(path).exists:
                    raise XfceIntegrationError(f"XFCE не освободил сочетание {path}")
        except Exception:
            for path in reversed(changed):
                before = states[path]
                if not self.get(path).exists and before.value is not None:
                    self._set(path, before.value)
            backup["active"] = False
            backup["rolled_back"] = True
            self._save_backup(backup)
            raise
        return states

    def restore(self) -> list[str]:
        backup = self._load_backup()
        if not backup or not backup.get("active"):
            return []
        conflicts: list[str] = []
        for path, entry in backup.get("entries", {}).items():
            current = self.get(path)
            applied = PropertyState(**entry["applied"])
            before = PropertyState(**entry["before"])
            if current != applied:
                conflicts.append(path)
                continue
            if before.exists and before.value is not None:
                self._set(path, before.value)
        backup["active"] = False
        backup["restored_at"] = int(time.time())
        backup["restore_conflicts"] = conflicts
        self._save_backup(backup)
        return conflicts
