import { describe, expect, it } from "vitest";

import { agentEvent, finished, notice } from "../test/fixtures";
import { buildFeed, type FeedItem } from "./feed";

const header = (agent: string, branch = "") => notice("run.header", "", { agent, task: "[code] A" }, { branch });

describe("feed", () => {
  it("splits work into attempts and joins neighbouring text", () => {
    const groups = buildFeed([
      header("codex"), agentEvent("text", "one", {}, { agent: "codex" }), agentEvent("text", "two\nlimit reached", {}, { agent: "codex" }),
      agentEvent("rate_limit", "limit reached", { until: 50, exact: true }, { agent: "codex" }),
      notice("run.limit", "codex hit its limit"), notice("run.switch", "\nSwitching the task from codex to claude."),
      header("claude"), agentEvent("result", "finished in 1s", { ok: true, cost_usd: 0.04 }), notice("run.closed", "\n✓ Closed: [code] A"),
    ]);
    expect(groups.map((group) => [group.kind, group.agent])).toEqual([["attempt", "codex"], ["attempt", "claude"]]);
    expect(groups[0]?.items.map((item) => [item.type, item.text])).toEqual([
      ["text", "one\ntwo"], ["limit", "limit reached"], ["notice", "Switching the task from codex to claude."],
    ]);
    expect(groups[1]?.items.at(-1)).toMatchObject({ type: "notice", text: "Task closed." });
  });

  it("puts a tool error into the call that caused it", () => {
    const [group] = buildFeed([
      header("claude"), agentEvent("tool_use", "Bash: npm test", { tool: "Bash", id: "t1", input: { command: "npm test" } }),
      agentEvent("tool_use", "Read: a.ts", { tool: "Read", id: "t2" }), agentEvent("tool_error", "exit 1", { id: "t1", output: "full log" }),
      agentEvent("tool_error", "unknown call", { id: "zzz" }),
    ]);
    expect(group?.items[0]).toMatchObject({ type: "tool", error: "exit 1", output: "full log", input: { command: "npm test" } });
    expect(group?.items[1]).toMatchObject({ type: "tool", error: null });
    expect(group?.items[2]).toMatchObject({ type: "error", text: "unknown call" });
  });

  it("follows the QA gate from the plan to the verdict", () => {
    const start = [header("claude"), agentEvent("qa_status", "", { status: "running", source: "AGENTS.md", checks: ["npm test", "npm run lint"] }),
      agentEvent("qa_status", "", { status: "running", check: "Tests", command: "npm test" })];
    const block = (messages: typeof start) => buildFeed(messages)[0]?.items.find((item): item is Extract<FeedItem, { type: "qa" }> => item.type === "qa");
    expect(block(start)?.checks.map((check) => [check.name, check.status])).toEqual([["Tests", "running"], ["npm run lint", "waiting"]]);
    const end = [...start, agentEvent("qa_status", "", { status: "failed", check: "Tests", command: "npm test", exit_code: 1, duration_ms: 20, tail: "boom" }),
      agentEvent("qa_status", "", { status: "passed", check: "Lint", command: "npm run lint", duration_ms: 5 }),
      agentEvent("qa_status", "QA gate failed.", { status: "failed", verdict: true })];
    expect(block(end)).toMatchObject({ verdict: "failed", checks: [{ name: "Tests", status: "failed", exitCode: 1, tail: "boom" }, { name: "Lint", status: "passed" }] });
  });

  it("keeps parallel branches apart", () => {
    const groups = buildFeed([
      header("claude", "b1"), header("codex", "b2"), agentEvent("text", "first", {}, { branch: "b1" }),
      agentEvent("text", "second", {}, { branch: "b2", agent: "codex" }), agentEvent("text", "first again", {}, { branch: "b1" }),
    ]);
    expect(groups.map((group) => [group.branch, group.items.map((item) => item.text)])).toEqual([["b1", ["first\nfirst again"]], ["b2", ["second"]]]);
  });

  it("closes the run with its outcome and starts afresh", () => {
    const outcome = { status: "done" as const, completed: 1, reason: "", task: null, task_id: null, waits: {}, at: 1 };
    const groups = buildFeed([header("claude"), finished(outcome), notice("run.paused", "Paused.")]);
    expect(groups.map((group) => group.kind)).toEqual(["attempt", "outcome", "system"]);
  });

  it("counts repeated retries instead of repeating them", () => {
    const [group] = buildFeed([header("claude"), agentEvent("retry", "… 1/10"), agentEvent("retry", "… 2/10")]);
    expect(group?.items).toMatchObject([{ type: "retry", times: 2, text: "… 2/10" }]);
  });
});
