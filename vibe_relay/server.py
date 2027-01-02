"""Локальный демон: REST и WebSocket для десктоп-приложения.

Слушает только 127.0.0.1. Каждый запрос проходит три проверки: Host (защита от
DNS rebinding), Origin (чужие сайты в браузере) и токен сессии, который меняется
при каждом запуске и лежит в файле, доступном одному пользователю.
"""

from __future__ import annotations

import hmac
import json
import os
import queue
import re
import secrets
import signal
import socket
import socketserver
import sys
import threading
import time
import traceback
import urllib.parse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import __version__, adapters, agents, envpath, i18n, websocket
from .i18n import t
from .limits import LimitDetector
from .project_config import load_qa_plan
from .sessions import ApiError, Session, Workspace
from .store import (
    DEFAULT_CONFIG,
    CooldownStore,
    VibeError,
    config_path,
    data_dir,
    load_config,
    read_user_config,
    save_user_config,
    write_atomic,
)
from .tasks import KNOWN_TAGS, TaskEditError, TaskFile, write_text
from .worktree_manager import MergeResult

HOST = "127.0.0.1"
DEFAULT_PORT = 47821
MAX_BODY = 2 * 1024 * 1024
# Откуда приходит окно Tauri: macOS и Linux, Windows, Windows с https.
APP_ORIGINS = ("tauri://localhost", "http://tauri.localhost", "https://tauri.localhost")
PROTOCOL = "vibe.v1"
TOKEN_PREFIX = "bearer."
PING_SECONDS = 20

Handler = Callable[["Request"], Any]
_ROUTES: List[Tuple[str, re.Pattern[str], Handler]] = []


def route(method: str, pattern: str) -> Callable[[Handler], Handler]:
    """{name} в пути это один сегмент."""
    regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

    def register(handler: Handler) -> Handler:
        _ROUTES.append((method, regex, handler))
        return handler

    return register


class Request:
    """Разобранный запрос: параметры пути, строки и тела с проверкой типов."""

    def __init__(self, daemon: Daemon, path: Dict[str, str], query: Dict[str, str], body: Any) -> None:
        self.daemon = daemon
        self.path = path
        self.query = query
        self.body: Dict[str, Any] = body

    @property
    def workspace(self) -> Workspace:
        return self.daemon.workspace

    def session(self, project_id: Optional[str] = None) -> Session:
        return self.workspace.session(project_id or self.path["project"])

    def body_session(self) -> Session:
        return self.workspace.session(str(self.get("project_id", str, required=True)))

    def get(self, name: str, kind: Any, required: bool = False, default: Any = None) -> Any:
        value = self.body.get(name)
        if value is None:
            if required:
                raise ApiError(400, "bad_request", "The field %s is required." % name)
            return default
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise ApiError(400, "bad_request", "The field %s has a wrong type." % name)
        return value

    def positive(self, name: str, limit: int) -> Optional[int]:
        value: Optional[int] = self.get(name, int)
        if value is not None and not 1 <= value <= limit:
            raise ApiError(400, "bad_request", "The field %s must be from 1 to %d." % (name, limit))
        return value

    def strings(self, name: str) -> Optional[List[str]]:
        value: Optional[List[str]] = self.get(name, list)
        if value is not None and not all(isinstance(item, str) for item in value):
            raise ApiError(400, "bad_request", "The field %s must be a list of strings." % name)
        return value

    def number(self, name: str, default: int, limit: int) -> int:
        try:
            value = int(self.query.get(name, default))
        except ValueError:
            raise ApiError(400, "bad_request", "%s must be a number." % name) from None
        return max(1, min(value, limit))


# ---------------------------------------------------------------- обзор и проекты


@route("GET", "/api/state")
def get_state(request: Request) -> Any:
    return dict(request.workspace.state(), version=__version__, listeners=request.workspace.hub.listeners)


@route("GET", "/api/version")
def get_version(request: Request) -> Any:
    """Самый дешёвый запрос с токеном: по нему узнают, что порт и токен всё ещё наши."""
    return {"version": __version__}


@route("GET", "/api/projects")
def list_projects(request: Request) -> Any:
    return {"projects": [session.summary() for session in request.workspace.sessions()]}


@route("POST", "/api/projects")
def add_project(request: Request) -> Any:
    lang = request.get("language", str)
    if lang is not None and lang not in i18n.LANGUAGES:
        raise ApiError(400, "bad_request", "language must be ru or en.")
    session = request.workspace.add_project(
        request.get("path", str, required=True), request.get("init", bool, default=False), lang)
    return session.details()


@route("GET", "/api/projects/{project}")
def get_project(request: Request) -> Any:
    return request.session().details()


@route("DELETE", "/api/projects/{project}")
def delete_project(request: Request) -> Any:
    request.workspace.remove_project(request.path["project"])
    return {"ok": True}


@route("GET", "/api/projects/{project}/events")
def get_events(request: Request) -> Any:
    limit = request.number("limit", 500, 2000)
    return {"events": list(request.session().history)[-limit:]}


@route("GET", "/api/projects/{project}/files/{name}")
def get_file(request: Request) -> Any:
    return request.session().read_file(request.path["name"])


@route("PUT", "/api/projects/{project}/files/{name}")
def put_file(request: Request) -> Any:
    session, name = request.session(), request.path["name"]
    text = request.get("text", str, required=True)
    with session.lock:
        session.check_version(name, request.get("version", str, required=True))
        write_text(session.file_path(name), text)
    session.check_files()
    return session.read_file(name)


# ---------------------------------------------------------------- задачи


def _edit_tasks(request: Request, change: Callable[[TaskFile], Any]) -> Any:
    session = request.session()
    with session.lock:
        editor = TaskFile(session.file_path("TASKS.md"))
        change(editor)
        editor.save()
    session.check_files()
    return {"tasks": session.task_rows()}


def _after(request: Request) -> Optional[List[str]]:
    names = request.strings("after")
    for name in names or []:
        if not re.fullmatch(r"[\w-]{1,40}", name):
            raise ApiError(400, "bad_request", "A dependency is a task id, prev or all.")
    return names


@route("GET", "/api/projects/{project}/tasks")
def list_tasks(request: Request) -> Any:
    return {"tasks": request.session().task_rows(), "tags": list(KNOWN_TAGS)}


@route("POST", "/api/projects/{project}/tasks")
def add_task(request: Request) -> Any:
    return _edit_tasks(request, lambda editor: editor.add(
        request.get("title", str, required=True), request.get("tag", str), request.get("details", str, default=""),
        _after(request) or [], request.get("before", str)))


@route("PATCH", "/api/projects/{project}/tasks/{task}")
def change_task(request: Request) -> Any:
    done = request.get("done", bool)

    def change(editor: TaskFile) -> None:
        task = editor.update(request.path["task"], request.get("title", str), request.get("tag", str), _after(request),
                             request.get("details", str))
        if done is not None:
            editor.set_done(task, done)

    return _edit_tasks(request, change)


@route("DELETE", "/api/projects/{project}/tasks/{task}")
def delete_task(request: Request) -> Any:
    return _edit_tasks(request, lambda editor: editor.delete(request.path["task"]))


@route("POST", "/api/projects/{project}/tasks/order")
def order_tasks(request: Request) -> Any:
    order = request.strings("order") or []
    return _edit_tasks(request, lambda editor: editor.reorder(order))


# ---------------------------------------------------------------- запуск


@route("POST", "/api/run")
def start_run(request: Request) -> Any:
    options = {
        "parallel": request.positive("parallel", 16), "max_tasks": request.positive("max_tasks", 1000),
        "qa": request.get("qa", bool, default=True), "wait": request.get("wait", bool, default=True),
        "auto_merge": request.get("auto_merge", bool, default=False), "task_id": request.get("task_id", str),
        "agent": request.get("agent", str),
    }
    return request.body_session().start(options)


@route("POST", "/api/retry")
def retry_run(request: Request) -> Any:
    return request.body_session().retry()


@route("POST", "/api/pause")
def pause_run(request: Request) -> Any:
    return request.body_session().pause()


@route("POST", "/api/resume")
def resume_run(request: Request) -> Any:
    return request.body_session().resume()


@route("POST", "/api/stop")
def stop_run(request: Request) -> Any:
    return request.body_session().stop(request.get("worktree", str))


@route("POST", "/api/switch-agent")
def switch_agent(request: Request) -> Any:
    return request.body_session().switch(request.get("agent", str, required=True), request.get("worktree", str))


@route("POST", "/api/reset-cooldown")
def reset_cooldown(request: Request) -> Any:
    name = request.get("agent", str, default="all")
    removed = CooldownStore().reset(None if name == "all" else [name])
    request.workspace.hub.publish("cooldowns", CooldownStore().active())
    return {"removed": removed}


# ---------------------------------------------------------------- рабочие копии


@route("GET", "/api/projects/{project}/worktrees")
def list_worktrees(request: Request) -> Any:
    session = request.session()
    manager = session.manager()
    rows = []
    for item in reversed(manager.items()):
        row: Dict[str, Any] = dict(asdict(item), files=[], additions=0, deletions=0, job=session.jobs.get(item.id),
                                   running=item.id in manager.controls)
        try:
            files = manager.diff(item.id, 0)["files"]
            row.update(files=files, additions=sum(f["additions"] or 0 for f in files),
                       deletions=sum(f["deletions"] or 0 for f in files))
        except VibeError as exc:
            row["error"] = row["error"] or str(exc)  # папку удалили руками
        rows.append(row)
    return {"worktrees": rows}


@route("GET", "/api/projects/{project}/worktrees/{tree}/diff")
def worktree_diff(request: Request) -> Any:
    return request.session().manager().diff(request.path["tree"])


def _merged(result: MergeResult) -> Dict[str, Any]:
    return {"result": result.status, "detail": result.detail}


@route("POST", "/api/projects/{project}/worktrees/{tree}/merge")
def merge_worktree(request: Request) -> Any:
    strategy = request.get("strategy", str, default="squash")
    if strategy not in ("squash", "merge"):
        raise ApiError(400, "bad_request", "strategy must be squash or merge.")
    session, confirmed = request.session(), request.get("confirm_resolved", bool, default=False)
    drop_files = request.get("drop_files", bool, default=False)
    # Параллельный запуск сам держит папку: слияние из того же процесса ему не мешает.
    return session.job("merge", request.path["tree"], lambda manager: _merged(
        manager.merge(request.path["tree"], strategy, confirmed, locked=session.busy and session.parallel,
                      drop_files=drop_files)))


@route("POST", "/api/projects/{project}/worktrees/{tree}/send-back")
def send_back(request: Request) -> Any:
    comment = request.get("comment", str, required=True).strip()
    if not comment:
        raise ApiError(400, "bad_request", "Write what should be changed.")
    agent = request.get("agent", str)
    return request.session().job("send_back", request.path["tree"], lambda manager: {
        "result": manager.send_back(request.path["tree"], comment, agent).status}, patience=0)


@route("POST", "/api/projects/{project}/worktrees/{tree}/rollback")
def rollback_worktree(request: Request) -> Any:
    return request.session().job("rollback", request.path["tree"], lambda manager: {
        "result": manager.rollback(request.path["tree"]).status})


@route("POST", "/api/projects/{project}/worktrees/{tree}/discard")
def discard_worktree(request: Request) -> Any:
    def work(manager: Any) -> Dict[str, Any]:
        manager.discard(request.path["tree"])
        return {"result": "discarded"}

    return request.session().job("discard", request.path["tree"], work)


# ---------------------------------------------------------------- статистика и настройки


@route("GET", "/api/stats")
def get_stats(request: Request) -> Any:
    project = request.query.get("project")
    path = str(request.session(project).path) if project else None
    return request.workspace.telemetry.summary(path, request.number("days", 30, 3650))


@route("GET", "/api/stats/recent")
def get_recent(request: Request) -> Any:
    project = request.query.get("project")
    path = str(request.session(project).path) if project else None
    return {"attempts": request.workspace.telemetry.recent(path, request.number("limit", 50, 500))}


@route("GET", "/api/agents")
def list_agents(request: Request) -> Any:
    return {"agents": request.workspace.agent_rows(), "outputs": list(adapters.OUTPUT_FORMATS),
            "codex_json": adapters.PRESETS["codex"]["json"]}


@route("POST", "/api/agents/{name}/enable")
def enable_agent(request: Request) -> Any:
    agents.enable(request.path["name"])
    return list_agents(request)


@route("POST", "/api/agents/{name}/disable")
def disable_agent(request: Request) -> Any:
    agents.disable(request.path["name"])
    return list_agents(request)


def _config_version() -> str:
    """Строкой: наносекунды не помещаются в число JavaScript без потери точности."""
    return str(config_path().stat().st_mtime_ns) if config_path().exists() else ""


def _config_view(user: Dict[str, Any], error: Optional[str] = None) -> Dict[str, Any]:
    effective = load_config(create=False) if error is None else None
    return {"path": str(config_path()), "user": user, "effective": effective, "defaults": DEFAULT_CONFIG, "error": error,
            "version": _config_version()}


@route("GET", "/api/config")
def get_config(_request: Request) -> Any:
    try:
        return _config_view(read_user_config())
    except VibeError as exc:
        return _config_view({}, str(exc))


@route("PUT", "/api/config")
def put_config(request: Request) -> Any:
    version = request.get("version", str)
    if version is not None and version != _config_version():
        raise ApiError(409, "file_changed", "The settings file changed on disk since you opened it.")
    save_user_config(request.get("config", dict, required=True))
    request.workspace.hub.publish("config", {})
    return _config_view(read_user_config())


@route("POST", "/api/config/test-limit")
def test_limit(request: Request) -> Any:
    """Проверка паттернов лимитов на строке из лога, до сохранения."""
    patterns = {}
    for name in ("limit_patterns", "limit_patterns_strict"):
        patterns[name] = request.strings(name) or load_config(create=False)[name]
        for pattern in patterns[name]:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ApiError(400, "bad_pattern", t("config.bad_pattern", key=name, pattern=pattern, error=exc)) from None
    detector = LimitDetector(patterns["limit_patterns"], patterns["limit_patterns_strict"])
    detector.feed(request.get("text", str, required=True))
    hit = detector.finish(request.get("exit_code", int, default=1), False, time.time())
    return {"limit": hit is not None, "line": hit.line if hit else None, "until": hit.until if hit else None}


@route("GET", "/api/projects/{project}/qa")
def get_qa(request: Request) -> Any:
    plan = load_qa_plan(request.session().path, load_config()["qa"])
    return {"enabled": plan.enabled, "source": plan.source, "checks": [asdict(check) for check in plan.checks]}


@route("POST", "/api/shutdown")
def shutdown(request: Request) -> Any:
    busy = [session.path.name for session in request.workspace.sessions() if session.busy or session.jobs]
    if busy and not request.get("force", bool, default=False):
        raise ApiError(409, "agents_running", "Agents are still working in: %s." % ", ".join(busy))
    request.daemon.stop_after_reply = True
    return {"ok": True}


# ---------------------------------------------------------------- HTTP


class _Http(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "vibe-relay"
    sys_version = ""
    timeout = 60  # молчащее соединение не держит поток вечно
    daemon: Daemon  # подставляет Daemon

    def log_message(self, *_args: Any) -> None:
        """Тишина: в строке запроса могут быть имена проектов."""

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def do_OPTIONS(self) -> None:
        """CORS preflight. Токен браузер в нём не присылает, поэтому проверяются Host и Origin."""
        if not self._trusted():
            return
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle(self, method: str) -> None:
        if not self._trusted():
            return
        parts = urllib.parse.urlsplit(self.path)
        if method == "GET" and parts.path == "/api/health":
            self._reply(200, {"ok": True, "name": "vibe-relay", "version": __version__})
            return
        if method == "GET" and parts.path == "/ws/events":
            self._websocket()
            return
        if not self.daemon.is_token(self._bearer()):
            self._fail(401, "unauthorized", "The session token is missing or wrong.")
            return
        try:
            body = self._body()
            status, answer = self._dispatch(method, parts.path, parts.query, body)
        except ApiError as exc:
            self._fail(exc.status, exc.code, str(exc))
        except TaskEditError as exc:
            self._fail(404 if exc.code == "task_missing" else 400, exc.code, _EDIT_ERRORS[exc.code])
        except VibeError as exc:
            self._fail(409, "refused", str(exc))
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            traceback.print_exc()
            self._fail(500, "internal", "%s: %s" % (type(exc).__name__, exc))
        else:
            self._reply(status, answer)
            if self.daemon.stop_after_reply:  # раньше нельзя: процесс успел бы выйти, не ответив
                self.close_connection = True
                threading.Thread(target=self.daemon.stop, daemon=True).start()

    def _dispatch(self, method: str, path: str, query: str, body: Any) -> Tuple[int, Any]:
        known = False
        for verb, pattern, handler in _ROUTES:
            match = pattern.match(path)
            if not match:
                continue
            known = True
            if verb != method:
                continue
            # Разбор %2F после выделения сегментов: имя файла не может стать путём.
            params = {name: urllib.parse.unquote(value) for name, value in match.groupdict().items()}
            answer = handler(Request(self.daemon, params, dict(urllib.parse.parse_qsl(query)), body))
            if isinstance(answer, tuple):  # долгая работа: 202, если ещё идёт
                finished, result = answer
                if finished and not result.get("ok"):
                    raise ApiError(409, "refused", result.get("error", ""))
                return (200, result) if finished else (202, {"ok": None, "result": "running"})
            return 200, answer
        if known:
            raise ApiError(405, "method_not_allowed", "%s is not supported here." % method)
        raise ApiError(404, "not_found", "There is no such address.")

    # --- проверки

    def _trusted(self) -> bool:
        if (self.headers.get("Host") or "").lower() not in self.daemon.hosts:
            self._fail(421, "bad_host", "This address is not served here.", cors=False)
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.daemon.origins:
            self._fail(403, "bad_origin", "Requests from this site are not allowed.", cors=False)
            return False
        return True

    def _bearer(self) -> str:
        scheme, _, token = (self.headers.get("Authorization") or "").partition(" ")
        return token.strip() if scheme.lower() == "bearer" else ""

    def _body(self) -> Dict[str, Any]:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ApiError(411, "length_required", "Send Content-Length instead of chunks.")
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size < 0 or size > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "too_large", "The request is larger than %d bytes." % MAX_BODY)
        if size == 0:
            return {}
        raw = self.rfile.read(size)
        if (self.headers.get("Content-Type") or "").partition(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "json_only", "Send the body as application/json.")
        try:
            data = json.loads(raw)
        except ValueError:
            raise ApiError(400, "bad_json", "The body is not valid JSON.") from None
        if not isinstance(data, dict):
            raise ApiError(400, "bad_json", "The body must be a JSON object.")
        return data

    # --- ответы

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin in self.daemon.origins:
            self.send_header("Access-Control-Allow-Origin", str(origin))
        self.send_header("Vary", "Origin")

    def _fail(self, status: int, code: str, message: str, cors: bool = True) -> None:
        if status in (401, 403, 421):
            self.close_connection = True  # тело отвергнутого запроса не читаем
        self._reply(status, {"error": {"code": code, "message": message}}, cors)

    def _reply(self, status: int, data: Any, cors: bool = True) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        try:
            self.send_response(status)
            if cors:
                self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            self.close_connection = True

    # --- WebSocket

    def _websocket(self) -> None:
        """Токен приходит подпротоколом: браузер не даёт задать заголовок, а адрес попал бы в журналы."""
        offered = [item.strip() for item in (self.headers.get("Sec-WebSocket-Protocol") or "").split(",")]
        token = next((item[len(TOKEN_PREFIX) :] for item in offered if item.startswith(TOKEN_PREFIX)), "")
        if not self.daemon.is_token(token) or PROTOCOL not in offered:
            self._fail(401, "unauthorized", "The session token is missing or wrong.")
            return
        accept = websocket.accept_key(self.headers)  # type: ignore[arg-type]
        if not accept:
            self._fail(400, "bad_handshake", "This address speaks WebSocket only.")
            return
        self.close_connection = True
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.send_header("Sec-WebSocket-Protocol", PROTOCOL)
        self.end_headers()
        self.wfile.flush()
        self.connection.settimeout(None)
        connection = websocket.Connection(self.rfile, self.wfile)
        hub = self.daemon.workspace.hub
        events = hub.subscribe()
        closed = threading.Event()

        def read() -> None:
            code = 1000
            try:
                while True:
                    connection.receive()  # от клиента ничего не ждём, кроме pong и close
            except websocket.Closed as exc:
                code = exc.code
            except OSError:
                pass
            connection.close(code if code != 1006 else 1000)
            closed.set()
            hub.unsubscribe(events)

        threading.Thread(target=read, daemon=True).start()
        try:
            connection.send(json.dumps({"seq": 0, "kind": "hello", "project": "", "ts": time.time(), "data": {
                "version": __version__, "cooldowns": CooldownStore().active()}}))
            last = time.monotonic()
            while not closed.is_set():
                try:
                    message = events.get(timeout=1)
                except queue.Empty:
                    if time.monotonic() - last > PING_SECONDS:
                        connection.ping()
                        last = time.monotonic()
                    continue
                if message is None:
                    connection.close(1001)
                    break
                connection.send(json.dumps(message, ensure_ascii=False, default=str))
        except OSError:
            pass
        finally:
            hub.unsubscribe(events)
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


_EDIT_ERRORS = {
    "task_missing": "This task is no longer in TASKS.md.",
    "empty_title": "A task needs a title.",
    "bad_tag": "Unknown tag. Use %s." % ", ".join(KNOWN_TAGS),
    "order_mismatch": "The task list changed meanwhile. Try again.",
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # На Windows SO_REUSEADDR позволил бы другой программе занять этот же порт.
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        # Мимо HTTPServer.server_bind: он спрашивает имя 127.0.0.1 у DNS и на macOS ждёт ответа полминуты.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class Daemon:
    def __init__(self, port: int = DEFAULT_PORT, origins: Sequence[str] = (), any_port: bool = False) -> None:
        handler = type("Handler", (_Http,), {"daemon": self})
        try:
            self.server = _Server((HOST, port), handler)
        except OSError:
            if not any_port:
                raise
            self.server = _Server((HOST, 0), handler)
        self.port: int = self.server.server_address[1]
        self.token = secrets.token_urlsafe(32)
        self.hosts = {"%s:%d" % (name, self.port) for name in (HOST, "localhost")}
        self.origins = {*APP_ORIGINS, *origins}
        self.workspace = Workspace()
        self.stop_after_reply = False
        self._stopped = threading.Event()
        self._stop_lock = threading.Lock()

    @property
    def url(self) -> str:
        return "http://%s:%d" % (HOST, self.port)

    def is_token(self, value: str) -> bool:
        return hmac.compare_digest(value.encode("utf-8"), self.token.encode("utf-8"))

    def write_session(self) -> None:
        write_atomic(session_path(), json.dumps({
            "port": self.port, "token": self.token, "pid": os.getpid(), "version": __version__,
            "started_at": time.time()}) + "\n", private=True)

    def serve(self, ready: Callable[[], None] = lambda: None) -> None:
        """Работает до stop(). ready вызывается, когда файл сессии на месте и порт принимает запросы."""
        try:
            self.write_session()
            threading.Thread(target=self.workspace.watch, daemon=True).start()
            ready()
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.server.server_close()
            self._forget_session()
            self._stopped.set()

    def _forget_session(self) -> None:
        """Удаляет файл сессии, если его ещё не занял другой демон."""
        try:
            if json.loads(session_path().read_text(encoding="utf-8")).get("token") == self.token:
                session_path().unlink()
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        """Останавливает агентов, потом сервер."""
        with self._stop_lock:
            if self._stopped.is_set():
                return
            self.workspace.close()
            self.server.shutdown()
            self._stopped.wait(5)


def session_path() -> Path:
    return data_dir() / "daemon.json"


def running_daemon() -> Optional[Dict[str, Any]]:
    """Сведения о демоне, который уже отвечает, или None."""
    import urllib.request

    try:
        info = json.loads(session_path().read_text(encoding="utf-8"))
        request = urllib.request.Request("http://%s:%d/api/version" % (HOST, int(info["port"])),
                                         headers={"Authorization": "Bearer " + info["token"]})
        # Прокси из окружения к локальному адресу не относится.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=2) as response:
            return dict(info) if response.status == 200 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def run_daemon(port: int, origins: Sequence[str], any_port: bool, exit_with_stdin: bool) -> Daemon:
    """Поднимает демона в текущем процессе и возвращается, когда он остановлен."""
    i18n.set_language("en")  # его тексты показывает английский интерфейс
    envpath.enrich()
    daemon = Daemon(port, origins, any_port)
    if exit_with_stdin:

        def wait_for_parent() -> None:
            """Родитель держит другой конец: закрытое окно или его сбой останавливают и демона."""
            try:
                # Мимо буфера: его замок, занятый этим потоком, роняет Python при выходе.
                while os.read(sys.stdin.fileno(), 4096):
                    pass
            except (OSError, ValueError):
                pass
            daemon.stop()

        threading.Thread(target=wait_for_parent, daemon=True).start()

    def stop(_number: int, _frame: Any) -> None:
        # Из обработчика сигнала ждать нельзя: сервер крутится в этом же потоке.
        threading.Thread(target=daemon.stop, daemon=True).start()

    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    daemon.serve(lambda: print(json.dumps({"event": "ready", "port": daemon.port, "pid": os.getpid()}), flush=True))
    return daemon
