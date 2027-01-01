import type { ElementContent, Root } from "hast";
import { common, createLowlight } from "lowlight";

const lowlight = createLowlight(common);

const BY_EXTENSION: Record<string, string> = {
  py: "python", pyi: "python", ts: "typescript", tsx: "typescript", mts: "typescript", cts: "typescript", js: "javascript",
  jsx: "javascript", mjs: "javascript", cjs: "javascript", rs: "rust", go: "go", java: "java", kt: "kotlin", kts: "kotlin",
  swift: "swift", c: "c", h: "c", cpp: "cpp", cc: "cpp", hpp: "cpp", cs: "csharp", rb: "ruby", php: "php", lua: "lua", r: "r",
  sh: "bash", bash: "bash", zsh: "bash", css: "css", scss: "scss", less: "less", html: "xml", xml: "xml", svg: "xml", vue: "xml",
  json: "json", yml: "yaml", yaml: "yaml", toml: "ini", ini: "ini", cfg: "ini", md: "markdown", sql: "sql", graphql: "graphql",
  gql: "graphql", diff: "diff", patch: "diff", pl: "perl", m: "objectivec",
};

export function languageOf(path: string): string | null {
  const name = path.split("/").pop()?.toLowerCase() ?? "";
  if (name === "makefile") return "makefile";
  return BY_EXTENSION[name.slice(name.lastIndexOf(".") + 1)] ?? null;
}

export interface Token {
  text: string;
  className: string;
}

/** Строки с цветами. Кусок разбирается целиком, чтобы многострочные комментарии не терялись. */
export function highlightLines(lines: string[], language: string | null): Token[][] {
  const plain = (): Token[][] => lines.map((text) => [{ text, className: "" }]);
  const source = lines.join("\n");
  if (!language || source.length > 200_000) return plain();
  let tree: Root;
  try {
    tree = lowlight.highlight(language, source);
  } catch {
    return plain();
  }
  const result: Token[][] = [[]];
  const walk = (nodes: (ElementContent | Root["children"][number])[], className: string): void => {
    for (const node of nodes) {
      if (node.type === "text") {
        node.value.split("\n").forEach((text, index) => {
          if (index) result.push([]);
          if (text) result.at(-1)?.push({ text, className });
        });
      } else if (node.type === "element") {
        const own = node.properties.className;
        walk(node.children, Array.isArray(own) ? own.join(" ") : className);
      }
    }
  };
  walk(tree.children, "");
  return result.length === lines.length ? result : plain();
}
