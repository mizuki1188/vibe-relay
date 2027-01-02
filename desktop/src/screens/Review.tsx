import { ChevronDown, GitMerge, MessageSquareReply, RotateCcw, ShieldCheck, ShieldQuestion, ShieldX, Square, Trash2 } from "lucide-react";
import { useRef, useState } from "react";

import { type DiffMode, DiffView, fileAnchor } from "../components/DiffView";
import { Menu } from "../components/Menu";
import { ProjectHeader } from "../components/ProjectHeader";
import { AgentName, Badge, Button, cx, Dialog, Empty, Field, Loading, Note, Segmented, type Tone } from "../components/ui";
import { agentTitle } from "../lib/agents";
import { api, enc, message } from "../lib/api";
import { ago, duration, plural } from "../lib/format";
import { useAction, useAppState, useDiff, useNow, useProject, useWorktrees } from "../lib/hooks";
import { keys } from "../lib/live";
import { go, href } from "../lib/router";
import type { JobResult, ProjectDetails, Worktree, WorktreeStatus } from "../lib/types";

const STATUS: Record<WorktreeStatus, [Tone, string]> = {
  running: ["accent", "Agent at work"],
  ready: ["good", "Ready to merge"],
  resolved: ["warn", "Conflict resolved, check it"],
  conflict: ["bad", "Merge conflict"],
  failed: ["bad", "Not finished"],
  stopped: ["neutral", "Stopped"],
  blocked: ["warn", "Waiting for an agent"],
  merging: ["accent", "Merging"],
  merged: ["neutral", "Merged"],
  rolled_back: ["neutral", "Rolled back"],
};

const JOB: Record<string, string> = { merge: "Merging", send_back: "Agent at work", rollback: "Rolling back", discard: "Discarding" };

function StatusBadge({ tree }: { tree: Worktree }) {
  if (tree.job) return <Badge tone="accent">{JOB[tree.job.kind] ?? "Busy"}</Badge>;
  const [tone, text] = STATUS[tree.status];
  return <Badge tone={tone}>{text}</Badge>;
}

function QaBadge({ tree }: { tree: Worktree }) {
  if (!tree.qa) return null;
  const size = 12;
  if (tree.qa.status === "passed") return <Badge tone="good" icon={<ShieldCheck size={size} aria-hidden />}>{plural(tree.qa.results.length, "check")} passed</Badge>;
  if (tree.qa.status === "failed") return <Badge tone="bad" icon={<ShieldX size={size} aria-hidden />}>Checks failed</Badge>;
  return <Badge tone="warn" icon={<ShieldQuestion size={size} aria-hidden />}>No checks ran</Badge>;
}

function BranchList({ project, trees, selected }: { project: string; trees: Worktree[]; selected: string | null }) {
  return (
    <ul aria-label="Branches" className="flex flex-col">
      {trees.map((tree) => {
        const active = tree.id === selected;
        return (
          <li key={tree.id} className={cx("border-b border-line", active && "bg-raised")}>
            <a href={href.review(project, tree.id)} aria-current={active ? "true" : undefined} className="block px-4 py-3 hover:bg-hover">
              <span className={cx("block font-medium break-words", ["merged", "rolled_back"].includes(tree.status) && "text-ink-2")}>{tree.task.title}</span>
              <span className="code mt-0.5 block truncate text-ink-3">{tree.branch}</span>
              <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <StatusBadge tree={tree} />
                <span className="text-xs">
                  <span className="text-good">+{tree.additions}</span> <span className="text-bad">-{tree.deletions}</span>
                </span>
              </span>
            </a>
            {active && tree.files.length > 0 && (
              <ul aria-label="Changed files" className="pb-2">
                {tree.files.map((file) => (
                  <li key={file.path}>
                    <button
                      type="button"
                      className="code flex w-full items-center gap-2 px-4 py-0.5 text-left text-ink-2 hover:bg-hover hover:text-ink"
                      onClick={() => document.getElementById(fileAnchor(file.path))?.scrollIntoView({ block: "start" })}
                    >
                      <span className="min-w-0 flex-1 truncate" title={file.path}>
                        {file.path}
                      </span>
                      <span className="text-good">+{file.additions ?? 0}</span>
                      <span className="text-bad">-{file.deletions ?? 0}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function SendBack({ tree, onClose, send }: { tree: Worktree; onClose: () => void; send: (comment: string, agent: string) => void }) {
  const { data: state } = useAppState();
  const [comment, setComment] = useState("");
  const [agent, setAgent] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  return (
    <Dialog
      open
      title="Send back with a comment"
      onClose={onClose}
      initialFocus={input}
      footer={
        <>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="primary" type="submit" form="send-back" disabled={!comment.trim()}>
            Send back
          </Button>
        </>
      }
    >
      <form
        id="send-back"
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          send(comment.trim(), agent);
          onClose();
        }}
      >
        <Field label="What should change" hint={`The agent continues on ${tree.branch} with your comment, then the checks run again.`}>
          {(id) => <textarea id={id} ref={input} rows={5} className="field" value={comment} onChange={(event) => setComment(event.target.value)} />}
        </Field>
        <Field label="Agent">
          {(id) => (
            <select id={id} className="field" value={agent} onChange={(event) => setAgent(event.target.value)}>
              <option value="">Chosen by the task's tag</option>
              {state?.agents
                .filter((item) => item.state === "enabled")
                .map((item) => (
                  <option key={item.name} value={item.name}>
                    {agentTitle(item.name)}
                  </option>
                ))}
            </select>
          )}
        </Field>
      </form>
    </Dialog>
  );
}

function Confirm({ title, text, action, onClose, run }: { title: string; text: string; action: string; onClose: () => void; run: () => void }) {
  return (
    <Dialog
      open
      title={title}
      onClose={onClose}
      footer={
        <>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button
            look="danger"
            onClick={() => {
              onClose();
              run();
            }}
          >
            {action}
          </Button>
        </>
      }
    >
      <p className="text-ink-2">{text}</p>
    </Dialog>
  );
}

function Branch({ project, tree }: { project: ProjectDetails; tree: Worktree }) {
  const now = useNow();
  const working = tree.running || tree.status === "running";
  const diff = useDiff(project.id, tree.id, working);
  const [mode, setMode] = useState<DiffMode>(() => (localStorage.getItem("diff.mode") === "split" ? "split" : "unified"));
  const [dialog, setDialog] = useState<"send" | "discard" | "rollback" | "squash" | "merge" | null>(null);
  const base = `/api/projects/${enc(project.id)}/worktrees/${enc(tree.id)}`;
  // Итог долгой работы приходит событием, уведомление показывает общий обработчик.
  const act = useAction(({ path, body }: { path: string; body?: object }, client) =>
    api.post<JobResult>(base + path, body).then((result) => client.invalidateQueries({ queryKey: keys.worktrees(project.id) }).then(() => result)));
  const stop = useAction(() => api.post("/api/stop", { project_id: project.id, worktree: tree.id }));
  const busy = Boolean(tree.job) || tree.running || tree.status === "merging" || working;
  const agent = tree.agent || project.run.active.find((item) => item.branch === tree.branch)?.agent;
  // After a failed merge the branch is as it was, and a person may try again.
  const mergeable = tree.status === "ready" || tree.status === "resolved" || tree.status === "conflict";
  const finished = tree.status === "merged" || tree.status === "rolled_back";
  const names = (clash: boolean): string => tree.left_out.filter((file) => file.clash === clash).map((file) => file.path).join(", ");
  const [carried, clashing] = [names(false), names(true)];
  const merge = (strategy: "squash" | "merge"): void => (clashing ? setDialog(strategy) : act.mutate({ path: "/merge", body: { strategy } }));
  const failed = tree.qa?.results.filter((check) => check.exit_code !== 0 || check.timed_out) ?? [];
  return (
    <section aria-label={tree.task.title} className="flex min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-4 py-3">
        <div className="min-w-60 flex-1">
          <h2 className="text-base font-semibold break-words">{tree.task.title}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-ink-2">
            {agent && <AgentName name={agent} live={busy} />}
            <QaBadge tree={tree} />
            <span className="text-xs text-ink-3">
              {finished ? STATUS[tree.status][1] : "Updated"} {ago(tree.updated_at, now)}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {tree.running && (
            <Button icon={<Square size={13} />} disabled={stop.isPending} onClick={() => stop.mutate()}>
              Stop
            </Button>
          )}
          {!finished && (
            <>
              <div className="flex">
                <Button look="primary" className="rounded-r-none" icon={<GitMerge size={14} />} disabled={!mergeable || busy || act.isPending} onClick={() => merge("squash")}>
                  Merge to {tree.base_branch}
                </Button>
                <Menu
                  items={[
                    { key: "squash", label: "Squash into one commit", run: () => merge("squash") },
                    { key: "merge", label: "Keep every commit of the branch", run: () => merge("merge") },
                  ]}
                  trigger={(props) => (
                    <Button look="primary" aria-label="How to merge" className="rounded-l-none border-l-white/25! px-1.5" disabled={!mergeable || busy || act.isPending} {...props}>
                      <ChevronDown size={14} />
                    </Button>
                  )}
                />
              </div>
              <Button icon={<MessageSquareReply size={14} />} disabled={busy || act.isPending} onClick={() => setDialog("send")}>
                Send back with comment
              </Button>
              <Button look="danger" icon={<Trash2 size={14} />} disabled={busy || act.isPending} onClick={() => setDialog("discard")}>
                Discard
              </Button>
            </>
          )}
          {tree.status === "merged" && (
            <Button look="danger" icon={<RotateCcw size={14} />} disabled={busy || act.isPending} onClick={() => setDialog("rollback")}>
              Roll back
            </Button>
          )}
        </div>
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
        {tree.status === "resolved" && <Note tone="warn">An agent resolved a merge conflict here and the checks passed. Read the result before you merge.</Note>}
        {tree.error && !finished && <Note tone="bad">{tree.error}</Note>}
        {failed.map((check) => (
          <details key={check.name} className="rounded-md border border-bad/30 bg-bad-soft px-3 py-2">
            <summary className="font-medium">
              {check.name} {check.timed_out ? `gave no result within ${duration(check.duration_ms)}` : `failed with exit code ${check.exit_code ?? "unknown"}`}
            </summary>
            <pre className="code mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-ink-2">{check.tail || "It printed nothing."}</pre>
          </details>
        ))}
        {tree.new_tasks.length > 0 && (
          <Note tone="accent">
            The agent also found {plural(tree.new_tasks.length, "new task")}. Merging adds {tree.new_tasks.length === 1 ? "it" : "them"} to TASKS.md.
          </Note>
        )}
        {!finished && carried && <Note tone="warn">Files that look like secrets stay out of the commit: {carried}. Merging puts them into the project folder.</Note>}
        {!finished && clashing && (
          <Note tone="warn">
            The project folder has other versions of these files: {clashing}. The agent's versions are in {tree.path} and stay out of the commit. Take what you need from there before you merge.
          </Note>
        )}
        <div className="flex items-center justify-between">
          <p className="text-ink-2">
            {plural(tree.files.length, "file")} changed against {tree.base_branch}
          </p>
          <Segmented
            label="Diff layout"
            value={mode}
            options={[
              { value: "unified", label: "Unified" },
              { value: "split", label: "Side by side" },
            ]}
            onChange={(value) => {
              setMode(value);
              localStorage.setItem("diff.mode", value);
            }}
          />
        </div>
        {diff.data ? <DiffView diff={diff.data} mode={mode} working={working} /> : diff.error ? <Note tone="bad">{message(diff.error)}</Note> : <Loading what="the diff" />}
      </div>
      {dialog === "send" && <SendBack tree={tree} onClose={() => setDialog(null)} send={(comment, agent) => act.mutate({ path: "/send-back", body: { comment, ...(agent ? { agent } : {}) } })} />}
      {(dialog === "squash" || dialog === "merge") && (
        <Confirm title="Merge without the agent's files" action="Merge anyway" onClose={() => setDialog(null)} run={() => act.mutate({ path: "/merge", body: { strategy: dialog, drop_files: true } })}
          text={`The project folder keeps its own versions of these files: ${clashing}. The agent's versions are deleted together with ${tree.path}.`} />
      )}
      {dialog === "discard" && (
        <Confirm title="Discard this branch" action="Discard branch" onClose={() => setDialog(null)} run={() => act.mutate({ path: "/discard" })}
          text={`The branch ${tree.branch} and the work in it are deleted. The task stays open in TASKS.md.`} />
      )}
      {dialog === "rollback" && (
        <Confirm title="Roll back this merge" action="Roll back" onClose={() => setDialog(null)} run={() => act.mutate({ path: "/rollback" })}
          text={`A revert commit undoes the change on ${tree.base_branch}, and the task opens again. History is not rewritten.`} />
      )}
    </section>
  );
}

export function Review({ id, tree: wanted }: { id: string; tree: string | null }) {
  const { data: project, error } = useProject(id);
  const { data: trees, error: treeError } = useWorktrees(id);
  if (!project) return error ? <Empty title="This project cannot be opened">{message(error)}</Empty> : <Loading what="the project" />;
  const tree = trees?.find((item) => item.id === wanted) ?? trees?.find((item) => item.status === "ready" || item.status === "resolved") ?? trees?.[0];
  return (
    <>
      <ProjectHeader project={project} section="review" />
      {!trees ? (
        treeError ? <Empty title="Branches cannot be read">{message(treeError)}</Empty> : <Loading what="branches" />
      ) : tree ? (
        <div className="grid min-h-0 flex-1 grid-cols-[19rem_minmax(0,1fr)]">
          <div className="min-h-0 overflow-y-auto border-r border-line">
            <BranchList project={id} trees={trees} selected={tree.id} />
          </div>
          <Branch key={tree.id} project={project} tree={tree} />
        </div>
      ) : (
        <Empty title="No branches yet" action={<Button onClick={() => go(href.project(id))}>Open the workspace</Button>}>
          Open Options next to Start and choose how many tasks to run in parallel. Each one gets its own branch, and you review it here before it reaches {project.branch ?? "your main branch"}.
        </Empty>
      )}
    </>
  );
}
