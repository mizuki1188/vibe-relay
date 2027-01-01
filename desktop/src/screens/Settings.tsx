import { ArrowDown, ArrowUp, X } from "lucide-react";
import { useState } from "react";

import { AgentSettings, fromLines } from "../components/AgentSettings";
import { current, SaveBar, useDraft } from "../components/SaveBar";
import { AgentName, Button, Check, cx, Field, IconButton, Loading, Note, NumberInput, PageHeader } from "../components/ui";
import { agentTitle } from "../lib/agents";
import { api, message } from "../lib/api";
import { dateTime } from "../lib/format";
import { useAction, useAgents, useAppState, useConfig } from "../lib/hooks";
import { href, SETTINGS_TABS, type SettingsTab } from "../lib/router";
import { type AgentList, type ConfigView, TAGS } from "../lib/types";

const TITLES: Record<SettingsTab, string> = { agents: "Agents", routing: "Routing", limits: "Limits", general: "General" };

const TAG_TEXT: Record<string, string> = {
  arch: "Design and hard decisions",
  code: "Implementation",
  test: "Tests",
  ui: "Interface work",
  review: "Reviews",
  default: "Tasks without a tag, and tags with no order of their own",
};

function Order({ tag, order, agents, onChange }: { tag: string; order: string[]; agents: string[]; onChange: (order: string[]) => void }) {
  const rest = agents.filter((name) => !order.includes(name));
  const swap = (a: number, b: number): void => {
    const next = [...order];
    [next[a], next[b]] = [next[b] ?? "", next[a] ?? ""];
    onChange(next);
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ol className="flex flex-wrap gap-2" aria-label={`Order for ${tag}`}>
        {order.map((name, index) => (
          <li key={name} className="flex h-8 items-center gap-1 rounded-md border border-line-strong bg-raised pr-1 pl-2.5">
            <span className="mr-1 text-ink-3">{index + 1}</span>
            <AgentName name={name} />
            <IconButton label={`Move ${agentTitle(name)} earlier for ${tag}`} className="ml-1 size-6" disabled={index === 0} onClick={() => swap(index, index - 1)}>
              <ArrowUp size={13} />
            </IconButton>
            <IconButton label={`Move ${agentTitle(name)} later for ${tag}`} className="size-6" disabled={index === order.length - 1} onClick={() => swap(index, index + 1)}>
              <ArrowDown size={13} />
            </IconButton>
            <IconButton label={`Remove ${agentTitle(name)} from ${tag}`} className="size-6" disabled={order.length === 1} onClick={() => onChange(order.filter((item) => item !== name))}>
              <X size={13} />
            </IconButton>
          </li>
        ))}
      </ol>
      {rest.length > 0 && (
        <select aria-label={`Add an agent for ${tag}`} className="field w-auto!" value="" onChange={(event) => onChange([...order, event.target.value])}>
          <option value="" disabled>
            Add agent
          </option>
          {rest.map((name) => (
            <option key={name} value={name}>
              {agentTitle(name)}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}

function Routing({ view, list }: { view: ConfigView; list: AgentList }) {
  const form = useDraft(view);
  const enabled = list.agents.filter((agent) => agent.state === "enabled").map((agent) => agent.name);
  const routing = { ...view.defaults.routing, ...view.user.routing, ...form.draft.routing };
  const manual = current(view, form.draft, "manual_tags");
  return (
    <div>
      <p className="max-w-[70ch] text-ink-2">A task goes to the first agent in the row. If that agent is on cooldown, not installed or already failed the task, the next one takes over.</p>
      <ul className="mt-4 rounded-lg border border-line bg-panel">
        {[...TAGS, "default"].map((tag) => {
          const byHand = manual.includes(tag);
          const order = (routing[tag] ?? routing.default ?? []).filter((name) => enabled.includes(name));
          return (
            <li key={tag} className="grid gap-x-6 gap-y-2 border-b border-line px-4 py-3 last:border-b-0 lg:grid-cols-[14rem_1fr]">
              <div>
                <p className="font-medium">{tag === "default" ? "Everything else" : `[${tag}]`}</p>
                <p className="text-xs text-ink-3">{TAG_TEXT[tag]}</p>
              </div>
              <div className="flex flex-col gap-2">
                {tag !== "default" && (
                  <Check
                    checked={byHand}
                    label="I do these by hand in an IDE, such as Antigravity"
                    onChange={(on) => form.change({ manual_tags: on ? [...manual, tag] : manual.filter((name) => name !== tag) })}
                  />
                )}
                {!byHand && <Order tag={tag} order={order.length ? order : enabled} agents={enabled} onChange={(next) => form.change({ routing: { ...view.user.routing, ...form.draft.routing, [tag]: next } })} />}
              </div>
            </li>
          );
        })}
      </ul>
      <SaveBar form={form} />
    </div>
  );
}

function Limits({ view }: { view: ConfigView }) {
  const form = useDraft(view);
  const [sample, setSample] = useState("You've hit your session limit, resets in 2h 15m");
  const patterns = current(view, form.draft, "limit_patterns");
  const strict = current(view, form.draft, "limit_patterns_strict");
  const [texts, setTexts] = useState({ patterns: patterns.join("\n"), strict: strict.join("\n") });
  const test = useAction(() =>
    api.post<{ limit: boolean; line: string | null; until: number | null }>("/api/config/test-limit", { text: sample, limit_patterns: patterns, limit_patterns_strict: strict }));
  const edit = (name: "patterns" | "strict", text: string): void => {
    setTexts({ ...texts, [name]: text });
    form.change({ [name === "patterns" ? "limit_patterns" : "limit_patterns_strict"]: fromLines(text) });
  };
  return (
    <div className="flex max-w-3xl flex-col gap-5">
      <Field label="Default cooldown, minutes" hint="Used when the CLI does not say when the limit ends.">
        {(id) => <NumberInput id={id} min={1} className="field w-40!" value={current(view, form.draft, "cooldown_min")} onChange={(cooldown_min) => form.change({ cooldown_min })} />}
      </Field>
      <Field label="Limit patterns, when the CLI ends with an error" hint="Regular expressions, one per line. Case does not matter.">
        {(id) => <textarea id={id} rows={7} spellCheck={false} className="field code" value={texts.patterns} onChange={(event) => edit("patterns", event.target.value)} />}
      </Field>
      <Field label="Limit patterns, when the CLI ends normally" hint="Some CLIs report success after a limit. These are checked only if the task is still open, and they should be exact: an agent may just be writing about limits.">
        {(id) => <textarea id={id} rows={5} spellCheck={false} className="field code" value={texts.strict} onChange={(event) => edit("strict", event.target.value)} />}
      </Field>
      <form
        className="rounded-lg border border-line bg-panel p-4"
        onSubmit={(event) => {
          event.preventDefault();
          test.mutate();
        }}
      >
        <Field label="Try a line from a log" hint="Checked against the patterns above, saved or not, as if the CLI had failed.">
          {(id) => (
            <div className="flex gap-2">
              <input id={id} className="field code" value={sample} onChange={(event) => setSample(event.target.value)} />
              <Button type="submit" disabled={!sample.trim() || test.isPending}>
                Test
              </Button>
            </div>
          )}
        </Field>
        {test.data && (
          <p role="status" className={cx("mt-2", test.data.limit ? "text-good" : "text-warn")}>
            {test.data.limit ? `Recognized as a limit. ${test.data.until ? `Cooldown until ${dateTime(test.data.until)}.` : "No time in the text, so the default cooldown applies."}` : "Not recognized as a limit."}
          </p>
        )}
      </form>
      <SaveBar form={form}>
        <Button
          look="quiet"
          onClick={() => {
            const { limit_patterns, limit_patterns_strict, cooldown_min } = view.defaults;
            setTexts({ patterns: limit_patterns.join("\n"), strict: limit_patterns_strict.join("\n") });
            form.change({ limit_patterns, limit_patterns_strict, cooldown_min });
          }}
        >
          Use the built-in patterns
        </Button>
      </SaveBar>
    </div>
  );
}

function General({ view }: { view: ConfigView }) {
  const form = useDraft(view);
  const qa = { ...view.defaults.qa, ...view.user.qa, ...form.draft.qa };
  const number = (label: string, hint: string, value: number, change: (value: number) => void, min = 1) => (
    <Field label={label} hint={hint}>
      {(id) => <NumberInput id={id} min={min} className="field w-40!" value={value} onChange={change} />}
    </Field>
  );
  return (
    <div className="flex max-w-3xl flex-col gap-5">
      <section className="flex flex-col gap-4 rounded-lg border border-line bg-panel p-4">
        <h2 className="text-base font-semibold">QA gate</h2>
        <Check checked={qa.enabled} onChange={(enabled) => form.change({ qa: { ...qa, enabled } })} label="Run the project's own checks after every task and reopen the task if they fail" />
        <div className="grid gap-4 md:grid-cols-2">
          {number("Time for one check, seconds", "A check that takes longer counts as failed.", qa.timeout_sec, (timeout_sec) => form.change({ qa: { ...qa, timeout_sec } }))}
          {number("Attempts to fix failing checks", "After this many in a row the run stops and asks for you.", qa.max_fix_attempts, (max_fix_attempts) => form.change({ qa: { ...qa, max_fix_attempts } }))}
        </div>
      </section>
      <section className="flex flex-col gap-4 rounded-lg border border-line bg-panel p-4">
        <h2 className="text-base font-semibold">Runs</h2>
        <div className="grid gap-4 md:grid-cols-2">
          {number("Attempts per task", "How many times in a row an agent may fail to close a task.", current(view, form.draft, "max_attempts"), (max_attempts) => form.change({ max_attempts }))}
          {number("Longest run of one agent, minutes", "0 means no limit.", current(view, form.draft, "agent_timeout_min"), (agent_timeout_min) => form.change({ agent_timeout_min }), 0)}
        </div>
        <Field label="Language in the terminal" hint="For the vibe command. Each project's own files and prompts keep the language they were created in.">
          {(id) => (
            <select id={id} className="field w-60!" value={current(view, form.draft, "language")} onChange={(event) => form.change({ language: event.target.value === "ru" ? "ru" : "en" })}>
              <option value="en">English</option>
              <option value="ru">Русский</option>
            </select>
          )}
        </Field>
      </section>
      <p className="text-xs text-ink-3">
        All settings live in <code className="code text-ink-2 select-text">{view.path}</code> and are shared with the vibe command.
      </p>
      <SaveBar form={form} />
    </div>
  );
}

function Body({ tab }: { tab: SettingsTab }) {
  const config = useConfig();
  const agents = useAgents();
  const error = config.error ?? agents.error;
  if (config.data?.error) return <Note tone="bad">{config.data.error} Fix the file by hand, and this page opens again.</Note>;
  if (error) return <Note tone="bad">{message(error)}</Note>;
  if (!config.data || !agents.data) return <Loading what="settings" />;
  switch (tab) {
    case "agents":
      return <AgentSettings list={agents.data} view={config.data} />;
    case "routing":
      return <Routing list={agents.data} view={config.data} />;
    case "limits":
      return <Limits view={config.data} />;
    case "general":
      return <General view={config.data} />;
  }
}

export function Settings({ tab }: { tab: SettingsTab }) {
  const { data: state } = useAppState();
  return (
    <>
      <PageHeader title="Settings" />
      <div className="grid min-h-0 flex-1 grid-cols-[11rem_minmax(0,1fr)]">
        <nav aria-label="Settings" className="flex flex-col gap-0.5 border-r border-line p-2.5">
          {SETTINGS_TABS.map((name) => (
            <a key={name} href={href.settings(name)} aria-current={name === tab ? "page" : undefined} className={cx("rounded-md px-2.5 py-1.5", name === tab ? "bg-raised" : "text-ink-2 hover:bg-hover hover:text-ink")}>
              {TITLES[name]}
            </a>
          ))}
        </nav>
        <div className="min-h-0 overflow-y-auto p-5">
          <div className="max-w-5xl"><Body key={tab} tab={tab} /></div>
        </div>
      </div>
      {state && <p className="border-t border-line px-5 py-2 text-xs text-ink-3">vibe-relay {state.version}</p>}
    </>
  );
}
