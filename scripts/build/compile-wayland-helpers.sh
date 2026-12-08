#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -Eeuo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
GENERATED_DIR="${1:?generated directory required}"
INCLUDES_DIR="${2:?chroot includes directory required}"
PROTOCOL_XML="/usr/share/wayland-protocols/staging/ext-workspace/ext-workspace-v1.xml"
mkdir -p -- "${GENERATED_DIR}" "${INCLUDES_DIR}/usr/bin"
for command in wayland-scanner cc; do
    command -v "${command}" >/dev/null 2>&1 || {
        printf 'Missing Debian build dependency: %s\n' "${command}" >&2
        exit 2
    }
done
[[ -r "${PROTOCOL_XML}" ]] || {
    printf 'Missing protocol XML: %s\n' "${PROTOCOL_XML}" >&2
    exit 2
}
wayland-scanner client-header "${PROTOCOL_XML}" "${GENERATED_DIR}/ext-workspace-v1-client-protocol.h"
wayland-scanner private-code "${PROTOCOL_XML}" "${GENERATED_DIR}/ext-workspace-v1-protocol.c"
cc -std=c11 -O2 -Wall -Wextra -Wno-unused-parameter \
    -I"${GENERATED_DIR}" \
    "${ROOT_DIR}/desktop/light-shell/light-workspaces.c" \
    "${GENERATED_DIR}/ext-workspace-v1-protocol.c" \
    -lwayland-client -o "${INCLUDES_DIR}/usr/bin/light-workspaces"
TOPLEVEL_XML="${ROOT_DIR}/desktop/light-shell/protocols/wlr-foreign-toplevel-management-unstable-v1.xml"
[[ -r "${TOPLEVEL_XML}" ]] || {
    printf 'Missing protocol XML: %s\n' "${TOPLEVEL_XML}" >&2
    exit 2
}
wayland-scanner client-header "${TOPLEVEL_XML}" "${GENERATED_DIR}/wlr-foreign-toplevel-management-unstable-v1-client-protocol.h"
wayland-scanner private-code "${TOPLEVEL_XML}" "${GENERATED_DIR}/wlr-foreign-toplevel-management-unstable-v1-protocol.c"
cc -std=c11 -O2 -Wall -Wextra -Wno-unused-parameter \
    -I"${GENERATED_DIR}" \
    "${ROOT_DIR}/desktop/light-shell/light-toplevels.c" \
    "${GENERATED_DIR}/wlr-foreign-toplevel-management-unstable-v1-protocol.c" \
    -lwayland-client -o "${INCLUDES_DIR}/usr/bin/light-toplevels"
