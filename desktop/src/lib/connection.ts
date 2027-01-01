import { invoke, isTauri } from "@tauri-apps/api/core";

export interface Connection {
  url: string;
  token: string;
}

const STORED = "vibe-relay.connection";

export const inApp = isTauri();

/** Демон слушает только 127.0.0.1, поэтому снаружи принимаем лишь номер порта. */
export function connectionFor(port: number, token: string): Connection {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("The port must be a number from 1 to 65535.");
  if (!token.trim()) throw new Error("Enter the session token.");
  return { url: `http://127.0.0.1:${port}`, token: token.trim() };
}

/** Адрес вида #daemon=47821&token=…: токен не уходит на сервер и сразу убирается из строки адреса. */
function fromFragment(): Connection | null {
  const params = new URLSearchParams(location.hash.slice(1));
  const port = params.get("daemon");
  const token = params.get("token");
  if (!port || !token) return null;
  history.replaceState(null, "", location.pathname + location.search + "#/");
  return connectionFor(Number(port), token);
}

export function remember(connection: Connection): void {
  sessionStorage.setItem(STORED, JSON.stringify(connection));
}

export function forget(): void {
  sessionStorage.removeItem(STORED);
}

/** В приложении адрес даёт оболочка: она запускает демона сама. В браузере его передают вручную. */
export async function findDaemon(): Promise<Connection | null> {
  if (inApp) return invoke<Connection>("daemon_connection");
  const given = fromFragment();
  if (given) {
    remember(given);
    return given;
  }
  const stored = sessionStorage.getItem(STORED);
  return stored ? (JSON.parse(stored) as Connection) : null;
}
