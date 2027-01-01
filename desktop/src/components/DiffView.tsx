import { ChevronRight } from "lucide-react";
import { Fragment, useMemo, useState } from "react";

import { type DiffLine, type FileDiff, type Hunk, pairLines, parseDiff } from "../lib/diff";
import { highlightLines, languageOf, type Token } from "../lib/highlight";
import type { Diff } from "../lib/types";
import { Badge, cx, Empty, Note } from "./ui";

export type DiffMode = "unified" | "split";

const BIG = 800;
const ROW = { add: "bg-good/10", del: "bg-bad/10", same: "" };
const SIGN = { add: "+", del: "-", same: " " };

export const fileAnchor = (path: string): string => `file-${encodeURIComponent(path)}`;

/** Цвета считаются отдельно для старой и новой стороны куска. */
function colorize(hunk: Hunk, language: string | null): Map<DiffLine, Token[]> {
  const colors = new Map<DiffLine, Token[]>();
  for (const side of ["del", "add"] as const) {
    const lines = hunk.lines.filter((line) => line.kind === side || line.kind === "same");
    highlightLines(lines.map((line) => line.text), language).forEach((tokens, index) => {
      const line = lines[index];
      if (line) colors.set(line, tokens);
    });
  }
  return colors;
}

function Code({ line, tokens }: { line: DiffLine; tokens: Token[] | undefined }) {
  return (
    <>
      <span aria-hidden className="inline-block w-4 text-ink-3 select-none">
        {SIGN[line.kind]}
      </span>
      {(tokens ?? [{ text: line.text, className: "" }]).map((token, index) => (
        <span key={index} className={token.className || undefined}>
          {token.text}
        </span>
      ))}
      {line.noNewline && <span className="ml-2 text-ink-3 select-none">no newline at the end</span>}
    </>
  );
}

const NUMBER = "w-12 border-r border-line px-2 text-right align-top text-ink-3 select-none";
const CODE = "px-2 align-top break-words whitespace-pre-wrap [overflow-wrap:anywhere]";

function Lines({ hunk, mode, language }: { hunk: Hunk; mode: DiffMode; language: string | null }) {
  const colors = useMemo(() => colorize(hunk, language), [hunk, language]);
  if (mode === "unified") {
    return hunk.lines.map((line, index) => (
      <tr key={index} className={ROW[line.kind]}>
        <td className={NUMBER}>{line.old}</td>
        <td className={NUMBER}>{line.new}</td>
        <td className={CODE}>
          <Code line={line} tokens={colors.get(line)} />
        </td>
      </tr>
    ));
  }
  return pairLines(hunk.lines).map(({ left, right }, index) => (
    <tr key={index}>
      {[left, right].map((line, side) => (
        <Fragment key={side}>
          <td className={cx(NUMBER, line && ROW[line.kind], side === 1 && "border-l")}>{line && (side ? line.new : line.old)}</td>
          <td className={cx(CODE, line ? ROW[line.kind] : "bg-hover")}>{line && <Code line={line} tokens={colors.get(line)} />}</td>
        </Fragment>
      ))}
    </tr>
  ));
}

const STATUS = { added: "new file", deleted: "deleted", renamed: "renamed", modified: null };

function File({ file, mode }: { file: FileDiff; mode: DiffMode }) {
  const size = file.hunks.reduce((sum, hunk) => sum + hunk.lines.length, 0);
  const [open, setOpen] = useState(size <= BIG);
  const language = languageOf(file.path);
  const changed = (kind: DiffLine["kind"]): number => file.hunks.reduce((sum, hunk) => sum + hunk.lines.filter((line) => line.kind === kind).length, 0);
  return (
    <section id={fileAnchor(file.path)} aria-label={file.path} className="scroll-mt-3 overflow-hidden rounded-lg border border-line bg-panel">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 bg-raised px-3 py-2 text-left">
        <ChevronRight size={14} aria-hidden className={cx("shrink-0 text-ink-3 transition-transform", open && "rotate-90")} />
        <span className="code min-w-0 flex-1 truncate">{file.oldPath ? `${file.oldPath} to ${file.path}` : file.path}</span>
        {STATUS[file.status] && <Badge>{STATUS[file.status]}</Badge>}
        {!file.binary && (
          <span className="text-xs">
            <span className="text-good">+{changed("add")}</span> <span className="text-bad">-{changed("del")}</span>
          </span>
        )}
      </button>
      {open &&
        (file.binary ? (
          <p className="p-3 text-ink-3">Binary file, no preview.</p>
        ) : file.hunks.length ? (
          <table className={cx("code w-full border-t border-line", mode === "split" && "table-fixed")}>
            {mode === "split" && (
              <colgroup>
                <col className="w-12" />
                <col />
                <col className="w-12" />
                <col />
              </colgroup>
            )}
            <tbody>
              {file.hunks.map((hunk) => (
                <Fragment key={hunk.header}>
                  <tr>
                    <td colSpan={mode === "split" ? 4 : 3} className="bg-accent-soft px-3 py-0.5 text-ink-2">
                      {hunk.header}
                    </td>
                  </tr>
                  <Lines hunk={hunk} mode={mode} language={language} />
                </Fragment>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="p-3 text-ink-3">No text changes.</p>
        ))}
    </section>
  );
}

export function DiffView({ diff, mode, working }: { diff: Diff; mode: DiffMode; working?: boolean }) {
  const files = useMemo(() => parseDiff(diff.diff), [diff.diff]);
  if (!files.length) {
    return working ? (
      <Empty title="No code changes yet">Changes show up here while the agent works.</Empty>
    ) : (
      <Empty title="No changes in the code">This branch only changed the relay files, which are merged separately.</Empty>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      {diff.truncated && <Note tone="warn">The diff is too large to show in full. Open the branch folder in your editor to see the rest.</Note>}
      {files.map((file) => (
        <File key={file.path} file={file} mode={mode} />
      ))}
    </div>
  );
}
