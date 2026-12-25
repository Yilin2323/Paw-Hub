#!/bin/bash
set -eu
cd "$(dirname "$0")"
python=/opt/anaconda3/bin/python3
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
"$python" -B -c '
import app, secrets
app.app.secret_key = secrets.token_hex(32)
app.start_booking_reminder_scheduler()
app.socketio.run(app.app, host="127.0.0.1", port=5058, debug=False,
                 use_reloader=False, allow_unsafe_werkzeug=True)
' &
server=$!
tunnel=""
cleanup() {
    trap - EXIT INT TERM HUP
    if [[ -n "$tunnel" ]]; then kill "$tunnel" 2>/dev/null || true; fi
    kill "$server" 2>/dev/null || true
    wait || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM HUP
for ((i=0; i<60; i++)); do
    kill -0 "$server" 2>/dev/null || exit 1
    if curl -fsS --max-time 2 --noproxy '*' http://127.0.0.1:5058/ -o /dev/null 2>/dev/null; then
        echo "Copy the full address inside the Cloudflare box below. Press Control+C to stop both."
        "$cloudflared" tunnel --url http://127.0.0.1:5058 --protocol http2 &
        tunnel=$!
        while kill -0 "$server" 2>/dev/null && kill -0 "$tunnel" 2>/dev/null; do sleep 1; done
        exit 0
    fi
    sleep 0.5
done
echo "Paw Hub did not start in time."
exit 1
