"""Starts the built app and checks that it is alive.

    python scripts/smoke_app.py path/to/vibe-relay[.exe] [--screenshot file.png]

In this order: a daemon of the right version came up, the window loaded and listens to
events (so CSP, CORS, the token and WebSocket work), and after the app is gone the daemon
stopped by itself. The data folder is temporary, your own settings are not touched.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibe_relay import __version__  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait(what, check, timeout):
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        result = check()
        if result:
            print("ok: %s, %.1f s" % (what, time.monotonic() - started), flush=True)
            return result
        time.sleep(0.25)
    raise SystemExit("gave up after %d s: %s" % (timeout, what))


def main():
    app = Path(sys.argv[1]).absolute()
    with tempfile.TemporaryDirectory(prefix="vibe smoke ", ignore_cleanup_errors=True) as folder:
        session = Path(folder) / ".vibe_relay" / "daemon.json"

        def state():
            try:
                info = json.loads(session.read_text("utf-8"))
                request = urllib.request.Request("http://127.0.0.1:%d/api/state" % info["port"],
                                                 headers={"Authorization": "Bearer " + info["token"]})
                with OPENER.open(request, timeout=3) as response:
                    return json.loads(response.read())
            except (OSError, ValueError):
                return None

        process = subprocess.Popen([str(app)], env=dict(os.environ, VIBE_RELAY_HOME=folder), stdin=subprocess.DEVNULL)
        try:
            found = wait("the daemon answers", state, 120)
            if found["version"] != __version__:
                raise SystemExit("the daemon is version %s, expected %s" % (found["version"], __version__))
            wait("the window listens to events", lambda: (state() or {}).get("listeners"), 60)
            if "--screenshot" in sys.argv:
                time.sleep(2)
                subprocess.run(["import", "-window", "root", sys.argv[sys.argv.index("--screenshot") + 1]], check=True)
            if process.poll() is not None:
                raise SystemExit("the app closed by itself with code %s" % process.returncode)
        finally:
            process.kill()
            process.wait()
        wait("the daemon stopped after the app", lambda: not session.exists() and state() is None, 40)


if __name__ == "__main__":
    main()
