import { GitBranch, Plus, TriangleAlert } from "lucide-react";

import { Legend, seriesByAgent, StackedColumns } from "../components/charts";
import { RelayLanes } from "../components/RelayLanes";
import { RunBadge } from "../components/RunBadge";
import { AgentDot, Badge, Button, Empty, Loading, PageHeader, Panel } from "../components/ui";
import { agentTitle } from "../lib/agents";
import { count, daysBetween, money, moneyOf, percent, plural } from "../lib/format";
import { useAppState } from "../lib/hooks";
import { go, href } from "../lib/router";
import { useStore } from "../lib/store";
import type { Project, Stats } from "../lib/types";

function Card({ project }: { project: Project }) {
  const total = project.open + project.closed;
  const review = (project.worktrees.ready ?? 0) + (project.worktrees.resolved ?? 0);
  const active = project.run.active[0];
  return (
    <a href={href.project(project.id)} className="flex flex-col gap-3 rounded-lg border border-line bg-panel p-4 transition-colors hover:border-line-strong">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-base font-semibold">{project.name}</h3>
          <p className="truncate text-xs text-ink-3" title={project.path}>
            {project.path}
          </p>
        </div>
        {project.exists ? project.initialized && <RunBadge run={project.run} /> : <Badge tone="bad">Folder not found</Badge>}
      </div>
      {project.initialized ? (
        <>
          <div>
            <div className="flex justify-between text-xs">
              <span>{project.open ? `${plural(project.open, "task")} open` : total ? "All tasks closed" : "No tasks yet"}</span>
              {total > 0 && (
                <span className="text-ink-3">
                  {project.closed} of {total} closed
                </span>
              )}
            </div>
            <div aria-hidden className="mt-1.5 h-1 overflow-hidden rounded-full bg-line">
              <div className="h-full rounded-full bg-accent" style={{ width: `${total ? (project.closed / total) * 100 : 0}%` }} />
            </div>
          </div>
          <p className="flex min-h-5 items-center gap-2 truncate text-ink-2">
            {active ? (
              <>
                <AgentDot name={active.agent} live />
                <span className="truncate">
                  {agentTitle(active.agent)}: {active.task}
                </span>
              </>
            ) : project.next_task ? (
              <span className="truncate">Next: {project.next_task}</span>
            ) : null}
          </p>
          {review > 0 && (
            <p className="flex items-center gap-1.5 text-xs text-good">
              <GitBranch size={13} aria-hidden />
              {plural(review, "branch", "branches")} ready to review
            </p>
          )}
        </>
      ) : (
        project.exists && (
          <p className="flex items-center gap-2 text-ink-2">
            <TriangleAlert size={14} className="text-warn" aria-hidden />
            No TASKS.md in this folder yet
          </p>
        )
      )}
    </a>
  );
}

function Week({ usage }: { usage: Stats }) {
  const days = daysBetween(usage.from, usage.to);
  const tokens = seriesByAgent(usage.by_day, days, "total_tokens");
  const cost = seriesByAgent(usage.by_day, days, "cost_usd");
  const { totals } = usage;
  if (!totals.attempts) {
    return <Empty title="Nothing spent yet">Tokens and cost appear here after the first run.</Empty>;
  }
  return (
    <div className="grid gap-x-8 gap-y-5 p-4 xl:grid-cols-2">
      <div>
        <p className="mb-2 flex items-baseline gap-2">
          <span className="text-xl font-semibold">{count(totals.total_tokens)}</span>
          <span className="text-ink-2">tokens</span>
        </p>
        <StackedColumns title="Tokens per day" days={days} series={tokens} format={count} height={128} />
      </div>
      <div>
        <p className="mb-2 flex items-baseline gap-2">
          <span className="text-xl font-semibold">{moneyOf(totals)}</span>
          <span className="text-ink-2">{totals.without_cost ? `for ${plural(totals.attempts - totals.without_cost, "run")} of ${totals.attempts} that report cost` : "spent"}</span>
        </p>
        <StackedColumns title="Cost per day" days={days} series={cost} format={money} height={128} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 xl:col-span-2">
        <Legend series={tokens.length >= cost.length ? tokens : cost} />
        <span className="text-xs text-ink-3">
          {plural(totals.closed, "task")} closed, {percent(totals.first_pass_rate)} passed checks the first time
        </span>
      </div>
    </div>
  );
}

export function CommandCenter() {
  const { data: state } = useAppState();
  const setAdding = useStore((store) => store.setAdding);
  if (!state) return <Loading what="projects" />;
  const add = (
    <Button look="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
      Add project
    </Button>
  );
  return (
    <>
      <PageHeader title="Command Center">{state.projects.length > 0 && add}</PageHeader>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-5">
        <Panel title="Relay" aside={<Button look="quiet" onClick={() => go(href.settings("agents"))}>Manage agents</Button>}>
          <RelayLanes state={state} />
        </Panel>
        {state.projects.length ? (
          <section aria-label="Projects" className="grid grid-cols-[repeat(auto-fill,minmax(20rem,1fr))] gap-3">
            {state.projects.map((project) => (
              <Card key={project.id} project={project} />
            ))}
          </section>
        ) : (
          <Panel>
            <Empty title="Add your first project" action={add}>
              Point vibe-relay at any folder. It adds a task list and a handoff journal, then passes tasks between your CLI agents.
            </Empty>
          </Panel>
        )}
        {state.usage && (
          <Panel title="Last 7 days" aside={<Button look="quiet" onClick={() => go(href.analytics)}>Open analytics</Button>}>
            <Week usage={state.usage} />
          </Panel>
        )}
      </div>
    </>
  );
}
