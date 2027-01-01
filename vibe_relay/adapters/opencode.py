"""OpenCode CLI: opencode run --format json."""

from __future__ import annotations

from typing import Any, Dict, List

from ..events import AgentEvent
from .base import JsonLinesAdapter, clip, describe_tool, first_line, number


class OpenCodeAdapter(JsonLinesAdapter):
    def handle(self, kind: str, event: Dict[str, Any]) -> List[AgentEvent]:
        if kind == "text":
            text = str(event["part"].get("text") or "").strip()
            return [self.event("text", text)] if text else []
        if kind == "reasoning":
            text = str(event["part"].get("text") or "").strip()
            return [self.event("text", text, role="thinking")] if text else []
        if kind == "tool_use":
            return self._tool(event["part"])
        if kind == "step_finish":
            self._count(event["part"])
            return []
        if kind == "error":
            return self._error(event.get("error") or {})
        return []

    def _tool(self, part: Dict[str, Any]) -> List[AgentEvent]:
        """Инструмент приходит одним событием, уже с результатом."""
        state = part.get("state") or {}
        name = str(part.get("tool"))
        events = [self.event("tool_use", describe_tool(name, state.get("input")), tool=name, id=part.get("callID"),
                             input=clip(state.get("input") or {}))]
        if state.get("status") == "error":
            message = str(state.get("error") or "")
            events.append(self.event("tool_error", first_line(message), id=part.get("callID"), output=clip(message)))
        return events

    def _count(self, part: Dict[str, Any]) -> None:
        tokens = part.get("tokens") or {}
        cache = tokens.get("cache") or {}
        output, reasoning = number(tokens.get("output")), number(tokens.get("reasoning"))
        self.usage.add(
            turns=1, input_tokens=number(tokens.get("input")),
            output_tokens=None if output is None else output + (reasoning or 0),
            cache_read_tokens=number(cache.get("read")), cache_write_tokens=number(cache.get("write")))
        cost = part.get("cost")
        # Ноль OpenCode пишет и тогда, когда не знает цену модели: такую стоимость не засчитываем.
        if isinstance(cost, (int, float)) and cost > 0:
            self.usage.add(cost_usd=float(cost))
            self.usage.cost_source = "reported"

    def _error(self, error: Dict[str, Any]) -> List[AgentEvent]:
        data = error.get("data") if isinstance(error.get("data"), dict) else {}
        message = str((data or {}).get("message") or error.get("name") or "error")
        code = (data or {}).get("statusCode")
        text = "%s (status: %s)" % (message, code) if code else message
        self.detector.feed(text)
        self.detector.mark_failed()
        return [self.event("result", first_line(text, 400), ok=False)]
