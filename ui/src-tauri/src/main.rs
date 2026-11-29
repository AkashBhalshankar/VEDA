// VEDA tray app (Tauri 2): system tray icon, HUD window, always-on-top orb, and the Python backend launcher.
// The windows load the HUD served by the local backend (http://127.0.0.1:8765/hud/), so the shell stays thin.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, PhysicalPosition, WindowEvent};

const BACKEND: &str = "127.0.0.1:8765";

/// The backend process, if this app started it (so Quit can stop it again).
struct Backend(Mutex<Option<Child>>);

fn backend_up() -> bool {
    let addr: SocketAddr = BACKEND.parse().expect("valid address");
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

/// VEDA project folder: $VEDA_HOME, else the repo this shell was built from.
fn veda_home() -> PathBuf {
    std::env::var("VEDA_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join(".."))
}

/// Start `python -m veda serve --voice` without a console window, unless a backend already runs.
fn start_backend() -> Option<Child> {
    if backend_up() {
        return None;
    }
    let home = veda_home();
    let python = std::env::var("VEDA_PYTHON")
        .map(PathBuf::from)
        .unwrap_or_else(|_| home.join(".venv").join("Scripts").join("python.exe"));
    let mut cmd = Command::new(python);
    cmd.args(["-m", "veda", "serve", "--voice"]).current_dir(&home);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(err) => {
            eprintln!("could not start the VEDA backend: {err}");
            None
        }
    }
}

#[tauri::command]
fn show_main(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}

fn toggle_orb(app: &AppHandle) {
    if let Some(orb) = app.get_webview_window("orb") {
        if orb.is_visible().unwrap_or(false) {
            let _ = orb.hide();
        } else {
            let _ = orb.show();
        }
    }
}

/// Bottom-right corner of the primary screen, above the taskbar.
fn place_orb(app: &AppHandle) {
    if let Some(orb) = app.get_webview_window("orb") {
        if let Ok(Some(monitor)) = orb.primary_monitor() {
            let size = monitor.size();
            let scale = monitor.scale_factor();
            let edge = (120.0 * scale) as i32;
            let x = size.width as i32 - edge;
            let y = size.height as i32 - edge - (60.0 * scale) as i32;
            let _ = orb.set_position(PhysicalPosition::new(x, y));
        }
    }
}

fn quit(app: &AppHandle) {
    if let Some(state) = app.try_state::<Backend>() {
        if let Some(mut child) = state.0.lock().expect("backend lock").take() {
            let _ = child.kill();
        }
    }
    app.exit(0);
}

fn main() {
    tauri::Builder::default()
        .manage(Backend(Mutex::new(start_backend())))
        .invoke_handler(tauri::generate_handler![show_main])
        .setup(|app| {
            let open = MenuItem::with_id(app, "open", "Open HUD", true, None::<&str>)?;
            let orb = MenuItem::with_id(app, "orb", "Show / hide orb", true, None::<&str>)?;
            let exit = MenuItem::with_id(app, "quit", "Quit VEDA", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &orb, &exit])?;
            TrayIconBuilder::with_id("veda")
                .icon(app.default_window_icon().cloned().expect("app icon"))
                .tooltip("VEDA")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => show_main(app.clone()),
                    "orb" => toggle_orb(app),
                    "quit" => quit(app),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } =
                        event
                    {
                        show_main(tray.app_handle().clone());
                    }
                })
                .build(app)?;
            place_orb(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the HUD keeps VEDA running in the tray; Quit is in the tray menu.
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running VEDA");
}
