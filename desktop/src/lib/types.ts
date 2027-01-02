/** Ответы локального демона. Поля повторяют vibe_relay/server.py и sessions.py. */

export type Tag = "arch" | "code" | "test" | "ui" | "review";
export const TAGS: Tag[] = ["arch", "code", "test", "ui", "review"];

export type RunPhase = "idle" | "running" | "pausing" | "paused" | "waiting" | "stopping";

export interface ActiveAgent {
  agent: string;
  task: string;
  task_id: string;
  branch: string;
  since: number;
  stage: "agent" | "qa";
}

export interface Outcome {
  status: "done" | "limit" | "blocked" | "unavailable" | "failed" | "stopped" | "waiting" | "error";
  completed: number;
  reason: string;
  task: string | null;
  task_id: string | null;
  waits: Record<string, number | null>;
  manual?: string[];
  waiting?: string[];
  merged?: number;
  ready?: number;
  failed?: number;
  antigravity_prompt?: string;
  at: number;
}

export interface RunState {
  state: RunPhase;
  parallel: boolean;
  active: ActiveAgent[];
  outcome: Outcome | null;
  jobs: Record<string, { kind: string; since: number }>;
}

export interface Project {
  id: string;
  path: string;
  name: string;
  exists: boolean;
  initialized: boolean;
  is_repo: boolean;
  run: RunState;
  open: number;
  closed: number;
  by_tag: Partial<Record<string, number>>;
  next_task: string | null;
  worktrees: Partial<Record<WorktreeStatus, number>>;
  handoff: string[];
  error: string | null;
}

export interface QaCheck {
  name: string;
  command: string;
}

export interface QaPlan {
  enabled: boolean;
  source: string;
  checks: QaCheck[];
}

export interface Task {
  id: string;
  title: string;
  tag: string | null;
  done: boolean;
  details: string[];
  after: string[];
  waiting_for: string[];
  line_no: number;
  qa: { status: "failed"; checks: string | null; text: string | null; agent: string | null } | null;
  worktree: { id: string; status: WorktreeStatus; branch: string } | null;
}

export interface ProjectDetails extends Project {
  qa: QaPlan | null;
  branch: string | null;
  tasks: Task[];
}

export interface Cooldown {
  until: number;
  until_local: string;
  reason: string;
}

export interface AgentConfig {
  command: string[] | string;
  output?: string;
  adapter?: string;
  enabled?: boolean;
  prices?: Partial<Record<"input" | "output" | "cache_read" | "cache_write", number>>;
  idle_timeout_min?: number;
  env?: Record<string, string>;
}

export interface Agent {
  name: string;
  title: string;
  state: "enabled" | "disabled" | "available";
  adapter: string;
  config: AgentConfig;
  executable: string | null;
  install: string;
  cooldown: Cooldown | null;
}

export interface AgentList {
  agents: Agent[];
  outputs: string[];
  codex_json: AgentConfig;
}

export interface UsageRow {
  attempts: number;
  closed: number;
  limits: number;
  qa_failed: number;
  errors: number;
  stopped: number;
  duration_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  total_tokens: number | null;
  cost_usd: number | null;
  estimated_cost: number;
  without_cost: number;
  qa_first: number;
  qa_first_passed: number;
  success_rate: number | null;
  first_pass_rate: number | null;
}

export interface DayRow {
  day: string;
  agent: string;
  total_tokens: number | null;
  cost_usd: number | null;
  closed: number;
  attempts: number;
}

export interface Stats {
  days: number;
  from: string;
  to: string;
  project: string | null;
  totals: UsageRow;
  by_project: (UsageRow & { project: string; last_at: number })[];
  by_agent: (UsageRow & { agent: string; last_at: number })[];
  by_day: DayRow[];
}

export interface Attempt {
  id: string;
  project: string;
  branch: string;
  task_label: string;
  tag: string;
  agent: string;
  model: string | null;
  status: "success" | "limit" | "qa_failed" | "error" | "stopped";
  started_at: number;
  duration_ms: number | null;
  total_tokens: number | null;
  cost_usd: number | null;
  qa_status: string;
  checks: { name: string; command: string; status: string; exit_code: number | null; duration_ms: number }[];
}

export interface State {
  version: string;
  started_at: number;
  projects: Project[];
  agents: Agent[];
  usage: Stats | null;
  errors: string[];
}

export type WorktreeStatus =
  | "running"
  | "ready"
  | "resolved"
  | "conflict"
  | "failed"
  | "stopped"
  | "blocked"
  | "merging"
  | "merged"
  | "rolled_back";

export interface DiffStat {
  path: string;
  old_path?: string | null;
  additions: number | null;
  deletions: number | null;
  binary?: boolean;
}

export interface QaResult {
  name: string;
  command: string;
  exit_code: number | null;
  duration_ms: number;
  timed_out: boolean;
  tail: string;
}

export interface QaReport {
  status: "passed" | "failed" | "skipped";
  source: string;
  results: QaResult[];
}

export interface Worktree {
  id: string;
  branch: string;
  path: string;
  base_branch: string;
  task: { title: string; label: string; tag: string | null };
  status: WorktreeStatus;
  agent: string;
  error: string;
  qa: QaReport | null;
  new_tasks: string[];
  /** Files that look like secrets, so they are in no commit. clash: the project folder has another version. */
  left_out: { path: string; clash: boolean }[];
  merge: { commit?: string; at?: number; strategy?: string } | null;
  created_at: number;
  updated_at: number;
  files: DiffStat[];
  additions: number;
  deletions: number;
  job: { kind: string; since: number } | null;
  running: boolean;
}

export interface Diff {
  diff: string;
  files: DiffStat[];
  truncated: boolean;
}

/** Итог слияния, отката или доработки. Пустой объект: работа ещё идёт, итог придёт событием job. */
export interface JobResult {
  ok?: boolean;
  result?: string;
  detail?: string;
  error?: string;
}

export interface ConfigView {
  path: string;
  user: Partial<RelayConfig>;
  effective: RelayConfig | null;
  defaults: RelayConfig;
  error: string | null;
  version: string;
}

export interface RelayConfig {
  language: "ru" | "en";
  cooldown_min: number;
  max_attempts: number;
  agent_timeout_min: number;
  qa: { enabled: boolean; timeout_sec: number; max_fix_attempts: number };
  agents: Record<string, AgentConfig>;
  routing: Record<string, string[]>;
  manual_tags: string[];
  limit_patterns: string[];
  limit_patterns_strict: string[];
}

export interface ProjectFile {
  name: string;
  exists: boolean;
  text: string;
  version: string;
}

export interface AgentEventData {
  kind: "agent";
  type: "text" | "tool_use" | "tool_error" | "retry" | "rate_limit" | "result" | "qa_status";
  agent: string;
  text: string;
  data: Record<string, unknown>;
  ts: number;
  task: string;
  task_id: string;
  branch: string;
}

export interface NoticeData {
  kind: "notice";
  code: string;
  text: string;
  level: "info" | "dim" | "good" | "warn" | "bad" | "title" | "blank";
  params: Record<string, string>;
  ts: number;
  task: string;
  task_id: string;
  branch: string;
}

interface Envelope<Kind extends string, Data> {
  seq: number;
  kind: Kind;
  project: string | null;
  ts: number;
  data: Data;
}

export type StreamMessage =
  | Envelope<"hello", { version: string; cooldowns: Record<string, Cooldown> }>
  | Envelope<"agent", AgentEventData>
  | Envelope<"notice", NoticeData>
  | Envelope<"run", RunState>
  | Envelope<"files", { names: string[] }>
  | Envelope<"worktrees", Record<string, never>>
  | Envelope<"job", JobResult & { kind: string; worktree: string }>
  | Envelope<"projects", unknown>
  | Envelope<"cooldowns", Record<string, Cooldown>>
  | Envelope<"config", unknown>;

/** То, что остаётся в ленте проекта. */
export type FeedMessage = Extract<StreamMessage, { kind: "agent" | "notice" | "run" | "job" }>;
