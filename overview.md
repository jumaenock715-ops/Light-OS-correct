# Light OS — System Architecture

**Status:** The Linux foundation and first Light Shell prototype are implemented. Headless Labwc/GTK integration tests pass in CI; physical-machine boot, hardware behaviour and real portal/user-service activation remain pending.

## 1. System model

Light OS has a Linux host system and a managed Android environment. They share physical hardware but do not share unrestricted process privileges or application data.

    LIGHT OS
    NORMAL USER                         ETHEREAL USER
    Light Shell                         Ethereal Launcher
    Taskbar / Launcher                  Android System UI
    Linux Settings                      Android Settings
    Linux applications                  Android applications
           |                                      |
    Wayland session                       Android framework
    Native Linux services                 ART / system services
           |                                      |
    Linux host services                   Managed Android runtime
    systemd / D-Bus / PipeWire            Binder / namespaces / HAL
           |                                      |
           +---------- Permission-checked bridges+
                      Files / clipboard / audio
                      notifications / input
                                  |
                       Linux kernel and drivers

This is the target architecture, not a claim that all components already exist.

## 2. Linux host

The host is responsible for boot, hardware, storage, networking, users, security policy, updates, recovery and the native Linux desktop.

Current implementation direction:

- Debian GNU/Linux 13 (Trixie) for the AMD64 development image.
- systemd for service supervision and boot.
- Wayland for the display protocol.
- labwc as the initial wlroots-based compositor.
- GTK 4 and GTK 4 Layer Shell for the first Light Shell implementation.
- PipeWire and WirePlumber for host audio.
- D-Bus for Linux service communication.

The compositor is separate from Light Shell. A shell crash must not require replacing the compositor or rebooting the host.

The current shell includes a stable-ID taskbar window list, title refresh, focus and window-state actions, per-output panel surfaces, four workspace shortcuts, a protocol-based active-workspace indicator, and persistent Recents. Headless CI verifies two panel surfaces and exercises live GTK windows through the compositor; physical display hotplug and hardware behaviour remain pending. Window-to-workspace membership is not implemented.

## 3. Normal User session

The first implementation is in desktop/light-shell/light_shell.py.

Implemented in source:

- Continuous bottom Wayland layer-shell panel.
- Centered application launcher with live search through installed desktop entries.
- Native application launching through GIO.
- Terminal shortcut using foot.
- Host clock.
- Wi-Fi state and toggle through NetworkManager (nmcli).
- Volume adjustment through PipeWire's wpctl.
- Neutral Wayland background through swaybg.
- Taskbar window listing with focus, minimize, maximize, restore and close through a `wlr-foreign-toplevel-management` helper (`light-toplevels`), with stable per-window IDs and per-output membership.
- Four workspace shortcuts and active-workspace indication through `wtype` and an `ext-workspace-v1` client. Light Shell persists workspace-identity-to-panel-slot mappings. It uses compositor protocol IDs when available and otherwise uses the four deterministic workspace names defined in Light OS's labwc configuration (needed because Debian Trixie's labwc 0.8.3 does not assign protocol IDs to its workspaces); unknown ID-less workspaces use a session-only numeric-name fallback.
- Persistent Recents list of up to twelve application IDs.

Not yet implemented:

- Window-to-workspace membership.
- Full Settings application.
- Notification daemon and grouped actionable notifications.
- Brightness, Bluetooth, battery and display controls.
- Power menu and session lifecycle supervision.

A control must not be shown as operational unless it reads and changes real host state.

## 4. Ethereal User session

Ethereal User is a managed Android environment with a distinct Android user/data space and its own application lifecycle. The current prototype of its session, authentication gate and shell is described in [Ethereal session](ethereal-session.md).

It requires, as applicable to the target device:

- Android framework and system services.
- ART runtime and Android package manager.
- Binder IPC and required kernel support.
- Android permissions and application sandboxing.
- Graphics, audio, input, camera, sensors, power and networking adaptation.
- Android home screen, app drawer, Settings, Quick Settings and notification shade.
- Session persistence and lifecycle management.

A container-based Android runtime may be suitable on some x86-64 systems. It must not be assumed to work on ARM64 phones or tablets without device-specific work. AOSP device builds and vendor hardware adaptation may be necessary on mobile devices.

Google Mobile Services, Play Store distribution, certification, hardware attestation and proprietary application dependencies are separate matters. Basic APK compatibility does not guarantee these services or every Android application will work.

## 5. Session manager

A host-side session manager will coordinate:

- Starting, stopping, pausing and resuming Android.
- Switching visible sessions without confusing the two user environments.
- Android runtime health checks and restart policy.
- Resource limits and battery-aware background behaviour.
- Display, input and audio focus transitions.
- Clean shutdown and recovery after runtime failure.

Keeping Android alive in the background is a policy goal, not an unconditional promise. Memory pressure, battery state and user settings may require pausing or stopping it.

## 6. Integration bridges

Cross-environment communication must use narrow, documented interfaces.

| Bridge | Required behaviour |
|---|---|
| Files | Explicit shared locations, access checks and safe file-picker integration |
| Clipboard | Controlled text and supported image transfer; no unrestricted host access |
| Notifications | Deliver Android notifications to the host panel without duplicate ownership |
| Audio | Route streams and handle device changes and focus |
| Display | Coordinate resolution, rotation, scaling and multi-display behaviour |
| Input | Keyboard, pointer, touch, stylus and navigation handling |
| Network | Deliberate connectivity sharing and isolation policy |
| Hardware | Permission-checked access to supported cameras, sensors and other devices |

Each bridge needs an interface specification, failure handling and tests before it is treated as complete.

## 7. Security and identity

The Linux host is authoritative for hardware and system administration. Android applications must not receive unrestricted host root access. Android app data must remain separate from Linux home directories. Cross-environment access must be mediated, logged where appropriate and revocable.

See SECURITY.md.

## 8. Architecture decisions still open

1. Android implementation strategy per architecture and device class.
2. Kernel baseline and required Android kernel features.
3. Long-term compositor and shell process architecture.
4. ARM64 boot chain, firmware and vendor driver strategy.
5. Android graphics and audio integration strategy.
6. Installer and partitioning model for each supported device class.
7. Update, rollback and recovery design.
8. Supported device matrix and minimum hardware requirements.

## 9. Design rule

Prefer a small number of well-defined services with explicit APIs over a monolithic shell. Keep UI code separate from privileged system operations. Every privileged operation must have a defined caller, authorization rule, error path and test.
