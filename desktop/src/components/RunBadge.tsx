import type { Outcome, RunPhase, RunState } from "../lib/types";
import { Badge, cx, type Tone } from "./ui";

const PHASE: Record<Exclude<RunPhase, "idle">, [Tone, string]> = {
  running: ["accent", "Running"],
  pausing: ["warn", "Pausing after this task"],
  paused: ["warn", "Paused"],
  waiting: ["warn", "Waiting for a cooldown"],
  stopping: ["warn", "Stopping"],
};

export function outcomeText(outcome: Outcome): { tone: Tone; title: string } {
  switch (outcome.status) {
    case "done":
      if (outcome.ready) return { tone: "good", title: outcome.ready === 1 ? "1 branch ready to review" : `${outcome.ready} branches ready to review` };
      return outcome.manual?.length ? { tone: "good", title: "Only manual tasks left" } : { tone: "good", title: "All tasks closed" };
    case "limit":
      return { tone: "neutral", title: "Stopped at your task limit" };
    case "blocked":
    case "waiting":
      return { tone: "warn", title: "Every agent is on cooldown" };
    case "unavailable":
      return { tone: "warn", title: "No agent can take this task" };
    case "failed":
      return { tone: "bad", title: "A task needs your help" };
    case "stopped":
      return { tone: "neutral", title: "Stopped" };
    case "error":
      return { tone: "bad", title: "The run did not start" };
  }
}

export function RunBadge({ run }: { run: RunState }) {
  if (run.state === "idle") {
    if (Object.keys(run.jobs).length) return <Badge tone="accent">Working on a branch</Badge>;
    if (!run.outcome) return <Badge>Idle</Badge>;
    const { tone, title } = outcomeText(run.outcome);
    return <Badge tone={tone}>{title}</Badge>;
  }
  const [tone, text] = PHASE[run.state];
  return (
    <Badge tone={tone} icon={<span aria-hidden className={cx("size-1.5 rounded-full bg-current", run.state === "running" && "live-dot")} />}>
      {text}
    </Badge>
  );
}
