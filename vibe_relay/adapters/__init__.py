"""Адаптеры CLI-агентов: выбор разборщика вывода по конфигу."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Type

from ..limits import LimitDetector
from .aider import AiderAdapter
from .antigravity import AntigravityAdapter
from .base import Adapter
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .custom import USAGE_FIELDS, CustomAdapter
from .opencode import OpenCodeAdapter
from .presets import PRESETS

__all__ = ["ADAPTERS", "OUTPUT_FORMATS", "PRESETS", "USAGE_FIELDS", "adapter_name", "create", "extra_arguments",
           "stdin_text"]

ADAPTERS: Dict[str, Type[Adapter]] = {
    "claude": ClaudeAdapter,
    "codex": CodexAdapter,
    "antigravity": AntigravityAdapter,
    "aider": AiderAdapter,
    "opencode": OpenCodeAdapter,
    "custom": CustomAdapter,
}

# output в конфиге -> адаптер, который понимает этот формат.
OUTPUT_FORMATS = {
    "text": "",
    "claude-stream-json": "claude",
    "codex-json": "codex",
    "antigravity-stream-json": "antigravity",
    "opencode-json": "opencode",
    "aider-text": "aider",
}


def adapter_name(agent: str, config: Mapping[str, Any]) -> str:
    """Явный adapter, затем формат вывода, затем имя агента. Иначе custom."""
    explicit = config.get("adapter")
    if explicit:
        return str(explicit)
    by_output = OUTPUT_FORMATS.get(str(config.get("output") or "text"), "")
    if by_output:
        return by_output
    # Обычный текст: у Codex и Aider из него берётся расход, остальные печатают просто текст.
    return agent if agent in ("codex", "aider") else "custom"


def create(agent: str, config: Mapping[str, Any], detector: LimitDetector) -> Adapter:
    return ADAPTERS[adapter_name(agent, config)](agent, config, detector)


def extra_arguments(agent: str, config: Mapping[str, Any], project: Path) -> List[str]:
    """Флаги, которые зависят от папки проекта, а не от конфига."""
    return ADAPTERS[adapter_name(agent, config)].extra_arguments(project)


def stdin_text(agent: str, config: Mapping[str, Any], arguments: Sequence[str], prompt: str) -> str:
    """Промпт в том виде, в каком этот CLI читает его из stdin."""
    return ADAPTERS[adapter_name(agent, config)].stdin_text(arguments, prompt)
