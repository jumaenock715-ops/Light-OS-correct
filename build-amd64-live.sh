#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -Eeuo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG_DIR="${ROOT_DIR}/build/live-build/amd64/config"
OUTPUT_DIR="${ROOT_DIR}/out"
WORK_DIR="${OUTPUT_DIR}/live-amd64"
ISO_NAME="Light-OS-amd64-live.iso"
for command in lb rsync sha256sum file xorriso install; do
    if ! command -v "${command}" >/dev/null 2>&1; then
        printf 'Required command not found: %s\n' "${command}" >&2
        exit 2
    fi
done
if [[ "${EUID}" -ne 0 ]]; then
    printf 'Run this build as root (for example: sudo %s).\n' "$0" >&2
    exit 2
fi
if [[ ! -d "${CONFIG_DIR}" ]]; then
    printf 'Missing live-build configuration: %s\n' "${CONFIG_DIR}" >&2
    exit 2
fi
printf '%s\n' '==> Preparing clean AMD64 build workspace'
rm -rf -- "${WORK_DIR}"
mkdir -p -- "${WORK_DIR}" "${OUTPUT_DIR}"
rsync -a -- "${CONFIG_DIR}/" "${WORK_DIR}/config/"
INCLUDES="${WORK_DIR}/config/includes.chroot"
# Compile Wayland helpers in Debian Trixie, never against arbitrary host headers/libraries.
GENERATED_DIR="${WORK_DIR}/generated-wayland"
mkdir -p -- "${GENERATED_DIR}" "${INCLUDES}/usr/bin"
if [[ -f /.dockerenv || "${LIGHT_OS_BUILD_CONTAINER:-0}" == "1" ]]; then
    bash "${ROOT_DIR}/scripts/build/compile-wayland-helpers.sh" "${GENERATED_DIR}" "${INCLUDES}"
else
    command -v docker >/dev/null 2>&1 || {
        printf 'Docker is required to compile Wayland helpers in a Debian Trixie container.\n' >&2
        exit 2
    }
    REL_GENERATED="${GENERATED_DIR#"${ROOT_DIR}/"}"
    REL_INCLUDES="${INCLUDES#"${ROOT_DIR}/"}"
    docker run --rm --volume "${ROOT_DIR}:/workspace" --workdir /workspace debian:trixie \
        bash -euo pipefail -c '
            apt-get update
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
                gcc libc6-dev libwayland-dev libwayland-bin wayland-protocols
            bash scripts/build/compile-wayland-helpers.sh "$1" "$2"
        ' _ "${REL_GENERATED}" "${REL_INCLUDES}"
fi
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_shell.py" "${INCLUDES}/usr/lib/light-os/light_shell.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_android.py" "${INCLUDES}/usr/lib/light-os/light_android.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_settings.py" "${INCLUDES}/usr/lib/light-os/light_settings.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_theme.py" "${INCLUDES}/usr/lib/light-os/light_theme.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_side_panel.py" "${INCLUDES}/usr/lib/light-os/light_side_panel.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_notifications.py" "${INCLUDES}/usr/lib/light-os/light_notifications.py"
install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/light_alerts.py" "${INCLUDES}/usr/lib/light-os/light_alerts.py"
# Ethereal User (Android): shell modules, gate service, separate session, units and PAM service.
for module in light_ethereal.py light_ethereal_auth.py light_ethereal_authd.py light_ethereal_client.py \
              light_ethereal_logind.py light_ethereal_model.py light_ethereal_unlock.py light_hostcmd.py; do
    install -D -m 0644 "${ROOT_DIR}/desktop/light-shell/${module}" "${INCLUDES}/usr/lib/light-os/${module}"
done
install -D -m 0755 "${ROOT_DIR}/desktop/ethereal/light-ethereal-session" "${INCLUDES}/usr/bin/light-ethereal-session"
install -D -m 0755 "${ROOT_DIR}/desktop/ethereal/light-ethereal-shell" "${INCLUDES}/usr/bin/light-ethereal-shell"
install -D -m 0755 "${ROOT_DIR}/desktop/ethereal/light-ethereal-ctl" "${INCLUDES}/usr/bin/light-ethereal-ctl"
install -D -m 0755 "${ROOT_DIR}/desktop/ethereal/labwc/autostart" "${INCLUDES}/etc/xdg/light-ethereal/labwc/autostart"
install -D -m 0644 "${ROOT_DIR}/desktop/ethereal/labwc/rc.xml" "${INCLUDES}/etc/xdg/light-ethereal/labwc/rc.xml"
install -D -m 0644 "${ROOT_DIR}/desktop/ethereal/light-ethereal-session.sh" "${INCLUDES}/etc/profile.d/light-ethereal-session.sh"
install -D -m 0644 "${ROOT_DIR}/desktop/ethereal/light-ethereal-tty.service" "${INCLUDES}/etc/systemd/system/light-ethereal-tty.service"
install -D -m 0644 "${ROOT_DIR}/desktop/ethereal/light-ethereal-authd.service" "${INCLUDES}/etc/systemd/system/light-ethereal-authd.service"
install -D -m 0644 "${ROOT_DIR}/desktop/ethereal/pam-light-ethereal" "${INCLUDES}/etc/pam.d/light-ethereal"
install -D -m 0755 "${ROOT_DIR}/desktop/labwc/autostart" "${INCLUDES}/etc/xdg/labwc/autostart"
install -D -m 0644 "${ROOT_DIR}/desktop/labwc/rc.xml" "${INCLUDES}/etc/xdg/labwc/rc.xml"
install -D -m 0755 "${ROOT_DIR}/desktop/session/light-session" "${INCLUDES}/usr/bin/light-session"
install -D -m 0755 "${ROOT_DIR}/desktop/session/light-shell" "${INCLUDES}/usr/bin/light-shell"
install -D -m 0644 "${ROOT_DIR}/desktop/session/light-os.desktop" "${INCLUDES}/usr/share/wayland-sessions/light-os.desktop"
# Enable the live image user to enter Light OS automatically on tty1.
install -D -m 0644 "${ROOT_DIR}/desktop/session/autologin.conf" "${INCLUDES}/etc/systemd/system/getty@tty1.service.d/override.conf"
install -D -m 0644 "${ROOT_DIR}/desktop/session/light-session.sh" "${INCLUDES}/etc/profile.d/light-session.sh"
# Select the GTK and wlroots portal implementations for the LightOS session.
install -D -m 0644 "${ROOT_DIR}/desktop/session/lightos-portals.conf" "${INCLUDES}/usr/share/xdg-desktop-portal/portals.conf"
cd -- "${WORK_DIR}"
printf '%s\n' '==> Configuring Debian 13 (Trixie) live-build'
lb config \
    --mode debian \
    --distribution trixie \
    --architectures amd64 \
    --binary-images iso-hybrid \
    --archive-areas "main contrib non-free-firmware" \
    --debian-installer false \
    --apt-recommends false \
    --bootappend-live "boot=live components username=light hostname=light-os locales=en_US.UTF-8 keyboard-layouts=us console=tty0 console=ttyS0,115200n8" \
    --iso-application "Light OS" \
    --iso-publisher "Light OS Project" \
    --iso-volume "LIGHT_OS_01"
printf '%s\n' '==> Building live ISO (this can take some time)'
lb build
BUILT_ISO="${WORK_DIR}/live-image-amd64.hybrid.iso"
if [[ ! -s "${BUILT_ISO}" ]]; then
    printf 'Expected ISO was not produced: %s\n' "${BUILT_ISO}" >&2
    printf 'Build directory contents:\n' >&2
    find "${WORK_DIR}" -maxdepth 2 -type f -printf '%P\n' >&2 || true
    exit 1
fi
FINAL_ISO="${OUTPUT_DIR}/${ISO_NAME}"
install -m 0644 -- "${BUILT_ISO}" "${FINAL_ISO}"
printf '%s\n' '==> Validating ISO image'
file "${FINAL_ISO}"
xorriso -indev "${FINAL_ISO}" -toc
# Store a relocatable checksum: the ISO is downloaded into a different path
# by CI and by users, so never embed the build container's absolute path.
(
    cd -- "${OUTPUT_DIR}"
    sha256sum -- "${ISO_NAME}" | tee "${ISO_NAME}.sha256"
)
printf '\nBuild complete: %s\n' "${FINAL_ISO}"
