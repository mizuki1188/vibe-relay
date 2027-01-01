"""Тексты интерфейса на русском и английском.

Команда vibe по умолчанию говорит по-английски. Русский включают переменная
VIBE_LANG или поле language в конфиге. Демон для десктоп-приложения работает на
английском. Файлы проекта и промпты пишутся на языке самого проекта.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

from .messages import MESSAGES

LANGUAGES = ("ru", "en")
_language = "en"


def set_language(name: Optional[str]) -> None:
    global _language
    if name in LANGUAGES:
        _language = str(name)


def language() -> str:
    return _language


def from_environment(configured: Optional[str], default: str = "en") -> str:
    """VIBE_LANG важнее конфига, конфиг важнее умолчания."""
    for value in (os.environ.get("VIBE_LANG"), configured):
        if value in LANGUAGES:
            return str(value)
    return default


def t(code: str, lang: Optional[str] = None, /, **params: Any) -> str:
    variants = MESSAGES[code]
    text = variants[LANGUAGES.index(lang or _language)]
    return text.format(**params) if params else text


_CYRILLIC_RE = re.compile(r"[а-яёіїєґ]", re.IGNORECASE)
_LETTER_RE = re.compile(r"[^\W\d_]")


def project_language(project: Path) -> str:
    """Язык файлов проекта: по нему выбираются промпты и записи HANDOFF.md."""
    text = _read(Path(project) / "AGENTS.md")
    letters = len(_LETTER_RE.findall(text))
    if letters:
        return "ru" if len(_CYRILLIC_RE.findall(text)) / letters > 0.15 else "en"
    # Без правил проекта решают задачи, а если и по ним не видно, то язык самого vibe.
    return "ru" if _CYRILLIC_RE.search(_read(Path(project) / "TASKS.md")) else _language


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="ignore")
    except OSError:
        return ""
