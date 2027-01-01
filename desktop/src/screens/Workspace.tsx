import { Ellipsis, FolderX, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { LanguageSelect } from "../components/AddProject";
import { Feed } from "../components/Feed";
import { FileEditor, RELAY_FILES } from "../components/FileEditor";
import { Menu } from "../components/Menu";
import { ProjectHeader } from "../components/ProjectHeader";
import { RunControls } from "../components/RunControls";
import { TaskList } from "../components/TaskList";
import { Button, cx, Empty, Field, Loading, Note } from "../components/ui";
import { api, enc, message } from "../lib/api";
import { useAction, useProject } from "../lib/hooks";
import { keys } from "../lib/live";
import { go, href } from "../lib/router";
import type { ProjectDetails } from "../lib/types";

function Initialize({ project }: { project: ProjectDetails }) {
  const [language, setLanguage] = useState("en");
  const init = useAction(
    (_, client) =>
      api.post<ProjectDetails>("/api/projects", { path: project.path, init: true, language }).then((data) => {
        client.setQueryData(keys.project(project.id), data);
        return client.invalidateQueries({ queryKey: keys.state });
      }),
    { success: "Relay files created." },
  );
  return (
    <Empty title="Set up this project">
      <p>
        vibe-relay adds four files: AGENTS.md with the rules, CLAUDE.md that points to it, TASKS.md with the task list and HANDOFF.md with the journal that agents pass to each other. Files you already have stay as they are.
      </p>
      <div className="mt-4 flex items-end gap-2">
        <Field label="Language of these files">{(id) => <LanguageSelect id={id} value={language} onChange={setLanguage} />}</Field>
        <Button look="primary" disabled={init.isPending} onClick={() => init.mutate()}>
          Create relay files
        </Button>
      </div>
    </Empty>
  );
}

function QaFooter({ project, onEdit }: { project: ProjectDetails; onEdit: () => void }) {
  const plan = project.qa;
  if (!plan) return null;
  const ready = plan.enabled && plan.checks.length > 0;
  return (
    <div className="flex items-center gap-2 border-t border-line px-4 py-2 text-xs">
      {ready ? <ShieldCheck size={14} className="shrink-0 text-good" aria-hidden /> : <ShieldAlert size={14} className="shrink-0 text-warn" aria-hidden />}
      <span className="min-w-0 flex-1 truncate text-ink-2" title={plan.checks.map((check) => `${check.name}: ${check.command}`).join("\n")}>
        {ready ? `QA gate from ${plan.source}: ${plan.checks.map((check) => check.name).join(", ")}` : plan.enabled ? "The QA gate has no commands to run" : "The QA gate is switched off"}
      </span>
      {plan.enabled && (
        <Button look="quiet" className="h-6 px-2 text-xs" onClick={onEdit}>
          {ready ? "Edit checks" : "Add checks"}
        </Button>
      )}
    </div>
  );
}

const TABS = ["Tasks", ...RELAY_FILES] as const;

export function Workspace({ id }: { id: string }) {
  const { data: project, error } = useProject(id);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Tasks");
  const remove = useAction((_, client) => api.delete(`/api/projects/${enc(id)}`).then(() => client.invalidateQueries({ queryKey: keys.state })), {
    success: "Project removed from the list. Its files are untouched.",
    done: () => go(href.home),
  });
  if (!project) return error ? <Empty title="This project cannot be opened" action={<Button onClick={() => go(href.home)}>Go to Command Center</Button>}>{message(error)}</Empty> : <Loading what="the project" />;
  return (
    <>
      <ProjectHeader project={project} section="work">
        <Menu
          items={[{ key: "remove", label: "Remove from the list", danger: true, disabled: project.run.state !== "idle", run: () => remove.mutate() }]}
          trigger={(props) => (
            <Button look="quiet" aria-label="Project actions" className="px-2" {...props}>
              <Ellipsis size={16} />
            </Button>
          )}
        />
      </ProjectHeader>
      {!project.exists ? (
        <Empty title="The project folder is gone" action={<Button icon={<FolderX size={14} />} onClick={() => remove.mutate()}>Remove from the list</Button>}>
          {project.path} does not exist any more. If you moved it, add it again from its new place.
        </Empty>
      ) : !project.initialized ? (
        <Initialize project={project} />
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(22rem,2fr)_minmax(24rem,3fr)]">
          <section aria-label="Tasks and files" className="flex min-h-0 flex-col border-r border-line">
            <div role="tablist" aria-label="Tasks and files" className="flex gap-1 border-b border-line px-3 pt-1.5">
              {TABS.map((name) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={tab === name}
                  onClick={() => setTab(name)}
                  className={cx("-mb-px border-b-2 px-2 py-2 transition-colors", tab === name ? "border-accent text-ink" : "border-transparent text-ink-3 hover:text-ink")}
                >
                  {name}
                </button>
              ))}
            </div>
            {project.error && (
              <div className="p-3">
                <Note tone="bad">{project.error}</Note>
              </div>
            )}
            {tab === "Tasks" ? <TaskList project={project} /> : <FileEditor key={tab} project={id} name={tab} />}
            <QaFooter project={project} onEdit={() => setTab("AGENTS.md")} />
          </section>
          <section aria-label="Agent activity" className="flex min-h-0 flex-col">
            <RunControls project={project} />
            <Feed project={id} />
          </section>
        </div>
      )}
    </>
  );
}
