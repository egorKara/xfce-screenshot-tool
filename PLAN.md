# Screenshot Tool — plan and acceptance criteria

## Repository location

The source repository may live in any user-writable development directory. The
installer deliberately keeps source code separate from screenshots (`~/Pictures`),
temporary files, and the installed copy under XDG user directories.

## Observed target environment

- Desktop: XFCE on X11 (`XDG_CURRENT_DESKTOP=XFCE`, `XDG_SESSION_TYPE=x11`).
- Runtime: Python 3.14.6, PyGObject 3.56.3, GTK 3.24.52.
- Build tools: Meson and Ninja are installed.
- No external screenshot/clipboard utility was found (`scrot`, `maim`,
  `xfce4-screenshooter`, `xclip`, `grim`, and `wl-copy` are absent).
- Live XFCE settings reserve `Print`, `Alt+Print`, and `Shift+Print` for
  `xfce4-screenshooter` even though that executable is absent. Directly grabbing
  those defaults will therefore collide until the user explicitly releases them.
- No dedicated image editor or default `image/png` MIME handler was found.
- GI bindings for Keybinder 3.0, GdkX11, and libnotify are installed. Xvfb and
  python-xlib are not installed.

## Product decisions

Build a native-feeling GTK 3 application explicitly supporting XFCE/X11. On
Wayland or without a display it exits with an actionable unsupported-session
message. PyGObject/GDK captures pixels, a dedicated Xlib connection owns global
hotkeys, a small GdkX11/EWMH adapter finds the active window, and GTK owns UI, clipboard, and
file dialogs. The application does not depend on an external screenshot tool.

Live testing proved that Keybinder drops `Alt+Print` on this XKB map because the
event keyval becomes `Sys_Req` after the physical keycode was grabbed. The Xlib
backend therefore matches physical keycode plus modifier mask, integrates only
its own connection fd through GLib, traps asynchronous `BadAccess` with `XSync`,
and derives Num/Caps/Scroll Lock masks dynamically. It never reads events from
GDK's X connection.

The resident application exposes:

1. `Print` — open the capture menu.
2. `Alt+Print` — capture the active window immediately.
3. `Shift+Print` — interactively select and capture a rectangular region.
4. `Ctrl+Print` — capture the whole virtual screen immediately.

All four bindings are editable. Duplicate/invalid bindings are rejected before
they can replace the working configuration. A rebind is transactional: either
every new XGrabKey set succeeds, or every partial grab is removed and the old
working set is restored. Caps/Num/Scroll Lock variants are derived from the live
modifier map. A failed grab leaves the application usable from its status icon.

On first run the application detects the three known XFCE conflicts and offers
an explicit takeover. Consent causes an exact backup of the affected
`/commands/custom/*` properties before removing only those bindings. Declining
changes nothing. The backup is idempotent and scoped to one active takeover
cycle. Restore/uninstall changes a property only when its current state still
matches the state created by this application; otherwise it preserves the
user's newer value and reports the conflict. A successful restore closes the
cycle, so a later takeover records a fresh backup instead of reusing stale
values. Arbitrary non-screenshooter bindings are never replaced without naming
them and asking.
The resident status icon provides menu, settings, restore, and quit actions; an
autostart desktop file makes accepted global keys available after login.

The capture menu lets the user independently choose capture mode (whole screen,
active window, or region) and destination (PNG file, clipboard, or editor).
The last menu mode and destination are persisted immediately and restored after
reopening or restarting. Immediate hotkeys keep their separately saved default
destination.

- File: save a timestamped PNG into a configurable directory, optionally ask
  for the exact filename. Creation is atomic, never follows a final-component
  symlink, never silently overwrites, and resolves timestamp collisions.
- Clipboard: publish the image through the GTK clipboard and keep the resident
  process alive so the content remains available.
- Editor: require a configurable argv template containing `{file}`, validate its
  executable, never invoke a shell, and write into a private `0700` cache
  directory with `0600` PNGs. With no editor configured, show a settings action
  instead of pretending `xdg-open` is an editor. Temp PNGs survive launcher exit
  and are cleaned by age (default seven days) at startup and after each export.

Capture semantics are explicit:

- Whole screen means the complete X11 virtual root, including monitor layouts
  whose root-space origins need translation; the pointer is not drawn.
- Active window means the external window active immediately before a hotkey or
  before the application menu takes focus. The result includes visible window
  manager decorations using `_NET_FRAME_EXTENTS`, is translated to root
  coordinates, and is clipped to the virtual root. Like normal X11 root capture,
  overlapping windows remain visible. Missing/own active windows are errors, not
  a fallback to full screen.
- Region capture snapshots the root before displaying the overlay, then crops
  that immutable snapshot. The root-sized overlay supports drag in every
  direction and boundary clipping; releasing the left button accepts a nonzero
  selection immediately, while Escape/zero area cancels without running a
  destination. This guarantees the overlay is absent from the output.

## Implementation plan

1. Create a Python package with distinct config, X11, capture, destination, UI,
   and application modules.
2. Implement virtual-root and active-window geometry, pre-menu active-window
   caching, EWMH frame extents, root translation, and boundary clipping.
3. Snapshot first, then implement the mouse/keyboard region overlay and crop the
   original snapshot after selection.
4. Implement the hardened file, clipboard, and editor destinations with clear
   success/error notifications and secret-free logs.
5. Implement transactional XGrabKey rebinding, explicit XFCE takeover with
   durable backup/restore, single-instance `Gtk.Application`, tray menu,
   settings, and XFCE/X11-scoped autostart integration.
6. Add deterministic unit/integration helpers, live X11 smoke tests on `:0`, a
   reversible user installer/uninstaller, and Russian documentation.

## Acceptance evidence matrix

| Requirement | Evidence required |
|---|---|
| Whole-screen capture | A known color-pattern window/root probe validates dimensions and control pixels on the live X11 display. |
| Active-window capture | A probe window with known geometry/colors validates the chosen window, frame math, clipping, pixels, and absence of application UI; no-active and own-window paths error. |
| Region capture | Live tests validate automatic acceptance on release, forward/reverse drag, root boundaries, control pixels, Escape, zero/minimum area, and prove the overlay is absent. |
| Main menu on PrintScreen | A synthesized real key event opens the menu after explicit takeover; closing it performs no capture. |
| Configurable keys | Live rebind works without restart; invalid/duplicate/external-conflict cases retain every old grab; immediate keys use the persisted default destination. |
| Save to file | All three capture modes produce pixel-checked PNGs; tests cover atomic visibility, timestamp collision, symlink/final-path collision, unwritable directory, and no overwrite. |
| Copy to clipboard | A separate GTK client reads back and pixel-checks each of the three capture modes. |
| Send to editor | A helper argv program receives an existing, private, pixel-checked PNG for each mode; shell metacharacters remain literal; files survive helper exit and age cleanup removes only expired managed files. |
| Persistent usability | Menu mode/destination and settings survive restart; a second instance activates the first without a second tray/grab; desktop files validate; quit/relaunch works. |
| XFCE integration | Conflict detection is shown; decline is non-mutating; takeover backs up exact values; install/restore/uninstall preserve unrelated properties. A user change made after takeover is never overwritten. The sequence `takeover → restore → new user binding → takeover → restore` restores the new binding from the second cycle, not stale state. |
| Platform errors | Wayland/no-display/editor-missing/destination-failure paths are actionable and do not silently fall back. |

Xvfb is not present, so display-independent tests run headlessly and display tests
run against the current authorized `:0` session using temporary probe windows,
clipboard readers, editor helpers, and transactional restoration traps. These
are project-owned test peers and are mandatory; they are not reported as
external-hardware gaps.
