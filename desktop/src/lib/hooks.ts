import { type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useSyncExternalStore } from "react";

import { api, enc, message } from "./api";
import { keys } from "./live";
import { toast, useStore } from "./store";
import type {
  AgentList, Attempt, ConfigView, Diff, FeedMessage, ProjectDetails, ProjectFile, State, Stats, Worktree,
} from "./types";

/* Общие часы: один таймер на всё приложение. */
let now = Date.now() / 1000;
const listeners = new Set<() => void>();
let ticker: ReturnType<typeof setInterval> | undefined;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  ticker ??= setInterval(() => {
    now = Date.now() / 1000;
    listeners.forEach((call) => call());
  }, 1000);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) {
      clearInterval(ticker);
      ticker = undefined;
    }
  };
}

/** Время в секундах, обновляется раз в секунду. */
export function useNow(): number {
  return useSyncExternalStore(subscribe, () => now);
}

export const useAppState = () => useQuery({ queryKey: keys.state, queryFn: () => api.get<State>("/api/state") });

export const useProject = (id: string) =>
  useQuery({ queryKey: keys.project(id), queryFn: () => api.get<ProjectDetails>(`/api/projects/${enc(id)}`) });

export const useWorktrees = (id: string) =>
  useQuery({
    queryKey: keys.worktrees(id),
    queryFn: async () => (await api.get<{ worktrees: Worktree[] }>(`/api/projects/${enc(id)}/worktrees`)).worktrees,
    // О каждой правке файла агент не сообщает, поэтому пока он работает, строки пересчитываются сами.
    refetchInterval: (query) => (query.state.data?.some((tree) => tree.running) ? 4000 : false),
  });

export const useDiff = (id: string, tree: string, working: boolean) =>
  useQuery({
    queryKey: keys.diff(id, tree),
    queryFn: () => api.get<Diff>(`/api/projects/${enc(id)}/worktrees/${enc(tree)}/diff`),
    refetchInterval: working ? 4000 : false,
  });

export const useFile = (id: string, name: string) =>
  useQuery({ queryKey: keys.file(id, name), queryFn: () => api.get<ProjectFile>(`/api/projects/${enc(id)}/files/${name}`) });

export const useStats = (project: string, days: number) =>
  useQuery({
    queryKey: keys.stats(project, days),
    queryFn: () => api.get<Stats>(`/api/stats?days=${days}${project ? `&project=${enc(project)}` : ""}`),
    placeholderData: (previous) => previous,
  });

export const useRecent = (project: string) =>
  useQuery({
    queryKey: keys.recent(project),
    queryFn: async () => (await api.get<{ attempts: Attempt[] }>(`/api/stats/recent?limit=50${project ? `&project=${enc(project)}` : ""}`)).attempts,
    placeholderData: (previous) => previous,
  });

export const useAgents = () => useQuery({ queryKey: keys.agents, queryFn: () => api.get<AgentList>("/api/agents") });
export const useConfig = () => useQuery({ queryKey: keys.config, queryFn: () => api.get<ConfigView>("/api/config") });

const NOTHING: FeedMessage[] = [];

/** История проекта и живой хвост без повторов. */
export function useFeed(id: string): { messages: FeedMessage[]; loading: boolean } {
  const history = useQuery({
    queryKey: keys.events(id),
    queryFn: async () => (await api.get<{ events: FeedMessage[] }>(`/api/projects/${enc(id)}/events?limit=2000`)).events,
  });
  const live = useStore((state) => state.feed[id] ?? NOTHING);
  const messages = useMemo(() => {
    const old = history.data ?? NOTHING;
    const seen = new Set(old.map((item) => `${item.seq}/${item.ts}`));
    return [...old, ...live.filter((item) => !seen.has(`${item.seq}/${item.ts}`))];
  }, [history.data, live]);
  return { messages, loading: history.isPending };
}

/** Ошибка действия показывается уведомлением. */
export function reportError(error: unknown): void {
  toast("bad", message(error));
}

/** Действие с демоном: блокирует кнопку, показывает ошибку, по желанию сообщает об успехе. */
export function useAction<Input = void, Output = unknown>(
  work: (input: Input, client: QueryClient) => Promise<Output>,
  options: { success?: string; done?: (output: Output, input: Input) => void } = {},
) {
  const client = useQueryClient();
  return useMutation<Output, Error, Input>({
    mutationFn: (input) => work(input, client),
    onError: reportError,
    onSuccess: (output, input) => {
      if (options.success) toast("good", options.success);
      options.done?.(output, input);
    },
  });
}

/** Сочетание клавиш на всё окно. mod это Ctrl или Cmd. */
export function useShortcut(key: string, run: () => void): void {
  useEffect(() => {
    const listen = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.code === `Key${key.toUpperCase()}`) {
        event.preventDefault();
        run();
      }
    };
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, [key, run]);
}

export const isMac = /mac/i.test(navigator.userAgent);
