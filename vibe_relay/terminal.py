"""События эстафеты -> строки терминала."""

from __future__ import annotations

from typing import List, Optional, Tuple

from . import ui
from .events import AgentEvent, Event, Notice
from .i18n import t

Line = Tuple[str, Optional[str]]

_LEVELS = {"dim": "dim", "good": "green", "warn": "yellow", "bad": "red", "title": "bold", "cyan": "cyan",
           "alert": "alert"}
_ROLES = {"system": "dim", "raw": "dim", "thinking": "dim", "error": "yellow"}


def lines(event: Event) -> List[Line]:
    if isinstance(event, Notice):
        return [(event.text, _LEVELS.get(event.level))]
    return _agent_lines(event)


def _agent_lines(event: AgentEvent) -> List[Line]:
    if event.type == "text":
        return [(event.text, _ROLES.get(str(event.data.get("role"))))]
    if event.type == "tool_use":
        return [("  ▸ " + event.text, "dim")]
    if event.type == "tool_error":
        return [("  ✗ " + event.text, "yellow")]
    if event.type == "retry":
        return [(event.text, "yellow")]
    if event.type == "result":
        return [(event.text, "dim" if event.data.get("ok") else "red")] if event.text else []
    if event.type == "qa_status":
        return _qa_lines(event)
    return []  # rate_limit: рядом всегда идёт Notice с временем разблокировки


def _qa_lines(event: AgentEvent) -> List[Line]:
    data = event.data
    status = data.get("status")
    if data.get("check"):
        time = ui.human_duration((data.get("duration_ms") or 0) / 1000)
        if status == "running":
            return [(t("qa.running", name=data["check"], command=data["command"]), "dim")]
        if status == "passed":
            return [(t("qa.passed", name=data["check"], time=time), "green")]
        if data.get("timed_out"):
            head = t("qa.timeout", name=data["check"], time=time)
        else:
            head = t("qa.failed", name=data["check"], code=data.get("exit_code"), time=time)
        tail = str(data.get("tail") or "").splitlines()[-12:]
        out: List[Line] = [(head, "red")]
        return out + [("      " + line, "dim") for line in tail]
    return [(event.text, {"running": "cyan", "passed": "green", "failed": "yellow"}.get(str(status), "dim"))]


def show(event: Event) -> None:
    for text, style in lines(event):
        ui.say(text, style)
