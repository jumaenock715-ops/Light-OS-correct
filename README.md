# Light Shell — desktop foundation milestone

Light Shell is the host-side panel and launcher for the Normal User session.

## Desktop design implementation (Complete Desktop Design Specification)

- **Taskbar:** one continuous, translucent bar centred at the bottom of every monitor (anchored to the bottom edge only, so the compositor centres a content-sized surface). Left to right: launcher icon, pinned and running applications with icons, the Ethereal User (Android) button, which opens the PIN/password gate and switches seats, network/volume indicators, workspace buttons, clock (tooltip shows the date) and the Control Centre button.
- **Pinned applications:** stored in `~/.local/state/light-os/pinned-apps.json` (terminal pinned on first run when installed). Right-click or long-press an entry, or an application in the launcher, to pin or unpin. A pinned app that is running is represented by its live window; clicking the active window minimises it and clicking a minimised window restores it.
- **Launcher:** centred floating surface with always-visible search (Enter opens the first match), a Recent row (opens or restores), the scrollable Applications list with a Running badge, and built-in Settings and Power shortcuts. Power offers Shut down, Restart (both ask for confirmation) and Sleep through `systemctl`. Escape clears the search, then closes; clicking outside closes. Opening and closing cross-fade.
- **Control Centre:** slides in from the right, closes on Escape or when it loses focus (clicking outside), and now includes a real Mute toggle and the current volume read from PipeWire.
- **Ethereal User:** the phone icon opens a PIN/password gate (first use: set a PIN, confirmed with your Linux password). It switches to the separate `ethereal` session without stopping either side. See [Ethereal session](../../docs/architecture/ethereal-session.md).
- **Settings shortcut:** launches `light-os-settings` if installed; otherwise it says so. The Settings application itself is not implemented.

## Current implementation

- GTK 4 application running as a Wayland layer-shell surface.
- Continuous bottom panel reserves its screen area from maximized windows.
- Centered launcher with Recents, Search and Apps views; recent application choices persist in the user session state directory.
- Applications launch through registered desktop entries using GIO.
- Live taskbar window list uses a persistent Light OS client for the wlroots foreign-toplevel protocol. Each live protocol handle receives a unique session-local window ID; title and app-ID changes do not change that identity, and focus, minimize, restore, maximize and close requests target the exact protocol handle rather than matching text. A per-window action menu exposes those controls. Minimized, maximized and fullscreen state changes update the taskbar entry; the menu enables only actions that make sense for the current state.
- Four labwc workspaces can be selected from the panel using `wtype` virtual-keyboard events or with Super+1–4. Super+Shift+1–4 sends the active window to a workspace without switching to it.
- The panel's active-workspace marker is read from the `ext-workspace-v1` Wayland protocol by the `light-workspaces` helper; it is not inferred from the last button clicked. The helper captures each compositor-provided workspace ID separately from its display name. Light Shell persists identity-to-panel-slot assignments in `~/.local/state/light-os/workspace-identities.json`, so a renamed workspace retains its panel slot when the compositor supplies a stable ID. The protocol makes IDs optional, and Debian Trixie's labwc 0.8.3 currently creates these workspaces without protocol IDs; Light OS therefore assigns deterministic identities using the four explicit workspace names in its own labwc configuration. Unknown ID-less workspaces use a non-persistent numeric-name fallback. The helper is compiled during the ISO build against Debian's `wayland-protocols` and `libwayland-client`.
- Terminal button starts foot; clock displays host local time.
- The taskbar Control Centre button opens an independent right-edge layer-shell surface on that monitor, not a popover attached to the taskbar.
- Control Centre has separate Quick Settings and Notifications views. Network, Bluetooth, Sound, Appearance and Do Not Disturb sections expand in place; Wi-Fi and Bluetooth state are read from NetworkManager and BlueZ and their radio controls issue real service commands.
- Volume controls adjust the default PipeWire sink through wpctl. Appearance and accent preferences persist in the session settings file.
- Light Shell owns the freedesktop.org notification service on the session D-Bus and advertises action support. Application-provided action buttons return selections through the standard ActionInvoked signal. Do Not Disturb suppresses normal-priority alerts while retaining history; critical-urgency notifications are exempt. Notification history is stored in a per-user SQLite database at $XDG_STATE_HOME/light-os/notifications.sqlite3 (or ~/.local/state/light-os/notifications.sqlite3), survives logout/reboot, is restricted to the current user, and is bounded to the latest 100 entries. Replacement, dismissal and Clear All update the durable history; notifications are grouped by application.
- labwc starts a neutral swaybg background and the shell at session startup.

Window tracking requires the packaged `light-toplevels` helper and a compositor exposing `zwlr_foreign_toplevel_manager_v1`. If the helper exits or the compositor protocol connection drops, Light Shell clears stale window entries and automatically restarts the tracker with a bounded 2–30 second backoff; only one retry timer and one tracker process are allowed at a time. Panel workspace buttons use packaged `wtype` to emit Super+number key events through the Wayland virtual-keyboard protocol; the labwc keyboard bindings remain the fallback. The active marker polls the compositor's `ext-workspace-v1` state every two seconds and therefore also follows keyboard-driven workspace changes. Each panel shows every tracked window reported on that monitor in a horizontally scrollable taskbar region. The tracker allocates one record per live compositor window and has no fixed window-count ceiling (allocation failure is reported and that individual handle is skipped). Windows spanning multiple outputs appear on each corresponding panel; before the compositor reports output membership, a window is temporarily shown on the primary panel only. Output connector names are resolved from wl_output metadata and updated when outputs are hotplugged. Each window receives a unique session-local identity tied to its live compositor protocol handle; the identity remains unchanged when its title or app ID changes, and disappears when the compositor closes that handle. These IDs are not persistent across shell/compositor restarts because the protocol does not provide a durable cross-session identifier. Per-window workspace membership is not yet exposed by the current panel. The workspace helper now records each ext-workspace group, its member outputs (using wl_output connector names), and the workspaces assigned to that group. The panel's active-workspace tooltip reports the outputs sharing that workspace group. Debian Trixie's labwc 0.8.3 currently creates one workspace group shared across its outputs, so all connected displays share the same active workspace set; it does not provide independent per-monitor workspace sets. Light Shell now creates a separate bottom layer-shell panel for each connected GDK monitor and listens for monitor additions/removals. Each panel has its own workspace controls, clock, window list and launch/Quick Settings entry points. Workspace highlighting is resolved against the compositor group containing that panel's output connector; controls only claim an active workspace when that group is the compositor's active group. On Debian Trixie's Labwc 0.8.3, all outputs currently share one group, so every monitor correctly reflects the same active workspace set. Each panel owns its own launcher popover and independent right-edge Control Centre layer-shell window. The Control Centre opens on the monitor whose taskbar button was clicked. Launcher content and recent-app state are synchronized from the shell's shared app model; Wi-Fi and Bluetooth state is refreshed across all panel-local controls.

Controls report unavailable when their host command or service is missing. No fake battery, brightness, Bluetooth, or notification controls are exposed yet.

## Runtime requirements

- Wayland compositor implementing zwlr_layer_shell_v1 and zwlr_foreign_toplevel_management_v1 (labwc is the initial compositor).
- GTK 4, PyGObject and GTK 4 Layer Shell introspection/shared library.
- The compiled `light-toplevels` and `light-workspaces` Wayland clients, `wtype`, NetworkManager, PipeWire/wpctl, foot and swaybg.

## Starting a development session

The current image does not yet include a graphical login manager. After logging in on a text console as the live user, start the desktop with:

    light-session

labwc starts the background and Light Shell from its system session autostart file. The Wayland session descriptor is installed for use by a display manager when one is added.

To run only the shell inside an existing compatible Wayland session:

    light-shell

## Current limitations

- The taskbar window region is horizontally scrollable and displays all windows reported for that monitor; the compositor helper dynamically tracks live windows without a fixed count limit. Each entry uses a unique session-local ID bound to a live foreign-toplevel protocol handle; titles and app IDs are display metadata only, never identity or focus selectors. IDs are discarded when a handle closes and are regenerated on a new shell/compositor session.
- The current panel tracks the active workspace but does not yet show each window's workspace membership. Window state feedback is driven by compositor events; physical interaction and multi-monitor popover placement remain unverified.
- Output-to-workspace-group membership is read from ext-workspace-v1. Each connected monitor receives a panel surface and its workspace controls are associated with the group containing that monitor's connector. Debian labwc 0.8.3 places all outputs in one shared group, so independent per-monitor workspaces are not available with this compositor configuration. Monitor hotplug also creates/removes the corresponding panel-local popovers. Hotplug handling, popover placement and interaction still require physical multi-monitor testing.
- Stable identity uses compositor protocol IDs when available, otherwise the deterministic Light OS workspace names configured for the four labwc desktops. Unknown ID-less workspaces fall back to numeric names for the current session only. Runtime verification on physical hardware remains pending.
- Android notification bridging remains future work: the Waydroid adapter has no Android NotificationListenerService or tested transport into the host session. Action metadata is session-only and is not restored from persistent history. This is not the full Settings application.
- Wi-Fi changes depend on NetworkManager policy and user authorization.
- The experimental Waydroid adapter is packaged as an isolated provider module but is not connected to the Normal User launcher or presented as the Ethereal User environment. The full Android framework, home screen, Settings, Quick Settings, notifications and session switching remain unimplemented.
- Runtime interaction has not yet been validated on physical hardware.

## Validation

    python3 -m py_compile desktop/light-shell/light_shell.py
    light-workspaces


Light Shell runs host utility commands asynchronously so workspace, Wi-Fi, and volume operations do not block the GTK event loop. Volume adjustments are capped at the normal 100% level. Window title-only changes do not trigger a full taskbar widget rebuild.
