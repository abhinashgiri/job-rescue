#!/usr/bin/env bash
# Starts the virtual display, the window manager, the VNC server (loopback only) and the
# app. If the display, the VNC server or the app ends, the container ends, so the host can
# restart it in a clean state.
set -euo pipefail

DATA="${JOBRESCUE_HOME:-/data}"
VNC_PORT="${JOBRESCUE_VNC_PORT:-5900}"
export DISPLAY="${DISPLAY:-:99}"
SCREEN="${DISPLAY#:}"
X_SOCKET="/tmp/.X11-unix/X${SCREEN}"

log() { echo "entrypoint: $*" >&2; }

# --- as root: hand the data volume to the app user, then drop to it ---------
if [ "$(id -u)" = 0 ]; then
  mkdir -p "$DATA" /tmp/.X11-unix
  chmod 1777 /tmp/.X11-unix
  # Hosts usually mount a new volume owned by root. Only wrong owners are touched.
  find "$DATA" ! -user app -exec chown -h app:app {} + || log "could not change the owner of everything in $DATA"
  exec gosu app "$0" "$@"
fi

# --- as the app user --------------------------------------------------------
umask 077
if [ ! -w "$DATA" ]; then
  log "$DATA is not writable by uid $(id -u); check the volume mount"
  exit 1
fi

# Left behind when a container was killed. Chromium's lock names the old container's host
# name, and with it Chromium would refuse to open the profile.
rm -f "/tmp/.X${SCREEN}-lock" "$X_SOCKET"
rm -f "$DATA"/browser-profile/Singleton{Lock,Cookie,Socket}

# The helpers have no use for the secrets in the environment.
HELPER=(env -u JOBRESCUE_PASSWORD -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN)

trap 'kill $(jobs -p) 2>/dev/null || true' EXIT

"${HELPER[@]}" Xvfb "$DISPLAY" -screen 0 1280x900x24 -nolisten tcp &
for _ in $(seq 100); do
  [ -S "$X_SOCKET" ] && break
  sleep 0.1
done
if [ ! -S "$X_SOCKET" ]; then
  log "the virtual display did not start"
  exit 1
fi

# Restarted when it ends, because its own desktop menu has an Exit entry.
while true; do
  "${HELPER[@]}" openbox --sm-disable || true
  sleep 1
done &

"${HELPER[@]}" x11vnc -display "$DISPLAY" -localhost -rfbport "$VNC_PORT" \
  -forever -shared -nopw -noxdamage -quiet &

python -m jobrescue --server &
APP=$!

STOPPING=0
trap 'STOPPING=1; kill -TERM "$APP" 2>/dev/null || true' TERM INT

# Returns when the first child ends, or early when a stop signal arrives.
CODE=0
ENDED=""
wait -n -p ENDED || CODE=$?
if [ "$STOPPING" = 1 ]; then
  CODE=0
  wait "$APP" || CODE=$?
elif [ "${ENDED:-}" != "$APP" ]; then
  log "the display or the VNC server ended; stopping"
  kill -TERM "$APP" 2>/dev/null || true
  wait "$APP" || true
  CODE=1
fi
exit "$CODE"
