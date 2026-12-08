# Contributing to Light OS

## Current project stage

Light OS is at the architecture and foundation stage. The first priority is a reproducible Linux base and a testable architecture. Do not add placeholder implementations that appear functional but do not control real system services.

## Engineering rules

- Keep Linux host and Android runtime responsibilities separate.
- Prefer small components with explicit interfaces.
- Keep privileged operations out of UI processes.
- Document architecture changes and their trade-offs.
- Include tests for bug fixes and new behaviour.
- Never claim hardware support without testing on the named device.
- Record upstream source revisions and license obligations.
- Avoid unrelated changes in a commit.
- Do not copy code from other projects without checking its license and compatibility.

## Before submitting a change

1. Explain the problem and intended behaviour.
2. Identify affected components and trust boundaries.
3. Add or update tests.
4. Run relevant formatting, static and functional checks.
5. Document limitations and hardware requirements.
6. Include logs or reproducible steps for failures.

## Commit guidance

Use concise messages with a clear scope, for example:

- `docs: define Android session boundary`
- `build: add Debian base image pipeline`
- `desktop: implement launcher search`
- `test: add boot smoke test`

A pull request should state what was actually tested and on which architecture or device.
