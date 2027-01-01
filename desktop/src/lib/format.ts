/** 4:05, 1:02:09, 2d 3h: сколько осталось до момента. */
export function countdown(seconds: number): string {
  const left = Math.max(0, Math.ceil(seconds));
  if (left >= 86400) return `${Math.floor(left / 86400)}d ${Math.floor((left % 86400) / 3600)}h`;
  const [hours, minutes, rest] = [Math.floor(left / 3600), Math.floor((left % 3600) / 60), left % 60];
  const tail = `${String(minutes).padStart(hours ? 2 : 1, "0")}:${String(rest).padStart(2, "0")}`;
  return hours ? `${hours}:${tail}` : tail;
}

export function duration(ms: number | null | undefined): string {
  if (ms == null) return "–";
  const seconds = ms / 1000;
  if (seconds < 10) return `${seconds.toFixed(1)}s`;
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** 12,300 и 1.2M. Неизвестное показывается прочерком, а не нулём. */
export function count(value: number | null | undefined): string {
  if (value == null) return "–";
  if (value < 10_000) return Math.round(value).toLocaleString("en-US");
  return Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

export function money(value: number | null | undefined): string {
  if (value == null) return "–";
  if (value > 0 && value < 0.01) return "<$0.01";
  return Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(value);
}

/** ~ значит «посчитано по ценам из настроек», + значит «известно не для всех запусков». */
export function moneyOf(row: { cost_usd: number | null; estimated_cost: number; without_cost: number }): string {
  if (row.cost_usd == null) return "–";
  return `${row.estimated_cost ? "~" : ""}${money(row.cost_usd)}${row.without_cost ? "+" : ""}`;
}

export function percent(value: number | null | undefined): string {
  return value == null ? "–" : `${Math.round(value * 100)}%`;
}

export function clock(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function dateTime(epoch: number, now = Date.now() / 1000): string {
  const date = new Date(epoch * 1000);
  const sameDay = date.toDateString() === new Date(now * 1000).toDateString();
  return sameDay ? clock(epoch) : `${date.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${clock(epoch)}`;
}

export function plural(value: number, one: string, many = `${one}s`): string {
  return `${value.toLocaleString("en-US")} ${value === 1 ? one : many}`;
}

export function ago(epoch: number, now = Date.now() / 1000): string {
  const seconds = Math.max(0, now - epoch);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return dateTime(epoch, now);
}

/** Последняя папка пути, Windows и POSIX. */
export function folderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

/** Дни от from до to включительно, YYYY-MM-DD. */
export function daysBetween(from: string, to: string): string[] {
  const days: string[] = [];
  const end = Date.parse(`${to}T00:00:00Z`);
  for (let day = Date.parse(`${from}T00:00:00Z`); day <= end; day += 86_400_000) days.push(new Date(day).toISOString().slice(0, 10));
  return days;
}

export function dayLabel(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}
