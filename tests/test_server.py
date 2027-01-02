import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from tests.helpers import FAKE_WORKER, ROOT
from tests.support import EngineCase
from tests.ws_client import WebSocketClient
from vibe_relay import envpath, i18n, server, templates, websocket
from vibe_relay.sessions import Hub
from vibe_relay.store import CooldownStore

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Api:
    """Ответ всегда (код, JSON), ошибки HTTP исключений не бросают."""

    def __init__(self, port, token):
        self.port, self.token = port, token

    def __call__(self, method, path, body=None, headers=None, raw=None, auth=True):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method)
        if auth:
            request.add_header("Authorization", "Bearer " + self.token)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with OPENER.open(request, timeout=30) as response:
                text = response.read()
                self.headers = dict(response.headers)
                return response.status, json.loads(text) if text else None
        except urllib.error.HTTPError as exc:
            self.headers = dict(exc.headers)
            text = exc.read()
            return exc.code, json.loads(text) if text else None


class StartTest(unittest.TestCase):
    def test_start_does_not_ask_dns(self):
        """На macOS вопрос об имени 127.0.0.1 задерживал запуск приложения на 35 секунд."""
        with mock.patch("socket.getfqdn", side_effect=AssertionError("вопрос к DNS")):
            daemon = server.Daemon(0)
        self.addCleanup(daemon.server.server_close)
        self.assertEqual(daemon.server.server_address, ("127.0.0.1", daemon.port))


class DaemonCase(EngineCase):
    fake = FAKE_WORKER

    def setUp(self):
        super().setUp()
        patch = self.in_env()
        patch.start()
        self.addCleanup(patch.stop)
        i18n.set_language("en")
        self.daemon = server.Daemon(0, ["http://127.0.0.1:4173"])
        self.thread = threading.Thread(target=self.daemon.serve, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_daemon)
        self.api = Api(self.daemon.port, self.daemon.token)
        self.sockets = []

    def stop_daemon(self):
        for client in self.sockets:
            client.close()
        self.daemon.stop()
        self.thread.join(10)

    def ok(self, method, path, body=None, status=200):
        code, data = self.api(method, path, body)
        self.assertEqual(code, status, data)
        return data

    def refused(self, status, code, method, path, body=None, **kwargs):
        actual, data = self.api(method, path, body, **kwargs)
        self.assertEqual((actual, data["error"]["code"]), (status, code), data)
        return data["error"]["message"]

    def add(self, **body):
        return self.ok("POST", "/api/projects", dict({"path": str(self.project)}, **body))["id"]

    def listen(self, **kwargs):
        client = WebSocketClient(self.daemon.port, self.daemon.token, **kwargs)
        self.sockets.append(client)
        return client

    def git_project(self):
        self.git("init", "-q", "-b", "main")
        self.write("AGENTS.md", "# Rules\n\n## Commands\n- **Tests:** `%s`\n" % self.write_check())
        self.write("HANDOFF.md", templates.HANDOFF_MD_EN)
        self.write("app.txt", "one\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")


def finished(message):
    return message["kind"] == "run" and message["data"]["state"] == "idle" and message["data"]["outcome"]


class SecurityTest(DaemonCase):
    def test_listens_on_the_loopback_only(self):
        self.assertEqual(self.daemon.server.server_address[0], "127.0.0.1")
        for address in {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}:
            if address.startswith("127."):
                continue
            with self.assertRaises(OSError, msg=address):
                socket.create_connection((address, self.daemon.port), timeout=2)

    def test_token_is_required_everywhere(self):
        checked = 0
        for method, pattern, _handler in server._ROUTES:
            path = pattern.pattern.strip("^$").replace("(?P<project>[^/]+)", "x").replace("(?P<name>[^/]+)", "x")
            path = path.replace("(?P<task>[^/]+)", "x").replace("(?P<tree>[^/]+)", "x")
            self.refused(401, "unauthorized", method, path, auth=False)
            self.refused(401, "unauthorized", method, path, headers={"Authorization": "Bearer wrong"})
            checked += 1
        self.assertGreater(checked, 32)
        self.assertEqual(self.api("GET", "/api/health", auth=False)[0], 200)
        self.assertNotIn(self.daemon.token, json.dumps(self.api("GET", "/api/health", auth=False)[1]))

    def test_token_changes_and_the_file_is_private(self):
        other = server.Daemon(0)
        self.addCleanup(other.server.server_close)
        self.assertNotEqual(other.token, self.daemon.token)
        self.assertGreaterEqual(len(self.daemon.token), 43)
        path = self.home / ".vibe_relay" / "daemon.json"
        self.wait_for(path.exists)
        self.assertEqual(json.loads(path.read_text("utf-8"))["token"], self.daemon.token)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_foreign_host_header(self):
        """DNS rebinding: чужой домен, который указывает на 127.0.0.1."""
        for host in ("evil.example", "evil.example:%d" % self.daemon.port, "127.0.0.1", "127.0.0.1:1", ""):
            self.refused(421, "bad_host", "GET", "/api/state", headers={"Host": host})
        self.assertEqual(self.api("GET", "/api/state", headers={"Host": "localhost:%d" % self.daemon.port})[0], 200)

    def test_foreign_origin(self):
        for origin in ("https://evil.example", "null", "http://127.0.0.1:%d.evil.example" % self.daemon.port,
                       "http://localhost:3000", "tauri://localhost.evil.example"):
            self.refused(403, "bad_origin", "GET", "/api/state", headers={"Origin": origin})
            self.assertNotIn("Access-Control-Allow-Origin", self.api.headers)
            self.assertEqual(self.api("OPTIONS", "/api/run", headers={"Origin": origin})[0], 403)

    def test_app_origins_and_preflight(self):
        for origin in ("tauri://localhost", "http://tauri.localhost", "http://127.0.0.1:4173"):
            self.assertEqual(self.api("GET", "/api/state", headers={"Origin": origin})[0], 200)
            self.assertEqual(self.api.headers["Access-Control-Allow-Origin"], origin)
            status, _ = self.api("OPTIONS", "/api/run", auth=False, headers={
                "Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Private-Network": "true"})
            self.assertEqual(status, 204)
            self.assertIn("Authorization", self.api.headers["Access-Control-Allow-Headers"])
            self.assertEqual(self.api.headers["Access-Control-Allow-Private-Network"], "true")

    def test_websocket_checks(self):
        port, token = self.daemon.port, self.daemon.token
        cases = [
            ({"token": ""}, 401), ({"token": "wrong"}, 401), ({"token": token, "protocols": ["bearer." + token]}, 401),
            ({"token": token, "origin": "https://evil.example"}, 403), ({"token": token, "host": "evil.example"}, 421),
            ({"token": token, "version": "8"}, 400), ({"token": token}, 101),
            ({"token": token, "origin": "tauri://localhost"}, 101)]
        for options, status in cases:
            client = WebSocketClient(port, **options)
            self.sockets.append(client)
            self.assertEqual(client.status, status, options)
        self.assertEqual(client.headers["sec-websocket-protocol"], "vibe.v1")
        self.assertEqual(self.api("GET", "/ws/events?token=" + token, auth=False)[0], 401, "токен в адресе не принимается")

    def test_path_traversal(self):
        project = self.add()
        (self.temp / "secret.txt").write_text("секрет", "utf-8")
        for name in ("../secret.txt", "..%2Fsecret.txt", "%2e%2e%2fsecret.txt", "..%5Csecret.txt", "check.py", ".env",
                     "%2Fetc%2Fpasswd", "TASKS.md%2F..%2F..%2Fsecret.txt", "TASKS.md%00.txt"):
            for method, body in (("GET", None), ("PUT", {"text": "x", "version": ""})):
                status, data = self.api(method, "/api/projects/%s/files/%s" % (project, name), body)
                self.assertEqual(status, 404, name)
                self.assertNotIn("секрет", json.dumps(data, ensure_ascii=False))
        for name in ("../" + project, "%2e%2e", "0" * 10):
            self.assertEqual(self.api("GET", "/api/projects/" + name)[0], 404)
        self.assertEqual((self.temp / "secret.txt").read_text("utf-8"), "секрет")

    @unittest.skipIf(os.name == "nt", "симлинки на Windows требуют прав")
    def test_link_that_leads_outside(self):
        project = self.add()
        (self.temp / "secret.txt").write_text("секрет", "utf-8")
        os.symlink(self.temp / "secret.txt", self.project / "TASKS.md")
        self.refused(403, "outside_project", "GET", "/api/projects/%s/files/TASKS.md" % project)
        self.refused(403, "outside_project", "PUT", "/api/projects/%s/files/TASKS.md" % project, {"text": "x", "version": ""})
        self.refused(403, "outside_project", "POST", "/api/projects/%s/tasks" % project, {"title": "x"})
        self.assertEqual((self.temp / "secret.txt").read_text("utf-8"), "секрет")

    def test_bad_bodies(self):
        self.refused(415, "json_only", "POST", "/api/projects", {"path": "/"}, headers={"Content-Type": "text/plain"})
        self.refused(400, "bad_json", "POST", "/api/projects", raw=b"{")
        self.refused(400, "bad_json", "POST", "/api/projects", raw=b"[]")
        self.refused(400, "bad_request", "POST", "/api/projects", {})
        self.refused(400, "bad_request", "POST", "/api/projects", {"path": 5})
        self.refused(413, "too_large", "POST", "/api/projects", raw=b"{}", headers={"Content-Length": str(3 * 1024 * 1024)})
        self.refused(404, "not_found", "GET", "/api/nothing")
        self.refused(405, "method_not_allowed", "DELETE", "/api/state")

    def test_folders_that_are_not_projects(self):
        self.refused(400, "bad_path", "POST", "/api/projects", {"path": "relative/path"})
        self.refused(404, "no_folder", "POST", "/api/projects", {"path": str(self.temp / "нет")})
        self.refused(400, "bad_path", "POST", "/api/projects", {"path": os.path.abspath(os.sep)})
        self.refused(400, "bad_path", "POST", "/api/projects", {"path": str(Path.home())})


class ProjectApiTest(DaemonCase):
    def test_add_init_edit_and_remove(self):
        data = self.ok("POST", "/api/projects", {"path": str(self.project), "init": True, "language": "en"})
        self.assertTrue(data["initialized"])
        self.assertEqual((data["name"], data["open"], data["run"]["state"]), ("мой проект", 1, "idle"))
        self.assertIn("relay started", data["handoff"][0])
        project = "/api/projects/" + data["id"]
        self.assertEqual(self.add(), data["id"], "повторное добавление не создаёт второй проект")
        tasks = self.ok("POST", project + "/tasks", {"title": "Write docs", "tag": "code", "details": "one\ntwo"})["tasks"]
        first, second = tasks
        self.assertEqual((second["title"], second["tag"], second["details"]), ("Write docs", "code", ["one", "two"]))
        tasks = self.ok("POST", project + "/tasks/order", {"order": [second["id"], first["id"]]})["tasks"]
        self.assertEqual([task["id"] for task in tasks], [second["id"], first["id"]])
        tasks = self.ok("PATCH", "%s/tasks/%s" % (project, second["id"]), {"tag": "test", "done": True})["tasks"]
        self.assertEqual((tasks[0]["tag"], tasks[0]["done"]), ("test", True))
        self.ok("PATCH", "%s/tasks/%s" % (project, first["id"]), {"after": ["prev"]})
        self.assertIn("{after: prev}", self.read("TASKS.md"))
        self.assertEqual(len(self.ok("DELETE", "%s/tasks/%s" % (project, first["id"]))["tasks"]), 1)
        self.refused(404, "task_missing", "DELETE", "%s/tasks/%s" % (project, first["id"]))
        self.refused(400, "bad_tag", "POST", project + "/tasks", {"title": "x", "tag": "boss"})
        self.refused(400, "empty_title", "POST", project + "/tasks", {"title": "  "})
        self.refused(400, "order_mismatch", "POST", project + "/tasks/order", {"order": []})
        self.refused(400, "bad_request", "POST", project + "/tasks", {"title": "x", "after": ["a} - [x] b"]})
        self.ok("DELETE", project)
        self.assertEqual(self.ok("GET", "/api/projects")["projects"], [])
        self.assertTrue((self.project / "TASKS.md").exists(), "файлы проекта остаются на месте")

    def test_files_and_lost_updates(self):
        self.write("TASKS.md", "- [ ] [code] А\r\n")
        path = "/api/projects/%s/files/TASKS.md" % self.add()
        data = self.ok("GET", path)
        saved = self.ok("PUT", path, {"text": "- [ ] [code] Б\n", "version": data["version"]})
        self.assertEqual(self.read("TASKS.md"), "- [ ] [code] Б\n")
        self.refused(409, "file_changed", "PUT", path, {"text": "x", "version": data["version"]})
        self.refused(400, "bad_request", "PUT", path, {"text": "x"})
        self.ok("PUT", path, {"text": "x", "version": saved["version"]})
        missing = self.ok("GET", path.replace("TASKS", "HANDOFF"))
        self.assertEqual((missing["exists"], missing["version"]), (False, ""))
        self.ok("PUT", path.replace("TASKS", "HANDOFF"), {"text": "# H\n", "version": ""})

    def test_state_for_the_main_screen(self):
        self.tasks("[code] А", "[ui] Б")
        self.add()
        with self.in_env():
            CooldownStore().set("codex", time.time() + 900, "limit")
        state = self.ok("GET", "/api/state")
        self.assertEqual(state["projects"][0]["by_tag"], {"code": 1, "ui": 1})
        rows = {row["name"]: row for row in state["agents"]}
        self.assertEqual((rows["codex"]["cooldown"]["reason"], rows["claude"]["cooldown"]), ("limit", None))
        self.assertTrue(rows["claude"]["executable"])
        self.assertEqual(rows["opencode"]["state"], "available")
        self.assertEqual(state["usage"]["totals"]["attempts"], 0)
        self.assertEqual(self.ok("POST", "/api/reset-cooldown", {"agent": "codex"})["removed"], ["codex"])

    def test_vanished_folder_and_broken_config(self):
        self.add()
        for _ in range(50):  # Windows не даёт переименовать папку, пока в ней дорабатывает git status
            try:
                os.rename(self.project, self.temp / "унесли")
                break
            except PermissionError:
                time.sleep(0.2)
        self.assertFalse(self.ok("GET", "/api/state")["projects"][0]["exists"])
        (self.home / ".vibe_relay_config.json").write_text("{", "utf-8")
        state = self.ok("GET", "/api/state")
        self.assertIn("damaged", state["errors"][0])
        self.assertIn("damaged", self.ok("GET", "/api/config")["error"])

    def test_config(self):
        data = self.ok("GET", "/api/config")
        config = dict(data["user"], cooldown_min=33)
        changed = self.ok("PUT", "/api/config", {"config": config, "version": data["version"]})
        self.assertEqual(changed["effective"]["cooldown_min"], 33)
        self.refused(409, "file_changed", "PUT", "/api/config", {"config": config, "version": data["version"]})
        self.assertIn("unknown agent boss", self.refused(409, "refused", "PUT", "/api/config",
                                                         {"config": {"routing": {"code": ["boss"]}}}))
        self.assertEqual(self.ok("GET", "/api/config")["effective"]["cooldown_min"], 33, "плохой конфиг не сохранён")
        rows = {row["name"]: row for row in self.ok("POST", "/api/agents/opencode/enable")["agents"]}
        self.assertEqual(rows["opencode"]["state"], "enabled")
        self.ok("POST", "/api/agents/codex/disable")
        self.refused(409, "refused", "POST", "/api/agents/boss/enable")

    def test_limit_patterns_can_be_tried(self):
        result = self.ok("POST", "/api/config/test-limit", {"text": "You've hit your session limit · resets in 2h"})
        self.assertTrue(result["limit"])
        self.assertAlmostEqual(result["until"], time.time() + 7200, delta=5)
        self.assertFalse(self.ok("POST", "/api/config/test-limit", {"text": "boom"})["limit"])
        self.assertTrue(self.ok("POST", "/api/config/test-limit", {"text": "boom", "limit_patterns": ["bo+m"]})["limit"])
        self.refused(400, "bad_pattern", "POST", "/api/config/test-limit", {"text": "x", "limit_patterns": ["("]})

    def test_qa_plan(self):
        self.write("AGENTS.md", "## Commands\n- Tests: `npm test`\n")
        project = self.add()
        self.assertEqual(self.ok("GET", "/api/projects/%s/qa" % project)["checks"][0]["command"], "npm test")
        self.write("vibe.toml", "[qa\n")
        self.assertIn("vibe.toml", self.ok("GET", "/api/projects/" + project)["error"])


class RunApiTest(DaemonCase):
    def test_events_of_a_whole_run(self):
        self.git_project()
        self.tasks("[code] First <<limit codex>> <<bug>> <<write a.txt: a>>", "[ui] Screen")
        project = self.add()
        client = self.listen()
        self.assertEqual(client.receive()["kind"], "hello")
        self.assertEqual(self.ok("GET", "/api/state")["listeners"], 1)
        self.assertEqual(self.ok("POST", "/api/run", {"project_id": project})["state"], "running")
        seen = client.until(finished)
        outcome = seen[-1]["data"]["outcome"]
        self.assertEqual((outcome["status"], outcome["completed"], outcome["manual"]), ("done", 1, ["[ui] Screen"]))
        self.assertIn("You are the Antigravity IDE agent", outcome["antigravity_prompt"])
        agent_events = [m["data"] for m in seen if m["kind"] == "agent"]
        types = {event["type"] for event in agent_events}
        self.assertEqual(types, {"text", "tool_use", "rate_limit", "qa_status", "result"})
        verdicts = [e["data"]["status"] for e in agent_events if e["data"].get("verdict")]
        self.assertEqual(verdicts, ["failed", "passed"])
        if not any(m["kind"] == "cooldowns" for m in seen):
            client.until(lambda m: m["kind"] == "cooldowns" and "codex" in m["data"])
        self.assertTrue(all(m["project"] == project for m in seen if m["kind"] in ("agent", "notice", "run")))
        self.assertEqual([m["seq"] for m in seen], sorted(m["seq"] for m in seen))
        history = self.ok("GET", "/api/projects/%s/events?limit=5" % project)["events"]
        self.assertEqual(len(history), 5)
        stats = self.ok("GET", "/api/stats?days=7&project=" + project)
        self.assertEqual((stats["totals"]["closed"], stats["totals"]["qa_failed"], stats["totals"]["limits"]), (1, 1, 1))
        self.assertEqual(len(self.ok("GET", "/api/stats/recent")["attempts"]), 3)

    def test_history_survives_a_restart(self):
        self.tasks("[code] First")
        project = self.add()
        client = self.listen()
        self.ok("POST", "/api/run", {"project_id": project})
        client.until(finished)
        second = server.Daemon(0)
        self.addCleanup(second.server.server_close)
        events = list(second.workspace.session(project).history)
        self.assertTrue(any(m["kind"] == "notice" and m["data"]["code"] == "run.closed" for m in events))

    def test_pause_resume_stop(self):
        self.tasks("[code] One <<sleep 1>>", "[code] Two", "[code] Three <<sleep 60>>")
        project = {"project_id": self.add()}
        self.refused(409, "not_running", "POST", "/api/pause", project)
        client = self.listen()
        self.ok("POST", "/api/run", project)
        self.refused(409, "already_running", "POST", "/api/run", project)
        client.until(lambda m: m["kind"] == "run" and m["data"]["active"])
        self.assertEqual(self.ok("POST", "/api/pause", project)["state"], "pausing")
        client.until(lambda m: m["kind"] == "run" and m["data"]["state"] == "paused")
        self.assertEqual(self.read("TASKS.md").count("[x]"), 1)
        self.assertEqual(self.ok("POST", "/api/resume", project)["state"], "running")
        client.until(lambda m: m["kind"] == "notice" and "Three" in m["data"]["task"])
        self.assertEqual(self.ok("POST", "/api/stop", project)["state"], "stopping")
        self.assertEqual(client.until(finished)[-1]["data"]["outcome"]["status"], "stopped")
        self.assertEqual(self.read("TASKS.md").count("[x]"), 2)
        self.refused(409, "not_running", "POST", "/api/stop", project)

    def test_stop_right_after_the_end_does_not_stick(self):
        self.tasks("[code] One")
        project = {"project_id": self.add()}
        session = self.daemon.workspace.session(project["project_id"])
        answers = []

        def stop_at_the_end(kind, data, **_):
            if kind == "run" and data["outcome"]:  # поток запуска в этот миг ещё жив
                answers.append((session.thread.is_alive(), self.api("POST", "/api/stop", project)[0]))
            return publish(kind, data, **_)

        publish = session.publish
        with mock.patch.object(session, "publish", stop_at_the_end):
            self.ok("POST", "/api/run", project)
            session.thread.join(30)
        self.assertEqual(answers, [(True, 409)])
        self.assertEqual(session.run_state()["state"], "idle")
        self.ok("POST", "/api/run", project)

    def test_switch_agent(self):
        self.tasks("[code] One <<sleep 60>>")
        project = {"project_id": self.add()}
        client = self.listen()
        self.ok("POST", "/api/run", project)
        client.until(lambda m: m["kind"] == "agent" and m["data"]["text"] == "Работает codex")
        self.refused(400, "unknown_agent", "POST", "/api/switch-agent", dict(project, agent="boss"))
        self.refused(409, "same_agent", "POST", "/api/switch-agent", dict(project, agent="codex"))
        self.write("TASKS.md", self.read("TASKS.md").replace("<<sleep 60>>", "<<sleep 0>>"))
        self.ok("POST", "/api/switch-agent", dict(project, agent="claude"))
        seen = client.until(lambda m: m["kind"] == "run" and any(a["agent"] == "claude" for a in m["data"]["active"]))
        self.assertTrue(seen)
        self.ok("POST", "/api/stop", project)

    def test_retry_continues_with_the_failed_task(self):
        self.edit_config(lambda c: c.update(max_attempts=1))
        self.tasks("[code] One <<fail>>")
        project = {"project_id": self.add()}
        client = self.listen()
        self.ok("POST", "/api/run", dict(project, wait=False))
        outcome = client.until(finished)[-1]["data"]["outcome"]
        self.assertEqual((outcome["status"], outcome["task"]), ("failed", "[code] One <<fail>>"))
        self.write("TASKS.md", "- [ ] [code] One\n")
        self.ok("POST", "/api/retry", project)
        client.until(lambda m: m["kind"] == "run" and m["data"]["state"] == "running")
        self.assertEqual(client.until(finished)[-1]["data"]["outcome"]["status"], "done")

    def test_waiting_for_a_cooldown_is_a_state(self):
        self.tasks("[code] One")
        for name in ("claude", "codex"):
            CooldownStore().set(name, time.time() + 600, "limit")
        project = {"project_id": self.add()}
        client = self.listen()
        self.ok("POST", "/api/run", project)
        client.until(lambda m: m["kind"] == "run" and m["data"]["state"] == "waiting")
        self.ok("POST", "/api/stop", project)
        client.until(finished)

    def test_errors_become_an_outcome(self):
        project = {"project_id": self.add()}
        self.refused(409, "not_initialized", "POST", "/api/run", project)
        self.tasks("[code] One")
        self.edit_config(lambda c: [a.update(command=["no-such-cli-xyz"]) for a in c["agents"].values()])
        client = self.listen()
        self.ok("POST", "/api/run", project)
        outcome = client.until(finished)[-1]["data"]["outcome"]
        self.assertEqual(outcome["status"], "error")
        self.assertIn("No CLI agent was found", outcome["reason"])
        self.refused(409, "refused", "POST", "/api/run", dict(project, parallel=2))
        self.refused(400, "bad_request", "POST", "/api/run", dict(project, parallel=0))

    def test_external_edits_are_announced(self):
        self.tasks("[code] One")
        self.add()
        client = self.listen()
        time.sleep(1.2)
        self.write("TASKS.md", "- [ ] [code] Edited in an editor\n")
        seen = client.until(lambda m: m["kind"] == "files")
        self.assertEqual(seen[-1]["data"]["names"], ["TASKS.md"])


class WorktreeApiTest(DaemonCase):
    def setUp(self):
        super().setUp()
        self.git_project()

    def run_parallel(self, *lines, **options):
        self.tasks(*lines)
        self.project_id = self.add()
        client = self.listen()
        self.ok("POST", "/api/run", dict({"project_id": self.project_id, "parallel": len(lines)}, **options))
        client.until(finished)
        self.base = "/api/projects/%s/worktrees" % self.project_id
        return client, {row["task"]["title"].split(" <<")[0]: row for row in self.ok("GET", self.base)["worktrees"]}

    def test_review_merge_and_rollback(self):
        client, rows = self.run_parallel("[code] One <<append app.txt: two>>", "[code] Two <<append app.txt: three>>")
        one, two = rows["One"], rows["Two"]
        self.assertEqual((one["status"], one["additions"], one["qa"]["status"]), ("ready", 1, "passed"))
        diff = self.ok("GET", "%s/%s/diff" % (self.base, one["id"]))
        self.assertIn("+two", diff["diff"])
        self.assertEqual(self.ok("POST", "%s/%s/merge" % (self.base, one["id"]), {})["result"], "merged")
        status, data = self.api("POST", "%s/%s/merge" % (self.base, two["id"]), {})
        if status == 202:
            data = client.until(lambda m: m["kind"] == "job")[-1]["data"]
        self.assertEqual(data["result"], "needs_confirmation")
        self.assertNotIn("three", self.read("app.txt"))
        self.assertEqual(self.ok("POST", "%s/%s/merge" % (self.base, two["id"]), {"confirm_resolved": True})["result"], "merged")
        self.assertIn("three", self.read("app.txt"))
        self.refused(409, "refused", "POST", "%s/%s/merge" % (self.base, two["id"]), {})
        self.assertEqual(self.ok("POST", "%s/%s/rollback" % (self.base, two["id"]), {})["result"], "rolled_back")
        self.assertNotIn("three", self.read("app.txt"))
        tasks = self.ok("GET", "/api/projects/%s/tasks" % self.project_id)["tasks"]
        self.assertEqual([task["done"] for task in tasks], [True, False])

    def test_send_back_and_discard(self):
        client, rows = self.run_parallel("[code] One <<append a.txt: x>>", "[code] Two <<write b.txt: y>>")
        one, two = rows["One"], rows["Two"]
        self.refused(400, "bad_request", "POST", "%s/%s/send-back" % (self.base, one["id"]), {"comment": " "})
        status, _ = self.api("POST", "%s/%s/send-back" % (self.base, one["id"]), {"comment": "Add one more line"})
        self.assertEqual(status, 202)
        job = client.until(lambda m: m["kind"] == "job")[-1]["data"]
        self.assertEqual((job["kind"], job["result"], job["worktree"]), ("send_back", "done", one["id"]))
        diff = self.ok("GET", "%s/%s/diff" % (self.base, one["id"]))["diff"].replace("\r", "")
        self.assertIn("+x\n+x", diff)
        self.ok("POST", "%s/%s/discard" % (self.base, two["id"]), {})
        self.assertEqual([row["id"] for row in self.ok("GET", self.base)["worktrees"]], [one["id"]])
        self.refused(409, "refused", "GET", "%s/%s/diff" % (self.base, two["id"]))

    def test_merge_asks_which_version_of_a_secret_to_keep(self):
        self.write(".npmrc", "mine")
        _, rows = self.run_parallel("[code] One <<write a.txt: x>> <<write .npmrc: registry>>", "[code] Two <<write b.txt: y>>")
        tree = rows["One"]["id"]
        self.assertEqual(rows["One"]["left_out"], [{"path": ".npmrc", "clash": True}])
        self.assertEqual(self.ok("POST", "%s/%s/merge" % (self.base, tree), {}), {"ok": True, "result": "files_differ", "detail": ".npmrc"})
        self.assertEqual(self.ok("POST", "%s/%s/merge" % (self.base, tree), {"drop_files": True})["result"], "merged")
        self.assertEqual((self.read(".npmrc"), self.read("a.txt")), ("mine", "x\n"))

    def test_a_run_leaves_a_branch_that_was_sent_back_alone(self):
        client, rows = self.run_parallel("[code] One <<append a.txt: x>>", "[code] Two <<fail>>")
        tree, calls = rows["One"]["id"], self.temp / "calls"
        before = len(list(calls.iterdir()))
        with mock.patch.dict(os.environ, {"FAKE_SLEEP": "60"}):
            self.assertEqual(self.api("POST", "%s/%s/send-back" % (self.base, tree), {"comment": "More"})[0], 202)
            self.wait_for(lambda: len(list(calls.iterdir())) > before)
        self.ok("POST", "/api/run", {"project_id": self.project_id, "parallel": 2})
        client.until(finished)
        row = next(row for row in self.ok("GET", self.base)["worktrees"] if row["id"] == tree)
        self.assertEqual((row["status"], row["error"], row["running"]), ("running", "", True))
        self.ok("POST", "/api/stop", {"project_id": self.project_id, "worktree": tree})
        job = client.until(lambda m: m["kind"] == "job")[-1]["data"]
        self.assertEqual((job["worktree"], job["result"]), (tree, "stopped"))

    def test_stop_one_of_two(self):
        self.tasks("[code] One <<sleep 60>>", "[code] Two <<write b.txt: y>>")
        project = self.add()
        client = self.listen()
        self.ok("POST", "/api/run", {"project_id": project, "parallel": 2})
        seen = client.until(lambda m: m["kind"] == "notice" and m["data"]["code"] == "tree.ready")
        name = next(m["data"]["task_id"] for m in seen if m["kind"] == "notice" and m["data"]["task"].startswith("[code] One"))
        self.refused(400, "worktree_needed", "POST", "/api/switch-agent", {"project_id": project, "agent": "claude"})
        self.ok("POST", "/api/stop", {"project_id": project, "worktree": name})
        client.until(finished)
        rows = self.ok("GET", "/api/projects/%s/worktrees" % project)["worktrees"]
        self.assertEqual(sorted(row["status"] for row in rows), ["ready", "stopped"])


class HubTest(unittest.TestCase):
    def test_slow_client_is_dropped(self):
        hub = Hub()
        slow = hub.subscribe()
        with mock.patch.object(slow, "maxsize", 3):
            for number in range(5):
                hub.publish("x", number)
        self.assertIsNone(slow.get_nowait())
        self.assertEqual(hub._subscribers, [])


class WebSocketTest(unittest.TestCase):
    def connection(self, data):
        import io
        out = io.BytesIO()
        return websocket.Connection(io.BytesIO(data), out), out

    def client_frame(self, opcode, payload, final=True):
        mask = b"\x01\x02\x03\x04"
        size = bytes([0x80 | len(payload)]) if len(payload) < 126 else bytes([0x80 | 126]) + len(payload).to_bytes(2, "big")
        return bytes([(0x80 if final else 0) | opcode]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))

    def test_rfc_example_key(self):
        headers = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                   "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}
        self.assertEqual(websocket.accept_key(headers), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        for name, value in (("Sec-WebSocket-Key", "short"), ("Upgrade", "h2c"), ("Connection", "close")):
            self.assertIsNone(websocket.accept_key(dict(headers, **{name: value})))

    def test_fragments_ping_and_text(self):
        data = (self.client_frame(0x1, "При".encode(), final=False) + self.client_frame(0x9, b"hi")
                + self.client_frame(0x0, "вет".encode()))
        connection, out = self.connection(data)
        self.assertEqual(connection.receive(), "Привет")
        self.assertEqual(out.getvalue(), websocket.frame(0xA, b"hi"))

    def test_frame_sizes(self):
        self.assertEqual(websocket.frame(1, b"x" * 125)[:2], bytes([0x81, 125]))
        self.assertEqual(websocket.frame(1, b"x" * 126)[:4], bytes([0x81, 126, 0, 126]))
        self.assertEqual(websocket.frame(1, b"x" * 70000)[:2], bytes([0x81, 127]))

    def test_the_close_frame_is_the_last_and_the_only_one(self):
        """Закрывают и поток чтения, и поток рассылки. Второй кадр браузер считает ошибкой."""
        connection, out = self.connection(b"")
        threads = [threading.Thread(target=connection.close, args=(code,)) for code in (1000, 1001) * 8]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        with self.assertRaises(OSError):
            connection.send("поздно")
        self.assertEqual((len(out.getvalue()), out.getvalue()[:2]), (4, bytes([0x88, 2])))

    def test_violations_close_the_connection(self):
        unmasked = bytes([0x81, 2]) + b"hi"
        for data, code in ((unmasked, 1002), (self.client_frame(0x2, b"x"), 1003), (self.client_frame(0x1, b"\xff\xfe"), 1007),
                           (self.client_frame(0x0, b"x"), 1002), (bytes([0xC1, 0x80]) + b"\0" * 4, 1002), (b"", 1006),
                           (bytes([0x81, 0xFF]) + (1 << 40).to_bytes(8, "big") + b"\0" * 4, 1009),
                           (self.client_frame(0x8, (1001).to_bytes(2, "big")), 1001), (self.client_frame(0x3, b""), 1002)):
            with self.assertRaises(websocket.Closed, msg=data[:4]) as caught:
                self.connection(data)[0].receive()
            self.assertEqual(caught.exception.code, code, data[:4])


class ProcessTest(EngineCase):
    """Демон как отдельная программа: так его запускает десктоп-приложение."""

    fake = FAKE_WORKER

    def start(self, *args, stdin=subprocess.PIPE):
        process = subprocess.Popen([sys.executable, "-m", "vibe_relay", "daemon", "--port", "0", *args], cwd=str(ROOT),
                                   env=self.env(), stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        ready = json.loads(process.stdout.readline())
        info = json.loads((self.home / ".vibe_relay" / "daemon.json").read_text("utf-8"))
        self.assertEqual((ready["event"], ready["port"], info["pid"]), ("ready", info["port"], ready["pid"]))
        return process, Api(info["port"], info["token"])

    def wait(self, process, timeout=25):
        code = process.wait(timeout)
        self.assertFalse((self.home / ".vibe_relay" / "daemon.json").exists(), "файл сессии убран")
        return code

    def test_shutdown_request_and_second_daemon(self):
        process, api = self.start("--exit-with-stdin")
        self.assertIn("уже работает на порту", self.vibe("daemon", code=1))
        self.assertEqual(api("POST", "/api/shutdown", {})[0], 200)
        self.assertEqual(self.wait(process), 0)
        process.stdin.close()

    def test_closed_window_stops_the_daemon_and_its_agents(self):
        self.tasks("[code] One <<sleep 60>>")
        process, api = self.start("--exit-with-stdin")
        project = api("POST", "/api/projects", {"path": str(self.project)})[1]["id"]
        api("POST", "/api/run", {"project_id": project})
        self.wait_for(lambda: (self.temp / "calls").exists())
        self.assertEqual(api("POST", "/api/shutdown", {})[1]["error"]["code"], "agents_running")
        process.stdin.close()
        self.assertEqual(self.wait(process), 0)
        if os.name != "nt":
            found = subprocess.run(["ps", "-eo", "args"], stdout=subprocess.PIPE).stdout.decode("utf-8", "replace")
            self.assertNotIn(str(self.temp), found, "агент остался работать")
        self.assertIn("- [ ]", self.read("TASKS.md"))

    @unittest.skipIf(os.name == "nt", "SIGTERM на Windows завершает процесс сразу")
    def test_sigterm(self):
        process, _api = self.start(stdin=subprocess.DEVNULL)
        process.terminate()
        self.assertEqual(self.wait(process), 0)

    def test_busy_port(self):
        holder = socket.socket()
        self.addCleanup(holder.close)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = str(holder.getsockname()[1])
        self.assertIn("could not be opened", self.vibe("daemon", "--port", port, code=1))
        process = subprocess.Popen([sys.executable, "-m", "vibe_relay", "daemon", "--port", port, "--any-port"], cwd=str(ROOT),
                                   env=self.env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.assertNotEqual(json.loads(process.stdout.readline())["port"], int(port))
        process.terminate()
        process.stdout.close()
        process.wait(20)

    def test_bad_port(self):
        result = subprocess.run([sys.executable, "-m", "vibe_relay", "daemon", "--port", "99999"], env=self.env(),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 2)


class PathTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "на Windows PATH и так полный")
    def test_login_shell_path_is_added(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            shell = Path(folder) / "shell"
            shell.write_text('#!/bin/sh\necho "приветствие оболочки"\nPATH="/from/shell:/usr/bin"\neval "$2"\n', "utf-8")
            shell.chmod(0o755)
            with mock.patch.dict(os.environ, {"SHELL": str(shell), "PATH": "/usr/bin:/mine"}):
                envpath.enrich()
                self.assertEqual(os.environ["PATH"].split(":")[:3], ["/from/shell", "/usr/bin", "/mine"])
            with mock.patch.dict(os.environ, {"SHELL": "/no/such/shell", "PATH": "/mine"}):
                envpath.enrich()
                self.assertEqual(os.environ["PATH"].split(":")[0], "/mine")


if __name__ == "__main__":
    unittest.main()
