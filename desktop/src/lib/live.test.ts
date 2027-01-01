import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { agentEvent, details, finished, idle, state, task } from "../test/fixtures";
import { applyMessage, keys, refresh, startLive } from "./live";
import { useStore } from "./store";
import type { ProjectDetails, State } from "./types";

const message = (kind: string, data: unknown) => ({ seq: 1, kind, project: "p1", ts: 1, data }) as Parameters<typeof applyMessage>[1];
const running = { ...idle, state: "running" as const };
let client: QueryClient;

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(keys.state, state());
  client.setQueryData(keys.project("p1"), details([task("a", "A")]));
  useStore.setState({ feed: {}, toasts: [], link: "connecting", problem: null });
});
afterEach(() => vi.unstubAllGlobals());

const cached = (): { home: State | undefined; open: ProjectDetails | undefined } => ({
  home: client.getQueryData<State>(keys.state), open: client.getQueryData<ProjectDetails>(keys.project("p1")),
});
const isStale = (key: readonly unknown[]): boolean => client.getQueryState(key)?.isInvalidated ?? false;

describe("live updates", () => {
  it("shows a new run state at once in both places", () => {
    applyMessage(client, message("run", running));
    expect([cached().home?.projects[0]?.run.state, cached().open?.run.state]).toEqual(["running", "running"]);
    expect(isStale(keys.project("p1"))).toBe(false);
  });

  it("reloads what a finished run could have changed", () => {
    applyMessage(client, finished({ status: "done", completed: 1, reason: "", task: null, task_id: null, waits: {}, at: 1 }));
    expect([isStale(keys.state), isStale(keys.project("p1"))]).toEqual([true, true]);
    expect(useStore.getState().feed.p1).toHaveLength(1);
  });

  it("sets and clears cooldowns", () => {
    applyMessage(client, message("cooldowns", { codex: { until: 99, until_local: "", reason: "limit" } }));
    expect(cached().home?.agents.map((item) => item.cooldown?.until)).toEqual([undefined, 99]);
    applyMessage(client, message("cooldowns", {}));
    expect(cached().home?.agents.every((item) => item.cooldown === null)).toBe(true);
  });

  it("reports branch work", () => {
    applyMessage(client, message("job", { kind: "merge", worktree: "t", ok: false, error: "The main folder has changes." }));
    applyMessage(client, message("job", { kind: "merge", worktree: "t", ok: true, result: "merged" }));
    expect(useStore.getState().toasts.map((toast) => [toast.tone, toast.text])).toEqual([["bad", "The main folder has changes."], ["good", "Merged to main."]]);
  });

  it("asks again when the first answer was already on its way", async () => {
    const answers = ["old", "new"];
    let calls = 0;
    const loading = client.query({
      queryKey: ["first"],
      queryFn: () => new Promise((resolve) => setTimeout(() => resolve(answers[calls++]), 5)),
    });
    refresh(client, ["first"]);
    await loading;
    await vi.waitFor(() => expect(isStale(["first"])).toBe(true));
  });

  it("keeps a bounded feed", () => {
    for (let i = 0; i < 2100; i++) useStore.getState().push(agentEvent("text", String(i)));
    expect(useStore.getState().feed.p1).toHaveLength(2000);
  });
});

describe("socket", () => {
  class FakeSocket {
    static all: FakeSocket[] = [];
    onmessage: ((frame: { data: string }) => void) | null = null;
    onclose: (() => void) | null = null;
    closed = false;
    constructor(readonly url: string, readonly protocols: string[]) {
      FakeSocket.all.push(this);
    }
    close(): void {
      this.closed = true;
    }
  }

  it("sends the token in the handshake, reconnects and stops on request", async () => {
    FakeSocket.all = [];
    vi.stubGlobal("WebSocket", FakeSocket);
    location.hash = "#daemon=5000&token=t0k";
    const stop = startLive(client);
    await vi.waitFor(() => expect(FakeSocket.all).toHaveLength(1));
    const [first] = FakeSocket.all;
    expect([first?.url, first?.protocols]).toEqual(["ws://127.0.0.1:5000/ws/events", ["vibe.v1", "bearer.t0k"]]);
    first?.onmessage?.({ data: JSON.stringify({ seq: 0, kind: "hello", project: null, ts: 1, data: { version: "2", cooldowns: {} } }) });
    expect([useStore.getState().link, isStale(keys.state)]).toEqual(["online", true]);
    first?.onclose?.();
    expect(useStore.getState()).toMatchObject({ link: "connecting", problem: "The connection to the relay service was lost." });
    await vi.waitFor(() => expect(FakeSocket.all).toHaveLength(2), { timeout: 3000 });
    stop();
    expect(FakeSocket.all[1]?.closed).toBe(true);
  });

  it("says offline when there is nothing to connect to", async () => {
    const stop = startLive(client);
    await vi.waitFor(() => expect(useStore.getState().link).toBe("offline"));
    stop();
  });
});
