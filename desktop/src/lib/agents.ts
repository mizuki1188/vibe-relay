/** Порядок слоёв на графиках и цвет каждого агента. Закреплены, чтобы фильтр ничего не перекрашивал. */
export const AGENT_ORDER = ["claude", "codex", "opencode", "aider", "antigravity"];

const TITLES: Record<string, string> = {
  claude: "Claude Code",
  codex: "Codex",
  aider: "Aider",
  opencode: "OpenCode",
  antigravity: "Antigravity CLI",
};

export function agentColor(name: string): string {
  return AGENT_ORDER.includes(name) ? `var(--agent-${name})` : "var(--agent-other)";
}

export function agentTitle(name: string): string {
  return TITLES[name] ?? name;
}

export function byAgentOrder(a: string, b: string): number {
  const rank = (name: string): number => (AGENT_ORDER.includes(name) ? AGENT_ORDER.indexOf(name) : AGENT_ORDER.length);
  return rank(a) - rank(b) || a.localeCompare(b);
}
