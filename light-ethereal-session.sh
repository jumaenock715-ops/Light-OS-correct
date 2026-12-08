# Start the Ethereal User session on the second virtual terminal only, for the ethereal account.
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${SSH_CONNECTION:-}" ] \
   && [ "$(tty 2>/dev/null)" = "/dev/tty2" ] \
   && [ "$(id -un)" = "ethereal" ] && command -v light-ethereal-session >/dev/null 2>&1; then
    exec light-ethereal-session
fi
