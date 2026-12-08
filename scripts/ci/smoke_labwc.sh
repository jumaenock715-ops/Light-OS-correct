#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Boots labwc headless, starts Light Shell, waits for its test marker.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"

if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
    exec dbus-run-session -- bash "${BASH_SOURCE[0]}" "$@"
fi

OUT="${SMOKE_OUT:-${ROOT}/smoke-out}"
WORK="$(mktemp -d)"
mkdir -p "${OUT}" "${WORK}/bin" "${WORK}/labwc" "${WORK}/run"
chmod 700 "${WORK}/run"
export XDG_RUNTIME_DIR="${WORK}/run"
export XDG_STATE_HOME="${WORK}/state"
export PATH="${WORK}/usr/bin:${WORK}/bin:${PATH}"

pids=()
cleanup() {
    for pid in "${pids[@]:-}"; do kill "${pid}" 2>/dev/null || true; done
    rm -rf -- "${WORK}"
}
trap cleanup EXIT
fail() { printf 'SMOKE FAIL: %s\n' "$*" >&2; exit 1; }

# Compile using the same Debian Trixie toolchain as the live image build.
gen="${WORK}/gen"
bash "${ROOT}/scripts/build/compile-wayland-helpers.sh" "${gen}" "${WORK}"

# Compositor: repo rc.xml, empty autostart (the shell is started below).
cp "${ROOT}/desktop/labwc/rc.xml" "${WORK}/labwc/rc.xml"
: > "${WORK}/labwc/autostart"
export WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=2 WLR_RENDERER=pixman
export WLR_LIBINPUT_NO_DEVICES=1 GDK_BACKEND=wayland GSK_RENDERER=cairo
labwc -C "${WORK}/labwc" >"${OUT}/labwc.log" 2>&1 &
pids+=($!)

for _ in $(seq 1 50); do
    [[ -S "${XDG_RUNTIME_DIR}/wayland-0" ]] && break
    kill -0 "${pids[0]}" 2>/dev/null || { cat "${OUT}/labwc.log" >&2; fail "labwc exited early"; }
    sleep 0.2
done
[[ -S "${XDG_RUNTIME_DIR}/wayland-0" ]] || fail "no Wayland socket after 10s"
export WAYLAND_DISPLAY=wayland-0
export GTK_A11Y=none

# Match the production labwc autostart background so screenshot artifacts
# represent the real Light OS session rather than wlroots' black fallback.
swaybg -c '#101827' >"${OUT}/swaybg.log" 2>&1 &
pids+=($!)
sleep 0.5

# Shell, using its built-in test hook.
marker="${OUT}/shell.marker"
rm -f "${marker}"
LIGHT_OS_TEST_MODE=1 LIGHT_OS_TEST_MARKER="${marker}" \
    python3 "${ROOT}/desktop/light-shell/light_shell.py" >"${OUT}/shell.log" 2>&1 &
shell_pid=$!
pids+=("${shell_pid}")

for _ in $(seq 1 100); do
    [[ -s "${marker}" ]] && break
    kill -0 "${shell_pid}" 2>/dev/null || { cat "${OUT}/shell.log" >&2; fail "shell exited early"; }
    sleep 0.2
done
[[ -s "${marker}" ]] || { cat "${OUT}/shell.log" >&2; fail "shell never wrote its marker"; }
grep -q 'panel=constructed' "${marker}" || fail "panel not constructed"
grep -q 'launcher=visible' "${marker}" || fail "launcher did not become visible"
grep -q 'launcher-layout=centered-layer' "${marker}" || fail "launcher is not using the centred layer surface"
grep -q 'quick-panel=constructed' "${marker}" || fail "right-side Control Centre not constructed"
grep -q 'notifications=constructed' "${marker}" || fail "notification surface not constructed"
grep -q 'panels=2' "${marker}" || fail "expected a panel surface on both headless monitors"

sleep 3   # let the 2s workspace poll and the window tracker run at least once
kill -0 "${shell_pid}" 2>/dev/null || fail "shell died after startup"
if grep -q 'Traceback' "${OUT}/shell.log"; then
    cat "${OUT}/shell.log" >&2; fail "Python traceback in shell log"
fi
light-workspaces | python3 -c 'import json,sys; d=json.load(sys.stdin); assert len(d["workspaces"])==4, d' \
    || fail "expected 4 workspaces from the compositor"
python3 "${ROOT}/scripts/ci/test_window_tracker.py" || fail "window tracker behavior test failed"
bash "${ROOT}/scripts/ci/test_session_environment.sh" || fail "session environment behavior test failed"

# The visual artifact is part of acceptance: capture the visible production
# launcher and both monitor panels, rather than only checking construction.
command -v grim >/dev/null 2>&1 || fail "grim is required for the graphical screenshot"
grim "${OUT}/screenshot.png" || fail "could not capture the Light Shell screenshot"
python3 - "${OUT}/screenshot.png" <<'PY'
import pathlib, struct, sys
path = pathlib.Path(sys.argv[1])
data = path.read_bytes()
if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
    raise SystemExit("SMOKE FAIL: screenshot is not a valid PNG")
width, height = struct.unpack(">II", data[16:24])
if width < 640 or height < 480:
    raise SystemExit(f"SMOKE FAIL: screenshot dimensions are too small: {width}x{height}")
print(f"SCREENSHOT PASS: {width}x{height}, {len(data)} bytes")
PY
python3 "${ROOT}/scripts/ci/test_notification_service.py" || fail "notification D-Bus service test failed"
python3 -m unittest tests.test_light_alerts -v || fail "notification alert policy/audio tests failed"
printf 'SMOKE PASS\n'
