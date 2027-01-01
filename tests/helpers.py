"""Временный проект с поддельными claude и codex. Настоящие CLI не вызываются."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKE = Path(__file__).resolve().parent / "fake_agent.py"
FAKE_WORKER = Path(__file__).resolve().parent / "fake_worker.py"


def install_fakes(folder, script, names=("claude", "codex")):
    """Кладёт в папку поддельные CLI, которые отвечают указанным скриптом."""
    for name in names:
        if os.name == "nt":
            text = '@echo off\r\n"%s" "%s" %s %%*\r\n' % (sys.executable, script, name)
            # Кодировка cmd-файла должна совпадать с кодовой страницей консоли.
            (folder / (name + ".cmd")).write_bytes(b"@chcp 65001 >nul\r\n" + text.encode("utf-8"))
            # npm кладёт рядом sh-скрипт без расширения, запускать его нельзя.
            (folder / name).write_text("#!/bin/sh\nexit 9\n")
        else:
            path = folder / name
            path.write_text('#!/bin/sh\nexec "%s" "%s" %s "$@"\n' % (sys.executable, script, name), "utf-8")
            path.chmod(0o755)


class ProjectCase(unittest.TestCase):
    fake = FAKE  # какой поддельный агент отвечает за claude и codex

    def setUp(self):
        # Пробел и кириллица в пути: частый случай на Windows.
        self.temp = Path(tempfile.mkdtemp(prefix="vibe тест "))
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)
        self.home = self.temp / "home"
        self.home.mkdir()
        self.project = self.temp / "мой проект"
        self.project.mkdir()
        self.bin = self.temp / "bin"
        self.bin.mkdir()
        self.scenario = {}
        install_fakes(self.bin, self.fake)

    def env(self, **extra):
        env = dict(os.environ)
        env.pop("FORCE_COLOR", None)
        env.update(
            VIBE_RELAY_HOME=str(self.home),
            VIBE_LANG="ru",
            PYTHONPATH=str(ROOT),
            PATH=str(self.bin) + os.pathsep + env.get("PATH", ""),
            FAKE_CALLS=str(self.temp / "calls.json"),
            FAKE_SCENARIO=json.dumps(self.scenario),
            FAKE_DIR=str(self.temp / "calls"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=str(self.temp / "gitconfig"),
        )
        env.update(extra)
        return env

    def vibe(self, *args, code=0, cwd=None, **extra):
        result = subprocess.run(
            [sys.executable, "-m", "vibe_relay"] + list(args),
            cwd=str(cwd or self.project),
            env=self.env(**extra),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=90,
        )
        output = result.stdout.decode("utf-8")
        self.assertNotIn("Traceback", output)
        if code is not None:
            self.assertEqual(result.returncode, code, output)
        return output

    def git(self, *args, cwd=None):
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off", "-c", "user.name=t", "-c", "user.email=t@t"] + list(args),
            cwd=str(cwd or self.project), env=self.env(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        return result.stdout.decode("utf-8")

    def write(self, name, text, cwd=None):
        path = (cwd or self.project) / name
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, name):
        return (self.project / name).read_text(encoding="utf-8")

    def tasks(self, *lines):
        self.write("TASKS.md", "# TASKS\n\n" + "\n".join("- [ ] " + line for line in lines) + "\n")

    def calls(self):
        path = self.temp / "calls.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def agents_called(self):
        return [call["agent"] for call in self.calls()]

    def state(self):
        path = self.home / ".vibe_relay_state.json"
        return json.loads(path.read_text(encoding="utf-8"))["cooldowns"] if path.exists() else {}

    def edit_config(self, change):
        from vibe_relay import store

        path = self.home / store.CONFIG_NAME
        config = json.loads(json.dumps(store.DEFAULT_CONFIG))
        change(config)
        path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
