"""Onyx patch v5 - single instance + X really quits.

Run from C:\\Onyx:   python patch_v5.py
Patches src-tauri/Cargo.toml and src-tauri/src/main.rs.
After this you must rebuild:  cd src-tauri  ->  cargo build --release  ->  copy the exe.
"""
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CARGO = HERE / "src-tauri" / "Cargo.toml"
MAIN = HERE / "src-tauri" / "src" / "main.rs"

CARGO_EDITS = [
    (
        "tauri-plugin-single-instance",
        'tauri-plugin-global-shortcut = "2"',
        'tauri-plugin-global-shortcut = "2"\ntauri-plugin-single-instance = "2"',
    ),
]

MAIN_EDITS = [
    (
        "tauri_plugin_single_instance",
        '''    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()''',
        '''    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.unminimize();
                let _ = win.show();
                let _ = win.set_focus();
            }
        }))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()''',
    ),
    (
        "closes the app",
        '''        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())''',
        '''        // X closes the app (closing the last window exits Onyx).
        .run(tauri::generate_context!())''',
    ),
    (
        "use tauri::{AppHandle, Emitter, Manager, State};",
        "use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};",
        "use tauri::{AppHandle, Emitter, Manager, State};",
    ),
]


def patch(path, edits, label):
    if not path.exists():
        print("! missing:", path)
        return False
    src = path.read_text(encoding="utf-8")
    backup = path.with_name(path.name + ".bak_%s" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(path, backup)

    applied = skipped = 0
    for marker, old, new in edits:
        if marker in src:
            skipped += 1
            continue
        if old not in src:
            print("  ! anchor not found in %s: %r" % (label, old.splitlines()[0][:60]))
            continue
        src = src.replace(old, new, 1)
        applied += 1

    path.write_text(src, encoding="utf-8")
    print("%s: applied %d, already there %d" % (label, applied, skipped))
    return True


def main():
    patch(CARGO, CARGO_EDITS, "Cargo.toml")
    ok = patch(MAIN, MAIN_EDITS, "main.rs")

    if ok:
        src = MAIN.read_text(encoding="utf-8")
        if src.count("{") != src.count("}"):
            print("! brace mismatch in main.rs - check it")
        print("main.rs lines:", len(src.splitlines()))

    print("patch v5 done. Now: cd src-tauri -> cargo build --release -> copy the exe")


if __name__ == "__main__":
    main()