import type { QueryClient } from "@tanstack/react-query";

import { message, setConnection } from "./api";
import { type Connection, findDaemon, forget, inApp } from "./connection";
import { toast, useStore } from "./store";
import type { Agent, AgentList, Cooldown, JobResult, ProjectDetails, RunState, State, StreamMessage } from "./types";

export const keys = {
  state: ["state"] as const,
  project: (id: string) => ["project", id] as const,
  events: (id: string) => ["events", id] as const,
  worktrees: (id: string) => ["worktrees", id] as const,
  diff: (id: string, tree: string) => ["diff", id, tree] as const,
  file: (id: string, name: string) => ["file", id, name] as const,
  stats: (project: string, days: number) => ["stats", project, days] as const,
  recent: (project: string) => ["recent", project] as const,
  agents: ["agents"] as const,
  config: ["config"] as const,
};

/**
 * Помечает данные устаревшими. Самую первую загрузку invalidateQueries не перезапускает,
 * поэтому ответ, который начал готовиться до события, запрашиваем ещё раз.
 */
export function refresh(client: QueryClient, queryKey: readonly unknown[]): void {
  void client.invalidateQueries({ queryKey });
  for (const query of client.getQueryCache().findAll({ queryKey })) {
    if (query.state.data === undefined && query.state.fetchStatus === "fetching") {
      void query.promise?.catch(() => undefined).then(() => client.invalidateQueries({ queryKey: query.queryKey, exact: true }));
    }
  }
}

/** После записи прямо в кэш: запрос, который сейчас в пути, мог снять более старое состояние. */
function outrun(client: QueryClient, queryKey: readonly unknown[]): void {
  if (client.isFetching({ queryKey })) refresh(client, queryKey);
}

function setRun(client: QueryClient, project: string, run: RunState): void {
  client.setQueryData<State>(keys.state, (old) =>
    old && { ...old, projects: old.projects.map((item) => (item.id === project ? { ...item, run } : item)) });
  client.setQueryData<ProjectDetails>(keys.project(project), (old) => old && { ...old, run });
}

function setCooldowns(client: QueryClient, cooldowns: Record<string, Cooldown>): void {
  const mark = (agents: Agent[]): Agent[] => agents.map((agent) => ({ ...agent, cooldown: cooldowns[agent.name] ?? null }));
  client.setQueryData<State>(keys.state, (old) => old && { ...old, agents: mark(old.agents) });
  client.setQueryData<AgentList>(keys.agents, (old) => old && { ...old, agents: mark(old.agents) });
}

const JOB_TEXT: Record<string, [Parameters<typeof toast>[0], string]> = {
  merged: ["good", "Merged to main."],
  needs_confirmation: ["warn", "The agent resolved the merge conflict. Check the diff, then merge."],
  conflict: ["bad", "The merge conflict could not be resolved. The branch is unchanged."],
  qa_failed: ["bad", "Checks failed after the merge, so nothing was merged."],
  files_differ: ["warn", "Nothing was merged. The project folder has other versions of some files, the branch shows which."],
  rolled_back: ["good", "Rolled back. The task is open again."],
  discarded: ["good", "Branch discarded."],
  done: ["good", "The agent finished the changes you asked for."],
  limit: ["warn", "Every agent is on cooldown. Send it back again later."],
  stopped: ["warn", "The agent was stopped."],
  failed: ["bad", "The agent did not finish the changes."],
};

export function announceJob(result: JobResult): void {
  if (result.error) toast("bad", result.error);
  else if (result.result) {
    const [tone, text] = JOB_TEXT[result.result] ?? ["warn", result.detail ?? `Finished: ${result.result}.`];
    toast(tone, text);
  }
}

/** Одно событие демона: обновляет кэш запросов или помечает его устаревшим. */
export function applyMessage(client: QueryClient, event: StreamMessage): void {
  const stale = (...names: (readonly unknown[])[]): void => {
    for (const queryKey of names) refresh(client, queryKey);
  };
  const project = event.project ?? "";
  switch (event.kind) {
    case "hello":
      // После обрыва связи мы могли пропустить что угодно.
      stale([]);
      break;
    case "agent":
      useStore.getState().push(event);
      if (event.data.type === "result" || event.data.type === "rate_limit" || event.data.data.verdict) stale(["stats"], ["recent"]);
      break;
    case "notice":
      useStore.getState().push(event);
      break;
    case "run":
      setRun(client, project, event.data);
      outrun(client, keys.state);
      outrun(client, keys.project(project));
      if (event.data.outcome && event.data.state === "idle") {
        useStore.getState().push(event);
        stale(keys.state, keys.project(project), keys.worktrees(project), ["stats"], ["recent"]);
      }
      break;
    case "files":
      stale(keys.project(project), keys.state, ["file", project]);
      break;
    case "worktrees":
      stale(keys.worktrees(project), ["diff", project], keys.project(project), keys.state);
      break;
    case "job":
      useStore.getState().push(event);
      announceJob(event.data);
      stale(keys.worktrees(project), ["diff", project], keys.project(project), keys.state);
      break;
    case "projects":
      stale(keys.state);
      break;
    case "cooldowns":
      setCooldowns(client, event.data);
      outrun(client, keys.state);
      outrun(client, keys.agents);
      break;
    case "config":
      stale(keys.config, keys.agents, keys.state, ["project"]);
      break;
  }
}

let stopCurrent: (() => void) | null = null;

/** Держит WebSocket открытым и переподключается. Повторный вызов заменяет прежнее соединение. */
export function startLive(client: QueryClient): () => void {
  stopCurrent?.();
  let socket: WebSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;
  let stopped = false;
  const { setLink, clearFeed } = useStore.getState();

  const again = (problem: string | null): void => {
    if (stopped) return;
    failures += 1;
    setLink(failures > 1 ? "offline" : "connecting", problem);
    timer = setTimeout(() => void open(), Math.min(500 * 2 ** Math.min(failures, 4), 5000));
  };

  const open = async (): Promise<void> => {
    let found: Connection | null;
    try {
      found = await findDaemon();
    } catch (error) {
      again(message(error));
      return;
    }
    if (stopped) return;
    setConnection(found);
    if (!found) {
      setLink("offline", null);
      return;
    }
    socket = new WebSocket(found.url.replace("http", "ws") + "/ws/events", ["vibe.v1", `bearer.${found.token}`]);
    let opened = false;
    socket.onmessage = (frame) => {
      const event = JSON.parse(String(frame.data)) as StreamMessage;
      if (event.kind === "hello") {
        opened = true;
        failures = 0;
        clearFeed();
        setLink("online");
      }
      applyMessage(client, event);
    };
    socket.onclose = () => {
      if (!opened && failures >= 3 && !inApp) {
        // Демон перезапустили: старый токен больше не подойдёт.
        forget();
        setConnection(null);
      }
      again(opened ? "The connection to the relay service was lost." : "The relay service does not answer.");
    };
  };

  void open();
  const stop = (): void => {
    stopped = true;
    clearTimeout(timer);
    if (socket) {
      socket.onclose = null;
      socket.close();
    }
  };
  stopCurrent = stop;
  return stop;
}
