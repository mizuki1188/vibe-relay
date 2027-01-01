import { X } from "lucide-react";
import { type ButtonHTMLAttributes, type InputHTMLAttributes, type KeyboardEvent, type ReactNode, type RefObject, useEffect, useId, useRef, useState } from "react";

import { agentColor, agentTitle } from "../lib/agents";

export type Tone = "neutral" | "accent" | "good" | "warn" | "bad";

export const cx = (...parts: (string | false | null | undefined)[]): string => parts.filter(Boolean).join(" ");

export const isSaveKey = (event: KeyboardEvent): boolean => (event.ctrlKey || event.metaKey) && event.code === "KeyS";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  look?: "primary" | "normal" | "quiet" | "danger";
  icon?: ReactNode;
}

const LOOK = {
  primary: "bg-accent text-white hover:bg-accent-strong border-transparent",
  normal: "border-line-strong bg-raised hover:bg-line",
  quiet: "border-transparent text-ink-2 hover:bg-hover hover:text-ink",
  danger: "border-bad/35 bg-bad-soft text-bad hover:bg-bad/20",
};

export function Button({ look = "normal", icon, className, children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      className={cx(
        "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-md border px-3 font-medium whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-40",
        LOOK[look],
        className,
      )}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}

/** Кнопка из одной иконки: подпись обязательна. */
export function IconButton({ label, className, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cx(
        "inline-flex size-7 shrink-0 items-center justify-center rounded-md text-ink-2 transition-colors hover:bg-hover hover:text-ink disabled:pointer-events-none disabled:opacity-40",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

const TONE: Record<Tone, string> = {
  neutral: "bg-hover text-ink-2",
  accent: "bg-accent-soft text-accent-ink",
  good: "bg-good-soft text-good",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
};

export function Badge({ tone = "neutral", icon, children, title }: { tone?: Tone; icon?: ReactNode; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex h-5 shrink-0 items-center gap-1 rounded px-1.5 text-xs font-medium whitespace-nowrap", TONE[tone])}>
      {icon}
      {children}
    </span>
  );
}

export function AgentDot({ name, live }: { name: string; live?: boolean }) {
  return <span aria-hidden className={cx("inline-block size-2 shrink-0 rounded-[3px]", live && "live-dot")} style={{ background: agentColor(name) }} />;
}

export function AgentName({ name, live }: { name: string; live?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <AgentDot name={name} live={live ?? false} />
      {agentTitle(name)}
    </span>
  );
}

export function Panel({ title, aside, children, className }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cx("rounded-lg border border-line bg-panel", className)}>
      {title && (
        <header className="flex min-h-11 items-center justify-between gap-3 border-b border-line px-4 py-1.5">
          <h2 className="text-base font-semibold">{title}</h2>
          {aside}
        </header>
      )}
      {children}
    </section>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-3 p-6">
      <div>
        <p className="text-base font-semibold">{title}</p>
        {children && <div className="mt-1 max-w-[62ch] text-ink-2">{children}</div>}
      </div>
      {action}
    </div>
  );
}

export function Note({ tone, children, action }: { tone: "warn" | "bad" | "accent"; children: ReactNode; action?: ReactNode }) {
  const look = { warn: "border-warn/30 bg-warn-soft", bad: "border-bad/30 bg-bad-soft", accent: "border-accent/40 bg-accent-soft" };
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={cx("flex items-center justify-between gap-4 rounded-md border px-3 py-2", look[tone])}>
      <div className="min-w-0 break-words">{children}</div>
      {action}
    </div>
  );
}

interface DialogProps {
  title: string;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: string;
  initialFocus?: RefObject<HTMLElement | null>;
}

/** Родной <dialog>: фокус внутри и Esc обеспечивает браузер. */
export function Dialog({ title, open, onClose, children, footer, width = "30rem", initialFocus }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
      initialFocus?.current?.focus();
    } else if (!open && dialog.open) dialog.close();
  }, [open, initialFocus]);
  return (
    <dialog
      ref={ref}
      aria-labelledby={heading}
      onClose={onClose}
      onMouseDown={(event) => {
        if (event.target === ref.current) onClose();
      }}
      className="rounded-xl border border-line-strong bg-panel p-0 text-ink shadow-[0_24px_80px_rgb(0_0_0/0.6)]"
      style={{ width: `min(${width}, calc(100vw - 2rem))` }}
    >
      {open && (
        <div className="flex max-h-[84vh] flex-col">
          <header className="flex items-center justify-between border-b border-line py-2 pr-2 pl-4">
            <h2 id={heading} className="text-base font-semibold">
              {title}
            </h2>
            <IconButton label="Close" onClick={onClose}>
              <X size={16} />
            </IconButton>
          </header>
          <div className="min-h-0 overflow-y-auto p-4">{children}</div>
          {footer && <footer className="flex justify-end gap-2 border-t border-line px-4 py-3">{footer}</footer>}
        </div>
      )}
    </dialog>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      {children(id)}
      {hint && <p className="mt-1 max-w-[70ch] text-xs text-ink-3">{hint}</p>}
    </div>
  );
}

/** Число можно стереть и набрать заново: пока поле пустое, настройка не меняется. */
export function NumberInput({ value, onChange, min = 0, ...rest }: Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "min"> & { value: number; onChange: (value: number) => void; min?: number }) {
  const [text, setText] = useState<string | null>(null);
  return (
    <input
      type="number"
      min={min}
      value={text ?? value}
      onBlur={() => setText(null)}
      onChange={(event) => {
        setText(event.target.value);
        const next = Number(event.target.value);
        if (event.target.value.trim() && Number.isFinite(next) && next >= min) onChange(next);
      }}
      {...rest}
    />
  );
}

export function Check({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label: ReactNode; disabled?: boolean }) {
  return (
    <label className={cx("flex items-start gap-2", disabled && "opacity-50")}>
      <input type="checkbox" className="mt-[3px] size-3.5 accent-accent" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

export function Segmented<Value extends string | number>({ label, value, options, onChange }: {
  label: string;
  value: Value;
  options: { value: Value; label: string }[];
  onChange: (value: Value) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex h-8 rounded-md border border-line-strong p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={cx("rounded px-2.5 transition-colors", option.value === value ? "bg-raised text-ink" : "text-ink-3 hover:text-ink")}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return (
    <p role="status" className="p-6 text-ink-3">
      Loading {what}
    </p>
  );
}

export function PageHeader({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-5 py-2">
      <div className="min-w-0">
        <h1 className="truncate text-lg font-semibold">{title}</h1>
        {sub && <div className="truncate text-xs text-ink-3">{sub}</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </header>
  );
}
