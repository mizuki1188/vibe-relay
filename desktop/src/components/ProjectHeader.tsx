import type { ReactNode } from "react";

import { href } from "../lib/router";
import type { Project } from "../lib/types";
import { RunBadge } from "./RunBadge";
import { cx, PageHeader } from "./ui";

export function ProjectHeader({ project, section, children }: { project: Project & { branch?: string | null }; section: "work" | "review"; children?: ReactNode }) {
  const waiting = (project.worktrees.ready ?? 0) + (project.worktrees.resolved ?? 0);
  const tabs = [
    { key: "work", label: "Workspace", to: href.project(project.id), count: 0 },
    { key: "review", label: "Branches", to: href.review(project.id), count: waiting },
  ];
  return (
    <PageHeader title={project.name} sub={project.branch ? `${project.path}, on ${project.branch}` : project.path}>
      {project.exists && <RunBadge run={project.run} />}
      {project.is_repo && (
        <nav aria-label="Project views" className="inline-flex h-8 rounded-md border border-line-strong p-0.5">
          {tabs.map((tab) => (
            <a
              key={tab.key}
              href={tab.to}
              aria-current={tab.key === section ? "page" : undefined}
              className={cx("flex items-center gap-1.5 rounded px-2.5 transition-colors", tab.key === section ? "bg-raised text-ink" : "text-ink-3 hover:text-ink")}
            >
              {tab.label}
              {tab.count > 0 && <span className="rounded-full bg-good-soft px-1.5 text-xs text-good">{tab.count}</span>}
            </a>
          ))}
        </nav>
      )}
      {children}
    </PageHeader>
  );
}
