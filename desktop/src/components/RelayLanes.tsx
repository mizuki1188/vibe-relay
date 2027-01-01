import { TimerReset } from "lucide-react";

import { agentColor, agentTitle } from "../lib/agents";
import { api } from "../lib/api";
import { clock, countdown, dateTime } from "../lib/format";
import { useAction, useNow } from "../lib/hooks";
import { href } from "../lib/router";
import type { Agent, State } from "../lib/types";
import { AgentDot, IconButton } from "./ui";

const HOUR = 3600;

/** Сколько часов показывает шкала: чтобы поместился самый долгий кулдаун. */
export function horizon(agents: Agent[], now: number): number {
  const longest = Math.max(0, ...agents.map((agent) => (agent.cooldown ? agent.cooldown.until - now : 0)));
  return [1, 2, 4, 6, 12, 24, 48, 24 * 7].find((hours) => longest <= hours * HOUR * 0.98) ?? 24 * 14;
}

interface Work {
  project: string;
  id: string;
  task: string;
  qa: boolean;
  since: number;
}

export function workOf(state: State): Map<string, Work[]> {
  const work = new Map<string, Work[]>();
  for (const project of state.projects) {
    for (const item of project.run.active) {
      const row = { project: project.name, id: project.id, task: item.task, qa: item.stage === "qa", since: item.since };
      work.set(item.agent, [...(work.get(item.agent) ?? []), row]);
    }
  }
  return work;
}

/** Дорожки эстафеты: кто может взять задачу сейчас, а кто и когда вернётся. Общая шкала времени. */
export function RelayLanes({ state }: { state: State }) {
  const now = useNow();
  const agents = state.agents.filter((agent) => agent.state === "enabled");
  const hours = horizon(agents, now);
  const marks = [0, 0.25, 0.5, 0.75].map((part) => part * hours);
  const work = workOf(state);
  const reset = useAction((agent: string) => api.post("/api/reset-cooldown", { agent }));
  const label = (at: number): string => (at === 0 ? "now" : hours > 48 ? dateTime(now + at * HOUR, now).split(",")[0] ?? "" : clock(now + at * HOUR));
  return (
    <div className="px-4 pt-3 pb-4">
      <div className="grid grid-cols-[15rem_1fr_2.5rem] gap-x-4">
        <div className="col-start-2 col-end-4 flex h-5 pr-14 text-xs text-ink-3">
          {marks.map((at) => (
            <span key={at} className="w-1/4">
              {label(at)}
            </span>
          ))}
        </div>
        {agents.map((agent) => {
          const left = agent.cooldown ? agent.cooldown.until - now : 0;
          const busy = work.get(agent.name) ?? [];
          const resting = left > 0;
          return (
            <div key={agent.name} className="contents">
              <div className="col-start-1 flex min-h-11 flex-col justify-center border-t border-line py-1.5">
                <span className="flex items-center gap-2 font-medium">
                  <AgentDot name={agent.name} live={busy.length > 0} />
                  {agentTitle(agent.name)}
                </span>
                <span className="truncate pl-4 text-xs text-ink-3">
                  {!agent.executable ? "Not found on this computer" : resting ? `Back at ${dateTime(agent.cooldown?.until ?? now, now)}` : busy.length ? "Working now" : "Ready"}
                </span>
              </div>
              <div className="relative flex min-h-11 items-center border-t border-line">
                {marks.map((at, index) => (
                  <span key={at} aria-hidden className="absolute inset-y-0 w-px bg-line" style={{ left: `${index * 25}%` }} />
                ))}
                {resting ? (
                  <div
                    className="relative flex h-6 min-w-20 items-center rounded-r-md px-2.5 text-xs font-medium"
                    style={{
                      width: `${Math.min(100, (left / (hours * HOUR)) * 100)}%`,
                      background: `color-mix(in srgb, ${agentColor(agent.name)} 24%, transparent)`,
                      borderRight: `2px solid ${agentColor(agent.name)}`,
                    }}
                    title={agent.cooldown?.reason}
                  >
                    <span role="timer" aria-label={`${agentTitle(agent.name)} is back in ${countdown(left)}`}>
                      {countdown(left)}
                    </span>
                  </div>
                ) : (
                  <div className="relative flex min-w-0 flex-col pl-2.5">
                    {busy.map((item) => (
                      <a key={`${item.id}${item.task}`} href={href.project(item.id)} className="truncate bg-panel hover:underline">
                        {item.task} <span className="text-ink-3">in {item.project}{item.qa ? ", running checks" : ""}, {countdown(now - item.since)}</span>
                      </a>
                    ))}
                  </div>
                )}
              </div>
              <div className="flex items-center justify-end border-t border-line">
                {resting && (
                  <IconButton label={`Clear the cooldown of ${agentTitle(agent.name)}`} disabled={reset.isPending} onClick={() => reset.mutate(agent.name)}>
                    <TimerReset size={15} />
                  </IconButton>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
