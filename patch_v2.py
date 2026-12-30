"""Onyx v2 backend patch.

Run from C:\Onyx:   python patch_v2.py
Adds: open_path + web_fetch tools, saved chat history, chat/agent mode, speak(), listen().
Backs up onyx_core.py first. Safe to run twice.
"""
import shutil
import sys
import time
from pathlib import Path

CORE = Path(__file__).resolve().parent / "onyx_core.py"

EDITS = []


def edit(old, new):
    old_lines = set(old.splitlines())
    marker = ""
    for ln in new.splitlines():
        if ln.strip() and ln not in old_lines:
            marker = ln.strip()
            break
    EDITS.append((marker, old, new))


# 1 - conversations table
edit(
    """            CREATE TABLE IF NOT EXISTS fixes(id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL, problem TEXT, solution TEXT);
            \"\"\"""",
    """            CREATE TABLE IF NOT EXISTS fixes(id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL, problem TEXT, solution TEXT);
            CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT, updated REAL, history TEXT);
            \"\"\"""",
)

# 2 - conversation helpers
edit(
    "def remember(key, value):",
    '''def conv_list(limit=100):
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


def remember(key, value):''',
)

# 3 - tiers
edit(
    '''    "run_elevated": ORANGE, "kill_process": ORANGE,
}''',
    '''    "run_elevated": ORANGE, "kill_process": ORANGE,
    "open_path": ORANGE, "web_fetch": GREEN,
}''',
)

# 4 - new tools
edit(
    "def _fn(name, desc, props, req=None):",
    '''@tool("open_path")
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
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\\1>", " ", raw)
    text = _html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    text = re.sub(r"[ \\t\\r\\f\\v]+", " ", text)
    text = re.sub(r"\\n\\s*\\n+", "\\n", text)
    return text.strip()[:int(a.get("max_chars", 6000))] or "No readable text."


def _fn(name, desc, props, req=None):''',
)

# 5 - tool schemas
edit(
    '''    _fn("recent_actions", "Recent audit log.", {"limit": I}),
]''',
    '''    _fn("recent_actions", "Recent audit log.", {"limit": I}),
    _fn("open_path", "Open a file, folder, app or URL with its default program.",
        {"path": S}, ["path"]),
    _fn("web_fetch", "Fetch a web page and return its readable text.",
        {"url": S, "max_chars": I}, ["url"]),
]''',
)

# 6 - agent: mode + saved conversations
edit(
    '''        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._lock = threading.Lock()

    def run(self, text):
        with self._lock:
            self.history.append({"role": "user", "content": text})
            if len(self.history) > 42:
                self.history = [self.history[0]] + self.history[-40:]
            try:
                self._loop()
            finally:
                self.emit({"type": "done"})

    def reset(self):
        with self._lock:
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]''',
    '''        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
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
        self.emit({"type": "conversations", "items": conv_list()})''',
)

# 7 - chat mode sends no tools
edit(
    '''            r = self.client.chat.completions.create(
                model=MODEL, messages=self.history, tools=TOOL_SCHEMAS,
                tool_choice="auto", temperature=0.2)''',
    '''            kwargs = {"model": MODEL, "messages": self.history, "temperature": 0.2}
            if self.mode == "agent":
                kwargs["tools"] = TOOL_SCHEMAS
                kwargs["tool_choice"] = "auto"
            r = self.client.chat.completions.create(**kwargs)''',
)

# 8 - voice
edit(
    "# --------------------------------------------------------------------- main\ndef cli():",
    '''def speak(text):
    """Say text out loud using the built-in Windows voice."""
    clean = re.sub(r"[^\\w\\s.,!?;:'\\"()\\-]", " ", str(text))[:1500]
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
def cli():''',
)


def main():
    if not CORE.exists():
        print("onyx_core.py not found next to this script.")
        sys.exit(1)

    src = CORE.read_text(encoding="utf-8")
    backup = CORE.with_name("onyx_core.backup_%s.py" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(CORE, backup)
    print("backup ->", backup.name)

    applied = skipped = 0
    for marker, old, new in EDITS:
        if marker and marker in src:
            skipped += 1
            continue
        if old not in src:
            print("! anchor not found, skipping:", old.splitlines()[0][:70])
            continue
        src = src.replace(old, new, 1)
        applied += 1

    CORE.write_text(src, encoding="utf-8")
    print("edits applied:", applied, " already there:", skipped)

    import py_compile
    try:
        py_compile.compile(str(CORE), doraise=True)
        print("syntax OK")
    except Exception as exc:
        print("SYNTAX ERROR -", exc)
        print("restoring backup")
        shutil.copy2(backup, CORE)
        sys.exit(1)

    print("done. lines:", len(src.splitlines()))


if __name__ == "__main__":
    main()