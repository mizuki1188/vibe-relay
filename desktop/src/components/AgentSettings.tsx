import { ChevronRight, Plus } from "lucide-react";
import { useState } from "react";

import { api, enc } from "../lib/api";
import { useAction } from "../lib/hooks";
import { keys } from "../lib/live";
import type { Agent, AgentConfig, AgentList, ConfigView } from "../lib/types";
import { useDraft } from "./SaveBar";
import { AgentDot, Badge, Button, cx, Dialog, Field, Note } from "./ui";

/** Аргумент на строку: так пробелы и кавычки внутри аргументов не теряются. */
export const toLines = (command: AgentConfig["command"] | undefined): string => (Array.isArray(command) ? command.join("\n") : (command ?? ""));
export const fromLines = (text: string): string[] => text.split("\n").map((line) => line.trim()).filter(Boolean);

const PRICES = [
  ["input", "Input"],
  ["output", "Output"],
  ["cache_read", "Cache read"],
  ["cache_write", "Cache write"],
] as const;

function Editor({ agent, list, view }: { agent: Agent; list: AgentList; view: ConfigView }) {
  const form = useDraft(view);
  const [command, setCommand] = useState(toLines(agent.config.command));
  const [output, setOutput] = useState(agent.config.output ?? "text");
  const [idle, setIdle] = useState(String(agent.config.idle_timeout_min ?? 0));
  const [prices, setPrices] = useState<Record<string, string>>(() =>
    Object.fromEntries(PRICES.map(([key]) => [key, agent.config.prices?.[key] === undefined ? "" : String(agent.config.prices[key])])));
  const save = (): void => {
    const set = PRICES.filter(([key]) => prices[key]?.trim()).map(([key]) => [key, Number(prices[key])] as const);
    const own = view.user.agents ?? {};
    const config: AgentConfig = { ...(own[agent.name] ?? {}), command: fromLines(command), output, idle_timeout_min: Number(idle) || 0 };
    if (set.length) config.prices = Object.fromEntries(set);
    else delete config.prices;
    void form.save({ agents: { ...own, [agent.name]: config } });
  };
  const json = agent.name === "codex" && output !== list.codex_json.output;
  return (
    <div className="flex flex-col gap-4 px-4 pt-1 pb-4 pl-10">
      <Field label="Command" hint="One argument per line. The prompt goes to standard input. Use {prompt} or {prompt_file} as a separate line if the CLI wants it as an argument.">
        {(id) => <textarea id={id} spellCheck={false} rows={Math.min(14, command.split("\n").length + 1)} className="field code" value={command} onChange={(event) => setCommand(event.target.value)} />}
      </Field>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Output format" hint="How vibe-relay reads what this CLI prints.">
          {(id) => (
            <select id={id} className="field" value={output} onChange={(event) => setOutput(event.target.value)}>
              {list.outputs.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field label="Stop when silent for, minutes" hint="0 means never. Useful for a CLI that hangs when it reaches a limit.">
          {(id) => <input id={id} type="number" min={0} className="field" value={idle} onChange={(event) => setIdle(event.target.value)} />}
        </Field>
      </div>
      {json && (
        <Note
          tone="accent"
          action={
            <Button
              onClick={() => {
                setCommand(toLines(list.codex_json.command));
                setOutput(list.codex_json.output ?? "text");
              }}
            >
              Use JSON output
            </Button>
          }
        >
          Codex can print JSON events. They show each command it runs and exact token counts.
        </Note>
      )}
      <fieldset>
        <legend className="mb-1 font-medium">Price per million tokens, USD</legend>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {PRICES.map(([key, label]) => (
            <label key={key} className="text-xs text-ink-2">
              {label}
              <input type="number" min={0} step="any" placeholder="Not set" className="field mt-1" value={prices[key]} onChange={(event) => setPrices({ ...prices, [key]: event.target.value })} />
            </label>
          ))}
        </div>
        <p className="mt-1 text-xs text-ink-3">Only used to estimate cost when the CLI does not report it. Estimates are marked with ~.</p>
      </fieldset>
      {form.error && <Note tone="bad">{form.error}</Note>}
      <Button look="primary" className="self-start" disabled={!fromLines(command).length || form.saving} onClick={save}>
        Save agent
      </Button>
    </div>
  );
}

function Row({ agent, list, view }: { agent: Agent; list: AgentList; view: ConfigView }) {
  const [open, setOpen] = useState(false);
  const toggle = useAction((action: "enable" | "disable", client) =>
    api.post<AgentList>(`/api/agents/${enc(agent.name)}/${action}`).then((data) => {
      client.setQueryData(keys.agents, data);
      return client.invalidateQueries({ queryKey: keys.config });
    }));
  const on = agent.state === "enabled";
  return (
    <li className="border-b border-line last:border-b-0">
      <div className="flex items-center gap-3 px-4 py-3">
        <button type="button" aria-expanded={open} aria-label={`Settings of ${agent.title}`} disabled={!on} onClick={() => setOpen(!open)} className="rounded text-ink-3 hover:text-ink disabled:opacity-30">
          <ChevronRight size={15} className={cx("transition-transform", open && on && "rotate-90")} />
        </button>
        <AgentDot name={agent.name} />
        <div className="min-w-0 flex-1">
          <p className="font-medium">{agent.title}</p>
          {agent.executable ? (
            <p className="code truncate text-ink-3">{agent.executable}</p>
          ) : (
            <p className="text-xs text-ink-3">
              Not found on this computer.{" "}
              {agent.install && (
                <>
                  Install: <code className="code text-ink-2 select-text">{agent.install}</code>
                </>
              )}
            </p>
          )}
        </div>
        {on && !agent.executable && <Badge tone="warn">Skipped until installed</Badge>}
        <Button disabled={toggle.isPending} onClick={() => toggle.mutate(on ? "disable" : "enable")}>
          {on ? "Turn off" : "Turn on"}
        </Button>
      </div>
      {open && on && <Editor key={view.version} agent={agent} list={list} view={view} />}
    </li>
  );
}

function AddCustom({ view, onClose }: { view: ConfigView; onClose: () => void }) {
  const form = useDraft(view);
  const [name, setName] = useState("");
  const [command, setCommand] = useState("");
  const taken = Boolean(view.user.agents?.[name] ?? view.defaults.agents[name]);
  const valid = /^[a-z][a-z0-9_-]{0,30}$/.test(name) && !taken && fromLines(command).length > 0;
  return (
    <Dialog
      open
      title="Add another CLI"
      onClose={onClose}
      footer={
        <>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="primary" type="submit" form="add-agent" disabled={!valid || form.saving}>
            Add agent
          </Button>
        </>
      }
    >
      <form
        id="add-agent"
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          const routing = { ...view.defaults.routing, ...view.user.routing };
          const order = [...(routing.default ?? []), name];
          void form.save({
            agents: { ...view.user.agents, [name]: { command: fromLines(command), output: "text" } },
            routing: { ...view.user.routing, default: order },
          }).then((saved) => saved && onClose());
        }}
      >
        <Field label="Name" hint={taken ? "This name is already used." : "Small letters, digits, - and _."}>
          {(id) => <input id={id} className="field" value={name} spellCheck={false} onChange={(event) => setName(event.target.value)} />}
        </Field>
        <Field label="Command" hint="One argument per line. The prompt goes to standard input, or to {prompt} or {prompt_file} if you put one on its own line.">
          {(id) => <textarea id={id} rows={5} spellCheck={false} className="field code" placeholder={"my-agent\nrun\n--yes"} value={command} onChange={(event) => setCommand(event.target.value)} />}
        </Field>
        {form.error && <Note tone="bad">{form.error}</Note>}
        <p className="text-ink-2">It joins the end of the default order. Set the order for each tag in Routing.</p>
      </form>
    </Dialog>
  );
}

export function AgentSettings({ list, view }: { list: AgentList; view: ConfigView }) {
  const [adding, setAdding] = useState(false);
  return (
    <div className="flex flex-col items-start gap-4">
      <ul className="w-full rounded-lg border border-line bg-panel">
        {list.agents.map((agent) => (
          <Row key={agent.name} agent={agent} list={list} view={view} />
        ))}
      </ul>
      <Button icon={<Plus size={14} />} onClick={() => setAdding(true)}>
        Add another CLI
      </Button>
      {adding && <AddCustom view={view} onClose={() => setAdding(false)} />}
    </div>
  );
}
