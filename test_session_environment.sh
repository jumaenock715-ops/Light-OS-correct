#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
mkdir -p "${WORK}/bin" "${WORK}/runtime"
chmod 700 "${WORK}/runtime"
cat >"${WORK}/bin/dbus-run-session" <<'STUB'
#!/bin/sh
[ "${1:-}" = "--" ] && shift
exec "$@"
STUB
cat >"${WORK}/bin/labwc" <<'STUB'
#!/bin/sh
printf '%s\n' "${XDG_CURRENT_DESKTOP:-}" "${XDG_SESSION_DESKTOP:-}" "${XDG_SESSION_TYPE:-}" >"${LIGHT_SESSION_CAPTURE}"
STUB
cat >"${WORK}/bin/dbus-update-activation-environment" <<'STUB'
#!/bin/sh
printf '%s\n' "$@" >"${LIGHT_ENV_ARGS}"
printf '%s\n' "${WAYLAND_DISPLAY:-}" "${XDG_CURRENT_DESKTOP:-}" "${XDG_SESSION_DESKTOP:-}" "${XDG_SESSION_TYPE:-}" "${XDG_RUNTIME_DIR:-}" >"${LIGHT_ENV_CAPTURE}"
STUB
cat >"${WORK}/bin/swaybg" <<'STUB'
#!/bin/sh
exit 0
STUB
cat >"${WORK}/bin/light-shell" <<'STUB'
#!/bin/sh
exit 0
STUB
chmod +x "${WORK}/bin/"*
export PATH="${WORK}/bin:${PATH}"
export XDG_RUNTIME_DIR="${WORK}/runtime"
export LIGHT_SESSION_CAPTURE="${WORK}/session"
sh "${ROOT}/desktop/session/light-session"
grep -qx 'LightOS' "${WORK}/session"
grep -qx 'light-os' "${WORK}/session"
grep -qx 'wayland' "${WORK}/session"
export WAYLAND_DISPLAY=wayland-test
export XDG_CURRENT_DESKTOP=LightOS XDG_SESSION_DESKTOP=light-os XDG_SESSION_TYPE=wayland
export LIGHT_ENV_ARGS="${WORK}/args" LIGHT_ENV_CAPTURE="${WORK}/activation-env"
sh "${ROOT}/desktop/labwc/autostart"
grep -qx -- '--systemd' "${WORK}/args"
grep -qx 'WAYLAND_DISPLAY' "${WORK}/args"
grep -qx 'XDG_CURRENT_DESKTOP' "${WORK}/args"
grep -qx 'wayland-test' "${WORK}/activation-env"
grep -qx 'LightOS' "${WORK}/activation-env"
printf 'SESSION ENVIRONMENT TEST PASS\n'
