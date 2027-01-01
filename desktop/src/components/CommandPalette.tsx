import { ChartNoAxesColumn, FolderGit2, GitBranch, LayoutDashboard, Pause, Play, Plus, Settings2, Square, TimerReset } from "lucide-react";
import { type ReactNode, useId, useMemo, useRef, useState } from "react";

import { api } from "../lib/api";
import { useAction } from "../lib/hooks";
import { go, href, SETTINGS_TABS } from "../lib/router";
import { useStore } from "../lib/store";
import type { State } from "../lib/types";
import { cx } from "./ui";

interface Command {
  id: string;
  label: string;
  hint?: string;
  icon: ReactNode;
  run: () => void;
}

/** Все слова запроса должны встретиться, в любом порядке. */
export function matches(query: string, text: string): boolean {
  const target = text.toLowerCase();
  return query.toLowerCase().split(/\s+/).every((word) => target.includes(word));
}

function useCommands(state: State): Command[] {
  const setAdding = useStore((store) => store.setAdding);
  const control = useAction(({ path, project }: { path: string; project: string }) => api.post(path, { project_id: project }));
  const reset = useAction(() => api.post("/api/reset-cooldown", { agent: "all" }), { success: "All cooldowns cleared." });
  const send = control.mutate;
  const clear = reset.mutate;
  return useMemo(() => {
    const size = 15;
    const list: Command[] = [
      { id: "home", label: "Command Center", icon: <LayoutDashboard size={size} />, run: () => go(href.home) },
      { id: "analytics", label: "Analytics", icon: <ChartNoAxesColumn size={size} />, run: () => go(href.analytics) },
      { id: "add", label: "Add project", icon: <Plus size={size} />, run: () => setAdding(true) },
    ];
    for (const project of state.projects) {
      const phase = project.run.state;
      list.push({ id: `open-${project.id}`, label: `Open ${project.name}`, hint: project.path, icon: <FolderGit2 size={size} />, run: () => go(href.project(project.id)) });
      if (project.is_repo) {
        list.push({ id: `review-${project.id}`, label: `Review branches in ${project.name}`, icon: <GitBranch size={size} />, run: () => go(href.review(project.id)) });
      }
      const act = (path: string): void => send({ path, project: project.id });
      if (phase === "idle" && project.open) list.push({ id: `run-${project.id}`, label: `Start ${project.name}`, icon: <Play size={size} />, run: () => act("/api/run") });
      if (phase === "running" || phase === "waiting") list.push({ id: `pause-${project.id}`, label: `Pause ${project.name}`, icon: <Pause size={size} />, run: () => act("/api/pause") });
      if (phase === "paused" || phase === "pausing") list.push({ id: `resume-${project.id}`, label: `Resume ${project.name}`, icon: <Play size={size} />, run: () => act("/api/resume") });
      if (phase !== "idle") list.push({ id: `stop-${project.id}`, label: `Stop ${project.name}`, icon: <Square size={size} />, run: () => act("/api/stop") });
    }
    if (state.agents.some((agent) => agent.cooldown)) {
      list.push({ id: "reset", label: "Clear all cooldowns", icon: <TimerReset size={size} />, run: () => clear() });
    }
    for (const tab of SETTINGS_TABS) {
      list.push({ id: `settings-${tab}`, label: `Settings: ${tab}`, icon: <Settings2 size={size} />, run: () => go(href.settings(tab)) });
    }
    return list;
  }, [state.projects, state.agents, setAdding, send, clear]);
}

function Palette({ state, close }: { state: State; close: () => void }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const list = useId();
  const commands = useCommands(state).filter((command) => matches(query, `${command.label} ${command.hint ?? ""}`));
  const active = Math.min(index, commands.length - 1);
  const choose = (command: Command | undefined): void => {
    if (!command) return;
    close();
    command.run();
  };
  return (
    <>
      <input
        autoFocus
        role="combobox"
        aria-label="Go to or run"
        aria-expanded
        aria-controls={list}
        aria-activedescendant={commands[active] ? `${list}-${commands[active].id}` : undefined}
        placeholder="Type a project, a screen or an action"
        className="h-12 w-full border-b border-line bg-transparent px-4 text-base outline-none placeholder:text-ink-3"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setIndex(0);
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            setIndex((active + step + commands.length) % Math.max(1, commands.length));
          } else if (event.key === "Enter" && !event.nativeEvent.isComposing) {
            event.preventDefault();
            choose(commands[active]);
          }
        }}
      />
      <ul id={list} role="listbox" aria-label="Commands" className="max-h-80 overflow-y-auto p-1.5">
        {commands.map((command, position) => (
          <li
            key={command.id}
            id={`${list}-${command.id}`}
            role="option"
            aria-selected={position === active}
            ref={(node) => {
              if (position === active) node?.scrollIntoView({ block: "nearest" });
            }}
            onMouseMove={() => setIndex(position)}
            onClick={() => choose(command)}
            className={cx("flex h-9 cursor-pointer items-center gap-3 rounded-md px-2.5", position === active ? "bg-accent-soft" : "text-ink-2")}
          >
            <span aria-hidden className="text-ink-3">
              {command.icon}
            </span>
            <span className="truncate">{command.label}</span>
            {command.hint && <span className="ml-auto truncate pl-4 text-xs text-ink-3">{command.hint}</span>}
          </li>
        ))}
        {!commands.length && <li className="px-2.5 py-3 text-ink-3">Nothing matches “{query}”.</li>}
      </ul>
    </>
  );
}

export function CommandPalette({ state }: { state: State }) {
  const open = useStore((store) => store.palette);
  const setOpen = useStore((store) => store.setPalette);
  const ref = useRef<HTMLDialogElement | null>(null);
  return (
    open && (
      <dialog
        ref={(node) => {
          ref.current = node;
          if (node && !node.open) node.showModal();
        }}
        aria-label="Command palette"
        onClose={() => setOpen(false)}
        onMouseDown={(event) => {
          if (event.target === ref.current) setOpen(false);
        }}
        className="mt-[14vh] w-[min(36rem,calc(100vw-2rem))] rounded-xl border border-line-strong bg-panel p-0 text-ink shadow-[0_24px_80px_rgb(0_0_0/0.6)]"
      >
        <Palette state={state} close={() => setOpen(false)} />
      </dialog>
    )
  );
}
