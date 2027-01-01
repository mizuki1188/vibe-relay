import { create } from "zustand";

import type { FeedMessage } from "./types";

export type Link = "connecting" | "online" | "offline";

export interface Toast {
  id: number;
  tone: "good" | "warn" | "bad";
  text: string;
}

interface Store {
  link: Link;
  problem: string | null;
  /** События, пришедшие после подключения. История до него приходит запросом. */
  feed: Record<string, FeedMessage[]>;
  toasts: Toast[];
  palette: boolean;
  adding: boolean;
  setLink: (link: Link, problem?: string | null) => void;
  push: (message: FeedMessage) => void;
  clearFeed: () => void;
  toast: (tone: Toast["tone"], text: string) => void;
  dismiss: (id: number) => void;
  setPalette: (open: boolean) => void;
  setAdding: (open: boolean) => void;
}

const FEED_LIMIT = 2000;
let lastToast = 0;

export const useStore = create<Store>((set) => ({
  link: "connecting",
  problem: null,
  feed: {},
  toasts: [],
  palette: false,
  adding: false,
  setLink: (link, problem = null) => set({ link, problem }),
  push: (message) =>
    set((state) => {
      const project = message.project ?? "";
      const old = state.feed[project] ?? [];
      const next = old.length >= FEED_LIMIT ? old.slice(-FEED_LIMIT + 1) : old;
      return { feed: { ...state.feed, [project]: [...next, message] } };
    }),
  clearFeed: () => set({ feed: {} }),
  toast: (tone, text) =>
    set((state) => ({ toasts: [...state.toasts.filter((item) => item.text !== text).slice(-3), { id: ++lastToast, tone, text }] })),
  dismiss: (id) => set((state) => ({ toasts: state.toasts.filter((item) => item.id !== id) })),
  setPalette: (palette) => set({ palette }),
  setAdding: (adding) => set({ adding }),
}));

export const toast = (tone: Toast["tone"], text: string): void => useStore.getState().toast(tone, text);
