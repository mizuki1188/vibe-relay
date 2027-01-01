import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { api, ApiError, message } from "../lib/api";
import { keys } from "../lib/live";
import { toast } from "../lib/store";
import type { ConfigView, RelayConfig } from "../lib/types";
import { Button, Note } from "./ui";

type Patch = Partial<RelayConfig>;

/** Значение настройки: из файла пользователя, а если его там нет, то по умолчанию. */
export function current<Key extends keyof RelayConfig>(view: ConfigView, draft: Patch, key: Key): RelayConfig[Key] {
  return draft[key] ?? view.user[key] ?? view.defaults[key];
}

/** Черновик настроек. В файл уходят только изменённые поля, остальное в нём не трогается. */
export function useDraft(view: ConfigView) {
  const client = useQueryClient();
  const [draft, setDraft] = useState<Patch>({});
  const [version, setVersion] = useState(view.version);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const dirty = Object.keys(draft).length > 0;
  const moved = dirty && version !== view.version;
  const save = async (extra: Patch = {}): Promise<boolean> => {
    setSaving(true);
    setError(null);
    try {
      const saved = await api.put<ConfigView>("/api/config", { config: { ...view.user, ...draft, ...extra }, version: view.version });
      client.setQueryData(keys.config, saved);
      setDraft({});
      toast("good", "Settings saved.");
      return true;
    } catch (failure) {
      if (failure instanceof ApiError && failure.code === "file_changed") await client.invalidateQueries({ queryKey: keys.config });
      setError(message(failure));
      return false;
    } finally {
      setSaving(false);
    }
  };
  return {
    draft,
    dirty,
    moved,
    error,
    saving,
    save,
    change: (part: Patch) => {
      if (!dirty) setVersion(view.version);
      setDraft({ ...draft, ...part });
    },
    discard: () => {
      setDraft({});
      setError(null);
    },
  };
}

export function SaveBar({ form, children }: { form: ReturnType<typeof useDraft>; children?: ReactNode }) {
  return (
    <div className="mt-6 flex flex-col gap-3">
      {form.moved && <Note tone="warn">The settings file also changed on disk. Saving keeps both changes, and your fields here win.</Note>}
      {form.error && <Note tone="bad">{form.error}</Note>}
      <div className="flex items-center gap-2">
        <Button look="primary" disabled={!form.dirty || form.saving} onClick={() => void form.save()}>
          Save settings
        </Button>
        <Button look="quiet" disabled={!form.dirty} onClick={form.discard}>
          Discard changes
        </Button>
        {children}
      </div>
    </div>
  );
}
