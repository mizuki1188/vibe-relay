import { type ReactNode, useEffect, useId, useRef, useState } from "react";

import { cx } from "./ui";

export interface MenuItem {
  key: string;
  label: ReactNode;
  note?: string;
  disabled?: boolean;
  danger?: boolean;
  run: () => void;
}

/** Выпадающее меню: стрелки, Esc и щелчок мимо. trigger получает атрибуты кнопки. */
export function Menu({ items, trigger, align = "right" }: {
  items: MenuItem[];
  trigger: (props: { onClick: () => void; "aria-haspopup": "menu"; "aria-expanded": boolean; "aria-controls": string }) => ReactNode;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    box.current?.querySelector<HTMLElement>("[role=menuitem]:not(:disabled)")?.focus();
    const outside = (event: PointerEvent): void => {
      if (event.target instanceof Node && !box.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const close = (): void => {
    setOpen(false);
    box.current?.querySelector<HTMLElement>("[aria-haspopup]")?.focus();
  };
  return (
    <div
      ref={box}
      className="relative"
      onKeyDown={(event) => {
        if (!open) return;
        if (event.key === "Escape") {
          event.stopPropagation();
          close();
        } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          const rows = [...(box.current?.querySelectorAll<HTMLElement>("[role=menuitem]:not(:disabled)") ?? [])];
          const at = rows.indexOf(document.activeElement as HTMLElement);
          rows[(at + (event.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length]?.focus();
        }
      }}
    >
      {trigger({ onClick: () => setOpen(!open), "aria-haspopup": "menu", "aria-expanded": open, "aria-controls": id })}
      {open && (
        <div
          id={id}
          role="menu"
          className={cx("absolute z-30 mt-1 min-w-48 rounded-lg border border-line-strong bg-raised p-1 shadow-[0_12px_40px_rgb(0_0_0/0.5)]", align === "right" ? "right-0" : "left-0")}
        >
          {items.map((item) => (
            <button
              key={item.key}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              onClick={() => {
                close();
                item.run();
              }}
              className={cx("flex w-full items-center justify-between gap-6 rounded px-2.5 py-1.5 text-left whitespace-nowrap hover:bg-line focus-visible:bg-line focus-visible:outline-none disabled:cursor-default disabled:opacity-45 disabled:hover:bg-transparent", item.danger && "text-bad")}
            >
              <span>{item.label}</span>
              {item.note && <span className="text-xs text-ink-3">{item.note}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
