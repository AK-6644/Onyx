"""Onyx -> GitHub export helper.

Run from C:\\Onyx:   python push_to_github.py https://github.com/<you>/onyx.git
(or just:  python push_to_github.py   and it will ask for the URL)

It writes a .gitignore + README.md, commits everything, and pushes.
It REFUSES to push if your .env / API key would be included.
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

GITIGNORE = """# --- secrets: NEVER commit these ---
.env
.env.*
*.key

# --- Rust build output (huge) ---
src-tauri/target/
src-tauri/gen/

# --- Python ---
__pycache__/
*.pyc
.venv/
venv/

# --- patch backups ---
*.bak_*
*.bak

# --- editor / OS junk ---
.vscode/
.idea/
Thumbs.db
.DS_Store
"""

README = """# Onyx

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
4. Copy `target\\release\\onyx.exe` up to `Onyx.exe` and run it.

## License

Personal project, provided as-is.
"""


def run(cmd, check=True):
    print("  > " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=HERE, text=True, capture_output=True)
    out = (r.stdout or "") + (r.stderr or "")
    if out.strip():
        print("    " + out.strip().replace("\n", "\n    "))
    if check and r.returncode != 0:
        print("! command failed")
        sys.exit(1)
    return r


def main():
    if not (HERE / "onyx_core.py").exists():
        print("! run this from the Onyx folder (where onyx_core.py lives)")
        return

    url = sys.argv[1] if len(sys.argv) > 1 else input("GitHub repo URL (https://github.com/you/onyx.git): ").strip()
    if not url:
        print("! no URL given, stopping")
        return

    print("1) writing .gitignore and README.md")
    (HERE / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    if not (HERE / "README.md").exists():
        (HERE / "README.md").write_text(README, encoding="utf-8")

    print("2) checking git is installed")
    v = run(["git", "--version"], check=False)
    if v.returncode != 0:
        print("! git is not installed - get it from https://git-scm.com/download/win and re-run")
        return

    if not (HERE / ".git").exists():
        print("3) git init")
        run(["git", "init", "-b", "main"], check=False)
        run(["git", "init"])

    print("4) staging files")
    run(["git", "add", "-A"])

    print("5) safety check: is any secret staged?")
    staged = run(["git", "diff", "--cached", "--name-only"], check=False).stdout.splitlines()
    bad = [f for f in staged if Path(f).name == ".env" or f.startswith(".env.") or f.endswith(".key")]
    if bad:
        print("! REFUSING TO PUSH - these secret files are staged:")
        for f in bad:
            print("    " + f)
        run(["git", "rm", "--cached", "-f"] + bad, check=False)
        print("  removed them from staging. Check .gitignore, then run again.")
        return
    print("    ok - no .env staged")

    if run(["git", "status", "--porcelain"], check=False).stdout.strip() == "":
        print("    nothing to commit")
    else:
        print("6) commit")
        r = run(["git", "-c", "user.email=onyx@local", "-c", "user.name=Onyx",
                 "commit", "-m", "Onyx: desktop AI agent (Tauri + Python + Groq)"], check=False)
        if r.returncode != 0:
            print("! commit failed - read the message above")
            return

    print("7) remote + push")
    run(["git", "remote", "remove", "origin"], check=False)
    run(["git", "remote", "add", "origin", url])
    r = run(["git", "push", "-u", "origin", "main"], check=False)
    if r.returncode != 0:
        print()
        print("Push failed. Most common reasons:")
        print("  - you have not created the empty repo on github.com yet")
        print("  - GitHub asked for a password: it wants a TOKEN, not your password")
        print("    (github.com -> Settings -> Developer settings -> Personal access tokens ->")
        print("     Tokens (classic) -> Generate new token -> tick 'repo' -> copy it)")
        print("  - the repo already has a README on GitHub: run  git pull --rebase origin main  first")
        return

    print()
    print("Done. Your code is on GitHub:", url)


if __name__ == "__main__":
    main()