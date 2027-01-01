import { CircleAlert, CircleCheck, TriangleAlert, X } from "lucide-react";
import { useEffect } from "react";

import { type Toast, useStore } from "../lib/store";
import { cx, IconButton } from "./ui";

const LOOK = {
  good: [CircleCheck, "text-good"],
  warn: [TriangleAlert, "text-warn"],
  bad: [CircleAlert, "text-bad"],
} as const;

function Item({ toast }: { toast: Toast }) {
  const dismiss = useStore((state) => state.dismiss);
  useEffect(() => {
    const timer = setTimeout(() => dismiss(toast.id), toast.tone === "good" ? 5000 : 12000);
    return () => clearTimeout(timer);
  }, [dismiss, toast]);
  const [Icon, color] = LOOK[toast.tone];
  return (
    <li className="flex items-start gap-2.5 rounded-lg border border-line-strong bg-raised py-2 pr-1.5 pl-3 shadow-[0_12px_40px_rgb(0_0_0/0.5)]">
      <Icon size={16} className={cx("mt-1.5 shrink-0", color)} aria-hidden />
      <p className="min-w-0 flex-1 py-1 break-words">{toast.text}</p>
      <IconButton label="Dismiss" onClick={() => dismiss(toast.id)}>
        <X size={14} />
      </IconButton>
    </li>
  );
}

export function Toaster() {
  const toasts = useStore((state) => state.toasts);
  return (
    <ul aria-live="polite" aria-label="Notifications" className="fixed right-4 bottom-4 z-50 flex w-96 max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((toast) => (
        <Item key={toast.id} toast={toast} />
      ))}
    </ul>
  );
}
