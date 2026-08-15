#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
test_root=$(mktemp -d -p /tmp screenshot-tool-install.XXXXXX)

cleanup() {
    case "$test_root" in
        /tmp/screenshot-tool-install.*) rm -rf -- "$test_root" ;;
        *) printf '%s\n' "Refusing unsafe cleanup path: $test_root" >&2 ;;
    esac
}
trap cleanup EXIT HUP INT TERM

test_home="$test_root/home"
data_home="$test_root/data"
config_home="$test_root/config"
mkdir -p "$test_home"

HOME="$test_home" XDG_DATA_HOME="$data_home" XDG_CONFIG_HOME="$config_home" \
    "$project_dir/scripts/install-user.sh"

launcher="$test_home/.local/bin/screenshot-tool"
lib_dir="$data_home/screenshot-tool"
desktop="$data_home/applications/screenshot-tool.desktop"
autostart="$config_home/autostart/screenshot-tool.desktop"

test -x "$launcher"
test -x "$lib_dir/launcher.py"
test -x "$lib_dir/restore-shortcuts.py"
test -f "$desktop"
test -f "$autostart"
diff -qr --exclude='__pycache__' "$project_dir/screenshot_tool" "$lib_dir/screenshot_tool"
desktop-file-validate "$desktop" "$autostart"

if HOME="$test_home" XDG_DATA_HOME="$data_home" XDG_CONFIG_HOME="$config_home" \
    DISPLAY= XDG_SESSION_TYPE=x11 "$launcher" --daemon \
    >"$test_root/launcher.stdout" 2>"$test_root/launcher.stderr"; then
    printf '%s\n' "Launcher unexpectedly succeeded without DISPLAY" >&2
    exit 1
fi
grep -F "переменная DISPLAY не задана" "$test_root/launcher.stderr" >/dev/null

mkdir -p "$config_home/screenshot-tool"
printf '%s\n' '{"preserve": true}' >"$config_home/screenshot-tool/user-marker.json"

HOME="$test_home" XDG_DATA_HOME="$data_home" XDG_CONFIG_HOME="$config_home" \
    DISPLAY= "$project_dir/scripts/uninstall-user.sh"

test ! -e "$launcher"
test ! -e "$lib_dir"
test ! -e "$desktop"
test ! -e "$autostart"
test -f "$config_home/screenshot-tool/user-marker.json"

printf '%s\n' \
    "INSTALL_LIFECYCLE_OK isolated_install=1 desktop_valid=2 launcher_error=actionable uninstall=clean settings=preserved"
