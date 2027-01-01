"""Глобальные файлы в домашней папке: конфиг и состояние кулдаунов."""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .i18n import LANGUAGES, t
from .limits import DEFAULT_LIMIT_PATTERNS, DEFAULT_STRICT_PATTERNS

STATE_NAME = ".vibe_relay_state.json"
CONFIG_NAME = ".vibe_relay_config.json"
PRICE_FIELDS = ("input", "output", "cache_read", "cache_write")

DEFAULT_CONFIG: Dict[str, Any] = {
    "_help": (
        "command: how to start the CLI without a human. The prompt goes to stdin; "
        "if the CLI wants it as an argument, put {prompt} in its place, "
        "and if it wants a path to a file with the prompt, put {prompt_file}. "
        "output: the format of the CLI's output, text or one of the formats in ARCHITECTURE.md."
    ),
    "language": "en",
    "cooldown_min": 60,
    "max_attempts": 2,
    "agent_timeout_min": 0,
    "qa": {
        "enabled": True,
        "timeout_sec": 900,
        "max_fix_attempts": 3,
    },
    "agents": {
        "claude": {
            "command": [
                "claude",
                "-p",
                "--output-format",
                "stream-json",
                "--verbose",
                "--permission-mode",
                "auto",
                "--allowedTools",
                "Read,Edit,Write",
            ],
            "output": "claude-stream-json",
        },
        "codex": {
            "command": [
                "codex",
                "exec",
                "--sandbox",
                "workspace-write",
                "--skip-git-repo-check",
                "-",
            ],
            "output": "text",
        },
    },
    "routing": {
        "arch": ["claude", "codex"],
        "code": ["codex", "claude"],
        "test": ["codex", "claude"],
        "default": ["claude", "codex"],
    },
    "manual_tags": ["ui", "review"],
    "limit_patterns": DEFAULT_LIMIT_PATTERNS,
    "limit_patterns_strict": DEFAULT_STRICT_PATTERNS,
}


class VibeError(Exception):
    """Ожидаемая ошибка: показывается пользователю без traceback."""


def home_dir() -> Path:
    override = os.environ.get("VIBE_RELAY_HOME")
    return Path(override) if override else Path.home()


def data_dir() -> Path:
    """~/.vibe_relay: база статистики, список проектов и файл сессии демона."""
    return home_dir() / ".vibe_relay"


def config_path() -> Path:
    return home_dir() / CONFIG_NAME


def state_path() -> Path:
    return home_dir() / STATE_NAME


def write_atomic(path: Path, text: str, private: bool = False) -> None:
    """Пишет через временный файл, чтобы соседний процесс не увидел половину.

    private=True закрывает файл от других пользователей ещё до записи содержимого.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    if private:
        if temp.exists():
            temp.unlink()
        os.close(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    for attempt in range(20):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            # Windows: файл в этот момент читает другой процесс.
            if attempt == 19:
                temp.unlink()
                raise
            time.sleep(0.05)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise VibeError(t("config.broken", path=path, line=exc.lineno, column=exc.colno, error=exc.msg)) from exc


# ---------------------------------------------------------------- конфиг


def load_config(create: bool = True) -> Dict[str, Any]:
    path = config_path()
    if not path.exists():
        config = deepcopy(DEFAULT_CONFIG)
        if create:
            write_atomic(path, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
        return config
    return merge_config(read_user_config(), path)


def read_user_config() -> Dict[str, Any]:
    """Файл пользователя как есть, без значений по умолчанию."""
    path = config_path()
    if not path.exists():
        return {}
    user = _read_json(path)
    if not isinstance(user, dict):
        raise VibeError(t("config.not_object", path=path))
    _keep_gemini_as_plain_cli(user)
    return user


def _keep_gemini_as_plain_cli(user: Dict[str, Any]) -> None:
    """Готового агента Gemini больше нет. Кто успел его включить, тот сохраняет обычный CLI с текстовым выводом."""
    rows = user.get("agents")
    for agent in rows.values() if isinstance(rows, dict) else []:
        if not isinstance(agent, dict):
            continue
        if agent.get("adapter") == "gemini":
            del agent["adapter"]
        if agent.get("output") == "gemini-stream-json":
            agent["output"] = "text"
            command = split_command(agent.get("command"))
            if "stream-json" in command[1:] and command[command.index("stream-json") - 1] == "--output-format":
                at = command.index("stream-json")
                agent["command"] = command[:at - 1] + command[at + 1:]


def save_user_config(user: Dict[str, Any]) -> Dict[str, Any]:
    """Проверяет и записывает конфиг. Возвращает его же со значениями по умолчанию."""
    path = config_path()
    merged = merge_config(user, path)
    write_atomic(path, json.dumps(user, ensure_ascii=False, indent=2) + "\n")
    return merged


def merge_config(user: Dict[str, Any], path: Path) -> Dict[str, Any]:
    config = deepcopy(DEFAULT_CONFIG)
    for key, value in user.items():
        if key in ("agents", "routing", "qa") and isinstance(value, dict):
            for name, item in value.items():
                if key == "agents" and isinstance(item, dict):
                    config[key][name] = dict(config[key].get(name, {}), **item)
                else:
                    config[key][name] = item
        else:
            config[key] = value
    _validate(config, path)
    return _without_disabled(config, path)


def _without_disabled(config: Dict[str, Any], path: Path) -> Dict[str, Any]:
    """Отключённые агенты (enabled: false) не участвуют ни в чём, но остаются в файле."""
    disabled = [name for name, agent in config["agents"].items() if agent.get("enabled") is False]
    if not disabled:
        return config
    for name in disabled:
        del config["agents"][name]
    if not config["agents"]:
        raise VibeError(t("config.error", path=path, error=t("config.no_agents")))
    for tag, order in config["routing"].items():
        config["routing"][tag] = [name for name in order if name not in disabled] or list(config["agents"])
    return config


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate(config: Dict[str, Any], path: Path) -> None:
    from . import adapters  # адаптеры сами пользуются этим модулем, поэтому импорт отложен

    def fail(code: str, **params: Any) -> None:
        raise VibeError(t("config.error", path=path, error=t(code, **params)))

    for key in ("agents", "routing", "qa"):
        if not isinstance(config[key], dict):
            fail("config.object", key=key)
    if config["language"] not in LANGUAGES:
        fail("config.language")
    for key in ("cooldown_min", "max_attempts"):
        if not _is_number(config[key]) or config[key] <= 0:
            fail("config.positive", key=key)
    if not _is_number(config["agent_timeout_min"]) or config["agent_timeout_min"] < 0:
        fail("config.not_negative", key="agent_timeout_min")
    for key in ("timeout_sec", "max_fix_attempts"):
        if not _is_number(config["qa"][key]) or config["qa"][key] <= 0:
            fail("config.positive", key="qa." + key)
    for key in ("limit_patterns", "limit_patterns_strict"):
        if not isinstance(config[key], list):
            fail("config.string_list", key=key)
        for pattern in config[key]:
            try:
                re.compile(pattern)
            except (re.error, TypeError) as exc:
                fail("config.bad_pattern", key=key, pattern=pattern, error=exc)
    if not isinstance(config["manual_tags"], list):
        fail("config.manual_tags")
    for name, agent in config["agents"].items():
        if not isinstance(agent, dict) or not split_command(agent.get("command")):
            fail("config.no_command", name=name)
        _validate_agent(name, agent, fail)
    for tag, order in config["routing"].items():
        if not isinstance(order, list) or not order:
            fail("config.routing_list", tag=tag)
        for name in order:
            if name not in config["agents"]:
                hint = t("config.enable_hint", name=name) if name in adapters.PRESETS else ""
                raise VibeError(t("config.error", path=path,
                                  error=t("config.routing_unknown", tag=tag, name=name) + hint))


def _validate_agent(name: str, agent: Dict[str, Any], fail: Any) -> None:
    from . import adapters

    adapter = agent.get("adapter")
    if adapter and adapter not in adapters.ADAPTERS:
        fail("config.bad_adapter", name=name, adapter=adapter, names=", ".join(adapters.ADAPTERS))
    output = agent.get("output") or "text"
    if output not in adapters.OUTPUT_FORMATS:
        fail("config.bad_output", name=name, output=output, names=", ".join(adapters.OUTPUT_FORMATS))
    prices = agent.get("prices")
    if prices is not None and not (isinstance(prices, dict) and set(prices) <= set(PRICE_FIELDS)
                                   and all(_is_number(value) and value >= 0 for value in prices.values())):
        fail("config.bad_prices", name=name, names=", ".join(PRICE_FIELDS))
    idle = agent.get("idle_timeout_min", 0)
    if not _is_number(idle) or idle < 0:
        fail("config.idle_timeout", name=name)
    patterns = agent.get("usage_patterns") or {}
    try:
        if not isinstance(patterns, dict) or not set(patterns) <= set(adapters.USAGE_FIELDS):
            raise TypeError
        for pattern in patterns.values():
            re.compile(pattern)
    except (re.error, TypeError):
        fail("config.usage_patterns", name=name, names=", ".join(adapters.USAGE_FIELDS))


def split_command(command: Any) -> List[str]:
    """Команда из конфига: список аргументов или одна строка."""
    if isinstance(command, list):
        return [str(part) for part in command]
    if not isinstance(command, str):
        return []
    if os.name == "nt":
        # posix=False сохраняет обратные слэши в путях, но оставляет кавычки.
        return [part.strip('"') for part in shlex.split(command, posix=False)]
    return shlex.split(command)


# ---------------------------------------------------------------- кулдауны


class CooldownStore:
    """Кулдауны аккаунта, общие для всех проектов."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or state_path()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            cooldowns = data["cooldowns"]
            return {name: item for name, item in cooldowns.items() if float(item["until"]) > 0}
        except (ValueError, KeyError, TypeError, AttributeError):
            # Это кэш, а не данные пользователя: повреждённый файл начинаем заново.
            return {}

    def _save(self, cooldowns: Dict[str, Dict[str, Any]]) -> None:
        data = {"version": 1, "cooldowns": cooldowns}
        write_atomic(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def active(self, now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
        """{'claude': {'until': ..., 'reason': ...}}: только действующие кулдауны."""
        now = time.time() if now is None else now
        return {name: item for name, item in self._load().items() if item["until"] > now}

    def set(self, agent: str, until: float, reason: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        with self._lock():
            cooldowns = self.active(now)
            cooldowns[agent] = {
                "until": round(until, 3),
                "until_local": datetime.fromtimestamp(until).strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason,
            }
            self._save(cooldowns)

    def reset(self, agents: Optional[Iterable[str]] = None) -> List[str]:
        """Снимает кулдауны; возвращает имена тех, у кого они действовали."""
        with self._lock():
            active = self.active()
            removed = [name for name in active if agents is None or name in agents]
            self._save({name: item for name, item in active.items() if name not in removed})
            return removed

    def _lock(self) -> FileLock:
        return FileLock(self.path.with_name(self.path.name + ".lock"))


class FileLock:
    """Простая межпроцессная блокировка для параллельных vibe run."""

    STALE_AFTER = 10

    def __init__(self, path: Path) -> None:
        self.path = path

    def __enter__(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + self.STALE_AFTER + 5
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - self.path.stat().st_mtime > self.STALE_AFTER:
                        self.path.unlink()
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise VibeError(t("store.lock", path=self.path)) from None
                time.sleep(0.05)

    def __exit__(self, *_exc: object) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass


def clock_time(epoch: float, now: Optional[float] = None) -> str:
    """Местное время: '03:45' сегодня, иначе '02.01 03:45'."""
    moment = datetime.fromtimestamp(epoch)
    today = datetime.fromtimestamp(time.time() if now is None else now)
    return moment.strftime("%H:%M" if moment.date() == today.date() else "%d.%m %H:%M")


class ProjectLock:
    """Один vibe run на папку. Замок держит ОС, поэтому после сбоя он снимается сам."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: Any = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle:
            self._handle.close()
            self._handle = None
