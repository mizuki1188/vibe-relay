import { FolderOpen } from "lucide-react";
import { useRef, useState } from "react";

import { api } from "../lib/api";
import { inApp } from "../lib/connection";
import { useAction } from "../lib/hooks";
import { keys } from "../lib/live";
import { pickFolder } from "../lib/open";
import { go, href } from "../lib/router";
import { useStore } from "../lib/store";
import type { ProjectDetails } from "../lib/types";
import { Button, Check, Dialog, Field } from "./ui";

export function LanguageSelect({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  return (
    <select id={id} className="field" value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="en">English</option>
      <option value="ru">Русский</option>
    </select>
  );
}

export function AddProject() {
  const open = useStore((state) => state.adding);
  const setOpen = useStore((state) => state.setAdding);
  const [path, setPath] = useState("");
  const [init, setInit] = useState(true);
  const [language, setLanguage] = useState("en");
  const input = useRef<HTMLInputElement>(null);
  const add = useAction(
    (_, client) =>
      api.post<ProjectDetails>("/api/projects", { path: path.trim(), init, language }).then((project) => {
        client.setQueryData(keys.project(project.id), project);
        return client.invalidateQueries({ queryKey: keys.state }).then(() => project);
      }),
    {
      success: "Project added.",
      done: (project) => {
        setOpen(false);
        setPath("");
        go(href.project(project.id));
      },
    },
  );
  const browse = useAction(async () => {
    const folder = await pickFolder();
    if (folder) setPath(folder);
  });
  return (
    <Dialog
      title="Add project"
      open={open}
      onClose={() => setOpen(false)}
      initialFocus={input}
      footer={
        <>
          <Button look="quiet" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button look="primary" type="submit" form="add-project" disabled={!path.trim() || add.isPending}>
            Add project
          </Button>
        </>
      }
    >
      <form
        id="add-project"
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        <Field label="Folder" hint="The full path to any project folder on this computer. A git repository is needed for parallel branches.">
          {(id) => (
            <div className="flex gap-2">
              <input id={id} ref={input} className="field code" value={path} spellCheck={false} placeholder="/home/you/code/shop or C:\code\shop" onChange={(event) => setPath(event.target.value)} />
              {inApp && (
                <Button icon={<FolderOpen size={14} />} onClick={() => browse.mutate()}>
                  Browse
                </Button>
              )}
            </div>
          )}
        </Field>
        <Check checked={init} onChange={setInit} label="Create AGENTS.md, CLAUDE.md, TASKS.md and HANDOFF.md if they are missing. Existing files are left as they are." />
        {init && (
          <Field label="Language of these files">{(id) => <LanguageSelect id={id} value={language} onChange={setLanguage} />}</Field>
        )}
      </form>
    </Dialog>
  );
}
