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
    python3 "$lib_dir/restore-shortcuts.py"
fi

rm -f "$config_home/autostart/screenshot-tool.desktop"
rm -f "$data_home/applications/screenshot-tool.desktop"
rm -f "$launcher"

expected_lib_dir="$data_home/screenshot-tool"
if [ -n "$lib_dir" ] && [ "$lib_dir" = "$expected_lib_dir" ] && [ -d "$lib_dir" ]; then
    rm -rf "$lib_dir"
fi

printf '%s\n' "Screenshot Tool удалён."
printf '%s\n' "Пользовательские настройки и созданные снимки сохранены."
