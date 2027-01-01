"""Claude Code CLI: claude -p --output-format stream-json --verbose."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping

from ..events import AgentEvent
from ..i18n import t
from ..limits import LimitDetector
from ..ui import human_duration
from .base import JsonLinesAdapter, clip, describe_tool, first_line, number


class ClaudeAdapter(JsonLinesAdapter):
    def __init__(self, agent: str, config: Mapping[str, Any], detector: LimitDetector) -> None:
        super().__init__(agent, config, detector)
        self._messages: Dict[str, Dict[str, Any]] = {}  # расход по id сообщения
        self._reported = False

    def handle(self, kind: str, event: Dict[str, Any]) -> List[AgentEvent]:
        if kind == "assistant":
            return self._assistant(event)
        if kind == "user":
            return self._tool_results(event)
        if kind == "system":
            return self._system(event)
        if kind == "rate_limit_event":
            info = event.get("rate_limit_info") or {}
            # При оплаченном перерасходе (overage) отказ окна не останавливает работу.
            overage = info.get("isUsingOverage") or str(info.get("overageStatus")).startswith("allowed")
            if info.get("status") == "rejected" and not overage:
                self.detector.mark_rejected(info.get("resetsAt"))
            return []
        if kind == "result":
            return self._result(event)
        return []

    def _assistant(self, event: Dict[str, Any]) -> List[AgentEvent]:
        message = event["message"]
        if isinstance(message.get("usage"), dict) and message.get("id"):
            self._messages[str(message["id"])] = message["usage"]
        nested = bool(event.get("parent_tool_use_id"))
        events = []
        for block in message["content"]:
            if block["type"] == "text" and block["text"].strip():
                events.append(self.event("text", block["text"].strip(), nested=nested))
            elif block["type"] == "tool_use":
                events.append(self.event(
                    "tool_use", describe_tool(block["name"], block.get("input")), tool=block["name"],
                    id=block.get("id"), input=clip(block.get("input") or {}), nested=nested))
        return events

    def _tool_results(self, event: Dict[str, Any]) -> List[AgentEvent]:
        content = event["message"]["content"]
        events = []
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_result" and block.get("is_error"):
                text = _result_text(block.get("content"))
                events.append(self.event("tool_error", first_line(text), id=block.get("tool_use_id"),
                                         output=clip(text)))
        return events

    def _system(self, event: Dict[str, Any]) -> List[AgentEvent]:
        if event.get("subtype") == "init":
            model = str(event.get("model", "?"))
            self.usage.model = model
            return [self.event("text", t("event.model", model=model), role="system", model=model)]
        if event.get("subtype") == "api_retry":
            return [self.event(
                "retry", t("event.retry", attempt=event.get("attempt"), limit=event.get("max_retries"),
                           error=event.get("error")),
                attempt=event.get("attempt"), max_retries=event.get("max_retries"), error=event.get("error"))]
        return []

    def _result(self, event: Dict[str, Any]) -> List[AgentEvent]:
        self._count(event)
        text = event.get("result") or ""
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        self.detector.feed(text)
        if event.get("is_error"):
            self.detector.mark_failed()
            detail = text or "; ".join(map(str, event.get("errors") or [])) or str(event.get("subtype", ""))
            if not text:
                self.detector.feed(detail)
            return [self.event("result", detail, ok=False)]
        seconds = (event.get("duration_ms") or 0) / 1000
        turns = event.get("num_turns", "?")
        return [self.event("result", t("event.finished", time=human_duration(seconds), turns=turns),
                           ok=True, turns=number(turns), duration_ms=event.get("duration_ms"),
                           cost_usd=event.get("total_cost_usd"))]

    def _count(self, event: Dict[str, Any]) -> None:
        """total_cost_usd и modelUsage это нарастающий итог сессии, usage относится к последнему ходу."""
        usage = self.usage
        cost = event.get("total_cost_usd")
        if isinstance(cost, (int, float)):
            usage.cost_usd, usage.cost_source = float(cost), "reported"
        usage.add(turns=number(event.get("num_turns")))
        models = event.get("modelUsage")
        if isinstance(models, dict) and models:
            totals = [item for item in models.values() if isinstance(item, dict)]
            usage.input_tokens = sum(number(item.get("inputTokens")) or 0 for item in totals)
            usage.output_tokens = sum(number(item.get("outputTokens")) or 0 for item in totals)
            usage.cache_read_tokens = sum(number(item.get("cacheReadInputTokens")) or 0 for item in totals)
            usage.cache_write_tokens = sum(number(item.get("cacheCreationInputTokens")) or 0 for item in totals)
            self._reported = True
        elif isinstance(event.get("usage"), dict):
            self._add(event["usage"])
            self._reported = True

    def _add(self, data: Mapping[str, Any]) -> None:
        self.usage.add(
            input_tokens=number(data.get("input_tokens")), output_tokens=number(data.get("output_tokens")),
            cache_read_tokens=number(data.get("cache_read_input_tokens")),
            cache_write_tokens=number(data.get("cache_creation_input_tokens")))

    def close(self) -> List[AgentEvent]:
        if not self._reported:
            # Процесс оборван до события result: складываем расход отдельных сообщений.
            for data in self._messages.values():
                self._add(data)
        return []


def _result_text(content: Any) -> str:
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")
