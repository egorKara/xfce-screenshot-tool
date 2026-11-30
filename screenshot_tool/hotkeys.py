from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from .errors import HotkeyError
from .shortcuts import normalize_bindings


class HotkeyBackend(Protocol):
    def bind(self, keystring: str, handler: Callable[..., None], user_data: Any) -> bool: ...

    def unbind(self, keystring: str) -> None: ...


class HotkeyManager:
    def __init__(
        self,
        dispatch: Callable[[str], None],
        backend: HotkeyBackend,
    ):
        self.dispatch = dispatch
        self.backend = backend
        self.current: dict[str, str] = {}
        # Keep one stable callback object across every backend registration.
        self._callback = self._handler

    def _handler(self, _keystring: str, action: str) -> None:
        self.dispatch(action)

    def _bind_set(self, bindings: dict[str, str]) -> None:
        grabbed: list[str] = []
        try:
            for action, shortcut in bindings.items():
                if not self.backend.bind(shortcut, self._callback, action):
                    raise HotkeyError(
                        f"Сочетание {shortcut} занято другим приложением"
                    )
                grabbed.append(shortcut)
        except Exception:
            for bound in reversed(grabbed):
                self.backend.unbind(bound)
            raise

    def clear(self) -> None:
        for shortcut in self.current.values():
            self.backend.unbind(shortcut)
        self.current = {}

    def apply(self, requested: dict[str, str]) -> dict[str, str]:
        normalized = normalize_bindings(requested)
        if normalized == self.current:
            return dict(self.current)

        previous = dict(self.current)
        self.clear()
        try:
            self._bind_set(normalized)
        except Exception as exc:
            try:
                self._bind_set(previous)
            except Exception as rollback_exc:
                self.current = {}
                raise HotkeyError(
                    f"Ошибка регистрации клавиш: {exc}; rollback также не удался: {rollback_exc}"
                ) from exc
            self.current = previous
            if not previous:
                raise HotkeyError(f"Ошибка регистрации клавиш: {exc}") from exc
            raise HotkeyError(
                f"Ошибка регистрации клавиш: {exc}; прежние клавиши восстановлены"
            ) from exc
        self.current = normalized
        return dict(self.current)
