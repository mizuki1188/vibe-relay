"""The stage for scripts/generate-demo-gif.mjs: the real daemon, a throwaway project and two fake agents.

    python scripts/generate-demo-gif.py           the daemon, started by the .mjs script
    python scripts/generate-demo-gif.py codex     a fake CLI, started by the daemon

Every step waits for its cue: a file that the .mjs script creates when the recording gets there.
No real CLI is called, no limits are spent, and the app's own code stays as it is.
"""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibe_relay import engine, handoff, project_init, server  # noqa: E402
from vibe_relay.events import Usage  # noqa: E402
from vibe_relay.telemetry import Attempt, Telemetry  # noqa: E402

LIMIT = "Rate limit reached. Try again in 2h 15m."
TASKS = """\
# TASKS.md: backlog

- [x] [arch] plan the game loop
- [ ] [code] add background music
"""
JOURNAL = """\
# HANDOFF.md: shift handoff journal

<!-- vibe:journal -->

## %s · claude · [arch] plan the game loop
- **Done:** the plan is in docs/loop.md
- **Next step:** take the next task
"""
FILES = {
    "TASKS.md": TASKS,
    "HANDOFF.md": JOURNAL % (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M"),
    "docs/loop.md": "# Game loop\n",
    "src/game.js": "export const tick = () => {};\n",
    "test.js": 'console.log("3 passed");\n',
    "package.json": '{ "name": "demo-app", "private": true, "scripts": { "test": "node test.js" } }\n',
}


def cue(name):
    """Waits until the recording gets to this step."""
    path = Path(os.environ["VIBE_DEMO_CUES"]) / name
    while not path.exists():
        time.sleep(0.02)


# ---------------------------------------------------------------- fake agents


def say(event):
    print(json.dumps(event), flush=True)


def codex():
    """codex exec --json: starts the task and runs into its limit."""
    def item(**data):
        say({"type": "item.completed", "item": data})

    cue("codex-reads")
    item(type="agent_message", text="Reading AGENTS.md and HANDOFF.md.")
    cue("codex-writes")
    Path("src/audio.js").write_text("export const music = new Audio('theme.ogg');\n", "utf-8")
    item(type="file_change", id="1", changes=[{"kind": "add", "path": "src/audio.js"}])
    cue("codex-limit")
    item(type="error", message=LIMIT)
    sys.exit(1)


def claude():
    """claude -p --output-format stream-json: finishes the same task."""
    cue("claude-reads")
    say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Codex stopped halfway. Continuing from HANDOFF.md."}]}})
    cue("claude-finishes")
    with open("src/audio.js", "a", encoding="utf-8") as file:
        file.write("music.loop = true;\n")
    tasks = Path("TASKS.md")
    tasks.write_text(tasks.read_text("utf-8").replace("[ ]", "[x]"), "utf-8")
    handoff.add_entry(Path("HANDOFF.md"), "claude", "[code] add background music",
                      [("Done", "the music plays in a loop"), ("Files", "src/audio.js")])
    say({"type": "result", "result": "Done", "num_turns": 6, "duration_ms": 48000})


# ---------------------------------------------------------------- daemon


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=demo", "-c", "user.email=demo@localhost", *args], cwd=str(folder), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_project(folder):
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    project_init.create_files(folder, False, "en")
    rules = folder / "AGENTS.md"
    rules.write_text(rules.read_text("utf-8").replace("**Tests:** `...`", "**Tests:** `npm test`"), "utf-8")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "start")


def seed_week(folder):
    """Made-up spending, so that the chart in Command Center is not empty. The same numbers on every run."""
    dice, store = random.Random(4), Telemetry()
    for number in range(38):
        agent, size = dice.choice(["claude", "claude", "codex"]), dice.uniform(0.3, 1.8)
        store.record(Attempt(
            id="seed-%d" % number, project=str(folder), task_key="k%d" % number, task_label="[code] demo", tag="code", agent=agent,
            started_at=time.time() - 3600 - dice.uniform(0, 6) * 86400, duration_ms=int(200000 * size), status="success", exit_code=0,
            usage=Usage(int(9000 * size), int(5200 * size), int(210000 * size), None, cost_usd=round(0.34 * size, 4), cost_source="reported"),
            qa_status="passed", qa_first=True))


class Site(SimpleHTTPRequestHandler):
    """The built interface. On Windows the registry may call .js plain text, and then modules do not load."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def log_message(self, *args):
        pass


def main():
    temp = Path(tempfile.mkdtemp(prefix="vibe-demo-")).resolve()
    home, cues, project = temp / "home", temp / "cues", temp / "demo-app"
    for folder in (home, cues, project):
        folder.mkdir()
    os.environ.update(VIBE_RELAY_HOME=str(home), VIBE_DEMO_CUES=str(cues), VIBE_LANG="en",
                      GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(temp / "gitconfig"))
    agents = {name: {"command": [sys.executable, str(Path(__file__).resolve()), name]} for name in ("claude", "codex")}
    agents["codex"]["output"] = "codex-json"
    (home / ".vibe_relay_config.json").write_text(json.dumps({"agents": agents}), "utf-8")
    make_project(project)
    seed_week(project)

    site = ThreadingHTTPServer(("127.0.0.1", 0), partial(Site, directory=str(ROOT / "desktop" / "dist")))
    threading.Thread(target=site.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % site.server_port
    daemon = server.Daemon(0, [url])
    session = daemon.workspace.add_project(str(project), False, None)

    # The relay hands the task over within milliseconds. Here it waits for the cue, so that there is time to read.
    choose = engine.Engine.choose

    def choose_on_cue(self, task, cooldowns, avoid=()):
        if "codex" in cooldowns:
            session.active = {}
            session.publish("run", session.run_state())
            cue("handoff")
        return choose(self, task, cooldowns, avoid)

    engine.Engine.choose = choose_on_cue

    def stop_with_parent():
        while sys.stdin.buffer.read(4096):
            pass
        daemon.stop()

    threading.Thread(target=stop_with_parent, daemon=True).start()
    daemon.serve(lambda: print(json.dumps({
        "site": url, "port": daemon.port, "token": daemon.token, "project": str(project), "cues": str(cues), "limit": LIMIT}), flush=True))
    shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    {"codex": codex, "claude": claude}.get(sys.argv[1] if len(sys.argv) > 1 else "", main)()
