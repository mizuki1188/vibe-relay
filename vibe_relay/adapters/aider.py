"""Aider CLI: aider --message-file. Вывод текстовый, расход печатается строкой Tokens."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from ..events import AgentEvent
from ..i18n import t
from ..limits import strip_ansi
from .base import Adapter, first_line

_NUMBER = r"([\d.,]+[kKmM]?)"
_TOKENS_RE = re.compile(
    r"^Tokens: %s sent(?:, %s cache write)?(?:, %s cache hit)?, %s received\." % ((_NUMBER,) * 4))
_COST_RE = re.compile(r"Cost: \$[\d.,]+ message, \$([\d.,]+) session")
_EDIT_RE = re.compile(r"^Applied edit to (.+)$")
_ERROR_RE = re.compile(r"^(?:litellm\.)?\w*(?:Error|Exception)\b")
_RETRY_RE = re.compile(r"^Retrying in [\d.]+ seconds")
_MODEL_RE = re.compile(r"^(?:Main model|Model): (\S+)")


class AiderAdapter(Adapter):
    @staticmethod
    def extra_arguments(project: Path) -> List[str]:
        # С --yes-always Aider сам создал бы git-репозиторий в обычной папке.
        inside = any((folder / ".git").exists() for folder in [Path(project), *Path(project).resolve().parents])
        return [] if inside else ["--no-git"]

    def feed(self, line: str) -> List[AgentEvent]:
        text = strip_ansi(line)
        match = _TOKENS_RE.match(text)
        if match:
            self._count(match, text)
            self.detector.clear_failed()  # модель ответила, значит прошлая ошибка пережита
            return [self.event("text", text, role="system")]
        self.detector.feed(line)
        if _RETRY_RE.match(text):
            return [self.event("retry", t("event.retry_plain", text=text))]
        if _ERROR_RE.match(text):
            # С --message Aider выходит с кодом 0 даже после ошибки API.
            self.detector.mark_failed()
            return [self.event("text", first_line(text, 400), role="error")]
        edit = _EDIT_RE.match(text)
        if edit:
            return [self.event("tool_use", "Edit: " + edit.group(1), tool="Edit", input=edit.group(1))]
        model = _MODEL_RE.match(text)
        if model:
            self.usage.model = model.group(1)
        return [self.event("text", text)]

    def _count(self, match: re.Match[str], text: str) -> None:
        sent, write, hit, received = (_amount(value) for value in match.groups())
        self.usage.add(input_tokens=max(0, (sent or 0) - (hit or 0) - (write or 0)), output_tokens=received,
                       cache_read_tokens=hit, cache_write_tokens=write, turns=1)
        cost = _COST_RE.search(text)
        if cost:
            self.usage.cost_usd = float(cost.group(1).replace(",", ""))  # нарастающий итог сессии
            self.usage.cost_source = "reported"


def _amount(text: Optional[str]) -> Optional[int]:
    """«2.3k» -> 2300."""
    if not text:
        return None
    scale = {"k": 1e3, "m": 1e6}.get(text[-1].lower(), 1)
    return round(float(text.rstrip("kKmM").replace(",", "")) * scale)
