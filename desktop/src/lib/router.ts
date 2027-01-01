import { useSyncExternalStore } from "react";

export type SettingsTab = "agents" | "routing" | "limits" | "general";
export const SETTINGS_TABS: SettingsTab[] = ["agents", "routing", "limits", "general"];

export type Route =
  | { name: "home" }
  | { name: "project"; id: string }
  | { name: "review"; id: string; tree: string | null }
  | { name: "analytics" }
  | { name: "settings"; tab: SettingsTab };

export function parseRoute(hash: string): Route {
  const [first, second, third, fourth] = hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  if (first === "project" && second) {
    return third === "review" ? { name: "review", id: second, tree: fourth ?? null } : { name: "project", id: second };
  }
  if (first === "analytics") return { name: "analytics" };
  if (first === "settings") return { name: "settings", tab: SETTINGS_TABS.find((tab) => tab === second) ?? "agents" };
  return { name: "home" };
}

export const href = {
  home: "#/",
  analytics: "#/analytics",
  settings: (tab: SettingsTab) => `#/settings/${tab}`,
  project: (id: string) => `#/project/${encodeURIComponent(id)}`,
  review: (id: string, tree?: string) => `#/project/${encodeURIComponent(id)}/review${tree ? `/${encodeURIComponent(tree)}` : ""}`,
};

export function go(target: string): void {
  location.hash = target;
}

function subscribe(listener: () => void): () => void {
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
}

export function useRoute(): Route {
  return parseRoute(useSyncExternalStore(subscribe, () => location.hash));
}
