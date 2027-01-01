"""Любой CLI с обычным текстовым выводом."""

from __future__ import annotations

import re
from typing import Any, List, Mapping

from ..events import AgentEvent
from ..limits import LimitDetector, strip_ansi
from .base import Adapter

USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "total_tokens", "cost_usd",
                "turns")


class CustomAdapter(Adapter):
    """Вывод показывается построчно, лимиты ищет общий детектор.

    usage_patterns в конфиге задаёт выражения, по которым из вывода берётся
    расход: {"input_tokens": "in: ([\\d,]+)", "cost_usd": "\\$([\\d.]+)"}.
    Действует последнее совпадение: CLI обычно печатает нарастающий итог.
    """

    def __init__(self, agent: str, config: Mapping[str, Any], detector: LimitDetector) -> None:
        super().__init__(agent, config, detector)
        self._patterns = {name: re.compile(pattern) for name, pattern in (config.get("usage_patterns") or {}).items()}

    def feed(self, line: str) -> List[AgentEvent]:
        text = strip_ansi(line)
        for name, pattern in self._patterns.items():
            match = pattern.search(text)
            if not match:
                continue
            try:
                value = float((match.group(1) if pattern.groups else match.group(0)).replace(",", ""))
            except ValueError:
                continue
            setattr(self.usage, name, value if name == "cost_usd" else int(value))
            if name == "cost_usd":
                self.usage.cost_source = "reported"
        return super().feed(line)
