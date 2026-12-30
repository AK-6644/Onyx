#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use serde_json::{json, Value};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

/// The folder that holds onyx_bridge.py (one level up from src-tauri).
fn project_dir() -> PathBuf {
    if let Some(manifest) = option_env!("CARGO_MANIFEST_DIR") {
        if let Some(parent) = std::path::Path::new(manifest).parent() {
            return parent.to_path_buf();
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

struct Bridge {
    stdin: Mutex<Option<ChildStdin>>,
}

fn write_line(bridge: &Bridge, value: &Value) -> Result<(), String> {
    let mut guard = bridge
        .stdin
        .lock()
        .map_err(|_| "bridge lock poisoned".to_string())?;
    let stdin = guard
        .as_mut()
        .ok_or_else(|| "the Python bridge is not running".to_string())?;
    let mut line = value.to_string();
    line.push('\n');
    stdin
        .write_all(line.as_bytes())
        .map_err(|e| e.to_string())?;
    stdin.flush().map_err(|e| e.to_string())?;
    Ok(())
}

fn spawn_bridge(app: AppHandle) -> Bridge {
    let dir = project_dir();

    let mut cmd = Command::new("python");
    cmd.arg("-u")
        .arg("onyx_bridge.py")
        .current_dir(&dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            let msg = format!(
                "Could not start Python ({}). Is `python` on PATH and is onyx_bridge.py in {}?",
                e,
                dir.display()
            );
            eprintln!("[onyx] {msg}");
            let handle = app.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(1200));
                let _ = handle.emit("onyx", json!({"type": "error", "text": msg}));
                let _ = handle.emit("onyx", json!({"type": "done"}));
            });
            return Bridge {
                stdin: Mutex::new(None),
            };
        }
    };

    let stdout = child.stdout.take();
    let stdin = child.stdin.take();

    if let Some(out) = stdout {
        let handle = app.clone();
        thread::spawn(move || {
            let reader = BufReader::new(out);
            for line in reader.lines() {
                let line = match line {
                    Ok(l) => l,
                    Err(_) => break,
                };
                if line.trim().is_empty() {
                    continue;
                }
                let payload: Value = match serde_json::from_str(&line) {
                    Ok(v) => v,
                    Err(_) => json!({"type": "status", "text": line.trim()}),
                };
                let _ = handle.emit("onyx", payload);
            }
            let _ = handle.emit(
                "onyx",
                json!({
                    "type": "error",
                    "text": "The Python bridge stopped. Close Onyx and start it again."
                }),
            );
            let _ = handle.emit("onyx", json!({"type": "done"}));
        });
    }

    Bridge {
        stdin: Mutex::new(stdin),
    }
}

#[tauri::command]
fn send_message(bridge: State<'_, Bridge>, text: String) -> Result<(), String> {
    write_line(&bridge, &json!({"type": "message", "text": text}))
}

#[tauri::command]
fn send_approval(
    bridge: State<'_, Bridge>,
    id: u32,
    ok: bool,
    confirm: String,
) -> Result<(), String> {
    write_line(
        &bridge,
        &json!({"type": "approval", "id": id, "ok": ok, "confirm": confirm}),
    )
}

#[tauri::command]
fn send_reset(bridge: State<'_, Bridge>) -> Result<(), String> {
    write_line(&bridge, &json!({"type": "reset"}))
}

#[tauri::command]
fn bridge_send(bridge: State<'_, Bridge>, payload: Value) -> Result<(), String> {
    write_line(&bridge, &payload)
}

fn toggle_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let visible = win.is_visible().unwrap_or(false);
        if visible {
            let _ = win.hide();
        } else {
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let toggle_item =
        MenuItem::with_id(app, "toggle", "Show / Hide  (Ctrl+Alt+O)", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Quit Onyx", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&toggle_item, &quit_item])?;

    let mut builder = TrayIconBuilder::with_id("onyx-tray")
        .tooltip("Onyx")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "toggle" => toggle_window(app),
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }

    builder.build(app)?;
    Ok(())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.unminimize();
                let _ = win.show();
                let _ = win.set_focus();
            }
        }))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state == ShortcutState::Pressed {
                        toggle_window(app);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            send_message,
            send_approval,
            send_reset,
            bridge_send
        ])
        .setup(|app| {
            let handle = app.handle().clone();

            let bridge = spawn_bridge(handle.clone());
            app.manage(bridge);

            build_tray(&handle)?;

            let shortcut =
                Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyO);
            app.global_shortcut().register(shortcut)?;

            Ok(())
        })
        // X closes the app (closing the last window exits Onyx).
        .run(tauri::generate_context!())
        .expect("error while running Onyx");
}