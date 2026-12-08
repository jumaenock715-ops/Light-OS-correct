# Light OS Security Policy

## Security objectives

Light OS combines a Linux host with an Android application environment. The security model must preserve host integrity while allowing deliberate, user-controlled integration.

## Trust boundaries

1. **Linux host:** controls boot, kernel, hardware, system services, user accounts and host storage.
2. **Linux applications:** run under ordinary Linux user permissions unless a specific, reviewed privilege is granted.
3. **Android runtime:** treated as a separate security domain with its own application sandbox and data store.
4. **Integration bridges:** narrow interfaces between environments. They must not become general-purpose privilege escalation paths.

## Mandatory rules

- Do not run the Android runtime or ordinary Android applications as host root.
- Do not expose the host root filesystem or Linux home directory wholesale to Android.
- Shared files must use explicitly configured paths and access checks.
- Clipboard and notification transfer must be mediated by host services.
- Privileged services must validate callers and inputs.
- Do not store credentials, signing keys or tokens in source code or CI logs.
- Pin or record third-party source revisions and licenses.
- Keep security-sensitive interfaces documented and tested.
- A failure in Android must not compromise the availability of the Linux host session.

## Threats to address

- Malicious or compromised Android applications attempting to access host data.
- Compromised bridge services.
- Malformed IPC messages and path traversal.
- Untrusted APKs and packages.
- Supply-chain compromise of build dependencies.
- Insecure update or rollback mechanisms.
- Device-specific firmware and driver vulnerabilities.

## Reporting vulnerabilities

Until a dedicated private reporting channel is established, do not publish exploit details or secrets in public issues. Report suspected vulnerabilities privately to the repository maintainers through GitHub's private vulnerability reporting feature if enabled.

## Status

This document establishes initial design requirements. It is not a completed security audit or a claim that current code is secure.

## Ethereal gate service

`light-ethereal-authd` runs as root with a deliberately small interface: status, enter, leave,
PIN setup and change, one-shot unlock grant, verify, and explicit stop. Requests are authorised by
peer UID, secrets are never logged, PINs are stored only as scrypt hashes in a root-only file, and
failed attempts are rate limited persistently. Switching between sessions never terminates either
one. See `docs/architecture/ethereal-session.md`.
