import { useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect } from "react";

import { AddProject } from "./components/AddProject";
import { CommandPalette } from "./components/CommandPalette";
import { Sidebar } from "./components/Sidebar";
import { Toaster } from "./components/Toaster";
import { Loading, Note } from "./components/ui";
import { useAppState, useShortcut } from "./lib/hooks";
import { startLive } from "./lib/live";
import { useRoute } from "./lib/router";
import { useStore } from "./lib/store";
import { Analytics } from "./screens/Analytics";
import { CommandCenter } from "./screens/CommandCenter";
import { Connect } from "./screens/Connect";
import { Settings } from "./screens/Settings";
import { Workspace } from "./screens/Workspace";

// Подсветка синтаксиса весит больше остального интерфейса, грузим её вместе с диффом.
const Review = lazy(async () => ({ default: (await import("./screens/Review")).Review }));

function Screen() {
  const route = useRoute();
  switch (route.name) {
    case "project":
      return <Workspace key={route.id} id={route.id} />;
    case "review":
      return (
        <Suspense fallback={<Loading what="the diff viewer" />}>
          <Review key={route.id} id={route.id} tree={route.tree} />
        </Suspense>
      );
    case "analytics":
      return <Analytics />;
    case "settings":
      return <Settings tab={route.tab} />;
    default:
      return <CommandCenter />;
  }
}

export function App() {
  const client = useQueryClient();
  const link = useStore((state) => state.link);
  const problem = useStore((state) => state.problem);
  const state = useAppState();
  const setPalette = useStore((store) => store.setPalette);
  useEffect(() => startLive(client), [client]);
  useShortcut("k", useCallback(() => setPalette(!useStore.getState().palette), [setPalette]));

  if (!state.data) return <Connect />;
  return (
    <div className="flex h-full">
      <Sidebar state={state.data} />
      <main className="flex min-w-0 flex-1 flex-col">
        {link !== "online" && (
          <div className="px-5 pt-3">
            <Note tone="warn">{problem ?? "Connecting to the relay service."} Reconnecting. What you see may be out of date.</Note>
          </div>
        )}
        {state.data.errors.map((text) => (
          <div key={text} className="px-5 pt-3">
            <Note tone="bad">{text}</Note>
          </div>
        ))}
        <Screen />
      </main>
      <CommandPalette state={state.data} />
      <AddProject />
      <Toaster />
    </div>
  );
}
