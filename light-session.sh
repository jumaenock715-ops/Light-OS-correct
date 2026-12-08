# Start the Light OS desktop on the first virtual terminal only.
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${SSH_CONNECTION:-}" ] \
   && [ "$(tty 2>/dev/null)" = "/dev/tty1" ] \
   && [ "$(id -un)" = "light" ] && command -v light-session >/dev/null 2>&1; then
    exec light-session
fi
