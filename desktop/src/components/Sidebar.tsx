import { ChartNoAxesColumn, LayoutDashboard, Plus, Search, Settings2 } from "lucide-react";
import type { ReactNode } from "react";

import { isMac } from "../lib/hooks";
import { href, useRoute } from "../lib/router";
import { useStore } from "../lib/store";
import type { Project, State } from "../lib/types";
import { Mark } from "./Mark";
import { cx, IconButton } from "./ui";

function Item({ to, active, icon, children, aside }: { to: string; active: boolean; icon: ReactNode; children: ReactNode; aside?: ReactNode }) {
  return (
    <a
      href={to}
      aria-current={active ? "page" : undefined}
      className={cx("flex h-8 items-center gap-2.5 rounded-md px-2.5 transition-colors", active ? "bg-raised text-ink" : "text-ink-2 hover:bg-hover hover:text-ink")}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {aside}
    </a>
  );
}

function ProjectState({ project }: { project: Project }) {
  const phase = project.run.state;
  if (!project.exists) return <span className="text-xs text-bad">missing</span>;
  if (phase === "running" || Object.keys(project.run.jobs).length) {
    return <span role="img" aria-label="Running" title="Running" className="live-dot size-2 rounded-full bg-accent-strong" />;
  }
  if (phase !== "idle") return <span role="img" aria-label="Paused" title="Paused or waiting" className="size-2 rounded-full bg-warn" />;
  return <span className="text-xs text-ink-3" title="Open tasks">{project.open || ""}</span>;
}

export function Sidebar({ state }: { state: State }) {
  const route = useRoute();
  const setPalette = useStore((store) => store.setPalette);
  const setAdding = useStore((store) => store.setAdding);
  const current = route.name === "project" || route.name === "review" ? route.id : null;
  return (
    <nav aria-label="Main" className="flex w-58 shrink-0 flex-col border-r border-line">
      <div className="flex h-14 items-center gap-2.5 px-4 text-base font-semibold">
        <Mark />
        vibe-relay
      </div>
      <div className="px-2.5 pb-3">
        <button
          type="button"
          onClick={() => setPalette(true)}
          className="flex h-8 w-full items-center gap-2 rounded-md border border-line px-2.5 text-ink-3 transition-colors hover:border-line-strong hover:text-ink-2"
        >
          <Search size={14} aria-hidden />
          <span className="flex-1 text-left">Go to or run</span>
          <kbd className="font-sans text-xs">{isMac ? "⌘K" : "Ctrl K"}</kbd>
        </button>
      </div>
      <div className="flex flex-col gap-0.5 px-2.5">
        <Item to={href.home} active={route.name === "home"} icon={<LayoutDashboard size={15} aria-hidden />}>
          Command Center
        </Item>
        <Item to={href.analytics} active={route.name === "analytics"} icon={<ChartNoAxesColumn size={15} aria-hidden />}>
          Analytics
        </Item>
        <Item to={href.settings("agents")} active={route.name === "settings"} icon={<Settings2 size={15} aria-hidden />}>
          Settings
        </Item>
      </div>
      <div className="mt-5 flex items-center justify-between pr-2.5 pl-5">
        <h2 className="text-xs font-medium text-ink-3">Projects</h2>
        <IconButton label="Add project" onClick={() => setAdding(true)}>
          <Plus size={15} />
        </IconButton>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-2.5">
        {state.projects.map((project) => (
          <Item key={project.id} to={href.project(project.id)} active={current === project.id} icon={null} aside={<ProjectState project={project} />}>
            {project.name}
          </Item>
        ))}
        {!state.projects.length && <p className="px-2.5 py-1 text-ink-3">No projects yet</p>}
      </div>
    </nav>
  );
}
