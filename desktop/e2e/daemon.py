"""Живой демон для сквозных тестов: настоящий код, поддельные агенты, временная папка.

Настройки приходят одной строкой JSON в первом аргументе, ответ одной строкой JSON в stdout.
Демон живёт, пока открыт stdin.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from tests.helpers import FAKE_WORKER, install_fakes  # noqa: E402

options = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
temp = Path(tempfile.mkdtemp(prefix="vibe-e2e "))
home, tools = temp / "home", temp / "bin"
home.mkdir()
tools.mkdir()
install_fakes(tools, FAKE_WORKER, options.get("agents", ["claude", "codex"]))
os.environ.update(
    VIBE_RELAY_HOME=str(home), FAKE_DIR=str(temp / "calls"), GIT_CONFIG_NOSYSTEM="1",
    GIT_CONFIG_GLOBAL=str(temp / "gitconfig"), PATH=str(tools) + os.pathsep + os.environ.get("PATH", ""))
# Иначе демон добавит к PATH настоящие CLI из оболочки входа.
os.environ.pop("SHELL", None)

from vibe_relay import i18n, server  # noqa: E402
from vibe_relay.events import Usage  # noqa: E402
from vibe_relay.telemetry import Attempt, Telemetry  # noqa: E402


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=e2e", "-c", "user.email=e2e@localhost", *args], cwd=str(folder), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_project(name, files, repo):
    folder = temp / name
    folder.mkdir()
    for path, text in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text.replace("{python}", sys.executable), "utf-8")
    if repo:
        git(folder, "init", "-q", "-b", "main")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "start")
    return folder


def seed_history(folders, days):
    """Расход за прошлые дни. Числа случайные, но одинаковые от запуска к запуску."""
    dice, store = random.Random(7), Telemetry()
    shares = {"claude": 1.0, "codex": 0.8, "antigravity": 0.35}
    for day in range(days):
        for number in range(dice.randint(3, 9) if day % 7 not in (5, 6) else dice.randint(0, 3)):
            agent = dice.choices(list(shares), list(shares.values()))[0]
            status = dice.choices(["success", "qa_failed", "limit", "error"], [74, 12, 9, 5])[0]
            size = dice.uniform(0.4, 2.2)
            reported = agent == "claude"
            usage = Usage(int(9000 * size), int(5200 * size), int(210000 * size), int(16000 * size) if reported else None,
                          cost_usd=round(0.34 * size, 4) if agent != "antigravity" else None,
                          cost_source="reported" if reported else "estimated" if agent == "codex" else None, turns=dice.randint(4, 40))
            first = status in ("success", "qa_failed") and dice.random() < 0.85
            store.record(Attempt(
                id="seed-%d-%d" % (day, number), project=str(dice.choice(folders)), branch="", task_key="k%d" % number,
                task_label=dice.choice(["[code] Cart totals", "[test] Checkout tests", "[arch] Payment flow", "[code] Order email"]),
                tag="code", agent=agent, started_at=time.time() - day * 86400 - dice.uniform(0, 3600) - 60,
                duration_ms=int(dice.uniform(60, 900) * 1000), status=status, exit_code=0, usage=usage,
                qa_status={"success": "passed", "qa_failed": "failed"}.get(status, ""), qa_first=first, checks=[]))


if options.get("config"):
    (home / ".vibe_relay_config.json").write_text(json.dumps(options["config"]), "utf-8")
folders = [make_project(item["name"], item.get("files", {}), item.get("repo", True)) for item in options.get("projects", [])]
if options.get("history"):
    seed_history(folders, options["history"])

i18n.set_language("en")
daemon = server.Daemon(0, [options.get("origin", "http://127.0.0.1:4173")])
ids = {folder.name: daemon.workspace.add_project(str(folder), False, None).id for folder in folders}


def stop_with_parent():
    while sys.stdin.buffer.read(4096):
        pass
    daemon.stop()


threading.Thread(target=stop_with_parent, daemon=True).start()
daemon.serve(lambda: print(json.dumps({"port": daemon.port, "token": daemon.token, "folder": str(temp), "projects": ids}), flush=True))
shutil.rmtree(temp, ignore_errors=True)
