import { ChevronDown, Pause, Play, Repeat2, RotateCcw, SlidersHorizontal, Square } from "lucide-react";
import { useState } from "react";

import { agentTitle } from "../lib/agents";
import { api } from "../lib/api";
import { countdown } from "../lib/format";
import { useAction, useAppState, useNow } from "../lib/hooks";
import type { Agent, ProjectDetails, RunState } from "../lib/types";
import { Menu, type MenuItem } from "./Menu";
import { AgentName, Button, Check, Field } from "./ui";

export interface RunOptions {
  parallel: number;
  max_tasks: number | null;
  qa: boolean;
  wait: boolean;
  auto_merge: boolean;
}

const DEFAULTS: RunOptions = { parallel: 1, max_tasks: null, qa: true, wait: true, auto_merge: false };

function storedOptions(project: string): RunOptions {
  try {
    return { ...DEFAULTS, ...(JSON.parse(localStorage.getItem(`run.${project}`) ?? "{}") as Partial<RunOptions>) };
  } catch {
    return DEFAULTS;
  }
}

/** Кого можно поставить на задачу прямо сейчас, и почему нельзя остальных. */
export function switchItems(agents: Agent[], run: RunState, now: number, choose: (agent: string, branch: string) => void): MenuItem[] {
  const several = run.active.length > 1;
  return run.active.flatMap((active) =>
    agents
      .filter((agent) => agent.state === "enabled")
      .map((agent) => {
        const left = agent.cooldown ? agent.cooldown.until - now : 0;
        const current = agent.name === active.agent;
        const note = current ? "working now" : !agent.executable ? "not installed" : left > 0 ? `back in ${countdown(left)}` : undefined;
        return {
          key: `${active.branch}/${agent.name}`,
          label: several ? `${active.task.slice(0, 40)}: ${agentTitle(agent.name)}` : <AgentName name={agent.name} />,
          ...(note ? { note } : {}),
          disabled: Boolean(note),
          run: () => choose(agent.name, active.task_id),
        };
      }),
  );
}

export function RunControls({ project }: { project: ProjectDetails }) {
  const { data: state } = useAppState();
  const now = useNow();
  const [options, setOptions] = useState(() => storedOptions(project.id));
  const [panel, setPanel] = useState(false);
  const { run } = project;
  const change = (part: Partial<RunOptions>): void => {
    const next = { ...options, ...part };
    setOptions(next);
    localStorage.setItem(`run.${project.id}`, JSON.stringify(next));
  };
  const act = useAction(({ path, body }: { path: string; body?: object }) => api.post(path, { project_id: project.id, ...body }));
  const send = (path: string, body: object = {}): void => act.mutate({ path, body });
  const idle = run.state === "idle";
  const held = run.state === "paused" || run.state === "pausing";
  const agents = state?.agents ?? [];
  const items = switchItems(agents, run, now, (agent, task) => send("/api/switch-agent", { agent, ...(run.parallel ? { worktree: task } : {}) }));
  const start = (): void => {
    const { max_tasks, ...rest } = options;
    send("/api/run", { ...rest, ...(project.is_repo ? {} : { parallel: 1 }), ...(max_tasks ? { max_tasks } : {}) });
  };
  return (
    <div className="border-b border-line">
      <div className="flex flex-wrap items-center gap-2 p-3">
        {held ? (
          <Button look="primary" icon={<Play size={14} />} disabled={act.isPending} onClick={() => send("/api/resume")}>
            Resume
          </Button>
        ) : (
          <Button look="primary" icon={<Play size={14} />} disabled={!idle || act.isPending || !project.open} onClick={start}>
            Start
          </Button>
        )}
        <Button icon={<Pause size={14} />} disabled={(run.state !== "running" && run.state !== "waiting") || act.isPending} title="The current task finishes first" onClick={() => send("/api/pause")}>
          Pause
        </Button>
        <Button icon={<Square size={13} />} disabled={(idle && !Object.keys(run.jobs).length) || run.state === "stopping" || act.isPending} title="Stops the agent now. The task stays open" onClick={() => send("/api/stop")}>
          Stop
        </Button>
        <Button icon={<RotateCcw size={14} />} disabled={!idle || !run.outcome || !project.open || act.isPending} title="Runs again with the same options" onClick={() => send("/api/retry")}>
          Retry
        </Button>
        <Menu
          items={items}
          align="left"
          trigger={(props) => (
            <Button icon={<Repeat2 size={14} />} disabled={!items.length || act.isPending} title="Gives the current task to another agent" {...props}>
              Switch agent
              <ChevronDown size={13} aria-hidden />
            </Button>
          )}
        />
        <Button look="quiet" className="ml-auto" icon={<SlidersHorizontal size={14} />} aria-expanded={panel} onClick={() => setPanel(!panel)}>
          Options
        </Button>
      </div>
      {panel && (
        <div className="grid gap-x-6 gap-y-3 border-t border-line bg-bg/40 p-4 md:grid-cols-2">
          <Field label="Tasks at the same time" hint={project.is_repo ? "Each task gets its own git branch and folder." : "Parallel work needs a git repository."}>
            {(id) => (
              <select id={id} className="field" disabled={!project.is_repo} value={project.is_repo ? options.parallel : 1} onChange={(event) => change({ parallel: Number(event.target.value) })}>
                {[1, 2, 3, 4, 6, 8].map((value) => (
                  <option key={value} value={value}>
                    {value === 1 ? "One, in the project folder" : `${value} in parallel`}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Stop after" hint="Leave empty to work through the whole list.">
            {(id) => (
              <input id={id} type="number" min={1} max={1000} placeholder="All tasks" className="field" value={options.max_tasks ?? ""} onChange={(event) => change({ max_tasks: Math.max(0, Math.floor(Number(event.target.value))) || null })} />
            )}
          </Field>
          <div className="flex flex-col gap-2 md:col-span-2">
            <Check checked={options.qa} onChange={(qa) => change({ qa })} label="Run the project's checks after each task and reopen it if they fail" />
            <Check checked={options.wait} onChange={(wait) => change({ wait })} label="Wait when every agent is on cooldown, then continue" />
            <Check checked={options.auto_merge} disabled={!project.is_repo || options.parallel < 2} onChange={(auto_merge) => change({ auto_merge })} label="Merge finished branches without a review when checks pass and there is no conflict" />
          </div>
        </div>
      )}
    </div>
  );
}
