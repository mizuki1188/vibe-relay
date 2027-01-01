"""Список агентов: какие есть, какие установлены, подключение и отключение."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List

from . import runner
from .adapters import PRESETS, adapter_name
from .i18n import t
from .store import DEFAULT_CONFIG, VibeError, config_path, merge_config, read_user_config, save_user_config


def overview() -> List[Dict[str, Any]]:
    """Все известные агенты: из конфига и готовые настройки, которые ещё не подключены."""
    user = read_user_config()
    active = merge_config(user, config_path())["agents"]
    listed = {**DEFAULT_CONFIG["agents"], **user.get("agents", {})}
    result = []
    for name in list(dict.fromkeys([*listed, *PRESETS])):
        preset = PRESETS.get(name, {})
        config = active.get(name) or {**preset.get("config", {}), **(listed.get(name) or {})}
        state = "enabled" if name in active else ("disabled" if name in listed else "available")
        result.append({
            "name": name,
            "title": preset.get("title", name),
            "state": state,
            "adapter": adapter_name(name, config),
            "config": deepcopy(config),
            "executable": runner.agent_executable(config) if config.get("command") else None,
            "install": preset.get("install", ""),
        })
    return result


def enable(name: str) -> Dict[str, Any]:
    """Подключает агента: берёт готовую настройку и ставит его последним в каждой очереди."""
    user = read_user_config()
    listed = user.setdefault("agents", {})
    known = name in listed or name in DEFAULT_CONFIG["agents"]
    if not known and name not in PRESETS:
        raise VibeError(t("agents.unknown", name=name, names=", ".join(PRESETS), path=config_path()))
    if known:
        if name in listed:
            listed[name].pop("enabled", None)
    else:
        listed[name] = deepcopy(PRESETS[name]["config"])
    routing = user.setdefault("routing", {})
    for tag, order in {**DEFAULT_CONFIG["routing"], **routing}.items():
        routing[tag] = [*order, name] if name not in order else list(order)
    return save_user_config(user)


def disable(name: str) -> Dict[str, Any]:
    user = read_user_config()
    listed = user.setdefault("agents", {})
    if name not in listed and name not in DEFAULT_CONFIG["agents"]:
        raise VibeError(t("agents.unknown", name=name, names=", ".join(DEFAULT_CONFIG["agents"]), path=config_path()))
    listed[name] = {**DEFAULT_CONFIG["agents"].get(name, {}), **listed.get(name, {}), "enabled": False}
    return save_user_config(user)
