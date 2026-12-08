# Light OS Development Roadmap

A milestone is complete only when its acceptance tests pass and evidence is recorded.

## L0 — Foundations

### L0.1: Repository and build foundation
- [x] Create independent Light OS repository.
- [x] Establish project and architecture documentation.
- [ ] Pin an immutable Debian package snapshot and record the package manifest.
- [x] Add coding standards and dependency policy.
- [x] Add CI for documentation and desktop static checks.
- [x] Establish artifact naming and SHA-256 output.

### L0.2: Bootable Linux base
- [x] Produce the first AMD64 live ISO through GitHub Actions.
- [ ] Boot the ISO on a physical AMD64 machine and verify the x86-64 target.
- [ ] Verify user creation, storage, network, logs and service supervision.

## L1 — Native Linux environment

### L1.1: Display and session
- [x] Add labwc Wayland compositor to the AMD64 image package set.
- [x] Add a Light OS Wayland session descriptor and labwc session configuration.
- [x] Add GTK 4 Layer Shell runtime dependencies.
- [ ] Validate session startup, display, keyboard and pointer in a real compositor session.
- [ ] Implement shell process supervision and crash recovery.
- [ ] Verify scaling, touch and rotation on supported hardware.

### L1.2: Desktop shell
- [x] Implement first continuous bottom panel as a Wayland layer surface.
- [x] Implement centered application launcher with Recents, Search and Apps views.
- [x] Persist recently launched applications across sessions.
- [x] Launch native apps through desktop entries.
- [x] Add host clock, terminal shortcut, NetworkManager Wi-Fi toggle and PipeWire volume controls.
- [x] Implement task/window listing and focus switching through the wlroots foreign-toplevel protocol.
- [x] Configure four workspaces, panel switching controls and keyboard shortcuts.
- [ ] Validate window focus and workspace switching in a real labwc session.
- [ ] Add full Quick Settings and a notification daemon/panel.
- [ ] Add a working power menu.
- [ ] Refine translucent launcher, animation and responsive layout.

### L1.3: Real system settings
- [ ] Network and Wi-Fi settings application.
- [ ] Display, brightness and orientation.
- [ ] Audio and output devices.
- [ ] Users and accounts.
- [ ] Security and permissions.
- [ ] Storage and system information.
- [ ] Application management.
- [ ] Power and battery information where hardware exposes it.

## L2 — Android / Ethereal environment

### L2.1: Runtime feasibility prototypes
- [ ] Build an x86-64 Android runtime proof of concept.
- [ ] Evaluate ARM64 strategy independently.
- [ ] Verify Binder, namespaces, graphics, audio, networking and input requirements.
- [ ] Record compatibility gaps and upstream licensing obligations.

### L2.2: Android session
- [ ] Start and stop Android from the Linux session manager.
- [ ] Boot to a functioning Android home screen.
- [ ] Install, launch, update and uninstall APKs.
- [ ] Verify Android app permissions and data isolation.
- [ ] Test runtime crash recovery without crashing the Linux host.

### L2.3: Ethereal interface
- [ ] Home screen and app drawer.
- [ ] Android Settings.
- [ ] Quick Settings and notification shade.
- [ ] Navigation and application lifecycle controls.

## L3 — Integration
- [ ] Session switching and background lifecycle policy.
- [ ] Permission-aware shared files.
- [ ] Clipboard bridge.
- [ ] Notification bridge and duplicate-delivery prevention.
- [ ] Audio routing and focus.
- [ ] Display, rotation and input transitions.
- [ ] Network policy.
- [ ] Hardware access policy.

## L4 — Installation, updates and recovery
- [ ] Installer for each explicitly supported platform.
- [ ] Partitioning and bootloader documentation.
- [ ] Update and rollback mechanism.
- [ ] Recovery environment.
- [ ] Integrity checks and checksums.
- [ ] Data-preserving upgrade tests.

## L5 — Device qualification and release

Each device must have its own support record covering boot, display, touch, storage, Wi-Fi, Bluetooth, audio, camera, sensors, suspend/resume, charging, thermal behaviour and Android compatibility.

No device is declared supported solely because its CPU architecture matches.

## Release gates

A stable release must pass repeated boot/shutdown, installation/recovery, suspend/resume where supported, Linux desktop and application tests, Android lifecycle and isolation tests, cross-environment integration tests, security review and update/rollback tests.
