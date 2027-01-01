import { type ReactNode, useEffect, useId, useRef, useState } from "react";

import { agentColor, agentTitle, byAgentOrder } from "../lib/agents";
import { dayLabel } from "../lib/format";
import type { DayRow } from "../lib/types";
import { cx } from "./ui";

export interface Series {
  key: string;
  label: string;
  color: string;
  values: number[];
}

/** Дни по горизонтали, по слою на каждого агента. Порядок слоёв и цвета не зависят от данных. */
export function seriesByAgent(rows: DayRow[], days: string[], field: "total_tokens" | "cost_usd"): Series[] {
  const agents = [...new Set(rows.map((row) => row.agent))].sort(byAgentOrder);
  return agents
    .map((agent) => ({
      key: agent,
      label: agentTitle(agent),
      color: agentColor(agent),
      values: days.map((day) => rows.reduce((sum, row) => (row.agent === agent && row.day === day ? sum + (row[field] ?? 0) : sum), 0)),
    }))
    .filter((series) => series.values.some((value) => value > 0));
}

/** Круглый верх шкалы и шаг делений. */
export function scale(max: number, ticks = 4): { top: number; step: number } {
  if (max <= 0) return { top: 1, step: 1 };
  const rough = max / ticks;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = ([1, 2, 2.5, 5, 10].find((factor) => factor * power >= rough) ?? 10) * power;
  return { top: Math.ceil(max / step - 1e-9) * step, step };
}

function useWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(entry.contentRect.width));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

export function Legend({ series }: { series: Pick<Series, "key" | "label" | "color">[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
      {series.map((item) => (
        <li key={item.key} className="flex items-center gap-1.5">
          <span aria-hidden className="size-2 rounded-[3px]" style={{ background: item.color }} />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

const GAP = 2;
const RADIUS = 4;

/** Подпись дня по центру столбца, а у правого края так, чтобы не обрезалась. */
const tickPlace = (x: number, width: number): { x: number; textAnchor: "middle" | "end" } =>
  x > width - 20 ? { x: width, textAnchor: "end" } : { x, textAnchor: "middle" };

/** Сегмент столбца. Скруглён только верхний: он и есть конец данных. */
function segment(x: number, y: number, width: number, height: number, top: boolean): string {
  const r = top ? Math.min(RADIUS, height, width / 2) : 0;
  return `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + height}Z`;
}

export function StackedColumns({ title, days, series, format, height = 200, axis = true }: {
  title: string;
  days: string[];
  series: Series[];
  format: (value: number) => string;
  height?: number;
  axis?: boolean;
}) {
  const [box, width] = useWidth();
  const [active, setActive] = useState<number | null>(null);
  const description = useId();
  const totals = days.map((_, day) => series.reduce((sum, item) => sum + (item.values[day] ?? 0), 0));
  const { top, step } = scale(Math.max(...totals, 0));
  const left = axis ? 48 : 0;
  const bottom = 20;
  const plot = height - bottom - 6;
  const band = Math.max(0, width - left) / days.length;
  const bar = Math.min(24, Math.max(2, band * 0.62));
  const y = (value: number): number => 6 + plot - (value / top) * plot;
  const every = Math.max(1, Math.ceil(52 / Math.max(band, 1)));
  const shown = active === null ? null : { day: days[active] ?? "", total: totals[active] ?? 0, at: left + band * (active + 0.5) };
  return (
    <div
      ref={box}
      className="relative"
      tabIndex={0}
      role="group"
      aria-label={`${title}. Use the arrow keys to read each day.`}
      aria-describedby={description}
      onPointerLeave={() => setActive(null)}
      onPointerMove={(event) => {
        const x = event.clientX - event.currentTarget.getBoundingClientRect().left - left;
        setActive(x < 0 || !band ? null : Math.min(days.length - 1, Math.floor(x / band)));
      }}
      onBlur={() => setActive(null)}
      onKeyDown={(event) => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        setActive((old) => (old === null ? days.length - 1 : Math.min(days.length - 1, Math.max(0, old + (event.key === "ArrowLeft" ? -1 : 1)))));
      }}
    >
      <svg width={width} height={height} aria-hidden className="block">
        {Array.from({ length: Math.round(top / step) + 1 }, (_, index) => index * step).map((tick) => (
          <g key={tick}>
            <line x1={left} x2={width} y1={y(tick)} y2={y(tick)} stroke="rgb(255 255 255 / 0.07)" />
            {axis && (
              <text x={left - 8} y={y(tick) + 4} textAnchor="end" fill="var(--color-ink-3)" fontSize={11}>
                {tick ? format(tick) : "0"}
              </text>
            )}
          </g>
        ))}
        {active !== null && <rect x={left + band * active} y={0} width={band} height={6 + plot} fill="rgb(255 255 255 / 0.04)" />}
        {width > 0 &&
          days.map((day, index) => {
            let base = 0;
            const parts = series.filter((item) => (item.values[index] ?? 0) > 0);
            const x = left + band * (index + 0.5) - bar / 2;
            return (
              <g key={day}>
                {parts.map((item, layer) => {
                  const value = item.values[index] ?? 0;
                  const from = y(base);
                  base += value;
                  const to = y(base);
                  const full = from - to - (layer ? GAP : 0);
                  return full > 0.4 ? <path key={item.key} d={segment(x, to, bar, full, layer === parts.length - 1)} fill={item.color} /> : null;
                })}
                {index % every === (days.length - 1) % every && (
                  <text {...tickPlace(left + band * (index + 0.5), width)} y={height - 4} fill="var(--color-ink-3)" fontSize={11}>
                    {dayLabel(day)}
                  </text>
                )}
              </g>
            );
          })}
      </svg>
      <p id={description} className="sr-only" aria-live="polite">
        {shown && `${dayLabel(shown.day)}: ${format(shown.total)}`}
      </p>
      {shown && (
        <div
          className={cx("pointer-events-none absolute top-0 z-10 min-w-36 rounded-md border border-line-strong bg-raised px-3 py-2 text-xs shadow-lg", shown.at > width / 2 ? "-translate-x-full" : "")}
          style={{ left: shown.at + (shown.at > width / 2 ? -band / 2 - 6 : band / 2 + 6) }}
        >
          <p className="flex justify-between gap-6 font-semibold">
            <span>{dayLabel(shown.day)}</span>
            <span>{format(shown.total)}</span>
          </p>
          {series
            .filter((item) => active !== null && (item.values[active] ?? 0) > 0)
            .map((item) => (
              <p key={item.key} className="mt-1 flex items-center justify-between gap-6 text-ink-2">
                <span className="flex items-center gap-1.5">
                  <span aria-hidden className="size-2 rounded-[3px]" style={{ background: item.color }} />
                  {item.label}
                </span>
                <span className="text-ink">{format(item.values[active ?? 0] ?? 0)}</span>
              </p>
            ))}
        </div>
      )}
    </div>
  );
}

export interface BarRow {
  key: string;
  label: ReactNode;
  value: number | null;
  color: string;
  text: string;
  hint: string;
}

/** Горизонтальные полосы с одним числом у конца. */
export function BarList({ rows, max }: { rows: BarRow[]; max?: number }) {
  const top = max ?? Math.max(...rows.map((row) => row.value ?? 0), 0);
  return (
    <ul className="flex flex-col gap-3">
      {rows.map((row) => (
        <li key={row.key} title={row.hint}>
          <div className="flex items-baseline justify-between gap-4">
            <span className="min-w-0 truncate">{row.label}</span>
            <span className="font-medium">{row.text}</span>
          </div>
          <div aria-hidden className="mt-1.5 h-2 rounded-r bg-hover">
            <div className="h-full rounded-r" style={{ width: `${top > 0 ? ((row.value ?? 0) / top) * 100 : 0}%`, background: row.color }} />
          </div>
        </li>
      ))}
    </ul>
  );
}
