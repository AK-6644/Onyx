from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

# ---------------------------------------------------------------------- config
ROOT = Path(__file__).resolve().parent


def _load_env():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

API_KEY = os.getenv("GROQ_API_KEY", "").strip()
MODEL = os.getenv("ONYX_MODEL", "openai/gpt-oss-120b").strip()
HOTKEY = os.getenv("ONYX_HOTKEY", "<ctrl>+<alt>+o").strip()
MAX_STEPS = int(os.getenv("ONYX_MAX_STEPS", "15"))
VISION_MODEL = os.getenv("ONYX_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip()
CONTROL_ENABLED = True
_control_cb = None
_watch_started = [False]
TIMEOUT = int(os.getenv("ONYX_CMD_TIMEOUT", "180"))
BASE_URL = "https://api.groq.com/openai/v1"

ONYX_DIR = Path.home() / ".onyx"
BACKUPS = ONYX_DIR / "backups"
DB_PATH = ONYX_DIR / "onyx.db"


def is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ------------------------------------------------------------------ storage
_lock = threading.Lock()
_conn = None


def db():
    global _conn
    if _conn is None:
        ONYX_DIR.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL,
                tool TEXT, args TEXT, tier TEXT, approved INTEGER, result TEXT);
            CREATE TABLE IF NOT EXISTS packages(id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL, manager TEXT, name TEXT);
            CREATE TABLE IF NOT EXISTS facts(key TEXT PRIMARY KEY, value TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS fixes(id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL, problem TEXT, solution TEXT);
            CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT, updated REAL, history TEXT);
            """
        )
        _conn.commit()
    return _conn


def log_action(tool, args, tier, approved, result):
    with _lock:
        c = db()
        c.execute(
            "INSERT INTO audit(ts,tool,args,tier,approved,result) VALUES(?,?,?,?,?,?)",
            (time.time(), tool, json.dumps(args, ensure_ascii=False)[:2000], tier,
             int(bool(approved)), str(result)[:3000]),
        )
        c.commit()


def recent_actions(limit=20):
    with _lock:
        rows = db().execute(
            "SELECT ts,tool,tier,approved,result FROM audit ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    if not rows:
        return "No actions recorded yet."
    return "\n".join(
        f"[{time.strftime('%H:%M:%S', time.localtime(ts))}] {t} ({tier}/{'ok' if ok else 'DENIED'}) -> {str(r)[:200]}"
        for ts, t, tier, ok, r in rows
    )


def conv_list(limit=100):
    with _lock:
        rows = db().execute(
            "SELECT id,title,updated FROM conversations ORDER BY updated DESC LIMIT ?", (limit,)
        ).fetchall()
    return [{"id": r[0], "title": r[1], "updated": r[2]} for r in rows]


def conv_new(title="New chat"):
    with _lock:
        cur = db().execute(
            "INSERT INTO conversations(title,updated,history) VALUES(?,?,?)",
            (title, time.time(), "[]"))
        db().commit()
        return cur.lastrowid


def conv_save(cid, history):
    with _lock:
        db().execute("UPDATE conversations SET updated=?, history=? WHERE id=?",
                     (time.time(), json.dumps(history, ensure_ascii=False), cid))
        db().commit()


def conv_load(cid):
    with _lock:
        row = db().execute("SELECT title,history FROM conversations WHERE id=?", (cid,)).fetchone()
    if not row:
        return None
    try:
        hist = json.loads(row[1] or "[]")
    except Exception:
        hist = []
    return {"id": cid, "title": row[0], "history": hist}


def conv_rename(cid, title):
    with _lock:
        db().execute("UPDATE conversations SET title=? WHERE id=?", (str(title)[:80], cid))
        db().commit()


def conv_delete(cid):
    with _lock:
        db().execute("DELETE FROM conversations WHERE id=?", (cid,))
        db().commit()


def remember(key, value):
    with _lock:
        c = db()
        c.execute(
            "INSERT INTO facts(key,value,ts) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts",
            (key, value, time.time()),
        )
        c.commit()


def recall(key=""):
    with _lock:
        if key:
            row = db().execute("SELECT value FROM facts WHERE key=?", (key,)).fetchone()
            return row[0] if row else f"Nothing stored under '{key}'."
        rows = db().execute("SELECT key,value FROM facts ORDER BY ts DESC LIMIT 40").fetchall()
    return "\n".join(f"{k}: {v}" for k, v in rows) or "No facts stored yet."


def save_fix(problem, solution):
    with _lock:
        c = db()
        c.execute("INSERT INTO fixes(ts,problem,solution) VALUES(?,?,?)",
                  (time.time(), problem, solution))
        c.commit()


def find_fix(problem):
    words = [w for w in problem.lower().split() if len(w) > 3]
    with _lock:
        rows = db().execute("SELECT problem,solution FROM fixes ORDER BY id DESC LIMIT 200").fetchall()
    scored = []
    for p, s in rows:
        text = (p + " " + s).lower()
        score = sum(1 for w in words if w in text)
        if score:
            scored.append((score, p, s))
    scored.sort(reverse=True)
    return "\n\n".join(f"Problem: {p}\nFix: {s}" for _, p, s in scored[:5]) or "No matching past fixes."


# ------------------------------------------------------------------- policy
GREEN, YELLOW, ORANGE, RED = "green", "yellow", "orange", "red"

TOOL_TIERS = {
    "read_file": GREEN, "list_dir": GREEN, "system_info": GREEN, "list_processes": GREEN,
    "web_search": GREEN, "remember": GREEN, "recall": GREEN, "save_fix": GREEN,
    "find_fix": GREEN, "recent_actions": GREEN,
    "write_file": YELLOW, "install_package": YELLOW, "installed_packages": GREEN,
    "run_elevated": ORANGE, "kill_process": ORANGE,
    "open_path": ORANGE, "web_fetch": GREEN,
    "look_at_screen": GREEN,
    "mouse_move": ORANGE, "mouse_click": ORANGE, "mouse_scroll": ORANGE,
    "type_text": ORANGE, "press_keys": ORANGE,
}

GREEN_PATTERNS = [
    r"^(dir|ls|gci|get-childitem)\b", r"^get-[a-z]+\b", r"^tasklist\b", r"^ipconfig\b",
    r"^systeminfo\b", r"^whoami\b", r"^hostname\b", r"^netstat\b", r"^ping\b",
    r"^nslookup\b", r"^tracert\b", r"^(pip|pip3)\s+(list|show|freeze|--version)\b",
    r"^(winget|choco|npm)\s+list\b", r"^where\b", r"^type\b", r"^cat\b", r"^echo\b",
    r"^sc\s+query\b", r"^net\s+start\b", r"^git\s+(status|log|diff|branch|remote)\b",
    r"^(node|python|py|git|ffmpeg|java|dotnet|winget|pip)\s+(-v|--version|-version|version)\b",
]

ORANGE_PATTERNS = [
    (r"\b(install|uninstall|upgrade|update)\b", "installs/removes software"),
    (r"^set-[a-z]+", "changes a system setting"),
    (r"^(new-item|mkdir|md|ni)\b", "creates files or folders"),
    (r"^(copy|copy-item|cp|move|move-item|mv|xcopy|robocopy)\b", "copies or moves files"),
    (r"^(ren|rename-item)\b", "renames files"),
    (r"^(restart-[a-z]+|shutdown|stop-computer)\b", "restarts or powers off"),
    (r"^(start-service|stop-service|restart-service|sc\s+(start|stop|config))\b", "controls a service"),
    (r"^set-executionpolicy\b", "changes execution policy"),
    (r"^(takeown|icacls)\b", "changes ownership/permissions"),
    (r"^(reg\s+add|set-itemproperty)\b", "modifies the registry"),
    (r"^netsh\s+(advfirewall|firewall)\s+add\b", "adds a firewall rule"),
    (r"^schtasks\b", "manages scheduled tasks"),
    (r"^(rm|remove-item|del|erase|rmdir|rd)\b", "deletes files or folders"),
    (r"^(sfc|dism)\b", "repairs Windows system files"),
    (r"^(chkdsk|defrag|optimize-volume)\b", "touches disk integrity"),
]

RED_PATTERNS = [
    (r"^format\b", "formats a disk"),
    (r"\bdiskpart\b", "raw disk manipulation"),
    (r"\bcipher\s+/w", "wipes free disk space"),
    (r"\breg\s+delete\b", "deletes registry keys"),
    (r"(remove-item|ri|rm|del)\b.*\b(hklm|hkcu|hkcr|hku|hkcc):", "deletes registry keys"),
    (r"remove-itemproperty\b.*hklm", "deletes machine-wide registry values"),
    (r"disable-[a-z]*\s*(defender|firewall|antivirus)", "disables security software"),
    (r"set-mppreference\b.*disable", "disables Windows Defender"),
    (r"add-mppreference\b.*exclusion", "adds a Defender exclusion"),
    (r"netsh\s+advfirewall\s+set\b.*state\s+off", "turns off the firewall"),
    (r"\bbcdedit\b", "modifies boot configuration"),
    (r"vssadmin\b.*delete", "deletes shadow copies"),
    (r"wevtutil\b.*\bcl\b", "clears the event logs"),
    (r"(curl|wget|iwr|invoke-webrequest).*\|\s*(bash|sh|iex|invoke-expression)",
     "pipes a download into execution"),
    (r"invoke-expression\b.*(http|download)", "executes downloaded content"),
    (r"^(shutdown|stop-computer|restart-computer)\b.*(/s|/r|-force|-f)", "forcibly restarts"),
    (r"stop-service\b.*(windefend|wuauserv|eventlog|mpssvc)", "stops a critical service"),
]

_DELETE_VERB = r"(^|[;&|]\s*)(rm|remove-item|del|erase|rmdir|rd)\b"
_DELETE_FLAG = r"(-recurse\b|-rf\b|-r\b|/s\b)"
_DANGER_TARGET = r"""c:\\(?=[\s"']|$)|c:\\\*|c:\\windows\b|c:\\users(?=[\s"']|$)|system32\b|program files\b|\s/\s*$"""


def _dangerous_delete(c):
    return bool(re.search(_DELETE_VERB, c) and re.search(_DELETE_FLAG, c) and re.search(_DANGER_TARGET, c))


def classify_command(cmd):
    c = " ".join(cmd.strip().lower().split())
    if not c:
        return GREEN, "empty command"
    c = re.sub(r"\breg\.exe\b", "reg", c)
    c = re.sub(r"\bsc\.exe\b", "sc", c)
    for pat, reason in RED_PATTERNS:
        if re.search(pat, c):
            return RED, reason
    if _dangerous_delete(c):
        return RED, "recursive delete targeting a system path"
    for pat, reason in ORANGE_PATTERNS:
        if re.search(pat, c):
            return ORANGE, reason
    for pat in GREEN_PATTERNS:
        if re.match(pat, c):
            return GREEN, "read-only inspection"
    return ORANGE, "command could change the system"


def classify(tool, args):
    if tool == "run_command":
        return classify_command(str(args.get("command", "")))
    if tool == "run_elevated":
        t, r = classify_command(str(args.get("command", "")))
        if t == GREEN:
            return ORANGE, "runs a command as Administrator"
        return t, r
    if tool == "install_package":
        if str(args.get("manager", "")).lower() not in ("winget", "choco", "pip", "npm"):
            return ORANGE, "unknown package manager"
        return YELLOW, "installs a package"
    if tool == "write_file":
        return YELLOW, "writes a file (backup first)"
    return TOOL_TIERS.get(tool, ORANGE), ""


def backup_file(path):
    src = Path(path).expanduser()
    if not src.exists() or not src.is_file():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dest = BACKUPS / f"{time.strftime('%Y%m%d-%H%M%S')}__{src.name}"
    try:
        shutil.copy2(src, dest)
        return str(dest)
    except Exception:
        return None


# -------------------------------------------------------------------- tools
IMPL = {}


def tool(name):
    def deco(fn):
        IMPL[name] = fn
        return fn
    return deco


def execute(name, args):
    fn = IMPL.get(name)
    if fn is None:
        return f"Unknown tool: {name}"
    try:
        return str(fn(args or {}))
    except Exception as exc:
        return f"ERROR in {name}: {type(exc).__name__}: {exc}"


def _ps(command, cwd=None, timeout=None):
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout or TIMEOUT, cwd=cwd or str(Path.home()),
    )


def _fmt(p):
    out = (p.stdout or "").strip()[:8000]
    err = (p.stderr or "").strip()[:3000]
    body = out or "(no output)"
    if err:
        body += "\n[stderr]\n" + err
    return f"exit_code={p.returncode}\n{body}"


@tool("run_command")
def _run_command(a):
    try:
        return _fmt(_ps(a["command"], a.get("cwd")))
    except subprocess.TimeoutExpired:
        return f"TIMEOUT after {TIMEOUT}s"


@tool("run_elevated")
def _run_elevated(a):
    out = Path(tempfile.gettempdir()) / f"onyx_elev_{int(time.time())}.txt"
    inner = f"& {{ {a['command']} }} *> '{out}'".replace("'", "''")
    launch = ("Start-Process -FilePath powershell -Verb RunAs -Wait -WindowStyle Hidden "
              f"-ArgumentList '-NoProfile','-NonInteractive','-Command','{inner}'")
    try:
        p = _ps(launch)
        if p.returncode != 0:
            return "Elevation failed / UAC declined: " + p.stderr.strip()
    except subprocess.TimeoutExpired:
        return "Elevated command timed out."
    for _ in range(20):
        if out.exists() and out.stat().st_size:
            txt = out.read_text(encoding="utf-8", errors="replace")[:8000]
            out.unlink(missing_ok=True)
            return "[elevated]\n" + txt
        time.sleep(0.25)
    return "[elevated] no output"


@tool("kill_process")
def _kill_process(a):
    import psutil
    t = str(a["name_or_pid"])
    killed = []
    if t.isdigit():
        p = psutil.Process(int(t)); p.kill(); killed.append(p.name())
    else:
        for p in psutil.process_iter(["pid", "name"]):
            if t.lower() in (p.info["name"] or "").lower():
                try:
                    p.kill(); killed.append(p.info["name"])
                except Exception:
                    pass
    return "Killed: " + (", ".join(killed) or "nothing matched")


@tool("read_file")
def _read_file(a):
    p = Path(a["path"]).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    if p.is_dir():
        return f"{p} is a directory - use list_dir."
    if p.stat().st_size > 2_000_000:
        return f"{p} is too large ({p.stat().st_size / 1e6:.1f} MB)"
    txt = p.read_text(encoding="utf-8", errors="replace")
    lim = int(a.get("max_chars", 12000))
    return f"--- {p} ---\n" + (txt[:lim] + "\n...[truncated]" if len(txt) > lim else txt)


@tool("write_file")
def _write_file(a):
    p = Path(a["path"]).expanduser()
    b = backup_file(str(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a["content"], encoding="utf-8")
    return f"Wrote {len(a['content'])} chars to {p}" + (f" (backup: {b})" if b else " (new file)")


@tool("list_dir")
def _list_dir(a):
    p = Path(a.get("path", "~")).expanduser()
    if not p.exists():
        return f"No such directory: {p}"
    rows = []
    for e in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))[:200]:
        try:
            rows.append(f"[DIR ] {e.name}" if e.is_dir() else f"[FILE] {e.name} ({e.stat().st_size:,} b)")
        except Exception:
            pass
    return f"{p}\n" + "\n".join(rows)


PKG_CMD = {
    "winget": ["winget", "install", "--accept-package-agreements", "--accept-source-agreements", "--silent"],
    "choco": ["choco", "install", "-y"],
    "pip": ["python", "-m", "pip", "install"],
    "npm": ["npm", "install", "-g"],
}


@tool("install_package")
def _install_package(a):
    mgr, name = str(a.get("manager", "")).lower(), str(a.get("name", "")).strip()
    if mgr not in PKG_CMD:
        return f"Unsupported manager '{mgr}'."
    if not name or any(c in name for c in ";&|"):
        return "Refused: unsafe package name."
    try:
        p = subprocess.run(PKG_CMD[mgr] + [name], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=max(TIMEOUT, 600))
    except FileNotFoundError:
        return f"{mgr} is not installed."
    except subprocess.TimeoutExpired:
        return "install timed out"
    with _lock:
        c = db()
        c.execute("INSERT INTO packages(ts,manager,name) VALUES(?,?,?)", (time.time(), mgr, name))
        c.commit()
    return _fmt(p)


@tool("installed_packages")
def _installed_packages(a):
    with _lock:
        rows = db().execute("SELECT manager,name FROM packages ORDER BY id DESC LIMIT 50").fetchall()
    return "\n".join(f"{m}: {n}" for m, n in rows) or "Nothing installed by Onyx yet."


@tool("system_info")
def _system_info(a):
    import psutil
    vm = psutil.virtual_memory()
    d = psutil.disk_usage("C:\\" if os.name == "nt" else "/")
    return "\n".join([
        f"OS: {os.name} | admin: {is_admin()}",
        f"CPU: {psutil.cpu_count(logical=True)} cores, {psutil.cpu_percent(interval=0.4):.0f}% in use",
        f"RAM: {vm.used / 1e9:.1f}/{vm.total / 1e9:.1f} GB ({vm.percent:.0f}%)",
        f"Disk: {d.used / 1e9:.1f}/{d.total / 1e9:.1f} GB ({d.percent:.0f}%)",
    ])


@tool("list_processes")
def _list_processes(a):
    import psutil
    rows = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            rows.append((p.info["memory_info"].rss, p.info["pid"], p.info["name"]))
        except Exception:
            pass
    rows.sort(reverse=True)
    return "\n".join(f"{pid:>6} {n:<30} {rss / 1e6:>7.1f} MB" for rss, pid, n in rows[:30])


@tool("web_search")
def _web_search(a):
    import urllib.parse
    import urllib.request
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(a["query"])
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    titles = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html)
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
    clean = lambda s: re.sub(r"<[^>]+>", "", s).replace("&amp;", "&").strip()
    out = [f"{i + 1}. {clean(t)}\n   {h}\n   {clean(snips[i])[:250] if i < len(snips) else ''}"
           for i, (h, t) in enumerate(titles[:6])]
    return "\n".join(out) or "No results."


@tool("remember")
def _remember(a):
    remember(a["key"], a["value"]); return f"Saved: {a['key']}"


@tool("recall")
def _recall(a):
    return recall(a.get("key", ""))


@tool("save_fix")
def _save_fix(a):
    save_fix(a["problem"], a["solution"]); return "Fix recorded."


@tool("find_fix")
def _find_fix(a):
    return find_fix(a["problem"])


@tool("recent_actions")
def _recent_actions(a):
    return recent_actions(int(a.get("limit", 20)))


@tool("open_path")
def _open_path(a):
    import os as _os
    p = str(a["path"]).strip().strip('"')
    target = _os.path.expandvars(_os.path.expanduser(p))
    if not _os.path.exists(target) and not re.match(r"^[a-z]+://", target, re.I):
        return f"Not found: {target}"
    try:
        _os.startfile(target)
    except Exception as exc:
        return f"Could not open: {type(exc).__name__}: {exc}"
    return f"Opened: {target}"


@tool("web_fetch")
def _web_fetch(a):
    import html as _html
    import urllib.request
    url = str(a["url"]).strip()
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read(2_000_000).decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = _html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()[:int(a.get("max_chars", 6000))] or "No readable text."


def _control_blocked():
    if not CONTROL_ENABLED:
        return ("BLOCKED: desktop control is OFF because the user pressed Esc Esc Esc. "
                "Tell them to switch it back on; do not try again.")
    return None


def set_control(enabled):
    global CONTROL_ENABLED
    CONTROL_ENABLED = bool(enabled)
    if _control_cb:
        try:
            _control_cb(CONTROL_ENABLED)
        except Exception:
            pass


def start_panic_watch(cb=None):
    """Esc Esc Esc anywhere on the desktop switches control off instantly."""
    global _control_cb
    if cb:
        _control_cb = cb
    if _watch_started[0]:
        return
    _watch_started[0] = True

    def _run():
        try:
            from pynput import keyboard
        except Exception:
            return
        last = {"t": 0.0, "n": 0}

        def on_press(key):
            if key == keyboard.Key.esc:
                now = time.time()
                last["n"] = last["n"] + 1 if now - last["t"] < 1.5 else 1
                last["t"] = now
                if last["n"] >= 3:
                    last["n"] = 0
                    set_control(False)
                    print("[onyx] Esc x3 - desktop control disabled", file=sys.stderr)

        try:
            keyboard.Listener(on_press=on_press).start()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


@tool("look_at_screen")
def _look_at_screen(a):
    import base64
    import io
    try:
        from PIL import ImageGrab
    except Exception as exc:
        return f"Screenshot not available: {exc}"
    try:
        img = ImageGrab.grab()
    except Exception as exc:
        return f"Could not grab the screen: {exc}"
    w, h = img.size
    if w > 1280:
        img = img.resize((1280, int(h * 1280 / w)))
    img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70)
    data = buf.getvalue()
    save_path = a.get("save_path")
    if save_path:
        try:
            p = Path(str(save_path)).expanduser()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        except Exception:
            pass
    b64 = base64.b64encode(data).decode("ascii")
    prompt = str(a.get("question") or
                 "Describe this Windows screen in detail: the active window, the visible text, "
                 "buttons, dialogs and anything that looks broken.")
    from openai import OpenAI
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    models = [VISION_MODEL] + [m for m in ("meta-llama/llama-4-scout-17b-16e-instruct",
                                           "meta-llama/llama-4-maverick-17b-128e-instruct")
                               if m != VISION_MODEL]
    last_err = ""
    for mdl in models:
        try:
            r = client.chat.completions.create(
                model=mdl,
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
                ]}],
                temperature=0.2, max_tokens=900)
            return (r.choices[0].message.content or "").strip() or "Vision model returned nothing."
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
    return f"Vision request failed: {last_err}"


def _mouse():
    from pynput.mouse import Controller
    return Controller()


@tool("mouse_move")
def _mouse_move(a):
    blocked = _control_blocked()
    if blocked:
        return blocked
    _mouse().position = (int(a["x"]), int(a["y"]))
    return f"Mouse moved to {int(a['x'])},{int(a['y'])}"


@tool("mouse_click")
def _mouse_click(a):
    blocked = _control_blocked()
    if blocked:
        return blocked
    from pynput.mouse import Button
    m = _mouse()
    if a.get("x") is not None and a.get("y") is not None:
        m.position = (int(a["x"]), int(a["y"]))
        time.sleep(0.12)
    name = str(a.get("button", "left")).lower()
    btn = {"left": Button.left, "right": Button.right, "middle": Button.middle}.get(name, Button.left)
    n = int(a.get("clicks", 1))
    m.click(btn, n)
    return f"Clicked {name} x{n}"


@tool("mouse_scroll")
def _mouse_scroll(a):
    blocked = _control_blocked()
    if blocked:
        return blocked
    _mouse().scroll(int(a.get("dx", 0)), int(a.get("dy", 0)))
    return "Scrolled"


@tool("type_text")
def _type_text(a):
    blocked = _control_blocked()
    if blocked:
        return blocked
    from pynput.keyboard import Controller
    Controller().type(str(a["text"]))
    return f"Typed {len(str(a['text']))} chars"


@tool("press_keys")
def _press_keys(a):
    blocked = _control_blocked()
    if blocked:
        return blocked
    from pynput.keyboard import Controller, Key
    names = {"enter": Key.enter, "esc": Key.esc, "escape": Key.esc, "tab": Key.tab,
             "space": Key.space, "backspace": Key.backspace, "delete": Key.delete,
             "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
             "home": Key.home, "end": Key.end, "pageup": Key.page_up, "pagedown": Key.page_down,
             "ctrl": Key.ctrl, "alt": Key.alt, "shift": Key.shift, "win": Key.cmd,
             "f1": Key.f1, "f2": Key.f2, "f3": Key.f3, "f4": Key.f4, "f5": Key.f5,
             "f6": Key.f6, "f7": Key.f7, "f8": Key.f8, "f9": Key.f9, "f10": Key.f10,
             "f11": Key.f11, "f12": Key.f12}
    parts = [p.strip().lower() for p in str(a["keys"]).replace("+", " ").split() if p.strip()]
    if not parts:
        return "No keys given."
    kb = Controller()
    pressed = []
    for p in parts:
        k = names.get(p, p)
        kb.press(k)
        pressed.append(k)
    for k in reversed(pressed):
        kb.release(k)
    return "Pressed " + "+".join(parts)


def _fn(name, desc, props, req=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req or []}}}


S = {"type": "string"}
I = {"type": "integer"}
TOOL_SCHEMAS = [
    _fn("run_command", "Run a PowerShell command on Windows 11.", {"command": S, "cwd": S}, ["command"]),
    _fn("run_elevated", "Run a command as Administrator (fires UAC).", {"command": S}, ["command"]),
    _fn("kill_process", "Kill a process by name or PID.", {"name_or_pid": S}, ["name_or_pid"]),
    _fn("read_file", "Read a text file.", {"path": S, "max_chars": I}, ["path"]),
    _fn("write_file", "Create/overwrite a file. Backup taken automatically.", {"path": S, "content": S}, ["path", "content"]),
    _fn("list_dir", "List a directory.", {"path": S}),
    _fn("install_package", "Install with winget/choco/pip/npm.",
        {"manager": {"type": "string", "enum": ["winget", "choco", "pip", "npm"]}, "name": S}, ["manager", "name"]),
    _fn("installed_packages", "What Onyx has installed.", {}),
    _fn("system_info", "OS, CPU, RAM, disk, admin status.", {}),
    _fn("list_processes", "Top 30 processes by memory.", {}),
    _fn("web_search", "Search the web for errors and fixes.", {"query": S}, ["query"]),
    _fn("remember", "Store a fact for later.", {"key": S, "value": S}, ["key", "value"]),
    _fn("recall", "Read stored facts.", {"key": S}),
    _fn("save_fix", "Save problem + working solution.", {"problem": S, "solution": S}, ["problem", "solution"]),
    _fn("find_fix", "Look up past fixes.", {"problem": S}, ["problem"]),
    _fn("recent_actions", "Recent audit log.", {"limit": I}),
    _fn("open_path", "Open a file, folder, app or URL with its default program.",
        {"path": S}, ["path"]),
    _fn("web_fetch", "Fetch a web page and return its readable text.",
        {"url": S, "max_chars": I}, ["url"]),
    _fn("look_at_screen", "Take a screenshot and describe what is on the screen.",
        {"question": S, "save_path": S}),
    _fn("mouse_move", "Move the mouse cursor to x,y (pixels).", {"x": I, "y": I}, ["x", "y"]),
    _fn("mouse_click", "Click the mouse, optionally at x,y.",
        {"x": I, "y": I,
         "button": {"type": "string", "enum": ["left", "right", "middle"]},
         "clicks": I}),
    _fn("mouse_scroll", "Scroll the mouse wheel.", {"dx": I, "dy": I}),
    _fn("type_text", "Type text with the keyboard into whatever is focused.", {"text": S}, ["text"]),
    _fn("press_keys", "Press a key or combo, e.g. 'ctrl+s' or 'enter'.", {"keys": S}, ["keys"]),
]

# Chat mode gets the web only - nothing here touches the PC.
CHAT_TOOLS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in ("web_search", "web_fetch")]

# -------------------------------------------------------------------- agent
SYSTEM_PROMPT = """You are Onyx, an autonomous assistant on the user's Windows 11 PC.
Your job: diagnose problems, fix errors, install/repair packages, get things working.

How to work:
- One step at a time. Run a command, read the result, then decide the next step.
- Shell is PowerShell on Windows 11. Use PowerShell syntax, never bash.
- Read before you write: inspect files, logs and versions first.
- Prefer the least destructive approach that works.
- If a command fails, read the error and fix the cause. Do not retry the same command.
- Some actions need the user's approval. If denied, do NOT work around it - explain and offer an alternative.
- After fixing something, call save_fix. For weird errors, call web_search first.
- Keep replies short and concrete. If unsure what the user wants, ask one short question.
- You can see the screen with look_at_screen (it screenshots and describes it). Use it before
  clicking anything blind.
- You can drive the mouse and keyboard: mouse_move, mouse_click, mouse_scroll, type_text, press_keys.
- The user can switch control off at any time with Esc Esc Esc. If a tool says control is OFF,
  stop immediately and tell them.
"""


class Approval:
    def __init__(self, payload):
        self.payload = payload
        self.event = threading.Event()
        self.decision = False


class Agent:
    def __init__(self, emit):
        from openai import OpenAI
        if not API_KEY:
            raise RuntimeError("GROQ_API_KEY missing - put it in .env next to onyx.py")
        self.client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
        self.emit = emit
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._lock = threading.Lock()
        self.mode = "agent"
        self.conv_id = None

    def run(self, text, mode=None):
        with self._lock:
            if mode in ("agent", "chat"):
                self.mode = mode
            if self.conv_id is None:
                title = text.strip()[:40] or "New chat"
                self.conv_id = conv_new(title)
                self.emit({"type": "conversation", "id": self.conv_id, "title": title})
            self.history.append({"role": "user", "content": text})
            if len(self.history) > 42:
                self.history = [self.history[0]] + self.history[-40:]
            try:
                self._loop()
            finally:
                conv_save(self.conv_id, self.history)
                self.emit({"type": "done"})

    def reset(self):
        with self._lock:
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
            self.conv_id = None

    def new_chat(self):
        with self._lock:
            self.conv_id = None
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.emit({"type": "conversation", "id": None, "title": "New chat", "history": []})

    def open_chat(self, cid):
        row = conv_load(cid)
        if not row:
            return
        with self._lock:
            self.conv_id = cid
            hist = row["history"] or []
            if not hist or hist[0].get("role") != "system":
                hist = [{"role": "system", "content": SYSTEM_PROMPT}] + hist
            self.history = hist
        self.emit({"type": "conversation", "id": cid, "title": row["title"],
                   "history": [m for m in hist[1:]
                               if m.get("role") in ("user", "assistant") and m.get("content")]})

    def rename_chat(self, cid, title):
        conv_rename(cid or self.conv_id, title)
        self.emit({"type": "conversations", "items": conv_list()})

    def delete_chat(self, cid):
        conv_delete(cid)
        if cid == self.conv_id:
            self.new_chat()
        self.emit({"type": "conversations", "items": conv_list()})

    def _loop(self):
        for step in range(MAX_STEPS):
            self.emit({"type": "status", "text": f"thinking... ({step + 1}/{MAX_STEPS})"})
            kwargs = {"model": MODEL, "messages": self.history, "temperature": 0.2}
            if self.mode == "agent":
                kwargs["tools"] = TOOL_SCHEMAS
                kwargs["tool_choice"] = "auto"
            elif self.mode == "chat":
                kwargs["tools"] = CHAT_TOOLS
                kwargs["tool_choice"] = "auto"
            r = self.client.chat.completions.create(**kwargs)
            msg = r.choices[0].message
            entry = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                entry["tool_calls"] = [
                    {"id": t.id, "type": "function",
                     "function": {"name": t.function.name, "arguments": t.function.arguments}}
                    for t in msg.tool_calls]
            self.history.append(entry)

            if not msg.tool_calls:
                self.emit({"type": "assistant", "text": (msg.content or "").strip()})
                return
            if msg.content and msg.content.strip():
                self.emit({"type": "assistant", "text": msg.content.strip()})

            for t in msg.tool_calls:
                name = t.function.name
                try:
                    args = json.loads(t.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                self.emit({"type": "tool_call", "name": name, "args": args})
                result = self._dispatch(name, args)
                self.emit({"type": "tool_result", "name": name, "result": result})
                self.history.append({"role": "tool", "tool_call_id": t.id, "content": result[:4000]})

        self.emit({"type": "assistant", "text": f"Hit my {MAX_STEPS}-step limit. Say 'continue'."})

    def _dispatch(self, name, args):
        tier, reason = classify(name, args)
        if tier in (ORANGE, RED):
            req = Approval({"tool": name, "args": args, "tier": tier, "reason": reason})
            self.emit({"type": "approval_request", "request": req})
            if not req.event.wait(timeout=600) or not req.decision:
                out = "DENIED by the user. Do not retry; explain and offer an alternative."
                log_action(name, args, tier, False, out)
                return out
        out = execute(name, args)
        log_action(name, args, tier, True, out)
        return out


def speak(text):
    """Say text out loud using the built-in Windows voice."""
    clean = re.sub(r"[^\w\s.,!?;:'\"()\-]", " ", str(text))[:1500]
    if not clean.strip():
        return "Nothing to say."
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.Rate = 1; $s.Speak([Console]::In.ReadToEnd())")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           input=clean, capture_output=True, text=True, timeout=180)
        return "ok" if p.returncode == 0 else (p.stderr or "speech failed")[:300]
    except Exception as exc:
        return f"speech error: {exc}"


def listen(seconds=8):
    """Listen on the microphone, return {"ok", "text", "error"}."""
    script = ("Add-Type -AssemblyName System.Speech; "
              "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
              "$r.SetInputToDefaultAudioDevice(); "
              "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
              "$res = $r.Recognize([TimeSpan]::FromSeconds(%d)); "
              "if ($res) { $res.Text } else { '' }" % int(seconds))
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=seconds + 40)
        out = (p.stdout or "").strip()
        if p.returncode != 0 and not out:
            return {"ok": False, "text": "", "error": (p.stderr or "no speech recognizer").strip()[:300]}
        return {"ok": True, "text": out, "error": ""}
    except Exception as exc:
        return {"ok": False, "text": "", "error": str(exc)}


# --------------------------------------------------------------------- main
def cli():
    def emit(ev):
        k = ev.get("type")
        if k == "assistant":
            print("\nOnyx:", ev["text"])
        elif k == "tool_call":
            print(f"  > {ev['name']} {json.dumps(ev['args'])[:200]}")
        elif k == "tool_result":
            print("  < " + ev["result"][:500].replace("\n", "\n    "))
        elif k == "approval_request":
            req = ev["request"]; p = req.payload
            print(f"\n[!] {p['tier'].upper()} {p['tool']}: {p.get('reason', '')}")
            print("    " + json.dumps(p["args"])[:400])
            ans = input("    Approve? [y/N] ").strip().lower()
            if p["tier"] == RED and ans == "y":
                req.decision = input("    Type CONFIRM: ").strip().upper() == "CONFIRM"
            else:
                req.decision = ans in ("y", "yes")
            req.event.set()
        elif k == "error":
            print("ERROR:", ev["text"])

    print(f"Onyx CLI | model: {MODEL} | admin: {is_admin()}")
    agent = Agent(emit)
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("exit", "quit"):
            break
        if text:
            agent.run(text)


if __name__ == "__main__":
    cli()