import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

import { setConnection } from "../lib/api";
import { useStore } from "../lib/store";
import type { Agent, AgentEventData, FeedMessage, NoticeData, Project, ProjectDetails, RunState, State, Task, Worktree } from "../lib/types";

export const idle: RunState = { state: "idle", parallel: false, active: [], outcome: null, jobs: {} };

export const task = (id: string, title: string, rest: Partial<Task> = {}): Task => ({
  id, title, tag: "code", done: false, details: [], after: [], waiting_for: [], line_no: 1, qa: null, worktree: null, ...rest,
});

export const project = (rest: Partial<Project> = {}): Project => ({
  id: "p1", path: "/work/shop", name: "shop", exists: true, initialized: true, is_repo: true, run: idle, open: 2, closed: 1,
  by_tag: { code: 2 }, next_task: "[code] First", worktrees: {}, handoff: [], error: null, ...rest,
});

export const details = (tasks: Task[], rest: Partial<ProjectDetails> = {}): ProjectDetails => ({
  ...project(), branch: "main", tasks, qa: { enabled: true, source: "AGENTS.md", checks: [{ name: "Tests", command: "npm test" }] }, ...rest,
});

export const worktree = (rest: Partial<Worktree> = {}): Worktree => ({
  id: "a", branch: "vibe/task-a", path: "/work/shop.worktrees/task-a", base_branch: "main", task: { title: "First", label: "[code] First", tag: "code" },
  status: "ready", agent: "codex", error: "", qa: null, new_tasks: [], left_out: [], merge: null, created_at: 0, updated_at: 0,
  files: [], additions: 0, deletions: 0, job: null, running: false, ...rest,
});

export const agent = (name: string, rest: Partial<Agent> = {}): Agent => ({
  name, title: name, state: "enabled", adapter: name, config: { command: [name] }, executable: `/bin/${name}`, install: "", cooldown: null, ...rest,
});

export const state = (rest: Partial<State> = {}): State => ({
  version: "2.0.0", started_at: 0, projects: [project()], agents: [agent("claude"), agent("codex")], usage: null, errors: [], ...rest,
});

let seq = 0;
export function agentEvent(type: AgentEventData["type"], text: string, data: Record<string, unknown> = {}, rest: Partial<AgentEventData> = {}): FeedMessage {
  seq += 1;
  const event: AgentEventData = { kind: "agent", type, agent: "claude", text, data, ts: seq, task: "[code] A", task_id: "a", branch: "", ...rest };
  return { seq, kind: "agent", project: "p1", ts: seq, data: event };
}

export function notice(code: string, text: string, params: Record<string, string> = {}, rest: Partial<NoticeData> = {}): FeedMessage {
  seq += 1;
  const event: NoticeData = { kind: "notice", code, text, level: "info", params, ts: seq, task: "[code] A", task_id: "a", branch: "", ...rest };
  return { seq, kind: "notice", project: "p1", ts: seq, data: event };
}

export function finished(outcome: RunState["outcome"]): FeedMessage {
  seq += 1;
  return { seq, kind: "run", project: "p1", ts: seq, data: { ...idle, outcome } };
}

export interface Call {
  method: string;
  path: string;
  body: unknown;
}

/** Подменяет fetch: ответы по «МЕТОД /путь». Возвращает список запросов. Сами данные тут тестовые. */
export function serve(answers: Record<string, unknown>): Call[] {
  const calls: Call[] = [];
  setConnection({ url: "http://127.0.0.1:1", token: "secret" });
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
    const path = url.replace("http://127.0.0.1:1", "");
    const method = init.method ?? "GET";
    calls.push({ method, path, body: typeof init.body === "string" ? JSON.parse(init.body) : undefined });
    const answer = answers[`${method} ${path}`];
    const [status, body] = answer === undefined ? [404, { error: { code: "missing", message: `No answer for ${method} ${path}` } }]
      : Array.isArray(answer) && typeof answer[0] === "number" ? (answer as [number, unknown]) : [200, answer];
    return Promise.resolve(new Response(JSON.stringify(body), { status }));
  });
  return calls;
}

export function show(element: ReactElement, seed: [readonly unknown[], unknown][] = []) {
  useStore.setState({ link: "online", problem: null, feed: {}, toasts: [], palette: false, adding: false });
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  for (const [key, data] of seed) client.setQueryData(key, data);
  return { client, ...render(<QueryClientProvider client={client}>{element}</QueryClientProvider>) };
}
