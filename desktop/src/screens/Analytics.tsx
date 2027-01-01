import { useState } from "react";

import { BarList, Legend, seriesByAgent, StackedColumns } from "../components/charts";
import { AgentName, Badge, cx, Empty, Loading, Note, PageHeader, Panel, Segmented, type Tone } from "../components/ui";
import { agentColor, agentTitle, byAgentOrder } from "../lib/agents";
import { message } from "../lib/api";
import { count, dateTime, dayLabel, daysBetween, duration, folderName, money, moneyOf, percent, plural } from "../lib/format";
import { useAppState, useRecent, useStats } from "../lib/hooks";
import type { Attempt, Stats } from "../lib/types";

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="border-line px-4 py-3 not-first:border-l">
      <p className="text-ink-2">{label}</p>
      <p className="mt-0.5 text-xl font-semibold">{value}</p>
      {note && <p className="text-xs text-ink-3">{note}</p>}
    </div>
  );
}

const TH = "px-3 py-2 text-right font-medium text-ink-3 first:pl-4 first:text-left last:pr-4";
const TD = "border-t border-line px-3 py-2 text-right whitespace-nowrap first:pl-4 first:text-left last:pr-4";

const STATUS: Record<Attempt["status"], [Tone, string]> = {
  success: ["good", "Closed"],
  limit: ["warn", "Hit a limit"],
  qa_failed: ["bad", "Checks failed"],
  error: ["bad", "Not closed"],
  stopped: ["neutral", "Stopped"],
};

function Daily({ stats }: { stats: Stats }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const days = daysBetween(stats.from, stats.to);
  const tokens = seriesByAgent(stats.by_day, days, "total_tokens");
  const cost = seriesByAgent(stats.by_day, days, "cost_usd");
  const agents = [...new Set([...tokens, ...cost].map((item) => item.key))].sort(byAgentOrder);
  return (
    <Panel
      title="Spend per day"
      aside={
        <Segmented
          label="Spend per day as"
          value={view}
          options={[
            { value: "chart", label: "Chart" },
            { value: "table", label: "Table" },
          ]}
          onChange={setView}
        />
      }
    >
      {view === "chart" ? (
        <div className="grid gap-x-8 gap-y-6 p-4 xl:grid-cols-2">
          <div>
            <h3 className="mb-2 text-ink-2">Tokens, cache included</h3>
            <StackedColumns title="Tokens per day" days={days} series={tokens} format={count} />
          </div>
          <div>
            <h3 className="mb-2 text-ink-2">Cost</h3>
            {cost.length ? <StackedColumns title="Cost per day" days={days} series={cost} format={money} /> : <p className="text-ink-3">No agent reported a cost in this period. Add token prices in Settings, Agents to estimate it.</p>}
          </div>
          <div className="xl:col-span-2">
            <Legend series={agents.map((agent) => ({ key: agent, label: agentTitle(agent), color: agentColor(agent) }))} />
          </div>
        </div>
      ) : (
        <div className="max-h-96 overflow-auto">
          <table className="w-full">
            <thead>
              <tr>
                <th className={TH}>Day</th>
                <th className={cx(TH, "text-left!")}>Agent</th>
                <th className={TH}>Tokens</th>
                <th className={TH}>Cost</th>
                <th className={TH}>Runs</th>
                <th className={TH}>Closed</th>
              </tr>
            </thead>
            <tbody>
              {stats.by_day.map((row) => (
                <tr key={`${row.day}${row.agent}`}>
                  <td className={TD}>{dayLabel(row.day)}</td>
                  <td className={cx(TD, "text-left!")}>
                    <AgentName name={row.agent} />
                  </td>
                  <td className={TD}>{count(row.total_tokens)}</td>
                  <td className={TD}>{money(row.cost_usd)}</td>
                  <td className={TD}>{row.attempts}</td>
                  <td className={TD}>{row.closed}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function Breakdown({ stats }: { stats: Stats }) {
  const agents = [...stats.by_agent].sort((a, b) => byAgentOrder(a.agent, b.agent));
  const projects = [...stats.by_project].sort((a, b) => (b.total_tokens ?? 0) - (a.total_tokens ?? 0));
  return (
    <div className="grid gap-5 xl:grid-cols-2">
      <Panel title="Passed checks the first time">
        <div className="p-4">
          <BarList
            max={1}
            rows={agents.map((row) => ({
              key: row.agent,
              label: <AgentName name={row.agent} />,
              value: row.first_pass_rate,
              color: agentColor(row.agent),
              text: percent(row.first_pass_rate),
              hint: `${row.qa_first_passed} of ${plural(row.qa_first, "first check")} passed`,
            }))}
          />
          <p className="mt-4 text-xs text-ink-3">The share of tasks whose first QA run passed. Runs without checks are not counted.</p>
        </div>
      </Panel>
      <Panel title="Tokens by project">
        <div className="p-4">
          <BarList
            rows={projects.map((row) => ({
              key: row.project,
              label: folderName(row.project),
              value: row.total_tokens,
              color: "var(--color-accent)",
              text: count(row.total_tokens),
              hint: `${row.project}: ${moneyOf(row)}`,
            }))}
          />
        </div>
      </Panel>
      {[
        { title: "Agents", rows: agents.map((row) => ({ ...row, key: row.agent, name: <AgentName name={row.agent} /> })) },
        { title: "Projects", rows: projects.map((row) => ({ ...row, key: row.project, name: <span title={row.project}>{folderName(row.project)}</span> })) },
      ].map((table) => (
        <Panel key={table.title} title={table.title}>
          <div className="overflow-x-auto pb-1">
            <table className="w-full">
              <thead>
                <tr>
                  <th className={TH}>Name</th>
                  <th className={TH}>Runs</th>
                  <th className={TH}>Closed</th>
                  <th className={TH}>Success</th>
                  <th className={TH}>Limits</th>
                  <th className={TH}>Cost</th>
                  <th className={TH}>Time</th>
                </tr>
              </thead>
              <tbody>
                {table.rows.map((row) => (
                  <tr key={row.key}>
                    <td className={TD}>{row.name}</td>
                    <td className={TD}>{row.attempts}</td>
                    <td className={TD}>{row.closed}</td>
                    <td className={TD}>{percent(row.success_rate)}</td>
                    <td className={TD}>{row.limits}</td>
                    <td className={TD}>{moneyOf(row)}</td>
                    <td className={TD}>{duration(row.duration_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ))}
    </div>
  );
}

function Recent({ project }: { project: string }) {
  const { data } = useRecent(project);
  if (!data?.length) return null;
  return (
    <Panel title="Latest runs">
      <div className="max-h-112 overflow-auto pb-1">
        <table className="w-full">
          <thead>
            <tr>
              <th className={TH}>Task</th>
              <th className={cx(TH, "text-left!")}>Agent</th>
              <th className={cx(TH, "text-left!")}>Result</th>
              <th className={TH}>Tokens</th>
              <th className={TH}>Cost</th>
              <th className={TH}>Time</th>
              <th className={TH}>Started</th>
            </tr>
          </thead>
          <tbody>
            {data.map((row) => (
              <tr key={row.id}>
                <td className={cx(TD, "max-w-0 w-full truncate")} title={`${row.task_label}\n${row.project}`}>
                  {row.task_label}
                </td>
                <td className={cx(TD, "text-left!")}>
                  <AgentName name={row.agent} />
                </td>
                <td className={cx(TD, "text-left!")}>
                  <Badge tone={STATUS[row.status][0]}>{STATUS[row.status][1]}</Badge>
                </td>
                <td className={TD}>{count(row.total_tokens)}</td>
                <td className={TD}>{money(row.cost_usd)}</td>
                <td className={TD}>{duration(row.duration_ms)}</td>
                <td className={cx(TD, "text-ink-2")}>{dateTime(row.started_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export function Analytics() {
  const { data: state } = useAppState();
  const [project, setProject] = useState("");
  const [days, setDays] = useState(30);
  const { data: stats, error, isPlaceholderData } = useStats(project, days);
  return (
    <>
      <PageHeader title="Analytics">
        <select aria-label="Project" className="field h-8 w-52!" value={project} onChange={(event) => setProject(event.target.value)}>
          <option value="">All projects</option>
          {state?.projects.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
        <Segmented label="Period" value={days} options={[7, 30, 90].map((value) => ({ value, label: `${value} days` }))} onChange={setDays} />
      </PageHeader>
      <div className={cx("flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-5 transition-opacity", isPlaceholderData && "opacity-60")}>
        {!stats ? (
          error ? <Note tone="bad">{message(error)}</Note> : <Loading what="analytics" />
        ) : stats.totals.attempts ? (
          <>
            <section aria-label="Totals" className="grid grid-cols-2 rounded-lg border border-line bg-panel lg:grid-cols-5">
              <Tile label="Tokens" value={count(stats.totals.total_tokens)} note={`${count(stats.totals.cache_read_tokens)} read from cache`} />
              <Tile label="Cost" value={moneyOf(stats.totals)} note={stats.totals.without_cost ? `${plural(stats.totals.without_cost, "run")} without a reported cost` : "Every run reported its cost"} />
              <Tile label="Tasks closed" value={count(stats.totals.closed)} note={`in ${plural(stats.totals.attempts, "run")}`} />
              <Tile label="First-time passes" value={percent(stats.totals.first_pass_rate)} note={`of ${plural(stats.totals.qa_first, "task")} with checks`} />
              <Tile label="Limits hit" value={count(stats.totals.limits)} note="runs that ended at a usage limit" />
            </section>
            <Daily stats={stats} />
            <Breakdown stats={stats} />
            <Recent project={project} />
          </>
        ) : (
          <Panel>
            <Empty title="No runs in this period">Start a project, and every attempt is recorded here on this computer. Nothing is sent anywhere.</Empty>
          </Panel>
        )}
      </div>
    </>
  );
}
