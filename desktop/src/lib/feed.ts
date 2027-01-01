import type { AgentEventData, FeedMessage, NoticeData, Outcome } from "./types";

/** Лента событий, собранная в то, что видит человек: попытки агентов с их действиями. */

export interface CheckRow {
  name: string;
  command: string;
  status: "waiting" | "running" | "passed" | "failed";
  exitCode: number | null;
  durationMs: number | null;
  timedOut: boolean;
  tail: string;
}

export type FeedItem =
  | { type: "text"; key: string; ts: number; text: string; role: string }
  | { type: "tool"; key: string; ts: number; tool: string; text: string; input: unknown; error: string | null; output: string | null }
  | { type: "error"; key: string; ts: number; text: string; output: string | null }
  | { type: "retry"; key: string; ts: number; text: string; times: number }
  | { type: "limit"; key: string; ts: number; text: string; until: number | null; exact: boolean }
  | { type: "result"; key: string; ts: number; text: string; ok: boolean; costUsd: number | null }
  | { type: "qa"; key: string; ts: number; source: string; checks: CheckRow[]; verdict: "running" | "passed" | "failed" | "skipped"; text: string }
  | { type: "notice"; key: string; ts: number; text: string; level: NoticeData["level"] };

export interface FeedGroup {
  key: string;
  kind: "attempt" | "system" | "outcome";
  ts: number;
  agent: string;
  task: string;
  branch: string;
  items: FeedItem[];
  outcome: Outcome | null;
}

/* Тексты, которые в терминале советуют команду, а здесь есть кнопка. */
const WORDS: Record<string, (params: Record<string, string>) => string> = {
  "run.closed": () => "Task closed.",
  "run.gave_up_hint": () => "Read the journal, make the task clearer, then press Retry.",
  "run.interrupted": () => "Stopped. The task is still open.",
  "run.max_tasks": ({ done, left }) => `Stopped at your limit. Closed: ${done}, left: ${left}.`,
  "tree.needs_confirmation": () => "An agent resolved the conflict and the checks passed. Review the diff, then merge.",
};

/* То же самое уже сказано событием агента. */
const REPEATS = new Set(["run.limit", "run.cooldown_exact", "run.cooldown_default"]);

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const num = (value: unknown): number | null => (typeof value === "number" ? value : null);

function noticeText(data: NoticeData): string {
  const words = WORDS[data.code];
  return (words ? words(data.params) : data.text).trim();
}

const emptyCheck = (name: string, command: string): CheckRow => ({
  name, command, status: "waiting", exitCode: null, durationMs: null, timedOut: false, tail: "",
});

function addQa(group: FeedGroup, event: AgentEventData, key: string): void {
  const { data } = event;
  const last = group.items.findLast((item) => item.type === "qa");
  let block = last?.verdict === "running" ? last : undefined;
  if (data.status === "skipped") {
    group.items.push({ type: "qa", key, ts: event.ts, source: "", checks: [], verdict: "skipped", text: event.text });
    return;
  }
  if (!block) {
    block = { type: "qa", key, ts: event.ts, source: text(data.source), checks: [], verdict: "running", text: "" };
    group.items.push(block);
  }
  if (Array.isArray(data.checks)) {
    // Вначале известны только команды, названия приходят с каждой проверкой.
    block.checks = (data.checks as unknown[]).map((command) => emptyCheck(String(command), String(command)));
  }
  const name = text(data.check);
  if (name) {
    let row = block.checks.find((check) => check.command === data.command);
    if (!row) {
      row = emptyCheck(name, text(data.command));
      block.checks.push(row);
    }
    Object.assign(row, {
      name, status: data.status as CheckRow["status"], exitCode: num(data.exit_code),
      durationMs: num(data.duration_ms), timedOut: data.timed_out === true, tail: text(data.tail),
    });
  }
  if (data.verdict) {
    block.verdict = data.status === "passed" ? "passed" : "failed";
    block.text = event.text;
  }
}

function addAgentEvent(group: FeedGroup, event: AgentEventData, key: string): void {
  const { data, ts } = event;
  const { items } = group;
  switch (event.type) {
    case "text": {
      const role = text(data.role);
      const last = items.at(-1);
      if (last?.type === "text" && last.role === role) last.text += `\n${event.text}`;
      else if (event.text.trim()) items.push({ type: "text", key, ts, text: event.text, role });
      break;
    }
    case "tool_use":
      items.push({ type: "tool", key: text(data.id) || key, ts, tool: text(data.tool), text: event.text, input: data.input ?? null, error: null, output: null });
      break;
    case "tool_error": {
      const call = items.findLast((item) => item.type === "tool" && item.key === data.id);
      if (call?.type === "tool") Object.assign(call, { error: event.text, output: text(data.output) || null });
      else items.push({ type: "error", key, ts, text: event.text, output: text(data.output) || null });
      break;
    }
    case "retry": {
      const last = items.at(-1);
      if (last?.type === "retry") Object.assign(last, { text: event.text, times: last.times + 1 });
      else items.push({ type: "retry", key, ts, text: event.text, times: 1 });
      break;
    }
    case "rate_limit": {
      // CLI печатает эту же строку обычным текстом: в ленте хватит одного раза.
      const last = items.at(-1);
      if (last?.type === "text" && event.text && last.text.endsWith(event.text)) {
        last.text = last.text.slice(0, -event.text.length).trimEnd();
        if (!last.text) items.pop();
      }
      items.push({ type: "limit", key, ts, text: event.text, until: num(data.until), exact: data.exact === true });
      break;
    }
    case "result":
      items.push({ type: "result", key, ts, text: event.text, ok: data.ok !== false, costUsd: num(data.cost_usd) });
      break;
    case "qa_status":
      addQa(group, event, key);
      break;
  }
}

export function buildFeed(messages: FeedMessage[]): FeedGroup[] {
  const groups: FeedGroup[] = [];
  const open = new Map<string, FeedGroup>();
  const start = (kind: FeedGroup["kind"], key: string, ts: number, agent: string, task: string, branch: string): FeedGroup => {
    const group: FeedGroup = { key, kind, ts, agent, task, branch, items: [], outcome: null };
    groups.push(group);
    return group;
  };
  for (const message of messages) {
    const key = `${message.seq}/${message.ts}`;
    if (message.kind === "job") continue;
    if (message.kind === "run") {
      open.clear();
      if (message.data.outcome) start("outcome", key, message.ts, "", "", "").outcome = message.data.outcome;
      continue;
    }
    const { branch, task, ts } = message.data;
    if (message.kind === "agent") {
      let group = open.get(branch);
      if (!group) {
        group = start("attempt", key, ts, message.data.agent, task, branch);
        open.set(branch, group);
      }
      addAgentEvent(group, message.data, key);
      continue;
    }
    const notice = message.data;
    if (notice.code === "run.header" || notice.code === "tree.resolving") {
      open.set(branch, start("attempt", key, ts, notice.params.agent ?? "", task, branch));
      continue;
    }
    const words = noticeText(notice);
    if (!words || REPEATS.has(notice.code)) continue;
    let group = open.get(branch);
    if (!group) {
      group = start("system", key, ts, "", task, branch);
      open.set(branch, group);
    }
    group.items.push({ type: "notice", key, ts, text: words, level: notice.level });
  }
  return groups;
}
