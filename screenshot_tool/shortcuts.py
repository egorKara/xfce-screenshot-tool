from __future__ import annotations

import re

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk

from .errors import HotkeyError


ACTIONS = ("menu", "active", "region", "full")
DEFAULT_HOTKEYS = {
    "menu": "Print",
    "active": "<Alt>Print",
    "region": "<Shift>Print",
    "full": "<Primary>Print",
}

_MODIFIER_ALIASES = {
    "primary": "Primary",
    "control": "Primary",
    "ctrl": "Primary",
    "shift": "Shift",
    "alt": "Alt",
    "super": "Super",
    "meta": "Meta",
    "hyper": "Hyper",
    "mod1": "Mod1",
    "mod2": "Mod2",
    "mod3": "Mod3",
    "mod4": "Mod4",
    "mod5": "Mod5",
}
_MODIFIER_ORDER = tuple(dict.fromkeys(_MODIFIER_ALIASES.values()))
_TOKEN = re.compile(r"<([^<>]+)>")


def split_shortcut(value: str) -> tuple[list[str], str]:
    """Split a keystring into raw modifier names and the key name.

    Used by both the canonical normalizer and the X11 backend, so the tokenizing
    rules cannot drift apart.
    """
    modifiers: list[str] = []
    remaining = value.strip()
    while remaining.startswith("<"):
        match = _TOKEN.match(remaining)
        if match is None:
            break
        modifiers.append(match.group(1))
        remaining = remaining[match.end() :]
    return modifiers, remaining.strip()


def normalize_shortcut(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HotkeyError("Сочетание клавиш не может быть пустым")
    modifiers: set[str] = set()
    raw_modifiers, key_name = split_shortcut(value)
    for raw in raw_modifiers:
        raw_modifier = raw.lower()
        modifier = _MODIFIER_ALIASES.get(raw_modifier)
        if modifier is None:
            raise HotkeyError(f"Неизвестный модификатор <{raw}>")
        if modifier in modifiers:
            raise HotkeyError(f"Модификатор <{modifier}> указан дважды")
        modifiers.add(modifier)
    if not key_name or "<" in key_name or ">" in key_name:
        raise HotkeyError(f"Некорректное сочетание клавиш: {value!r}")
    invalid_keyvals = {0, int(Gdk.KEY_VoidSymbol)}
    keyval = int(Gdk.KEY_VoidSymbol)
    for candidate in dict.fromkeys((key_name, key_name.capitalize(), key_name.upper())):
        candidate_keyval = Gdk.keyval_from_name(candidate)
        if candidate_keyval not in invalid_keyvals:
            keyval = candidate_keyval
            break
    if keyval in invalid_keyvals and len(key_name) == 1:
        keyval = Gdk.unicode_to_keyval(ord(key_name))
    if keyval in invalid_keyvals:
        raise HotkeyError(f"Некорректное сочетание клавиш: {value!r}")
    canonical_key = Gdk.keyval_name(keyval)
    if not canonical_key:
        raise HotkeyError(f"Не удалось нормализовать сочетание: {value!r}")
    prefix = "".join(f"<{item}>" for item in _MODIFIER_ORDER if item in modifiers)
    return f"{prefix}{canonical_key}"


def normalize_bindings(bindings: dict[str, str]) -> dict[str, str]:
    if set(bindings) != set(ACTIONS):
        missing = sorted(set(ACTIONS) - set(bindings))
        extra = sorted(set(bindings) - set(ACTIONS))
        raise HotkeyError(
            f"Неверный набор действий (нет: {missing or '—'}; лишние: {extra or '—'})"
        )
    normalized = {action: normalize_shortcut(bindings[action]) for action in ACTIONS}
    reverse: dict[str, str] = {}
    for action, shortcut in normalized.items():
        if shortcut in reverse:
            raise HotkeyError(
                f"Сочетание {shortcut} назначено и для {reverse[shortcut]}, и для {action}"
            )
        reverse[shortcut] = action
    return normalized
