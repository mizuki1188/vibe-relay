/** Системный выбор папки. Есть только в приложении. */
export async function pickFolder(): Promise<string | null> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  return open({ directory: true, multiple: false, title: "Choose a project folder" });
}

export async function copy(text: string): Promise<void> {
  await navigator.clipboard.writeText(text);
}
