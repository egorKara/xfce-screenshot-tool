#!/bin/sh
set -eu

data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
bin_dir="$HOME/.local/bin"
lib_dir="$data_home/screenshot-tool"
launcher="$bin_dir/screenshot-tool"

if [ -x "$launcher" ] && [ -n "${DISPLAY:-}" ]; then
    "$launcher" --quit >/dev/null 2>&1 || true
fi

if [ -x "$lib_dir/restore-shortcuts.py" ]; then
    # A failed restore must not trap the user in a half-installed state: the backup
    # stays on disk, so it can still be applied after a reinstall.
    if ! python3 "$lib_dir/restore-shortcuts.py"; then
        printf '%s\n' "ВНИМАНИЕ: сочетания XFCE не восстановлены." >&2
        printf '%s\n' "Резервная копия сохранена: $config_home/screenshot-tool/xfce-takeover.json" >&2
        printf '%s\n' "Удаление продолжится; копию можно применить после переустановки." >&2
    fi
fi

rm -f "$config_home/autostart/screenshot-tool.desktop"
rm -f "$data_home/applications/screenshot-tool.desktop"
rm -f "$launcher"

# Only delete a directory that is verifiably our installed copy: the marker file
# is written by the installer, so a user-owned directory that merely happens to
# live at the same path is never removed.
if [ -n "$lib_dir" ] && [ -d "$lib_dir" ] && [ -f "$lib_dir/launcher.py" ]; then
    rm -rf "$lib_dir"
fi

printf '%s\n' "Screenshot Tool удалён."
printf '%s\n' "Пользовательские настройки и созданные снимки сохранены."
