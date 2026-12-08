# Ethereal User session (Android)

Status: **prototype**. Everything below is implemented in code and unit-tested where it can be
tested without hardware; it has **not** been run on a physical Light OS machine. The Android
runtime itself (Waydroid) is not bundled in the live image and must be installed separately.

## Model

Ethereal User is a separate Linux account (`ethereal`) with its own home directory (mode `0700`),
its own login session on its own virtual terminal (tty2), and its own Wayland compositor. Android
apps appear as Waydroid windows inside that session. The Normal User (`light`, tty1) keeps its own
session. This follows the isolation rules in `SECURITY.md`: Android data is never in the Linux home
directory, and neither account is root.

```
 tty1: light session (labwc + Light Shell)      tty2: ethereal session (labwc + Ethereal Shell)
          │   click Android icon                          ▲
          ▼                                               │ loginctl activate (seat switch only)
   PIN / password gate ──► light-ethereal-authd (root) ───┘
```

## Switching never stops anything

Both directions are a logind **seat switch** (`loginctl activate <session>`): the other session's
VT is brought forward. No process in either session is signalled, paused, or killed.

* Linux → Ethereal: `enter` starts the Ethereal login if it does not exist yet, otherwise reuses the
  running session (the Android apps keep their state).
* Ethereal → Linux: `leave` activates the Linux session; Ethereal keeps running in the background.
* The only operation that ends Ethereal is the explicit **Stop Android** action, which needs the PIN.

This is covered by tests that assert `enter`/`leave` never call terminate
(`tests/test_light_ethereal_auth.py::test_switching_never_terminates_either_session`).

**Hardware caveat (must be verified on devices):** processes keep running, but display, input and
audio device access follow the *active* seat session. Android audio and rendering may pause while
the other session is in front. Systemd's defaults (`KillUserProcesses=no`) keep both sessions alive;
do not change them.

## Authentication

* Credential: a 4–12 digit **PIN** (scrypt-hashed, stored root-only in `/var/lib/light-os`) or the
  Ethereal account's **password** (checked through PAM service `light-ethereal`).
* First use: set a PIN, confirmed with your own Linux account password.
* 5 free failures, then lockout of 30 s doubling to 15 min; the lockout survives daemon restarts.
* `light-ethereal-authd` authorises every request by the kernel-reported peer UID; only the `light`
  and `ethereal` accounts can talk to it.
* The Ethereal session **locks whenever it leaves the foreground** (logind `Active` property) and
  at start-up. A one-shot grant (valid 90 s, single use) lets the shell skip a second prompt right
  after a successful PIN entry in Linux. Reaching tty2 by keyboard (Ctrl+Alt+F2) without the PIN
  therefore shows the lock screen.

## Ethereal Shell

Home with swipeable icon pages (touch swipe, mouse wheel, arrow keys, page dots; one bottom row on wide
displays, a multi-row grid on phones/tablets), a navigation bar (Recents, Home, Back, search, app
drawer, dock and running apps, Linux switch, network/volume/battery/clock), an app drawer with
search, recents, and Quick Settings (Wi-Fi, Bluetooth, sound, mobile data, dark mode, airplane
mode, battery saver, lock, brightness, volume). Each control calls the real service
(`nmcli`, `bluetoothctl`, `wpctl`, `brightnessctl`, `powerprofilesctl`) and is disabled with a reason
when that service or hardware is missing; nothing is simulated.

## Known limits

* Android notifications are not bridged into the shell yet (deferred by the design specification).
* **Back** sends the Escape key to the focused window with `wtype`; Waydroid's mapping of Escape to
  Android Back is best-effort and must be verified.
* Android runtime lifecycle events are limited to what Waydroid exposes (see `light_android.py`).
* Android app categories, widgets and the Android-native Settings are not re-implemented; Settings
  opens Android's own app through Waydroid when installed.
* Waydroid needs kernel binder support and a root container service; neither is validated here.
