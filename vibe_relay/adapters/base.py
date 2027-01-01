"""Общее для всех адаптеров: разбор вывода одного запуска CLI в AgentEvent."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..events import AgentEvent, Usage
from ..limits import LimitDetector, strip_ansi

# Поле с главным аргументом инструмента: по нему понятно, что агент делает.
_ARGUMENT_KEYS = ("file_path", "filePath", "path", "absolute_path", "notebook_path", "command", "pattern",
                  "url", "query", "prompt", "description",
                  "CommandLine", "TargetFile", "AbsolutePath", "Query", "Url", "SearchPath")


class Adapter:
    """Построчный разбор. Подкласс переопределяет feed и, если нужно, close."""

    #: Строки вывода это JSON: сырой поток сохраняется рядом с логом.
    raw_log = False

    def __init__(self, agent: str, config: Mapping[str, Any], detector: LimitDetector) -> None:
        self.agent = agent
        self.config = config
        self.detector = detector
        self.usage = Usage()
        #: Лимит исчерпан, а CLI не выходит и повторяет запрос: запуск пора прервать.
        self.exhausted = False

    @staticmethod
    def stdin_text(command: Sequence[str], prompt: str) -> str:
        """Как промпт записать в stdin этого CLI."""
        return prompt

    @staticmethod
    def extra_arguments(project: Path) -> List[str]:
        """Флаги командной строки, которые зависят от папки проекта."""
        return []

    def feed(self, line: str) -> List[AgentEvent]:
        """Одна строка вывода CLI -> события."""
        self.detector.feed(line)
        return [self.event("text", strip_ansi(line))]

    def close(self) -> List[AgentEvent]:
        """Процесс завершился: отдать накопленное и подвести расход."""
        return []

    def event(self, kind: str, text: str = "", **data: Any) -> AgentEvent:
        return AgentEvent(kind, self.agent, text, data)


class JsonLinesAdapter(Adapter):
    """CLI печатает по одному JSON-объекту в строке. Чужие строки показываются как есть."""

    raw_log = True
    #: Поле, в котором CLI называет вид события.
    kind_key = "type"

    def feed(self, line: str) -> List[AgentEvent]:
        if not line.strip():
            return []
        try:
            event = json.loads(line)
            kind = str(event[self.kind_key])
        except (ValueError, KeyError, TypeError):
            # Не событие: сообщение об ошибке самого CLI.
            self.detector.feed(line)
            return [self.event("text", strip_ansi(line))]
        try:
            return self.handle(kind, event)
        except (AttributeError, KeyError, TypeError, ValueError):
            # Формат события изменился: показываем как есть, работу не прерываем.
            return [self.event("text", line[:300], role="raw")]

    def handle(self, kind: str, event: Dict[str, Any]) -> List[AgentEvent]:
        raise NotImplementedError


def describe_tool(name: str, arguments: Any) -> str:
    """«Bash: pytest -q»: имя инструмента и главный аргумент одной строкой."""
    data = arguments if isinstance(arguments, dict) else {}
    for key in _ARGUMENT_KEYS:
        if data.get(key):
            return "%s: %s" % (name, first_line(str(data[key])))
    return name


def first_line(text: str, limit: int = 140) -> str:
    text = re.sub(r"\s+", " ", text.strip().split("\n", 1)[0])
    return text[: limit - 1] + "…" if len(text) > limit else text


def clip(value: Any, limit: int = 4000) -> str:
    """Подробности для разворачиваемого блока в интерфейсе: не больше limit символов."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, default=str)
    return text if len(text) <= limit else text[:limit] + "\n…"


def number(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
