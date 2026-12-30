# Onyx

A local AI desktop agent for Windows 11. A Tauri v2 window talks to a Python
brain that talks to Groq, so the assistant can actually see your screen and
use your mouse and keyboard.

## What it does

- **Chat mode** - web search + web fetch only, no PC access.
- **Agent mode** - can open files and folders, run PowerShell, type, move the
  mouse, click, scroll, press keys, and take screenshots to look at the screen.
- **Guardrails** - every action is sorted into a tier before it runs:
  green (just do it), yellow (do it and log it), orange (ask first),
  red (never). The model proposes; the policy layer decides.
- **Panic stop** - press Esc three times to abort whatever is running.
- **Hotkey** - Ctrl+Alt+O shows / hides the window.
- **Single instance** - launching it twice just raises the window that is open.

## Layout

Onyx/ onyx_core.py the brain: tools, guardrail tiers, Groq calls onyx_bridge.py stdin/stdout bridge the UI talks to dist/index.html the interface src-tauri/ Rust shell (window, tray, hotkey, single instance) .env YOUR KEY - not in this repo


## Running it

1. `pip install groq pynput`
2. Put `GROQ_API_KEY=...` and `ONYX_MODEL=...` in `.env`
3. Build the shell: `cd src-tauri` then `cargo build --release`
4. Copy `target\release\onyx.exe` up to `Onyx.exe` and run it.

## License

Personal project, provided as-is.
