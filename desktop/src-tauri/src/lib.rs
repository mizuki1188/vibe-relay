//! Оболочка приложения: окно, демон рядом с ним и вопрос перед закрытием.

mod daemon;

use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use tauri::{AppHandle, Manager, State, Window, WindowEvent};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

use daemon::{Connection, Daemon, Stop};

#[derive(Clone, Default)]
struct Shared(Arc<Mutex<Daemon>>);

impl Shared {
    fn lock(&self) -> MutexGuard<'_, Daemon> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Куда подключаться интерфейсу. Запускает демона, если он не отвечает.
#[tauri::command]
async fn daemon_connection(
    app: AppHandle,
    shared: State<'_, Shared>,
) -> Result<Connection, String> {
    let shared = shared.inner().clone();
    let version = app.package_info().version.to_string();
    tauri::async_runtime::spawn_blocking(move || shared.lock().connect(&version))
        .await
        .map_err(|error| error.to_string())?
}

/// Закрытие окна: сначала остановить демона, а если агенты заняты, спросить.
fn close(window: &Window) {
    let shared = window.state::<Shared>().inner().clone();
    let window = window.clone();
    std::thread::spawn(move || {
        // Отдельной строкой: внутри if let замок держался бы до конца блока.
        let answer = shared.lock().stop(false);
        if let Stop::Busy = answer {
            let sure = window
                .dialog()
                .message(
                    "Agents are still working. Quitting stops them, and their tasks stay open.",
                )
                .title("Stop the agents and quit?")
                .kind(MessageDialogKind::Warning)
                .buttons(MessageDialogButtons::OkCancelCustom(
                    "Stop and quit".into(),
                    "Keep working".into(),
                ))
                .parent(&window)
                .blocking_show();
            if !sure {
                return;
            }
            let _ = window.hide();
            shared.lock().stop(true);
        }
        let _ = window.destroy();
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let result = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _folder| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(Shared::default())
        .invoke_handler(tauri::generate_handler![daemon_connection])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                close(window);
            }
        })
        .run(tauri::generate_context!());
    if let Err(error) = result {
        eprintln!("vibe-relay could not open its window: {error}");
        std::process::exit(1);
    }
}
