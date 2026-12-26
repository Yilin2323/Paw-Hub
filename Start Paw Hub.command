#!/bin/bash
set -eu
cd "$(dirname "$0")"
python=/opt/anaconda3/bin/python3
if [[ -x .venv/bin/python ]]; then python=.venv/bin/python; fi
cloudflared=/opt/homebrew/bin/cloudflared
[[ -x "$python" && -x "$cloudflared" ]] || { echo "Check the Python and cloudflared paths in this launcher."; exit 1; }
"$python" -B -c '
import socket
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", 5058))
    except OSError:
        raise SystemExit("Port 5058 is busy. Stop the previous Paw Hub server first.")
'
umask 077
logs="$HOME/Library/Logs/PawHub"
mkdir -p "$logs"
fail() {
    printf '\n%s\nLogs are in %s\n' "$1" "$logs"
    exit 1
}
echo "Starting Paw Hub and checking the public link..."
"$python" -B -c '
import app, secrets
app.app.secret_key = secrets.token_hex(32)
app.start_booking_reminder_scheduler()
app.socketio.run(app.app, host="127.0.0.1", port=5058, debug=False,
                 use_reloader=False, allow_unsafe_werkzeug=True)
' >"$logs/server.log" 2>&1 &
server=$!
tunnel=""
cleanup() {
    trap - EXIT INT TERM HUP
    if [[ -n "$tunnel" ]]; then kill "$tunnel" 2>/dev/null || true; fi
    kill "$server" 2>/dev/null || true
    wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM HUP
for ((i=0; i<60; i++)); do
    kill -0 "$server" 2>/dev/null || fail "Paw Hub stopped during startup."
    if curl -fsS --max-time 2 --noproxy '*' http://127.0.0.1:5058/ -o /dev/null 2>/dev/null; then
        "$cloudflared" tunnel --url http://127.0.0.1:5058 --protocol http2 >"$logs/tunnel.log" 2>&1 &
        tunnel=$!
        running() {
            kill -0 "$server" 2>/dev/null && kill -0 "$tunnel" 2>/dev/null
        }
        deadline=$((SECONDS + 90))
        while running && (( SECONDS < deadline )); do
            url=$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$logs/tunnel.log" | head -1)
            if [[ -n "$url" ]] && curl -fsS --max-time 5 "$url" 2>/dev/null | grep -qi '<title>Paw Hub</title>'; then
                printf '\n========== PAW HUB PUBLIC URL ==========\n\n%s\n\n========================================\n' "$url"
                echo "Copy the link above to share Paw Hub."
                echo "Keep this window open. Press Control+C to stop."
                while running; do sleep 1; done
                fail "The server or tunnel stopped."
            fi
            sleep 1
        done
        fail "Could not verify the public link. Check your connection and try again."
    fi
    sleep 0.5
done
fail "Paw Hub did not start in time."
