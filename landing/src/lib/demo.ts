/** Сценарий для живого макета в шапке: чистая модель эстафеты, без времени и случайности. */

export type AgentId = "claude" | "codex" | "antigravity";

export const AGENTS: Record<AgentId, { title: string; color: string; away: number }> = {
  codex: { title: "Codex", color: "var(--agent-codex)", away: 135 },
  claude: { title: "Claude Code", color: "var(--agent-claude)", away: 190 },
  antigravity: { title: "Antigravity", color: "var(--agent-antigravity)", away: 60 },
};
export const ORDER: AgentId[] = ["codex", "claude", "antigravity"];

/** Минуты сценария на один шаг и ширина шкалы. */
export const STEP_MINUTES = 6;
export const HORIZON = 240;

export interface DemoTask {
  title: string;
  tag: string;
  work: [string, string];
  check: string;
}

export const TASKS: DemoTask[] = [
  { title: "Keep the cart after sign-in", tag: "code", work: ["Read src/cart/session.ts", "Edit src/cart/merge.ts"], check: "cart.test.ts: 2 items expected, 0 received" },
  { title: "Retry failed webhooks", tag: "code", work: ["Read src/webhooks/queue.ts", "Edit src/webhooks/retry.ts"], check: "retry.test.ts: called 1 time, expected 3" },
  { title: "Cover refunds with tests", tag: "test", work: ["Read src/refunds.ts", "Write tests/refunds.test.ts"], check: "refunds.test.ts: partial refund is negative" },
  { title: "Speed up the product list", tag: "code", work: ["Bash npm run profile", "Edit src/products/list.tsx"], check: "list.test.tsx: renders 50 rows, expected 20" },
];

export type Phase = "reading" | "editing" | "checking" | "fixing" | "waiting";
export type LogKind = "start" | "tool" | "limit" | "pass" | "fail" | "wait";

export interface LogLine {
  id: number;
  kind: LogKind;
  agent: AgentId;
  text: string;
}

export interface Demo {
  /** Минуты от начала сценария. */
  clock: number;
  task: number;
  phase: Phase;
  agent: AgentId;
  /** Когда агент вернётся, в минутах сценария. */
  back: Partial<Record<AgentId, number>>;
  /** Посетитель попросил, чтобы ближайшая проверка упала. */
  broken: boolean;
  closed: number[];
  reopened: number | null;
  log: LogLine[];
}

const LOG_SIZE = 7;
const task = (index: number): DemoTask => TASKS[index % TASKS.length] as DemoTask;

function say(demo: Demo, kind: LogKind, text: string, agent = demo.agent): Demo {
  const id = (demo.log.at(-1)?.id ?? 0) + 1;
  return { ...demo, log: [...demo.log, { id, kind, agent, text }].slice(-LOG_SIZE) };
}

export function isAway(demo: Demo, agent: AgentId): boolean {
  return (demo.back[agent] ?? 0) > demo.clock;
}

function begin(demo: Demo, agent: AgentId): Demo {
  return say({ ...demo, agent, phase: "reading" }, "start", task(demo.task).title);
}

/** Первый свободный агент по порядку, а если все отдыхают, тот, кто вернётся раньше. */
function pass(demo: Demo): Demo {
  const free = ORDER.find((agent) => !isAway(demo, agent));
  if (free) return begin(demo, free);
  const next = [...ORDER].sort((a, b) => (demo.back[a] ?? 0) - (demo.back[b] ?? 0))[0] as AgentId;
  return say({ ...demo, agent: next, phase: "waiting" }, "wait", `Everyone is resting. ${AGENTS[next].title} is back first.`);
}

/** Начальный кадр: он же виден без JavaScript, поэтому сразу показывает середину работы. */
export function initial(): Demo {
  const demo: Demo = { clock: 0, task: 0, phase: "reading", agent: "codex", back: {}, broken: false, closed: [], reopened: null, log: [] };
  return advance(advance(advance(advance(begin(demo, "codex")))));
}

/** Один шаг вперёд. */
export function advance(demo: Demo): Demo {
  const next = { ...demo, clock: demo.clock + STEP_MINUTES };
  const current = task(next.task);
  switch (next.phase) {
    case "waiting": {
      const clock = Math.max(next.clock, next.back[next.agent] ?? 0);
      return begin({ ...next, clock }, next.agent);
    }
    case "reading":
      return say({ ...next, phase: "editing" }, "tool", current.work[0]);
    case "editing":
      return say({ ...next, phase: "checking" }, "tool", current.work[1]);
    case "checking":
      if (next.broken) return say({ ...next, phase: "fixing", broken: false, reopened: next.task }, "fail", current.check);
      return pass({
        ...say({ ...next, reopened: null, closed: [...next.closed, next.task] }, "pass", "npm test, npm run lint"),
        task: next.task + 1,
      });
    case "fixing":
      return say({ ...next, phase: "checking" }, "tool", "Fix the failing check, its log is in the prompt");
  }
}

/** Агент упёрся в лимит: задача сразу уходит следующему. */
export function hitLimit(demo: Demo): Demo {
  if (demo.phase === "waiting") return demo;
  const { away, title } = AGENTS[demo.agent];
  const hours = Math.floor(away / 60);
  const minutes = away % 60;
  const text = `${title} hit its limit, back in ${hours}h${minutes ? ` ${minutes}m` : ""}`;
  return pass(say({ ...demo, back: { ...demo.back, [demo.agent]: demo.clock + away } }, "limit", text));
}

export function breakTests(demo: Demo): Demo {
  return { ...demo, broken: true };
}

/** 2:15, 0:45: часы и минуты до возвращения. */
export function remaining(demo: Demo, agent: AgentId): string {
  const left = Math.max(0, (demo.back[agent] ?? 0) - demo.clock);
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}

/** Четыре строки списка: закрытые уходят вверх, впереди всегда есть работа. */
export function visibleTasks(demo: Demo): { index: number; title: string; tag: string; state: "closed" | "active" | "open" }[] {
  const first = Math.max(0, demo.task - 1);
  return [0, 1, 2, 3].map((offset) => {
    const index = first + offset;
    return { index, title: task(index).title, tag: task(index).tag, state: index < demo.task ? "closed" : index === demo.task ? "active" : "open" };
  });
}
