/** Тексты таблицы, списка и вопросов. Каждое утверждение здесь проверяется по коду продукта. */

export const COMPARISON: { what: string; alone: string; relay: string }[] = [
  {
    what: "You reach a usage limit",
    alone: "The session stops, and you come back later to restart it.",
    relay: "The same task goes to your next agent. If all of them are resting, the run waits and continues by itself.",
  },
  {
    what: "An agent says a task is done",
    alone: "You run the tests yourself, or write hooks for that CLI.",
    relay: "Your test, lint and build commands run after every task. If one fails, the task is reopened and the agent gets the log.",
  },
  {
    what: "Several tasks at once",
    alone: "A terminal and a git worktree for each, set up and merged by hand.",
    relay: "Choose how many. Each task gets its own branch, and conflicts are resolved and tested before you confirm the merge.",
  },
  {
    what: "Agents from different vendors",
    alone: "Each one starts from its own context.",
    relay: "They share one task list, one rules file and one handoff journal, kept as plain Markdown in your project.",
  },
  {
    what: "Knowing what it costs",
    alone: "Each CLI reports its own usage.",
    relay: "Tokens and cost by project, agent and day, stored in a database on your computer.",
  },
  {
    what: "Access to models",
    alone: "Your own plan or API key.",
    relay: "The same plans and keys. vibe-relay does not include model access.",
  },
];

export const INCLUDED = [
  "A desktop app for Windows, macOS and Linux, and the vibe command for your terminal",
  "Claude Code, Codex, Antigravity CLI, Aider and OpenCode, plus any CLI you add",
  "QA gate, parallel branches, diff review and analytics",
  "No account, no server of ours, no telemetry sent out",
  "Installers built by GitHub Actions from the public code, with SHA-256 checksums",
];

export const FAQ: { question: string; answer: string }[] = [
  {
    question: "Does it get around my usage limits?",
    answer:
      "No. It reads the limit message, leaves that agent alone until the time the CLI names, and gives the task to another tool you already have. Each CLI keeps the one account you signed in with.",
  },
  {
    question: "Do I still pay for the agents?",
    answer: "Yes. vibe-relay starts the CLIs installed on your computer, with your own plans or API keys. It needs at least one of them, and a relay needs two.",
  },
  {
    question: "Where does my code go?",
    answer:
      "Nowhere new. The app runs on your computer and has no server of its own. The CLIs talk to their providers as they always do. vibe-relay itself sends nothing out.",
  },
  {
    question: "What if my project has no tests?",
    answer:
      "The app tells you that the gate has nothing to run, and tasks close on the agent's word. Add one command to AGENTS.md, even a linter or a build, and the gate starts working.",
  },
  {
    question: "A CLI changed its limit message. Now what?",
    answer:
      "Open Settings, Limits, paste the message and fix the pattern until the test recognizes it. The patterns are plain regular expressions in your config, so nothing has to be rebuilt. A pull request with the new pattern helps everyone else.",
  },
  {
    question: "Why does my system warn me about the installer?",
    answer:
      "The installers are not signed with a paid certificate, so Windows SmartScreen and macOS Gatekeeper ask you to confirm. Each release lists SHA-256 checksums, the build log is public, and you can build the same app yourself from the source.",
  },
  {
    question: "What do I need to start?",
    answer: "Git and one of the supported CLIs, installed and signed in. For the relay itself you need two. The desktop app brings everything else with it.",
  },
];
