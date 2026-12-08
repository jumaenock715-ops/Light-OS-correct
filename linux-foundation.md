# Linux Foundation Baseline

## First supported build target

The first executable target is an AMD64 live image intended for physical-machine testing. Virtual boot testing is not part of the current validation plan. This allows the boot chain, kernel, userspace and service configuration to be validated on compatible x86-64 hardware without depending on a specific phone vendor's bootloader or firmware.

ARM64 mobile support remains a separate device-enablement track. An AMD64 image is not expected to boot on an ARM64 phone.

## Distribution baseline

- Distribution: Debian GNU/Linux 13, codename Trixie.
- Build method: Debian live-build.
- Image type: hybrid ISO for optical/USB boot.
- Architecture: AMD64.
- Init and service manager: systemd.
- Device discovery: udev (provided by the systemd/udev package set).
- Service IPC: D-Bus.
- Network management: NetworkManager.
- Package management for the installed system: APT.

The build uses Debian's Trixie archive areas `main`, `contrib` and `non-free-firmware`. Firmware inclusion is intended to improve hardware detection; it does not guarantee support for every adapter or device.

## Why a live image first

A live image gives us a repeatable way to validate the kernel, userspace and the current Light Shell prototype before introducing disk partitioning, an installer or the Android environment. The same artifact can be written to USB and booted on compatible x86-64 hardware.

The first image is a development environment. Persistent installation, secure user provisioning, disk encryption, update/rollback and recovery are not yet implemented.

## Build reproducibility

At this stage the build tracks the Debian Trixie repositories. This makes it easier to receive current security fixes, but a later build may resolve newer package versions. Before release engineering, the project must:

1. Pin an immutable Debian snapshot timestamp.
2. Save the resolved package manifest and versions.
3. Record the live-build and debootstrap versions.
4. Generate and publish SHA-256 checksums.
5. Rebuild from the same inputs and compare outputs where deterministic output is feasible.

## First acceptance gate

The first Linux foundation milestone is accepted only after the generated ISO boots on a physical AMD64 machine and the checks in [the AMD64 live-image test guide](../installation/amd64-live-image.md) pass. Successful CI image creation alone is insufficient.
