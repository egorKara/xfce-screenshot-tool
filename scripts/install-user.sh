#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
bin_dir="$HOME/.local/bin"
lib_dir="$data_home/screenshot-tool"
app_dir="$data_home/applications"
autostart_dir="$config_home/autostart"
launcher="$bin_dir/screenshot-tool"

install -d -m 0755 "$bin_dir" "$app_dir" "$autostart_dir"
install -d -m 0755 "$lib_dir" "$lib_dir/screenshot_tool"

for source in "$project_dir"/screenshot_tool/*.py; do
    install -m 0644 "$source" "$lib_dir/screenshot_tool/$(basename -- "$source")"
done
install -m 0755 "$project_dir/bin/screenshot-tool" "$lib_dir/launcher.py"
install -m 0755 "$project_dir/bin/restore-shortcuts" "$lib_dir/restore-shortcuts.py"

launcher_tmp="$launcher.tmp.$$"
desktop_tmp="$app_dir/.screenshot-tool.desktop.tmp.$$"
autostart_tmp="$autostart_dir/.screenshot-tool.desktop.tmp.$$"
trap 'rm -f "$launcher_tmp" "$desktop_tmp" "$autostart_tmp"' EXIT HUP INT TERM

sed "s|@LIBDIR@|$lib_dir|g" "$project_dir/data/screenshot-tool.in" >"$launcher_tmp"
chmod 0755 "$launcher_tmp"
mv -f "$launcher_tmp" "$launcher"

sed "s|@LAUNCHER@|$launcher|g" \
    "$project_dir/data/screenshot-tool.desktop.in" >"$desktop_tmp"
chmod 0644 "$desktop_tmp"
mv -f "$desktop_tmp" "$app_dir/screenshot-tool.desktop"

sed "s|@LAUNCHER@|$launcher|g" \
    "$project_dir/data/screenshot-tool-autostart.desktop.in" >"$autostart_tmp"
chmod 0644 "$autostart_tmp"
mv -f "$autostart_tmp" "$autostart_dir/screenshot-tool.desktop"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$app_dir/screenshot-tool.desktop"
    desktop-file-validate "$autostart_dir/screenshot-tool.desktop"
fi

trap - EXIT HUP INT TERM
printf '%s\n' "Установлено: $launcher"
printf '%s\n' "Запустите: $launcher --menu"
printf '%s\n' "На первом запуске приложение предложит безопасно освободить PrintScreen в XFCE."
