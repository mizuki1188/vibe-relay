import { useEffect, useRef, useState } from "preact/hooks";

import { advance, AGENTS, breakTests, hitLimit, HORIZON, initial, isAway, type LogLine, ORDER, remaining, visibleTasks } from "../lib/demo";

const STEP_MS = 1700;
const MARKS = ["now", "+1h", "+2h", "+3h"];

const LINE: Record<LogLine["kind"], string> = {
  start: "text-ink",
  tool: "code text-ink-2",
  limit: "text-warn",
  pass: "text-good",
  fail: "text-bad",
  wait: "text-ink-3",
};

function line({ kind, text }: LogLine): string {
  if (kind === "start") return `Takes “${text}”`;
  if (kind === "pass") return `Checks passed: ${text}`;
  if (kind === "fail") return `Checks failed, task reopened: ${text}`;
  return text;
}

/** Живой макет Command Center. Данные выдуманы, и это сказано под ним. */
export default function Demo() {
  const [demo, setDemo] = useState(initial);
  const [playing, setPlaying] = useState(false);
  const [seen, setSeen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!box.current) return;
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const observer = new IntersectionObserver(([entry]) => setSeen(entry?.isIntersecting ?? false), { threshold: 0.3 });
    observer.observe(box.current);
    setPlaying(!still);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!playing || !seen) return;
    const timer = setInterval(() => setDemo(advance), STEP_MS);
    return () => clearInterval(timer);
  }, [playing, seen]);

  const checking = demo.phase === "checking";
  return (
    <div ref={box}>
      <div class="overflow-hidden rounded-xl border border-line-strong bg-panel text-[0.9rem] leading-normal shadow-[0_30px_80px_-30px_rgb(0_0_0/0.9)]">
        <div class="grid grid-cols-[7.5rem_1fr] gap-x-3 px-4 pt-3 pb-4 sm:grid-cols-[11rem_1fr] sm:px-5">
          <div class="col-start-2 flex text-xs text-ink-3">
            {MARKS.map((mark) => (
              <span key={mark} class="w-1/4">
                {mark}
              </span>
            ))}
          </div>
          {ORDER.map((id) => {
            const agent = AGENTS[id];
            const away = isAway(demo, id);
            const busy = demo.agent === id && demo.phase !== "waiting";
            const left = (demo.back[id] ?? 0) - demo.clock;
            return (
              <div key={id} class="contents">
                <div class="flex min-h-12 items-center gap-2 border-t border-line font-medium">
                  <span aria-hidden="true" class={`size-2 shrink-0 rounded-[3px] ${busy ? "live-dot" : ""}`} style={{ background: agent.color }} />
                  {agent.title}
                </div>
                <div class="relative flex min-h-12 items-center border-t border-line" data-agent={id} data-state={away ? "away" : busy ? "working" : "ready"}>
                  {MARKS.map((mark, index) => (
                    <span key={mark} aria-hidden="true" class="absolute inset-y-0 w-px bg-line" style={{ left: `${index * 25}%` }} />
                  ))}
                  {away ? (
                    <div
                      class="relative flex h-7 min-w-24 items-center rounded-r-md border-r-2 px-2.5 text-xs font-medium transition-[width] duration-500"
                      style={{ width: `${Math.min(100, (left / HORIZON) * 100)}%`, borderColor: agent.color, background: `color-mix(in srgb, ${agent.color} 24%, transparent)` }}
                    >
                      back in {remaining(demo, id)}
                    </div>
                  ) : (
                    <span class={`relative ml-2.5 truncate bg-panel pr-2 ${busy ? "" : "text-ink-3"}`}>
                      {busy ? visibleTasks(demo).find((task) => task.state === "active")?.title : "Ready"}
                      {busy && checking && <span class="text-ink-3">, running checks</span>}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
        <div class="grid border-t border-line md:grid-cols-[2fr_3fr]">
          <ul aria-label="Tasks" class="border-b border-line px-4 py-3 md:border-r md:border-b-0 sm:px-5">
            {visibleTasks(demo).map((task) => (
              <li key={task.index} data-state={task.state} class="flex items-center gap-2.5 py-1.5">
                <span
                  aria-hidden="true"
                  class={`grid size-4 shrink-0 place-items-center rounded border text-[0.65rem] ${task.state === "closed" ? "border-accent bg-accent text-white" : "border-line-strong"}`}
                >
                  {task.state === "closed" ? "✓" : ""}
                </span>
                <span class={`min-w-0 flex-1 truncate ${task.state === "closed" ? "text-ink-3 line-through" : ""}`}>{task.title}</span>
                {task.index === demo.reopened ? (
                  <span class="rounded bg-bad-soft px-1.5 text-xs leading-5 text-bad">checks failed</span>
                ) : (
                  <span class="text-xs text-ink-3">{task.tag}</span>
                )}
              </li>
            ))}
          </ul>
          <ol aria-label="Agent activity" class="flex h-60 flex-col justify-end gap-1.5 overflow-hidden px-4 py-3 sm:px-5">
            {demo.log.map((entry) => (
              <li key={entry.id} class="arrive flex items-start gap-2.5 rounded">
                <span aria-hidden="true" class="mt-[0.45rem] size-2 shrink-0 rounded-[3px]" style={{ background: AGENTS[entry.agent].color }} />
                <span class={`min-w-0 ${LINE[entry.kind]}`}>{line(entry)}</span>
              </li>
            ))}
          </ol>
        </div>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-2.5">
        <button type="button" class="button button-small" disabled={demo.phase === "waiting"} onClick={() => setDemo(hitLimit)}>
          Hit a usage limit
        </button>
        <button type="button" class="button button-small" disabled={demo.broken || demo.phase === "fixing"} onClick={() => setDemo(breakTests)}>
          {demo.broken ? "The next check will fail" : "Break the tests"}
        </button>
        <button type="button" class="button button-small" onClick={() => (playing ? setPlaying(false) : setPlaying(true))}>
          {playing ? "Pause" : "Play"}
        </button>
        <p class="w-full text-sm text-ink-3 sm:ml-auto sm:w-auto">A simulation with made-up tasks. The app shows your own projects.</p>
      </div>
    </div>
  );
}
