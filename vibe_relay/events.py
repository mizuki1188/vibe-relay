"""Единый формат событий: его читают терминал, демон и десктоп-приложение."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Optional, Union

EVENT_TYPES = ("text", "tool_use", "tool_error", "retry", "rate_limit", "result", "qa_status")


@dataclass
class AgentEvent:
    """Одно событие агента. type всегда из EVENT_TYPES."""

    type: str
    agent: str = ""
    text: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    run_id: str = ""
    task: str = ""
    task_id: str = ""
    branch: str = ""

    def __post_init__(self) -> None:
        if self.type not in EVENT_TYPES:
            raise ValueError("unknown event type %r" % self.type)

    def to_dict(self) -> Dict[str, Any]:
        return dict(asdict(self), kind="agent")


@dataclass
class Notice:
    """Сообщение самой эстафеты: снапшот, кулдаун, итог. Код не зависит от языка."""

    code: str
    text: str
    level: str = "info"  # info | dim | good | warn | bad | title | blank
    params: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    task: str = ""
    task_id: str = ""
    branch: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return dict(asdict(self), kind="notice")


Event = Union[AgentEvent, Notice]
Sink = Callable[[Event], None]


@dataclass
class Usage:
    """Расход одного запуска агента.

    input_tokens не включает кэш: так считает Claude, остальные CLI приведены к
    этому же виду. None значит «CLI не сообщил», а не ноль.
    """

    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cache_read_tokens: Optional[int] = None
    cache_write_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    cost_usd: Optional[float] = None
    cost_source: Optional[str] = None  # reported | estimated
    turns: Optional[int] = None
    model: Optional[str] = None

    def add(self, **values: Optional[float]) -> None:
        """Прибавляет счётчики: за один запуск CLI может отчитаться несколько раз."""
        for name, value in values.items():
            if value is not None:
                setattr(self, name, (getattr(self, name) or 0) + value)

    def total(self) -> Optional[int]:
        parts = [self.input_tokens, self.output_tokens, self.cache_read_tokens, self.cache_write_tokens]
        known = [part for part in parts if part is not None]
        return sum(known) if known else self.total_tokens
