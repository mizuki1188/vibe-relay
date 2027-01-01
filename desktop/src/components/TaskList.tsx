import {
  type Announcements, closestCenter, DndContext, type DragEndEvent, KeyboardSensor, PointerSensor, type UniqueIdentifier, useSensor, useSensors,
} from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useQueryClient } from "@tanstack/react-query";
import { Ellipsis, GitBranch, GripVertical, Link2, Plus, ShieldX } from "lucide-react";
import { useRef, useState } from "react";

import { api, enc } from "../lib/api";
import { useAction } from "../lib/hooks";
import { keys } from "../lib/live";
import { go, href } from "../lib/router";
import { type ProjectDetails, TAGS, type Task } from "../lib/types";
import { Menu } from "./Menu";
import { Badge, Button, Check, cx, Dialog, Empty, Field, IconButton } from "./ui";

const TAG_HINT: Record<string, string> = {
  arch: "Design and hard decisions",
  code: "Implementation",
  test: "Tests",
  ui: "Done by hand in an IDE",
  review: "Done by hand in an IDE",
};

/** Переносит задачу на место другой, не трогая остальные. */
export function moved(ids: string[], from: string, to: string): string[] {
  const [start, end] = [ids.indexOf(from), ids.indexOf(to)];
  if (start < 0 || end < 0) return ids;
  const next = ids.filter((id) => id !== from);
  next.splice(end, 0, from);
  return next;
}

function useTasks(project: string) {
  const client = useQueryClient();
  const base = `/api/projects/${enc(project)}/tasks`;
  const put = (tasks: Task[]): void => {
    client.setQueryData<ProjectDetails>(keys.project(project), (old) => old && { ...old, tasks });
  };
  const refresh = (): void => void client.invalidateQueries({ queryKey: keys.project(project) });
  const save = { done: ({ tasks }: { tasks: Task[] }) => put(tasks) };
  return {
    put,
    refresh,
    add: useAction((body: { title: string; tag: string | null }) => api.post<{ tasks: Task[] }>(base, body), save),
    change: useAction(({ id, ...body }: { id: string; title?: string; tag?: string; done?: boolean; details?: string; after?: string[] }) =>
      api.patch<{ tasks: Task[] }>(`${base}/${enc(id)}`, body), save),
    remove: useAction((id: string) => api.delete<{ tasks: Task[] }>(`${base}/${enc(id)}`), save),
    order: useAction((order: string[]) => api.post<{ tasks: Task[] }>(`${base}/order`, { order }), save),
  };
}

export function TagSelect({ value, onChange, label, id, className }: { value: string | null; onChange: (tag: string) => void; label?: string; id?: string; className?: string }) {
  return (
    <select id={id} aria-label={label} value={value ?? ""} title={value ? TAG_HINT[value] : "Goes to the first agent in your default order"} onChange={(event) => onChange(event.target.value)} className={className}>
      <option value="">any</option>
      {TAGS.map((tag) => (
        <option key={tag} value={tag}>
          {tag}
        </option>
      ))}
    </select>
  );
}

interface RowProps {
  task: Task;
  project: string;
  working: string | null;
  canRun: boolean;
  onEdit: () => void;
  onRun: () => void;
  actions: ReturnType<typeof useTasks>;
}

function Row({ task, project, working, canRun, onEdit, onRun, actions }: RowProps) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: task.id });
  return (
    <li
      ref={setNodeRef}
      data-testid="task"
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={cx("group/task relative flex items-start gap-2 border-b border-line py-2 pr-2 pl-1", isDragging && "z-10 rounded-md bg-raised shadow-[0_8px_30px_rgb(0_0_0/0.5)]", working && "bg-accent-soft")}
    >
      <button
        type="button"
        ref={setActivatorNodeRef}
        {...attributes}
        {...listeners}
        aria-label={`Move “${task.title}”`}
        className="mt-0.5 cursor-grab touch-none rounded text-ink-3 opacity-40 transition-opacity group-hover/task:opacity-100 focus-visible:opacity-100"
      >
        <GripVertical size={15} />
      </button>
      <input
        type="checkbox"
        aria-label={task.done ? `Reopen “${task.title}”` : `Close “${task.title}”`}
        className="mt-[3px] size-3.5 accent-accent"
        checked={task.done}
        onChange={(event) => actions.change.mutate({ id: task.id, done: event.target.checked })}
      />
      <div className="min-w-0 flex-1">
        <button type="button" onClick={onEdit} className={cx("w-full text-left break-words hover:underline", task.done && "text-ink-3 line-through decoration-ink-3/50")}>
          {task.title}
        </button>
        {(working ?? (task.qa || task.waiting_for.length > 0 || task.worktree)) && (
          <div className="mt-1 flex flex-wrap gap-1.5">
            {working && <Badge tone="accent">{working}</Badge>}
            {task.qa && (
              <Badge tone="bad" icon={<ShieldX size={12} aria-hidden />} title={task.qa.text ?? undefined}>
                Checks failed{task.qa.checks ? `: ${task.qa.checks}` : ""}
              </Badge>
            )}
            {task.waiting_for.length > 0 && (
              <Badge icon={<Link2 size={12} aria-hidden />} title={task.waiting_for.join("\n")}>
                Waits for {task.waiting_for.length === 1 ? "another task" : `${task.waiting_for.length} tasks`}
              </Badge>
            )}
            {task.worktree && (
              <a href={href.review(project, task.worktree.id)} className="rounded">
                <Badge tone={task.worktree.status === "ready" || task.worktree.status === "resolved" ? "good" : "neutral"} icon={<GitBranch size={12} aria-hidden />}>
                  {task.worktree.status === "ready" || task.worktree.status === "resolved" ? "Ready to review" : task.worktree.branch}
                </Badge>
              </a>
            )}
          </div>
        )}
      </div>
      <TagSelect
        label={`Tag of “${task.title}”`}
        value={task.tag}
        onChange={(tag) => actions.change.mutate({ id: task.id, tag })}
        className="h-6 rounded border border-transparent bg-transparent px-1 text-xs text-ink-2 hover:border-line-strong"
      />
      <Menu
        trigger={(props) => (
          <IconButton label={`Actions for “${task.title}”`} className="size-6" {...props}>
            <Ellipsis size={15} />
          </IconButton>
        )}
        items={[
          { key: "edit", label: "Edit", run: onEdit },
          { key: "run", label: "Run only this task", disabled: !canRun || task.done, run: onRun },
          { key: "delete", label: "Delete", danger: true, run: () => actions.remove.mutate(task.id) },
        ]}
      />
    </li>
  );
}

type After = "none" | "prev" | "all" | "pick";

function TaskDialog({ task, tasks, onClose, actions }: { task: Task; tasks: Task[]; onClose: () => void; actions: ReturnType<typeof useTasks> }) {
  const [title, setTitle] = useState(task.title);
  const [tag, setTag] = useState(task.tag ?? "");
  const [details, setDetails] = useState(task.details.join("\n"));
  const [after, setAfter] = useState<After>(task.after.includes("prev") ? "prev" : task.after.includes("all") ? "all" : task.after.length ? "pick" : "none");
  const [picked, setPicked] = useState(task.after.filter((name) => name !== "prev" && name !== "all"));
  const others = tasks.filter((item) => item.id !== task.id);
  const names = after === "none" ? [] : after === "pick" ? picked : [after];
  return (
    <Dialog
      open
      title="Edit task"
      onClose={onClose}
      width="34rem"
      footer={
        <>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="primary" type="submit" form="edit-task" disabled={!title.trim() || actions.change.isPending}>
            Save changes
          </Button>
        </>
      }
    >
      <form
        id="edit-task"
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          actions.change.mutate({ id: task.id, title, tag, details, after: names }, { onSuccess: onClose });
        }}
      >
        <Field label="Task">{(id) => <input id={id} className="field" value={title} onChange={(event) => setTitle(event.target.value)} />}</Field>
        <Field label="Tag" hint="The tag decides which agent gets the task. Change the order in Settings, Routing.">
          {(id) => <TagSelect id={id} value={tag} onChange={setTag} className="field" />}
        </Field>
        <Field label="Details" hint="Written under the task in TASKS.md. The agent gets them with the task.">
          {(id) => <textarea id={id} rows={5} className="field" value={details} onChange={(event) => setDetails(event.target.value)} />}
        </Field>
        <Field label="Start after" hint="Only matters for parallel runs. In a normal run tasks go from top to bottom.">
          {(id) => (
            <select id={id} className="field" value={after} onChange={(event) => setAfter(event.target.value as After)}>
              <option value="none">Nothing, it is independent</option>
              <option value="prev">The task above it</option>
              <option value="all">All tasks above it</option>
              <option value="pick">Chosen tasks</option>
            </select>
          )}
        </Field>
        {after === "pick" && (
          <div className="flex max-h-44 flex-col gap-1.5 overflow-y-auto rounded-md border border-line p-3">
            {others.map((item) => (
              <Check
                key={item.id}
                label={item.title}
                checked={picked.includes(item.id)}
                onChange={(on) => setPicked(on ? [...picked, item.id] : picked.filter((name) => name !== item.id))}
              />
            ))}
            {!others.length && <p className="text-ink-3">There are no other tasks.</p>}
          </div>
        )}
      </form>
    </Dialog>
  );
}

export function TaskList({ project }: { project: ProjectDetails }) {
  const actions = useTasks(project.id);
  const [title, setTitle] = useState("");
  const [tag, setTag] = useState("code");
  const [editing, setEditing] = useState<string | null>(null);
  const [showClosed, setShowClosed] = useState(true);
  const input = useRef<HTMLInputElement>(null);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const run = useAction((id: string) => api.post("/api/run", { project_id: project.id, task_id: id }));
  const { tasks } = project;
  const closed = tasks.filter((task) => task.done).length;
  const visible = showClosed ? tasks : tasks.filter((task) => !task.done);
  const edited = tasks.find((task) => task.id === editing);
  const working = new Map(project.run.active.map((item) => [item.task_id, item.stage === "qa" ? "Running checks" : `${item.agent} is working`]));
  // Для программ чтения с экрана: название и место вместо внутренних номеров.
  const name = (id: UniqueIdentifier): string => `“${tasks.find((task) => task.id === id)?.title ?? ""}”`;
  const place = (id: UniqueIdentifier): string => `position ${visible.findIndex((task) => task.id === id) + 1} of ${visible.length}`;
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${name(active.id)}, ${place(active.id)}.`,
    onDragOver: ({ active, over }) => over ? `${name(active.id)} moved to ${place(over.id)}.` : undefined,
    onDragEnd: ({ active, over }) => over ? `${name(active.id)} dropped at ${place(over.id)}.` : undefined,
    onDragCancel: ({ active }) => `${name(active.id)} went back to ${place(active.id)}.`,
  };
  const drop = ({ active, over }: DragEndEvent): void => {
    if (!over || active.id === over.id) return;
    const order = moved(tasks.map((task) => task.id), String(active.id), String(over.id));
    const byId = new Map(tasks.map((task) => [task.id, task]));
    actions.put(order.flatMap((id) => byId.get(id) ?? []));
    actions.order.mutate(order, { onError: actions.refresh });
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <form
        className="flex items-center gap-2 border-b border-line p-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (!title.trim()) return;
          actions.add.mutate({ title, tag: tag || null }, { onSuccess: () => setTitle("") });
          input.current?.focus();
        }}
      >
        <input ref={input} aria-label="New task" placeholder="Add a task" className="field min-w-0 flex-1" value={title} onChange={(event) => setTitle(event.target.value)} />
        <TagSelect label="Tag of the new task" value={tag} onChange={setTag} className="field w-auto!" />
        <Button type="submit" icon={<Plus size={14} />} disabled={!title.trim() || actions.add.isPending}>
          Add
        </Button>
      </form>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {visible.length ? (
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={drop} accessibility={{ announcements }}>
            <SortableContext items={visible.map((task) => task.id)} strategy={verticalListSortingStrategy}>
              <ul aria-label="Tasks" className="pr-1 pl-2">
                {visible.map((task) => (
                  <Row
                    key={task.id}
                    task={task}
                    project={project.id}
                    working={working.get(task.id) ?? null}
                    canRun={project.run.state === "idle"}
                    onEdit={() => setEditing(task.id)}
                    onRun={() => run.mutate(task.id)}
                    actions={actions}
                  />
                ))}
              </ul>
            </SortableContext>
          </DndContext>
        ) : (
          <Empty title={closed ? "All tasks are closed" : "No tasks yet"}>Add the next task above. One task should be one clear result that the checks can confirm.</Empty>
        )}
      </div>
      {closed > 0 && (
        <div className="border-t border-line px-3 py-1.5">
          <Button look="quiet" className="h-7 px-2" onClick={() => setShowClosed(!showClosed)}>
            {showClosed ? "Hide" : "Show"} {closed} closed
          </Button>
          <Button look="quiet" className="h-7 px-2" onClick={() => go(href.review(project.id))}>
            Review branches
          </Button>
        </div>
      )}
      {edited && <TaskDialog key={edited.id} task={edited} tasks={tasks} actions={actions} onClose={() => setEditing(null)} />}
    </div>
  );
}
