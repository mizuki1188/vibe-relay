"""QA-гейт: vibe сам запускает проверки проекта и не верит отметке [x] на слово."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from . import proc
from .events import AgentEvent, Sink
from .i18n import t
from .limits import strip_ansi
from .project_config import Check, QaPlan
from .store import write_atomic
from .tasks import Task

STATE_NAME = "qa_state.json"
TAIL_LINES = 60
TAIL_CHARS = 6000
LINE_CHARS = 400

# Лог проверки попадает в HANDOFF.md, а он в git: похожее на ключи вырезается.
_SECRET_RES = [
    re.compile(r"\b(?:sk|pk|rk)[-_](?:live[-_]|test[-_]|ant[-_]|proj[-_])?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),
]


def redact(text: str) -> str:
    for pattern in _SECRET_RES:
        text = pattern.sub("[…]", text)
    return text


@dataclass
class CheckResult:
    name: str
    command: str
    exit_code: Optional[int]
    duration_ms: int
    tail: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass
class QaReport:
    status: str  # passed | failed | skipped
    results: List[CheckResult] = field(default_factory=list)
    source: str = ""

    @property
    def failed(self) -> List[CheckResult]:
        return [result for result in self.results if not result.ok]

    def names(self, only_failed: bool = False) -> str:
        return ", ".join(result.name for result in (self.failed if only_failed else self.results))

    def failure_text(self) -> str:
        """Лог упавших проверок для HANDOFF.md и промпта."""
        parts = []
        for result in self.failed:
            code = "timeout" if result.timed_out else "exit code %s" % result.exit_code
            parts.append("$ %s  (%s)\n%s" % (result.command, code, result.tail))
        return "\n\n".join(parts).strip()

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "source": self.source, "results": [asdict(item) for item in self.results]}


def run_checks(plan: QaPlan, folder: Path, agent: str, emit: Sink, log_path: Optional[Path] = None,
               interrupt: Optional[Callable[[], Optional[str]]] = None) -> QaReport:
    """Запускает все проверки подряд: агенту полезен полный список того, что упало."""
    if not plan.enabled or not plan.checks:
        emit(AgentEvent("qa_status", agent, t("qa.none"), {"status": "skipped"}))
        return QaReport("skipped", [], plan.source)
    emit(AgentEvent("qa_status", agent, t("qa.start", source=plan.source),
                    {"status": "running", "source": plan.source, "checks": plan.commands()}))
    report = QaReport("passed", [], plan.source)
    for check in plan.checks:
        emit(AgentEvent("qa_status", agent, "", {"status": "running", "check": check.name, "command": check.command}))
        result = run_check(check, folder, log_path, interrupt)
        report.results.append(result)
        emit(AgentEvent("qa_status", agent, "", {
            "status": "passed" if result.ok else "failed", "check": check.name, "command": check.command,
            "exit_code": result.exit_code, "duration_ms": result.duration_ms, "timed_out": result.timed_out,
            "tail": result.tail if not result.ok else "",
        }))
    if report.failed:
        report.status = "failed"
    return report


def run_check(check: Check, folder: Path, log_path: Optional[Path] = None,
              interrupt: Optional[Callable[[], Optional[str]]] = None) -> CheckResult:
    """Команда идёт через оболочку: в AGENTS.md пишут «npm test && npm run lint»."""
    started = time.monotonic()
    tail: Deque[str] = deque(maxlen=TAIL_LINES)
    # CI=1 отключает интерактивные и watch-режимы vitest, jest и подобных.
    process = proc.spawn(check.command, str(folder), proc.child_env(CI="1"), shell=True)
    timed_out = False
    log = open(log_path, "a", encoding="utf-8", newline="\n") if log_path else None
    try:
        if log:
            log.write("$ %s\n" % check.command)
        try:
            for line in proc.stream(process, None, interrupt, check.timeout):
                line = strip_ansi(line).rstrip()
                if log:
                    log.write(line + "\n")
                if line:
                    tail.append(line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + "…")
            process.wait(timeout=5)
        except proc.Interrupted as exc:
            if exc.reason != "timeout":
                raise
            timed_out = True
        finally:
            proc.kill_tree(process, grace=2)  # заодно убирает забытые проверкой фоновые процессы
        if log:
            log.write("# exit: %s\n\n" % ("timeout" if timed_out else process.returncode))
    finally:
        if log:
            log.close()
    text = redact("\n".join(tail))
    if len(text) > TAIL_CHARS:
        text = "…" + text[-TAIL_CHARS:]
    code = None if timed_out else process.returncode
    return CheckResult(check.name, check.command, code, int((time.monotonic() - started) * 1000), text, timed_out)


class QaMemory:
    """Помнит последний провал каждой задачи, чтобы передать лог и в следующем запуске vibe."""

    def __init__(self, log_dir: Path) -> None:
        self.path = log_dir / STATE_NAME

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, task: Task) -> Optional[Dict[str, Any]]:
        item = self._load().get(task.key)
        return item if isinstance(item, dict) else None

    def remember(self, task: Task, agent: str, report: QaReport) -> None:
        data = self._load()
        data[task.key] = {"agent": agent, "at": time.time(), "label": task.label, "text": report.failure_text(),
                          "checks": report.names(only_failed=True)}
        self._save(data)

    def forget(self, task: Task) -> None:
        data = self._load()
        if data.pop(task.key, None) is not None:
            self._save(data)

    def all(self) -> Dict[str, Any]:
        return self._load()

    def _save(self, data: Dict[str, Any]) -> None:
        write_atomic(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
