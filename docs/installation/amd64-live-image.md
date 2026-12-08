# AMD64 Linux Foundation — Live Image

## Purpose

The first Light OS image is a Debian 13 (Trixie) AMD64 live image. It is intended for initial boot and hardware discovery on a physical AMD64 computer. It is not yet an installer and does not contain the Android environment. The Light Shell is included, but its operation must be validated on target hardware.

## Included foundation

- Debian Linux kernel for AMD64.
- systemd and D-Bus.
- live-boot and live-config.
- NetworkManager and WPA supplicant.
- Basic network, storage, PCI and USB diagnostics.
- Common command-line administration tools.
- Free and selected non-free firmware packages.

The package list is maintained in `build/live-build/amd64/config/package-lists/light-os.list.chroot`.

## Build in Debian 13

Install the build dependencies:

```bash
sudo apt update
sudo apt install -y live-build debootstrap rsync xorriso squashfs-tools   debian-archive-keyring file
```

Clone the repository and run:

```bash
git clone https://github.com/jumaenock715-ops/Light-OS.git
cd Light-OS
sudo bash ./scripts/build/build-amd64-live.sh
```

The expected output is:

- `out/Light-OS-amd64-live.iso`
- `out/Light-OS-amd64-live.iso.sha256`

The build script deliberately deletes and recreates only `out/live-amd64`, its own temporary workspace. It does not modify source configuration.

## Build through GitHub Actions

Open the repository's **Actions** tab and run **Build AMD64 Linux foundation** using `workflow_dispatch`. A successful run publishes the ISO and SHA-256 checksum as workflow artifacts.

The build currently uses the Debian Trixie repositories at build time. It is therefore not yet bit-for-bit reproducible: package versions can change as Debian publishes updates. Pinning an immutable Debian snapshot and recording the full package manifest is a required follow-up before release builds.

## Boot on a physical AMD64 machine

1. Write `Light-OS-amd64-live.iso` to a USB drive using a trusted image-writing utility. This erases the selected USB drive.
2. Connect the USB drive to the test computer.
3. Open the machine's one-time boot menu and select the USB device.
4. Use the default Light OS live boot entry.
5. Record the machine model, CPU, RAM, firmware mode and any boot errors.

Do not install over an existing operating system during this initial test. Use the live session only; installation and disk partitioning are not part of this milestone.

The initial live session uses the live-config default account settings. Treat this as a disposable development image: do not store personal data or expose remote services. This image is not a secure daily-use installation.

## Initial acceptance checks

After boot, record the following:

```bash
uname -a
cat /etc/os-release
systemctl is-system-running
ip -brief address
ip route
lsblk
lspci
lsusb
dmesg --level=err,warn
```

Confirm that:
- The system boots to a usable live console.
- The kernel and systemd are running.
- The physical network adapter is detected and obtains connectivity when DHCP is available.
- The machine's storage and relevant hardware are detected.
- Shutdown and reboot complete cleanly.

Capture the machine configuration, boot screen and command output when reporting a failure. Do not mark the milestone complete until the ISO has been boot-tested, not merely built.
