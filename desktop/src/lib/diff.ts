/** Разбор unified diff от git в файлы, куски и строки. */

export interface DiffLine {
  kind: "add" | "del" | "same";
  text: string;
  old: number | null;
  new: number | null;
  noNewline?: boolean;
}

export interface Hunk {
  header: string;
  lines: DiffLine[];
}

export interface FileDiff {
  path: string;
  oldPath: string | null;
  status: "added" | "deleted" | "renamed" | "modified";
  binary: boolean;
  hunks: Hunk[];
}

/** git берёт в кавычки пути с кириллицей и спецсимволами, байты пишет восьмерично. */
export function unquote(path: string): string {
  if (!path.startsWith('"')) return path;
  const bytes: number[] = [];
  const plain: Record<string, number> = { n: 10, t: 9, r: 13, '"': 34, "\\": 92, a: 7, b: 8, f: 12, v: 11 };
  const body = path.slice(1, path.lastIndexOf('"'));
  for (let i = 0; i < body.length; i++) {
    if (body[i] !== "\\") {
      bytes.push(...new TextEncoder().encode(body[i]));
      continue;
    }
    const octal = /^[0-7]{3}/.exec(body.slice(i + 1));
    if (octal) {
      bytes.push(parseInt(octal[0], 8));
      i += 3;
    } else {
      bytes.push(plain[body[i + 1] ?? ""] ?? 63);
      i += 1;
    }
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}

const sidePath = (text: string): string | null => {
  const path = unquote(text.replace(/\t$/, ""));
  return path === "/dev/null" ? null : path.replace(/^[ab]\//, "");
};

export function parseDiff(text: string): FileDiff[] {
  const files: FileDiff[] = [];
  let file: FileDiff | null = null;
  let hunk: Hunk | null = null;
  let [oldLine, newLine, oldLeft, newLeft] = [0, 0, 0, 0];
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  for (const line of lines) {
    if (file && hunk && (oldLeft > 0 || newLeft > 0)) {
      const sign = line[0];
      const body = line.slice(1).replace(/\r$/, "");
      if (sign === "+") {
        hunk.lines.push({ kind: "add", text: body, old: null, new: newLine++ });
        newLeft -= 1;
        continue;
      }
      if (sign === "-") {
        hunk.lines.push({ kind: "del", text: body, old: oldLine++, new: null });
        oldLeft -= 1;
        continue;
      }
      if (sign === " " || sign === undefined) {
        hunk.lines.push({ kind: "same", text: body, old: oldLine++, new: newLine++ });
        oldLeft -= 1;
        newLeft -= 1;
        continue;
      }
    }
    if (line.startsWith("\\")) {
      const last = hunk?.lines.at(-1);
      if (last) last.noNewline = true;
    } else if (line.startsWith("diff --git ")) {
      // Путь уточнят строки ---/+++ и rename; у двоичных и пустых файлов есть только эта.
      const rest = line.slice("diff --git ".length);
      const half = rest.startsWith('"') ? rest.slice(0, rest.indexOf('" ') + 1) : rest.slice(0, (rest.length - 1) / 2);
      file = { path: sidePath(half) ?? rest, oldPath: null, status: "modified", binary: false, hunks: [] };
      files.push(file);
      hunk = null;
    } else if (!file) {
      continue;
    } else if (line.startsWith("new file")) file.status = "added";
    else if (line.startsWith("deleted file")) file.status = "deleted";
    else if (line.startsWith("rename from ")) {
      file.status = "renamed";
      file.oldPath = unquote(line.slice(12));
    } else if (line.startsWith("rename to ")) file.path = unquote(line.slice(10));
    else if (line.startsWith("Binary files ") || line.startsWith("GIT binary patch")) file.binary = true;
    else if (!hunk && line.startsWith("+++ ")) file.path = sidePath(line.slice(4)) ?? file.path;
    else if (!hunk && line.startsWith("--- ")) file.path = sidePath(line.slice(4)) ?? file.path;
    else {
      const range = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(line);
      if (range) {
        [oldLine, newLine] = [Number(range[1]), Number(range[3])];
        [oldLeft, newLeft] = [Number(range[2] ?? 1), Number(range[4] ?? 1)];
        hunk = { header: line, lines: [] };
        file.hunks.push(hunk);
      }
    }
  }
  return files;
}

export interface Pair {
  left: DiffLine | null;
  right: DiffLine | null;
}

/** Для вида «рядом»: удалённые строки встают напротив добавленных. */
export function pairLines(lines: DiffLine[]): Pair[] {
  const pairs: Pair[] = [];
  let [removed, added]: [DiffLine[], DiffLine[]] = [[], []];
  const flush = (): void => {
    for (let i = 0; i < Math.max(removed.length, added.length); i++) pairs.push({ left: removed[i] ?? null, right: added[i] ?? null });
    [removed, added] = [[], []];
  };
  for (const line of lines) {
    if (line.kind === "del") {
      if (added.length) flush();
      removed.push(line);
    } else if (line.kind === "add") added.push(line);
    else {
      flush();
      pairs.push({ left: line, right: line });
    }
  }
  flush();
  return pairs;
}
