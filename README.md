# Light OS

Light OS is a lightweight Linux-based operating system project with a separate Android environment called **Ethereal User**. The Linux environment is the **Normal User**. The current base is Debian 13 (Trixie); the current image workflow targets AMD64. ARM64/mobile support remains a device-enablement programme, not an established compatibility claim.

## Repository layout

- `desktop/light-shell/` — GTK 4 Light Shell, launcher, taskbar, Control Centre, notifications, theme and Ethereal UI modules.
- `desktop/labwc/` — Normal User labwc configuration and session autostart.
- `desktop/session/` — Light OS Wayland session descriptor and session entry points.
- `desktop/ethereal/` — Ethereal session scripts, authentication service, PAM and labwc configuration.
- `desktop/light-shell/protocols/` — vendored Wayland protocol XML.
- `build/live-build/amd64/config/` — AMD64 live-build package list and chroot hooks.
- `scripts/build/` — Debian Trixie Wayland helper compiler and live-image build.
- `scripts/ci/` — documentation, session, compositor and smoke-test validators.
- `tests/` — Python unit tests.
- `docs/` — architecture and development roadmap.

The repository uses one canonical copy of each source file. GitHub Actions workflows live only in `.github/workflows/`.

## Normal User desktop

The current Light Shell implementation includes:

- A continuous bottom panel with application/window entries, workspace controls, system indicators and a launcher entry point.
- A centred launcher with search, Recents, installed applications, Settings shortcut and Power menu.
- Per-monitor panel surfaces and compositor-driven workspace/window tracking.
- An independent right-side Control Centre.
- NetworkManager Wi-Fi state and controls, PipeWire volume controls, appearance preferences and Do Not Disturb controls.
- A freedesktop.org notification service with actionable notifications and persistent SQLite history (bounded to the latest 100 entries).
- labwc Wayland session integration and session environment export.

The Control Centre currently exposes only controls backed by implemented host services. It must not present unavailable brightness, battery or Bluetooth operations as functional. Full device Settings is not complete: `light_settings.py` currently provides settings/state support, not the finished Settings application and all of its pages.

## Ethereal User

Ethereal User is a separately authenticated Android-oriented session prototype. The repository contains:

- A home-screen and application-drawer UI prototype.
- A bottom navigation surface.
- A right-side Quick Settings prototype.
- PIN/password gate and separate Linux account/session scripts.
- A Waydroid adapter for compatible host configurations.

This is not yet a complete Android platform or a verified Android implementation for ARM phones/tablets. The Android framework, Binder/kernel integration, vendor hardware adaptation, complete Settings, full notification shade, and cross-environment bridges remain incomplete. Screen Recorder, Smart View and media-output controls must not be described as complete until implemented and tested against real backends.

## Build and development

The current image build is Debian 13 Trixie AMD64. It is intentionally not run by ordinary CI pushes; the ISO workflow is manually dispatched.

Required build host: Linux with Docker, or a Debian Trixie build container with the packages documented in the workflow.

Run source tests locally:

```sh
PYTHONPATH=desktop/light-shell python3 -m py_compile desktop/light-shell/*.py
PYTHONPATH=desktop/light-shell python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 scripts/ci/validate_desktop_controls.py
python3 scripts/ci/validate_docs.py
```

Run the graphical headless smoke test in Debian Trixie with the dependencies listed in `.github/workflows/smoke.yml`:

```sh
PYTHONPATH=desktop/light-shell bash scripts/ci/smoke_labwc.sh
```

Build the AMD64 live image only when deliberately requested:

```sh
sudo bash scripts/build/build-amd64-live.sh
```

The resulting ISO and SHA-256 file are written under `out/`.

## Verification boundaries

A passing unit test verifies only the behaviour covered by that test. A passing headless Labwc smoke test verifies the tested graphical session in the CI container; it does not prove physical-device display, touch, suspend/resume, Wi-Fi, audio, Android runtime or vendor-driver compatibility. No physical-device qualification is claimed by this repository.

QEMU/virtual-machine boot testing is not part of the current acceptance process. Physical testing is required before declaring a device supported.

## Project status

See [the development roadmap](docs/roadmap.md), [the system overview](docs/architecture/overview.md), [the Linux foundation](docs/architecture/linux-foundation.md), and [the Ethereal session architecture](docs/architecture/ethereal-session.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
