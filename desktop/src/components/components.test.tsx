import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { keys } from "../lib/live";
import { useStore } from "../lib/store";
import type { ConfigView, RelayConfig } from "../lib/types";
import { Review } from "../screens/Review";
import { Settings } from "../screens/Settings";
import { agent, agentEvent, details, idle, notice, project, serve, show, state, task, worktree } from "../test/fixtures";
import { fromLines, toLines } from "./AgentSettings";
import { scale, seriesByAgent, StackedColumns } from "./charts";
import { CommandPalette, matches } from "./CommandPalette";
import { Feed } from "./Feed";
import { FileEditor } from "./FileEditor";
import { horizon, RelayLanes } from "./RelayLanes";
import { RunControls, switchItems } from "./RunControls";
import { moved, TaskList } from "./TaskList";

afterEach(() => vi.unstubAllGlobals());
const user = userEvent.setup();

const defaults: RelayConfig = {
  language: "ru", cooldown_min: 60, max_attempts: 2, agent_timeout_min: 0, qa: { enabled: true, timeout_sec: 900, max_fix_attempts: 3 },
  agents: { claude: { command: ["claude", "-p"] }, codex: { command: ["codex", "exec", "-"] } },
  routing: { arch: ["claude", "codex"], code: ["codex", "claude"], test: ["codex", "claude"], default: ["claude", "codex"] },
  manual_tags: ["ui", "review"], limit_patterns: ["usage limit"], limit_patterns_strict: ["429"],
};
const config = (own: Partial<RelayConfig> = {}): ConfigView => ({ path: "/home/me/.vibe_relay_config.json", user: own, effective: defaults, defaults, error: null, version: "7" });
const agentList = { agents: [agent("claude"), agent("codex"), agent("aider", { state: "available", executable: null, install: "pip install aider" })], outputs: ["text", "codex-json"], codex_json: { command: ["codex", "exec", "--json", "-"], output: "codex-json" } };
const settings = (own: Partial<RelayConfig> = {}): [readonly unknown[], unknown][] => [[keys.state, state()], [keys.config, config(own)], [keys.agents, agentList]];

describe("review", () => {
  const MERGE = "POST /api/projects/p1/worktrees/a/merge";
  const open = (rest: Parameters<typeof worktree>[0] = {}) => {
    const calls = serve({ [MERGE]: {}, "GET /api/projects/p1/worktrees": { worktrees: [worktree(rest)] } });
    show(<Review id="p1" tree="a" />, [
      [keys.state, state()], [keys.project("p1"), details([])], [keys.worktrees("p1"), [worktree(rest)]], [keys.diff("p1", "a"), { diff: "", files: [], truncated: false }]]);
    return () => calls.filter((call) => call.path.endsWith("/merge")).map((call) => call.body);
  };
  const merge = () => user.click(screen.getByRole("button", { name: "Merge to main" }));

  it("leaves the confirmation of a resolved conflict to the daemon", async () => {
    const merges = open({ status: "resolved" });
    await merge();
    expect(merges()).toEqual([{ strategy: "squash" }]);
  });

  it("lets a failed merge be tried again", async () => {
    const merges = open({ status: "conflict", error: "The conflict could not be resolved." });
    await merge();
    expect(merges()).toEqual([{ strategy: "squash" }]);
  });

  it("names the files that are in no commit", async () => {
    const merges = open({ left_out: [{ path: ".npmrc", clash: false }, { path: "certs/dev.pem", clash: false }] });
    expect(screen.getByText(/stay out of the commit: \.npmrc, certs\/dev\.pem\. Merging puts them/)).toBeTruthy();
    await merge();
    expect(merges()).toEqual([{ strategy: "squash" }]);
  });

  it("asks before it drops the agent's version of a file", async () => {
    const merges = open({ left_out: [{ path: ".env", clash: true }] });
    await merge();
    expect(merges()).toEqual([]);
    expect(within(screen.getByRole("dialog")).getByText(/keeps its own versions of these files: \.env\./)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Merge anyway" }));
    expect(merges()).toEqual([{ strategy: "squash", drop_files: true }]);
  });
});

describe("task list", () => {
  const tasks = [task("a", "First"), task("b", "Second", { qa: { status: "failed", checks: "Tests", text: "boom", agent: "codex" } }), task("c", "Third", { done: true })];

  it("moves a task in the full order", () => {
    expect(moved(["a", "b", "c", "d"], "a", "c")).toEqual(["b", "c", "a", "d"]);
    expect(moved(["a", "b", "c", "d"], "d", "b")).toEqual(["a", "d", "b", "c"]);
    expect(moved(["a", "b"], "a", "missing")).toEqual(["a", "b"]);
  });

  it("adds a task with its tag and clears the field", async () => {
    const calls = serve({ "POST /api/projects/p1/tasks": { tasks: [] } });
    show(<TaskList project={details(tasks)} />);
    await user.type(screen.getByLabelText("New task"), "Write docs");
    await user.selectOptions(screen.getByLabelText("Tag of the new task"), "test");
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(screen.getByLabelText("New task")).toHaveProperty("value", ""));
    expect(calls).toEqual([{ method: "POST", path: "/api/projects/p1/tasks", body: { title: "Write docs", tag: "test" } }]);
  });

  it("shows failed checks, changes the tag and reopens a task", async () => {
    const calls = serve({ "PATCH /api/projects/p1/tasks/b": { tasks }, "PATCH /api/projects/p1/tasks/c": { tasks } });
    show(<TaskList project={details(tasks)} />);
    expect(screen.getByText("Checks failed: Tests").getAttribute("title")).toBe("boom");
    await user.selectOptions(screen.getByLabelText("Tag of “Second”"), "arch");
    await user.click(screen.getByLabelText("Reopen “Third”"));
    expect(calls.map((call) => call.body)).toEqual([{ tag: "arch" }, { done: false }]);
  });

  it("edits details and dependencies", async () => {
    const calls = serve({ "PATCH /api/projects/p1/tasks/a": { tasks } });
    show(<TaskList project={details(tasks)} />);
    await user.click(screen.getByRole("button", { name: "First" }));
    const dialog = within(screen.getByRole("dialog"));
    await user.type(dialog.getByLabelText("Details"), "Keep it small");
    await user.selectOptions(dialog.getByLabelText("Start after"), "pick");
    await user.click(dialog.getByLabelText("Second"));
    await user.click(dialog.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls[0]?.body).toEqual({ title: "First", tag: "code", details: "Keep it small", after: ["b"] });
  });

  it("runs one task and hides closed ones", async () => {
    const calls = serve({ "POST /api/run": idle });
    show(<TaskList project={details(tasks)} />);
    await user.click(screen.getByRole("button", { name: "Actions for “First”" }));
    await user.click(screen.getByRole("menuitem", { name: "Run only this task" }));
    expect(calls[0]?.body).toEqual({ project_id: "p1", task_id: "a" });
    await user.click(screen.getByRole("button", { name: "Hide 1 closed" }));
    expect(screen.queryByText("Third")).toBeNull();
  });

  it("says what went wrong when the daemon refuses", async () => {
    serve({ "DELETE /api/projects/p1/tasks/a": [404, { error: { code: "task_missing", message: "This task is not in the file any more." } }] });
    show(<TaskList project={details(tasks)} />);
    await user.click(screen.getByRole("button", { name: "Actions for “First”" }));
    await user.click(screen.getByRole("menuitem", { name: "Delete" }));
    await waitFor(() => expect(useStore.getState().toasts[0]?.text).toBe("This task is not in the file any more."));
  });
});

describe("run controls", () => {
  const working = { ...idle, state: "running" as const, active: [{ agent: "codex", task: "[code] A", task_id: "a", branch: "", since: 0, stage: "agent" as const }] };

  it("starts with the chosen options and remembers them", async () => {
    const calls = serve({ "POST /api/run": idle });
    const { unmount } = show(<RunControls project={details([task("a", "A")])} />, [[keys.state, state()]]);
    await user.click(screen.getByRole("button", { name: "Options" }));
    await user.selectOptions(screen.getByLabelText("Tasks at the same time"), "3");
    await user.type(screen.getByLabelText("Stop after"), "5");
    await user.click(screen.getByLabelText(/Merge finished branches/));
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(calls[0]?.body).toEqual({ project_id: "p1", parallel: 3, max_tasks: 5, qa: true, wait: true, auto_merge: true });
    unmount();
    show(<RunControls project={details([], { is_repo: false })} />, [[keys.state, state()]]);
    await user.click(screen.getByRole("button", { name: "Options" }));
    expect(screen.getByLabelText("Tasks at the same time")).toHaveProperty("value", "1");
  });

  it("offers only the buttons that make sense", async () => {
    const calls = serve({ "POST /api/pause": idle, "POST /api/stop": idle, "POST /api/resume": idle });
    const enabled = (): string[] => screen.getAllByRole("button").filter((button) => !(button as HTMLButtonElement).disabled).map((button) => button.textContent);
    const { unmount } = show(<RunControls project={details([task("a", "A")], { run: working })} />, [[keys.state, state()]]);
    expect(enabled()).toEqual(["Pause", "Stop", "Switch agent", "Options"]);
    await user.click(screen.getByRole("button", { name: "Pause" }));
    unmount();
    show(<RunControls project={details([task("a", "A")], { run: { ...working, state: "pausing" } })} />, [[keys.state, state()]]);
    expect(enabled()).toEqual(["Resume", "Stop", "Switch agent", "Options"]);
    await user.click(screen.getByRole("button", { name: "Resume" }));
    expect(calls.map((call) => call.path)).toEqual(["/api/pause", "/api/resume"]);
  });

  it("explains why an agent cannot take over", () => {
    const agents = [agent("codex"), agent("claude"), agent("opencode", { cooldown: { until: 160, until_local: "", reason: "" } }), agent("aider", { executable: null }), agent("old", { state: "disabled" })];
    const chosen: string[] = [];
    const items = switchItems(agents, working, 100, (name, id) => chosen.push(`${name} ${id}`));
    expect(items.map((item) => [item.key, item.note, item.disabled])).toEqual([
      ["/codex", "working now", true], ["/claude", undefined, false], ["/opencode", "back in 1:00", true], ["/aider", "not installed", true]]);
    items[1]?.run();
    expect(chosen).toEqual(["claude a"]);
  });
});

describe("feed", () => {
  it("opens failed tool calls and folds the rest", async () => {
    serve({ "GET /api/projects/p1/events?limit=2000": { events: [
      notice("run.header", "", { agent: "claude", task: "[code] A" }), agentEvent("tool_use", "Read: a.ts", { tool: "Read", id: "1", input: { path: "a.ts" } }),
      agentEvent("tool_use", "Bash: npm test", { tool: "Bash", id: "2", input: {} }), agentEvent("tool_error", "exit 1", { id: "2", output: "12 failing" })] } });
    const { container } = show(<Feed project="p1" />);
    expect(await screen.findByText("12 failing")).toBeTruthy();
    expect([...container.querySelectorAll("details")].map((item) => item.open)).toEqual([false, true]);
  });

  it("does not repeat an event that is both in history and live", async () => {
    const event = agentEvent("text", "only once");
    serve({ "GET /api/projects/p1/events?limit=2000": { events: [event] } });
    show(<Feed project="p1" />);
    await screen.findByText("only once");
    useStore.getState().push(event);
    useStore.getState().push(agentEvent("retry", "… again"));
    await screen.findByText("again");
    expect(screen.getAllByText("only once")).toHaveLength(1);
  });

  it("gives the prompt for manual work", async () => {
    const copied: string[] = [];
    vi.spyOn(navigator.clipboard, "writeText").mockImplementation((text) => {
      copied.push(text);
      return Promise.resolve();
    });
    const outcome = { status: "done", completed: 1, reason: "", task: null, task_id: null, waits: {}, manual: ["[ui] Screen"], antigravity_prompt: "Do it", at: 1 };
    serve({ "GET /api/projects/p1/events?limit=2000": { events: [{ seq: 1, ts: 1, kind: "run", project: "p1", data: { ...idle, outcome } }] } });
    show(<Feed project="p1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Copy prompt for Antigravity IDE" }));
    await waitFor(() => expect(copied).toEqual(["Do it"]));
    expect(screen.getByText("Only manual tasks left")).toBeTruthy();
  });
});

describe("file editor", () => {
  const path = "GET /api/projects/p1/files/TASKS.md";

  it("saves with the version it loaded", async () => {
    const calls = serve({ [path]: { name: "TASKS.md", exists: true, text: "one", version: "v1" }, "PUT /api/projects/p1/files/TASKS.md": { name: "TASKS.md", exists: true, text: "one two", version: "v2" } });
    show(<FileEditor project="p1" name="TASKS.md" />);
    await user.type(await screen.findByLabelText("TASKS.md"), " two");
    await user.keyboard("{Control>}s{/Control}");
    await screen.findByText("Saved");
    expect(calls.at(-1)?.body).toEqual({ text: "one two", version: "v1" });
  });

  it("does not overwrite a change made on disk", async () => {
    const answers: Record<string, unknown> = { [path]: { name: "TASKS.md", exists: true, text: "one", version: "v1" }, "PUT /api/projects/p1/files/TASKS.md": [409, { error: { code: "file_changed", message: "changed" } }] };
    const calls = serve(answers);
    show(<FileEditor project="p1" name="TASKS.md" />);
    await user.type(await screen.findByLabelText("TASKS.md"), "!");
    answers[path] = { name: "TASKS.md", exists: true, text: "agent wrote this", version: "v2" };
    await user.click(screen.getByRole("button", { name: "Save file" }));
    await screen.findByText("TASKS.md changed on disk while you were editing.");
    expect(screen.getByLabelText("TASKS.md")).toHaveProperty("value", "one!");
    expect(screen.getByRole("button", { name: "Save file" })).toHaveProperty("disabled", true);
    answers["PUT /api/projects/p1/files/TASKS.md"] = { name: "TASKS.md", exists: true, text: "one!", version: "v3" };
    await user.click(screen.getByRole("button", { name: "Keep mine" }));
    await user.click(screen.getByRole("button", { name: "Save file" }));
    await screen.findByText("Saved");
    expect(calls.at(-1)?.body).toEqual({ text: "one!", version: "v2" });
  });
});

describe("settings", () => {
  it("writes only what was changed", async () => {
    const calls = serve({ "PUT /api/config": config() });
    show(<Settings tab="routing" />, settings({ cooldown_min: 45 }));
    await user.click(screen.getByRole("button", { name: "Move Claude Code earlier for code" }));
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.body).toEqual({ config: { cooldown_min: 45, routing: { code: ["claude", "codex"] } }, version: "7" });
  });

  it("makes a tag manual and back", async () => {
    const calls = serve({ "PUT /api/config": config() });
    show(<Settings tab="routing" />, settings());
    const [arch] = screen.getAllByLabelText(/by hand/);
    if (arch) await user.click(arch);
    expect(screen.queryByLabelText("Order for arch")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(calls[0]?.body).toEqual({ config: { manual_tags: ["ui", "review", "arch"] }, version: "7" }));
  });

  it("tries a log line against unsaved patterns", async () => {
    const calls = serve({ "POST /api/config/test-limit": { limit: false, line: null, until: null } });
    show(<Settings tab="limits" />, settings());
    await user.type(screen.getByLabelText("Limit patterns, when the CLI ends with an error"), "\nslow down");
    await user.click(screen.getByRole("button", { name: "Test" }));
    await screen.findByText("Not recognized as a limit.");
    expect(calls[0]?.body).toMatchObject({ limit_patterns: ["usage limit", "slow down"], limit_patterns_strict: ["429"] });
  });

  it("keeps the form and shows the reason when saving is refused", async () => {
    serve({ "PUT /api/config": [409, { error: { code: "refused", message: "cooldown_min must be above zero" } }] });
    show(<Settings tab="general" />, settings());
    const field = screen.getByLabelText("Attempts per task");
    await user.clear(field);
    await user.type(field, "4");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await screen.findByText("cooldown_min must be above zero");
    expect(field).toHaveProperty("value", "4");
  });

  it("edits a command as separate arguments", async () => {
    expect(fromLines(toLines(["a", "--name=b c", "-"]))).toEqual(["a", "--name=b c", "-"]);
    const calls = serve({ "PUT /api/config": config() });
    show(<Settings tab="agents" />, settings());
    await user.click(screen.getByRole("button", { name: "Settings of codex" }));
    await user.click(screen.getByRole("button", { name: "Use JSON output" }));
    await user.type(screen.getByLabelText("Input"), "1.25");
    await user.click(screen.getByRole("button", { name: "Save agent" }));
    await waitFor(() => expect(calls[0]?.body).toEqual({ config: { agents: { codex: {
      command: ["codex", "exec", "--json", "-"], output: "codex-json", idle_timeout_min: 0, prices: { input: 1.25 } } } }, version: "7" }));
  });

  it("turns an agent on and tells how to install it", async () => {
    const calls = serve({ "POST /api/agents/aider/enable": agentList });
    show(<Settings tab="agents" />, settings());
    expect(screen.getByText("pip install aider")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Turn on" }));
    expect(calls[0]?.path).toBe("/api/agents/aider/enable");
  });
});

describe("relay lanes", () => {
  it("fits the longest cooldown on the time axis", () => {
    const rest = (hours: number) => [agent("codex", { cooldown: { until: 1000 + hours * 3600, until_local: "", reason: "" } })];
    expect([horizon([agent("claude")], 1000), horizon(rest(2.3), 1000), horizon(rest(30), 1000), horizon(rest(400), 1000)]).toEqual([1, 4, 48, 336]);
  });

  it("shows who works, who rests and clears a cooldown", async () => {
    const calls = serve({ "POST /api/reset-cooldown": { removed: ["codex"] } });
    const busy = project({ run: { ...idle, state: "running", active: [{ agent: "claude", task: "[code] Totals", task_id: "a", branch: "", since: Date.now() / 1000, stage: "qa" }] } });
    show(<RelayLanes state={state({ projects: [busy], agents: [agent("claude"), agent("codex", { cooldown: { until: Date.now() / 1000 + 8100, until_local: "", reason: "limit" } }), agent("aider", { state: "disabled" })] })} />);
    expect(screen.getByRole("timer").textContent).toMatch(/^2:1[45]:\d\d$/);
    expect(screen.getByRole("link").textContent).toContain("[code] Totals in shop, running checks");
    expect(screen.queryByText("Aider")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Clear the cooldown of Codex" }));
    expect(calls[0]?.body).toEqual({ agent: "codex" });
  });
});

describe("charts", () => {
  it("picks round ticks", () => {
    expect([scale(0), scale(3.1), scale(2_140_000), scale(7)]).toEqual([{ top: 1, step: 1 }, { top: 4, step: 1 }, { top: 3_000_000, step: 1_000_000 }, { top: 8, step: 2 }]);
  });

  it("sums by agent in a fixed order and reads each day from the keyboard", () => {
    const row = (day: string, name: string, tokens: number | null) => ({ day, agent: name, total_tokens: tokens, cost_usd: null, closed: 1, attempts: 1 });
    const days = ["2027-01-01", "2027-01-02"];
    const series = seriesByAgent([row(days[0] ?? "", "codex", 5), row(days[1] ?? "", "claude", 7), row(days[1] ?? "", "codex", 1), row(days[1] ?? "", "aider", null)], days, "total_tokens");
    expect(series.map((item) => [item.key, item.values])).toEqual([["claude", [0, 7]], ["codex", [5, 1]]]);
    show(<StackedColumns title="Tokens per day" days={days} series={series} format={String} />);
    const chart = screen.getByRole("group", { name: /Tokens per day/ });
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(chart.textContent).toContain("Jan 2: 8");
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(chart.textContent).toContain("Jan 1: 5");
  });
});

describe("command palette", () => {
  it("matches words in any order", () => {
    expect([matches("shop open", "Open shop"), matches("pause", "Open shop"), matches("", "x")]).toEqual([true, false, true]);
  });

  it("runs the chosen command from the keyboard", async () => {
    const calls = serve({ "POST /api/run": idle });
    show(<CommandPalette state={state()} />);
    useStore.setState({ palette: true });
    await user.type(await screen.findByRole("combobox"), "start shop{Enter}");
    expect(calls[0]).toMatchObject({ path: "/api/run", body: { project_id: "p1" } });
    expect(useStore.getState().palette).toBe(false);
  });
});
