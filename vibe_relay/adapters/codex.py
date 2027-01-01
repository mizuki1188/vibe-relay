"""Codex CLI: codex exec, обычный вывод или --json."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping

from ..events import AgentEvent
from ..i18n import t
from ..limits import LimitDetector, strip_ansi
from .base import JsonLinesAdapter, clip, describe_tool, first_line, number

_TOKENS_RE = re.compile(r"^\W*tokens used\W*([\d,._\s]*)$", re.IGNORECASE)
_RECONNECT_RE = re.compile(r"reconnect|retry", re.IGNORECASE)


class CodexAdapter(JsonLinesAdapter):
    def __init__(self, agent: str, config: Mapping[str, Any], detector: LimitDetector) -> None:
        super().__init__(agent, config, detector)
        self.raw_log = config.get("output") == "codex-json"
        self._total_next = False  # следующая строка это число токенов

    def feed(self, line: str) -> List[AgentEvent]:
        return super().feed(line) if self.raw_log else self._plain(line)

    def _plain(self, line: str) -> List[AgentEvent]:
        """Обычный вывод: в конце Codex печатает «tokens used» и общее число."""
        self.detector.feed(line)
        text = strip_ansi(line)
        match = _TOKENS_RE.match(text)
        digits = re.sub(r"\D", "", match.group(1) if match else text)
        if match:
            self._total_next = not digits
            if digits:
                self.usage.add(total_tokens=int(digits))
        elif self._total_next and text.strip():
            self._total_next = False
            if digits and not re.search(r"[^\d,._\s]", text):
                self.usage.add(total_tokens=int(digits))
        return [self.event("text", text)]

    def handle(self, kind: str, event: Dict[str, Any]) -> List[AgentEvent]:
        if kind in ("item.started", "item.updated", "item.completed"):
            return self._item(kind, event["item"])
        if kind == "turn.completed":
            self._count(event.get("usage") or {})
            self.usage.add(turns=1)
            return [self.event("result", t("event.turn_done"), ok=True)]
        if kind in ("turn.failed", "error"):
            error = event.get("error") if kind == "turn.failed" else event
            text = str((error or {}).get("message") or kind)
            self.detector.feed(text)
            if kind == "error" and _RECONNECT_RE.search(text):
                return [self.event("retry", t("event.retry_plain", text=first_line(text)))]
            self.detector.mark_failed()
            return [self.event("result", first_line(text, 400), ok=False)]
        return []

    def _item(self, kind: str, item: Dict[str, Any]) -> List[AgentEvent]:
        what = item.get("type")
        if what == "command_execution":
            if kind == "item.started":
                return [self.event("tool_use", describe_tool("Shell", item), tool="Shell", id=item.get("id"),
                                   input=clip(item.get("command") or ""))]
            if kind == "item.completed" and (item.get("status") == "failed" or item.get("exit_code")):
                output = str(item.get("aggregated_output") or "")
                last = output.strip().splitlines()[-1:] or ["exit code %s" % item.get("exit_code")]
                return [self.event("tool_error", first_line(last[0]), id=item.get("id"), output=clip(output[-4000:]),
                                   exit_code=item.get("exit_code"))]
            return []
        if what == "mcp_tool_call":
            name = "%s.%s" % (item.get("server"), item.get("tool"))
            if kind == "item.started":
                return [self.event("tool_use", describe_tool(name, item.get("arguments")), tool=name,
                                   id=item.get("id"), input=clip(item.get("arguments") or {}))]
            if kind == "item.completed" and item.get("error"):
                message = str(item["error"].get("message") or "")
                return [self.event("tool_error", first_line(message), id=item.get("id"), output=clip(message))]
            return []
        if kind != "item.completed":
            return []
        if what == "agent_message":
            return [self.event("text", str(item.get("text") or "").strip())] if item.get("text") else []
        if what == "reasoning":
            return [self.event("text", str(item.get("text") or "").strip(), role="thinking")] if item.get("text") else []
        if what == "file_change":
            changes = item.get("changes") or []
            names = ", ".join(str(change.get("path")) for change in changes)
            events = [self.event("tool_use", "Edit: " + first_line(names), tool="Edit", id=item.get("id"),
                                 input="\n".join("%s %s" % (c.get("kind"), c.get("path")) for c in changes))]
            if item.get("status") == "failed":
                events.append(self.event("tool_error", first_line(names), id=item.get("id")))
            return events
        if what == "web_search":
            return [self.event("tool_use", describe_tool("WebSearch", item), tool="WebSearch", id=item.get("id"))]
        if what == "error":
            message = str(item.get("message") or "")
            self.detector.feed(message)
            return [self.event("text", first_line(message, 400), role="error")]
        return []

    def _count(self, data: Mapping[str, Any]) -> None:
        """input_tokens у Codex включает кэш; храним их раздельно, как у остальных."""
        total, cached = number(data.get("input_tokens")), number(data.get("cached_input_tokens"))
        self.usage.add(input_tokens=None if total is None else max(0, total - (cached or 0)),
                       cache_read_tokens=cached, output_tokens=number(data.get("output_tokens")))
