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

# A directory that is not a complete installation of this project must survive
# uninstall: only a copy that still carries the installer's marker is removed.
HOME="$test_home" XDG_DATA_HOME="$data_home" XDG_CONFIG_HOME="$config_home" \
    "$project_dir/scripts/install-user.sh" >/dev/null
rm -f "$lib_dir/launcher.py"
printf '%s\n' "not ours" >"$lib_dir/user-file.txt"

HOME="$test_home" XDG_DATA_HOME="$data_home" XDG_CONFIG_HOME="$config_home" \
    DISPLAY= "$project_dir/scripts/uninstall-user.sh" >/dev/null 2>&1
test -f "$lib_dir/user-file.txt"
rm -rf "$lib_dir"

# Subpackages must be installed too, and byte-code caches from the source tree must
# not be: a flat "cp *.py" install would break the moment the package grows a module
# directory.
copy_root="$test_root/project-copy"
mkdir -p "$copy_root"
(cd "$project_dir" && tar -cf - --exclude=.git --exclude=__pycache__ scripts bin data screenshot_tool) \
    | (cd "$copy_root" && tar -xf -)
mkdir -p "$copy_root/screenshot_tool/nested/deeper"
printf 'VALUE = 1\n' >"$copy_root/screenshot_tool/nested/__init__.py"
printf 'DEEP = 2\n' >"$copy_root/screenshot_tool/nested/deeper/__init__.py"
mkdir -p "$copy_root/screenshot_tool/nested/__pycache__"
printf 'stale\n' >"$copy_root/screenshot_tool/nested/__pycache__/junk.cpython-311.pyc"

copy_home="$test_root/home-copy"
copy_data="$test_root/data-copy"
copy_config="$test_root/config-copy"
mkdir -p "$copy_home"
HOME="$copy_home" XDG_DATA_HOME="$copy_data" XDG_CONFIG_HOME="$copy_config" \
    "$copy_root/scripts/install-user.sh" >/dev/null

copy_lib="$copy_data/screenshot-tool/screenshot_tool"
test -f "$copy_lib/nested/__init__.py"
test -f "$copy_lib/nested/deeper/__init__.py"
test ! -e "$copy_lib/nested/__pycache__"
diff -qr --exclude='__pycache__' "$copy_root/screenshot_tool" "$copy_lib"

HOME="$copy_home" XDG_DATA_HOME="$copy_data" XDG_CONFIG_HOME="$copy_config" \
    DISPLAY= "$copy_root/scripts/uninstall-user.sh" >/dev/null
test ! -e "$copy_data/screenshot-tool"

printf '%s\n' \
    "INSTALL_LIFECYCLE_OK isolated_install=1 desktop_valid=2 launcher_error=actionable uninstall=clean settings=preserved lib_dir_guard=1 recursive_package=1"
