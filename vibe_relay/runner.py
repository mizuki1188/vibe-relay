"""Запуск CLI-агента: поиск файла, живой вывод, лог, события."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Mapping, Optional, Sequence, Tuple

from . import adapters, proc, terminal
from .events import AgentEvent, Sink, Usage
from .i18n import t
from .limits import LimitDetector, LimitHit, strip_ansi
from .store import split_command
from .tasks import Task
from .ui import human_duration

LOG_DIR = ".vibe_logs"
WINDOWS_EXTENSIONS = (".exe", ".cmd", ".bat", ".com")


@dataclass
class RunResult:
    exit_code: int
    hit: Optional[LimitHit]
    log_path: Path
    usage: Usage
    duration_ms: int
    started_at: float
    interrupted: str = ""  # stop | switch | timeout | idle, если процесс остановил vibe


class AgentLaunchError(Exception):
    pass


def find_executable(name: str) -> Optional[str]:
    """Полный путь к CLI. На Windows предпочитает .exe/.cmd, а не sh-скрипт npm."""
    found = shutil.which(name)
    if os.name == "nt":
        if found and found.lower().endswith(WINDOWS_EXTENSIONS):
            return found
        for extension in WINDOWS_EXTENSIONS:
            candidate = shutil.which(name + extension)
            if candidate:
                return candidate
        return None
    return found


def agent_executable(agent_config: Mapping[str, Any]) -> Optional[str]:
    return find_executable(split_command(agent_config["command"])[0])


def build_argv(agent_config: Mapping[str, Any], prompt: str, prompt_file: str,
               executable: str) -> Tuple[List[str], Optional[str]]:
    """Возвращает (argv, текст для stdin или None).

    {prompt} заменяется текстом промпта, {prompt_file} путём к файлу с ним.
    Без этих меток промпт уходит в stdin.
    """
    args = split_command(agent_config["command"])[1:]
    if any("{prompt_file}" in arg for arg in args):
        return [executable] + [arg.replace("{prompt_file}", prompt_file) for arg in args], None
    if not any("{prompt}" in arg for arg in args):
        return [executable] + args, prompt
    if executable.lower().endswith((".cmd", ".bat")):
        # cmd.exe обрезает аргумент на переводе строки и раскрывает %VAR%,
        # поэтому .cmd получает короткую ссылку на файл с промптом.
        prompt = "Read the file %s and follow its instructions exactly." % prompt_file
    return [executable] + [arg.replace("{prompt}", prompt) for arg in args], None


def make_log_dir(project: Path) -> Path:
    path = Path(project) / LOG_DIR
    path.mkdir(exist_ok=True)
    ignore = path / ".gitignore"
    if not ignore.exists():
        # Папка игнорирует сама себя, даже если vibe init не запускали.
        ignore.write_text("*\n", encoding="utf-8")
    return path


def run_agent(name: str, agent_config: Mapping[str, Any], task: Task, prompt: str, project: Path,
              patterns: Tuple[Sequence[str], Sequence[str]], is_done: Callable[[], bool], emit: Sink,
              interrupt: Optional[Callable[[], Optional[str]]] = None,
              timeout: Optional[float] = None, idle_timeout: Optional[float] = None) -> RunResult:
    """Запускает агента и ждёт его. is_done() читает TASKS.md после завершения."""
    executable = agent_executable(agent_config)
    if not executable:
        raise AgentLaunchError(t("agent.not_found", name=split_command(agent_config["command"])[0]))

    logs = make_log_dir(project)
    base = _free_name(logs, "%s_%s_L%d" % (datetime.now().strftime("%Y%m%d-%H%M%S"), name, task.line_no))
    prompt_path = logs / (base + ".prompt.md")
    prompt_path.write_text(prompt, encoding="utf-8")
    log_path = logs / (base + ".log")
    prompt_ref = "%s/%s" % (LOG_DIR, prompt_path.name)
    argv, stdin_text = build_argv(agent_config, prompt, prompt_ref, executable)
    argv += adapters.extra_arguments(name, agent_config, project)
    if stdin_text is not None:
        stdin_text = adapters.stdin_text(name, agent_config, argv[1:], stdin_text)

    detector = LimitDetector(*patterns)
    adapter = adapters.create(name, agent_config, detector)
    started = time.time()
    try:
        process = proc.spawn(argv, str(project), proc.child_env(VIBE_RELAY_AGENT=name), stdin=True)
    except OSError as exc:
        raise AgentLaunchError(t("agent.launch_failed", agent=name, error=exc)) from exc

    raw_log = open(logs / (base + ".jsonl"), "w", encoding="utf-8", newline="\n") if adapter.raw_log else None
    interrupted = ""
    with open(log_path, "w", encoding="utf-8", newline="\n") as log:
        log.write(t("log.agent", agent=name, task=task.raw, command=subprocess.list2cmdline(argv),
                    start=datetime.now().isoformat(" ", "seconds")))

        def publish(events: Sequence[AgentEvent]) -> None:
            for event in events:
                for text, _style in terminal.lines(event):
                    log.write(strip_ansi(text) + "\n")
                emit(event)
            log.flush()

        def stop() -> Optional[str]:
            return (interrupt() if interrupt else None) or ("limit" if adapter.exhausted else None)

        try:
            for line in proc.stream(process, stdin_text, stop, timeout, idle_timeout):
                if raw_log:
                    raw_log.write(line + "\n")
                publish(adapter.feed(line))
            exit_code = process.wait()
        except proc.Interrupted as exc:
            # «limit»: CLI остановили мы, но причина в нём самом, дальше это обычный исчерпанный лимит.
            interrupted = "" if exc.reason == "limit" else exc.reason
            proc.kill_tree(process)
            exit_code = process.returncode if process.returncode is not None else -1
            log.write(t("log.interrupted"))
        except BaseException:
            proc.kill_tree(process)
            log.write(t("log.interrupted"))
            raise
        finally:
            if raw_log:
                raw_log.close()
        publish(adapter.close())
        duration = time.time() - started
        log.write(t("log.finished", code=exit_code, time=human_duration(duration)))
    hit = None if interrupted else detector.finish(exit_code, is_done(), time.time())
    return RunResult(exit_code, hit, log_path, adapter.usage, int(duration * 1000), started, interrupted)


def _free_name(folder: Path, base: str) -> str:
    """Две попытки за одну секунду не должны писать в один лог."""
    number = 1
    name = base
    while (folder / (name + ".log")).exists():
        number += 1
        name = "%s-%d" % (base, number)
    return name
