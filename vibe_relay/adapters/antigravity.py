"""Antigravity CLI: agy --input-format stream-json --output-format stream-json.

Это отдельная программа agy, а не Antigravity IDE, куда человек вставляет промпт сам.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

from ..events import AgentEvent
from ..i18n import t
from ..limits import LimitDetector, parse_reset
from ..ui import human_duration
from .base import JsonLinesAdapter, clip, describe_tool, first_line, number

# «Individual quota reached», «Third-party quota reached»: лимит плана, а не минутный 429.
_QUOTA_RE = re.compile(r"\bquota (?:reached|exhausted|exceeded)\b", re.IGNORECASE)
# То же сообщение иногда приходит обычным ответом. Узнаём только строку, которая с него начинается.
_QUOTA_ANSWER_RE = re.compile(r"^\W*(?:[\w-]+ )?quota reached\b", re.IGNORECASE)


class AntigravityAdapter(JsonLinesAdapter):
    kind_key = "event"

    def __init__(self, agent: str, config: Mapping[str, Any], detector: LimitDetector) -> None:
        super().__init__(agent, config, detector)
        self._text = ""  # ответ приходит кусками, показываем целыми абзацами
        self._shown: Set[Any] = set()  # шаги инструментов, которые уже в ленте
        self._steps: Dict[Any, Mapping[str, Any]] = {}  # расход по шагам, если итога не будет
        self._limit: Optional[str] = None  # последнее сообщение о лимите, после которого работы не было
        self._reported = False

    @staticmethod
    def stdin_text(command: Sequence[str], prompt: str) -> str:
        """В потоковом вводе промпт это строка JSON. Аргументом его не передать: на Windows мешает предел длины."""
        joined = " ".join(command).replace("=", " ")
        if "--input-format stream-json" not in joined:
            return prompt
        return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"

    def handle(self, kind: str, event: Dict[str, Any]) -> List[AgentEvent]:
        data = event.get(kind) or {}
        if kind == "init":
            model = data.get("model")
            if not model:
                return []  # модель названа, только если её задали флагом
            self.usage.model = str(model)
            return [self.event("text", t("event.model", model=model), role="system", model=model)]
        if kind == "step_update":
            return self._step(data)
        if kind == "result":
            return self._flush() + self._result(data)
        return []

    def _step(self, step: Mapping[str, Any]) -> List[AgentEvent]:
        kind = str(step.get("step_type") or "")
        if step.get("state") == "DONE" and isinstance(step.get("usage"), dict):
            self._steps[step.get("step_index")] = step["usage"]
        if kind == "agent_response":
            return self._answer(str(step.get("text_delta") or ""), step.get("state") == "DONE")
        if kind == "tool" or step.get("tool_info"):
            return self._flush() + self._tool(step)
        if "error" in kind:
            return self._flush() + self._error(step)
        return []  # user_input, checkpoint

    def _answer(self, delta: str, done: bool) -> List[AgentEvent]:
        self._text += delta
        if done:
            return self._flush()
        ready, separator, rest = self._text.rpartition("\n")
        if not separator:
            return []
        self._text = ready
        events = self._flush()
        self._text = rest
        return events

    def _flush(self) -> List[AgentEvent]:
        text, self._text = self._text.strip(), ""
        if not text:
            return []
        self._limit = text if _QUOTA_ANSWER_RE.match(text) else None
        return [self.event("text", text)]

    def _tool(self, step: Mapping[str, Any]) -> List[AgentEvent]:
        info = step.get("tool_info") or {}
        name = str(step.get("tool_name") or info.get("name") or "?")
        index = step.get("step_index")
        arguments = info.get("parameters")
        self._limit = None
        events = []
        if index not in self._shown and (arguments or step.get("state") == "DONE"):
            self._shown.add(index)
            self.usage.add(turns=1)
            events.append(self.event("tool_use", describe_tool(name, arguments), tool=name, id=index, input=clip(arguments or {})))
        if info.get("error"):
            message = _message(info["error"]) or str(info.get("output") or "")
            events.append(self.event("tool_error", first_line(message), id=index, output=clip(message)))
        return events

    def _error(self, step: Mapping[str, Any]) -> List[AgentEvent]:
        text = _message(step.get("error")) or str(step.get("text_delta") or step.get("message") or "")
        if not text:
            return []
        if _QUOTA_RE.search(text):
            # agy продолжал бы повторять запрос до сброса, а до него бывают часы и дни.
            self._limit = text
            self.exhausted = True
            return [self.event("text", first_line(text, 400), role="error")]
        return [self.event("retry", t("event.retry_plain", text=first_line(text, 400)))]

    def _result(self, result: Mapping[str, Any]) -> List[AgentEvent]:
        usage = result.get("usage")
        if isinstance(usage, dict):
            self._count([usage])
        status = str(result.get("status") or "")
        if status != "SUCCESS":
            message = _message(result.get("error")) or self._limit or status or "error"
            return [self._failed(message)]
        if self._limit:
            return [self._failed(self._limit)]
        if not str(result.get("response") or "").strip() and not self.usage.total():
            return [self._failed(t("event.empty_answer"))]  # известный сбой agy: успех без единого токена
        seconds = float(result.get("duration_seconds") or 0)
        return [self.event("result", t("event.finished_no_turns", time=human_duration(seconds)), ok=True,
                           duration_ms=int(seconds * 1000))]

    def _failed(self, message: str) -> AgentEvent:
        self.detector.feed(message)
        self.detector.mark_failed()
        if self._limit or _QUOTA_RE.search(message):
            # Узнан по событию самого CLI: сработает и со своим списком фраз в конфиге.
            self.detector.mark_rejected(parse_reset(message, time.time()))
        self._limit = None
        return self.event("result", first_line(message, 400), ok=False)

    def _count(self, items: Sequence[Mapping[str, Any]]) -> None:
        """input_tokens уже включает прочитанное из кеша, output_tokens включает размышления."""
        self._reported = True
        for item in items:
            total, cached = number(item.get("input_tokens")), number(item.get("cache_read_tokens"))
            self.usage.add(input_tokens=None if total is None else max(0, total - (cached or 0)),
                           cache_read_tokens=cached, output_tokens=number(item.get("output_tokens")))

    def close(self) -> List[AgentEvent]:
        events = self._flush()
        if not self._reported:
            self._count(list(self._steps.values()))
        if self._limit:
            self._failed(self._limit)
        return events


def _message(error: Any) -> str:
    return str(error.get("message") or "") if isinstance(error, dict) else str(error or "")
