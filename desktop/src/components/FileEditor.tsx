import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, ApiError, enc, message } from "../lib/api";
import { useFile } from "../lib/hooks";
import { keys } from "../lib/live";
import { toast } from "../lib/store";
import type { ProjectFile } from "../lib/types";
import { Button, isSaveKey, Loading, Note } from "./ui";

export const RELAY_FILES = ["TASKS.md", "AGENTS.md", "HANDOFF.md"] as const;

/** Правка одного из трёх файлов эстафеты. Чужую правку на диске молча не затирает. */
export function FileEditor({ project, name }: { project: string; name: string }) {
  const client = useQueryClient();
  const file = useFile(project, name);
  const [draft, setDraft] = useState<{ text: string; version: string } | null>(null);
  const [saving, setSaving] = useState(false);
  if (!file.data) return file.error ? <div className="p-4"><Note tone="bad">{message(file.error)}</Note></div> : <Loading what={name} />;
  const disk = file.data;
  const conflict = draft !== null && draft.version !== disk.version;
  const dirty = draft !== null && draft.text !== disk.text;
  const save = async (): Promise<void> => {
    if (!draft) return;
    setSaving(true);
    try {
      const saved = await api.put<ProjectFile>(`/api/projects/${enc(project)}/files/${name}`, { text: draft.text, version: draft.version });
      client.setQueryData(keys.file(project, name), saved);
      setDraft(null);
      toast("good", `${name} saved.`);
    } catch (error) {
      if (error instanceof ApiError && error.code === "file_changed") await file.refetch();
      else toast("bad", message(error));
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3">
      {conflict && dirty && (
        <Note
          tone="warn"
          action={
            <div className="flex gap-2">
              <Button onClick={() => setDraft(null)}>Load from disk</Button>
              <Button onClick={() => setDraft({ ...draft, version: disk.version })}>Keep mine</Button>
            </div>
          }
        >
          {name} changed on disk while you were editing.
        </Note>
      )}
      <textarea
        aria-label={name}
        spellCheck={false}
        className="field code min-h-0 flex-1 resize-none"
        value={dirty ? draft.text : disk.text}
        onChange={(event) => setDraft({ text: event.target.value, version: draft?.version ?? disk.version })}
        onKeyDown={(event) => {
          if (isSaveKey(event)) {
            event.preventDefault();
            if (dirty && !conflict) void save();
          }
        }}
      />
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs text-ink-3">{dirty ? "Unsaved changes" : disk.exists ? "Saved" : "This file does not exist yet. Saving creates it."}</span>
        <div className="flex gap-2">
          <Button look="quiet" disabled={!dirty} onClick={() => setDraft(null)}>
            Discard changes
          </Button>
          <Button look="primary" disabled={!dirty || conflict || saving} onClick={() => void save()}>
            Save file
          </Button>
        </div>
      </div>
    </div>
  );
}
