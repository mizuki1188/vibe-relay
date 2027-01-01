import { Check, ChevronRight, CircleAlert, Clock3, Copy, FileText, LoaderCircle, RotateCw, ShieldCheck, ShieldX, TimerOff, TriangleAlert, Wrench, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { agentColor, agentTitle } from "../lib/agents";
import { buildFeed, type CheckRow, type FeedGroup, type FeedItem } from "../lib/feed";
import { clock, countdown, dateTime, duration, money } from "../lib/format";
import { useAction, useFeed, useNow } from "../lib/hooks";
import { copy } from "../lib/open";
import type { Outcome } from "../lib/types";
import { outcomeText } from "./RunBadge";
import { AgentDot, Badge, Button, cx, Empty, Loading } from "./ui";

const LEVEL: Record<string, string> = { good: "text-good", warn: "text-warn", bad: "text-bad", dim: "text-ink-3" };

function Output({ text, tone }: { text: string; tone?: "bad" }) {
  return <pre className={cx("code mt-1.5 max-h-72 overflow-auto rounded-md border border-line bg-bg p-2.5 whitespace-pre-wrap", tone === "bad" ? "text-bad" : "text-ink-2")}>{text}</pre>;
}

function ToolCall({ item }: { item: Extract<FeedItem, { type: "tool" }> }) {
  const input = item.input && typeof item.input === "object" && Object.keys(item.input).length ? JSON.stringify(item.input, null, 2) : null;
  const more = Boolean(input ?? item.output);
  const line = (
    <span className="flex min-w-0 flex-1 items-center gap-2">
      <Wrench size={13} aria-hidden className={cx("shrink-0", item.error ? "text-bad" : "text-ink-3")} />
      <span className="code min-w-0 truncate">{item.text || item.tool}</span>
      {item.error && <Badge tone="bad">failed</Badge>}
    </span>
  );
  if (!more && !item.error) return <div className="flex py-0.5 pl-[18px] text-ink-2">{line}</div>;
  return (
    <details className="group/tool" open={Boolean(item.error)}>
      <summary className="flex items-center gap-1 rounded py-0.5 text-ink-2 hover:text-ink">
        <ChevronRight size={14} aria-hidden className="shrink-0 transition-transform group-open/tool:rotate-90" />
        {line}
      </summary>
      <div className="pb-1 pl-[18px]">
        {input && <Output text={input} />}
        {item.error && <Output tone="bad" text={item.output ?? item.error} />}
      </div>
    </details>
  );
}

const CHECK_ICON = {
  waiting: <Clock3 size={13} className="text-ink-3" aria-hidden />,
  running: <LoaderCircle size={13} className="animate-spin text-accent-ink" aria-hidden />,
  passed: <Check size={13} className="text-good" aria-hidden />,
  failed: <X size={13} className="text-bad" aria-hidden />,
};

function CheckLine({ check }: { check: CheckRow }) {
  const state = { waiting: "waiting", running: "running", passed: `passed in ${duration(check.durationMs)}`, failed: check.timedOut ? `no result within ${duration(check.durationMs)}` : `exit code ${check.exitCode ?? "unknown"}` }[check.status];
  return (
    <li>
      <div className="flex items-center gap-2">
        {CHECK_ICON[check.status]}
        <span>{check.name}</span>
        <span className="code min-w-0 flex-1 truncate text-ink-3">{check.command}</span>
        <span className={cx("text-xs", check.status === "failed" ? "text-bad" : "text-ink-3")}>{state}</span>
      </div>
      {check.tail && <Output text={check.tail} tone="bad" />}
    </li>
  );
}

function QaBlock({ item }: { item: Extract<FeedItem, { type: "qa" }> }) {
  if (item.verdict === "skipped") {
    return (
      <p className="flex items-start gap-2 py-1 text-warn">
        <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden />
        {item.text}
      </p>
    );
  }
  const title = { running: "QA gate is checking the work", passed: "QA gate passed", failed: "QA gate failed, the task is open again" }[item.verdict];
  return (
    <div
      data-testid="qa-block"
      data-verdict={item.verdict}
      className={cx("my-1.5 rounded-md border px-3 py-2", { running: "border-accent/40 bg-accent-soft", passed: "border-good/25 bg-good-soft", failed: "border-bad/30 bg-bad-soft" }[item.verdict])}
    >
      <p className="flex items-center gap-2 font-medium">
        {item.verdict === "running" ? <LoaderCircle size={14} className="animate-spin" aria-hidden /> : item.verdict === "passed" ? <ShieldCheck size={14} className="text-good" aria-hidden /> : <ShieldX size={14} className="text-bad" aria-hidden />}
        {title}
      </p>
      <ul className="mt-1.5 flex flex-col gap-1">
        {item.checks.map((check) => (
          <CheckLine key={check.name} check={check} />
        ))}
      </ul>
    </div>
  );
}

function LimitBlock({ item }: { item: Extract<FeedItem, { type: "limit" }> }) {
  const now = useNow();
  const left = (item.until ?? 0) - now;
  return (
    <div className="my-1.5 flex items-start gap-2 rounded-md border border-warn/30 bg-warn-soft px-3 py-2">
      <TimerOff size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
      <div className="min-w-0">
        <p className="break-words">{item.text || "The agent reached its usage limit."}</p>
        {item.until && (
          <p className="text-xs text-ink-2">
            {left > 0 ? `Back in ${countdown(left)}, at ${dateTime(item.until, now)}` : `Was away until ${dateTime(item.until, now)}`}
            {!item.exact && ". The CLI did not say when, so this is your default cooldown"}
          </p>
        )}
      </div>
    </div>
  );
}

function Row({ item }: { item: FeedItem }) {
  switch (item.type) {
    case "tool":
      return <ToolCall item={item} />;
    case "qa":
      return <QaBlock item={item} />;
    case "limit":
      return <LimitBlock item={item} />;
    case "text":
      return <p className={cx("py-0.5 break-words whitespace-pre-wrap", item.role ? "text-xs text-ink-3" : "text-ink")}>{item.text}</p>;
    case "retry":
      return (
        <p className="flex items-center gap-2 py-0.5 text-warn">
          <RotateCw size={13} aria-hidden /> {item.text.replace(/^[\s…]+/, "")}
        </p>
      );
    case "error":
      return (
        <div className="py-0.5">
          <p className="flex items-start gap-2 text-bad">
            <CircleAlert size={14} className="mt-0.5 shrink-0" aria-hidden /> {item.text}
          </p>
          {item.output && item.output !== item.text && <Output tone="bad" text={item.output} />}
        </div>
      );
    case "result":
      return (
        <p className={cx("py-0.5 text-xs", item.ok ? "text-ink-3" : "text-bad")}>
          Agent {item.text || "finished"}
          {item.costUsd != null && `, ${money(item.costUsd)}`}
        </p>
      );
    case "notice":
      return <p className={cx("py-0.5 break-words whitespace-pre-wrap", LEVEL[item.level] ?? "text-ink-2")}>{item.text}</p>;
  }
}

function OutcomeBlock({ outcome }: { outcome: Outcome }) {
  const { tone, title } = outcomeText(outcome);
  const copyPrompt = useAction(() => copy(outcome.antigravity_prompt ?? ""), { success: "Prompt copied. Paste it into Antigravity IDE." });
  const waits = Object.entries(outcome.waits).filter((entry): entry is [string, number] => typeof entry[1] === "number");
  return (
    <div data-testid="outcome" data-status={outcome.status} className="rounded-lg border border-line-strong bg-raised px-4 py-3">
      <p className="flex items-center justify-between gap-3">
        <span className="font-semibold">{title}</span>
        <Badge tone={tone}>{clock(outcome.at)}</Badge>
      </p>
      {outcome.reason && <p className="mt-1 break-words whitespace-pre-wrap text-ink-2">{outcome.reason.trim()}</p>}
      {waits.length > 0 && <p className="mt-1 text-ink-2">{waits.map(([agent, until]) => `${agentTitle(agent)} is back at ${dateTime(until)}`).join(". ")}.</p>}
      {outcome.manual && outcome.manual.length > 0 && (
        <ul className="mt-1.5 list-disc pl-4 text-ink-2">
          {outcome.manual.map((task) => (
            <li key={task}>{task}</li>
          ))}
        </ul>
      )}
      {outcome.antigravity_prompt && (
        <Button className="mt-3" icon={<Copy size={14} />} onClick={() => copyPrompt.mutate()}>
          Copy prompt for Antigravity IDE
        </Button>
      )}
    </div>
  );
}

function Group({ group }: { group: FeedGroup }) {
  if (group.outcome) return <OutcomeBlock outcome={group.outcome} />;
  const attempt = group.kind === "attempt";
  return (
    <section className="border-l-2 pl-3.5" style={{ borderColor: attempt && group.agent ? agentColor(group.agent) : "var(--color-line)" }}>
      {attempt && (
        <header className="mb-1 flex items-baseline gap-2.5">
          <span className="flex items-center gap-2 font-semibold whitespace-nowrap">
            <AgentDot name={group.agent} />
            {agentTitle(group.agent)}
          </span>
          <span className="min-w-0 flex-1 truncate text-ink-2" title={group.task}>
            {group.task}
          </span>
          <time className="text-xs text-ink-3">{clock(group.ts)}</time>
        </header>
      )}
      {group.items.map((item) => (
        <Row key={item.key} item={item} />
      ))}
    </section>
  );
}

const PAGE = 40;

export function Feed({ project }: { project: string }) {
  const { messages, loading } = useFeed(project);
  const groups = useMemo(() => buildFeed(messages), [messages]);
  const [pages, setPages] = useState(1);
  const box = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  useEffect(() => {
    if (pinned.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [messages]);
  if (loading) return <Loading what="events" />;
  if (!groups.length) {
    return (
      <Empty title="Nothing has run here yet">
        Press Start. The next open task goes to the right agent, and everything it does shows up here.
      </Empty>
    );
  }
  const shown = groups.slice(-PAGE * pages);
  return (
    <div
      ref={box}
      data-testid="feed"
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4"
      onScroll={(event) => {
        const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
        pinned.current = scrollHeight - scrollTop - clientHeight < 40;
      }}
    >
      {shown.length < groups.length && (
        <Button look="quiet" icon={<FileText size={14} />} className="self-start" onClick={() => setPages(pages + 1)}>
          Show earlier events
        </Button>
      )}
      {shown.map((group) => (
        <Group key={group.key} group={group} />
      ))}
    </div>
  );
}
