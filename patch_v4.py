"""Onyx patch v4 - screen vision + mouse/keyboard control with an Esc-Esc-Esc panic stop.

Run from C:\Onyx:   python patch_v4.py
Patches onyx_core.py, onyx_bridge.py and dist/index.html. Safe to run twice.
"""
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE / "onyx_core.py"
BRIDGE = HERE / "onyx_bridge.py"
HTML = HERE / "dist" / "index.html"

# ------------------------------------------------------------------ core
CORE_EDITS = [
    (
        "VISION_MODEL = os.getenv",
        'MAX_STEPS = int(os.getenv("ONYX_MAX_STEPS", "15"))',
        'MAX_STEPS = int(os.getenv("ONYX_MAX_STEPS", "15"))\n'
        'VISION_MODEL = os.getenv("ONYX_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip()\n'
        'CONTROL_ENABLED = True\n'
        '_control_cb = None\n'
        '_watch_started = [False]',
    ),
    (
        '"look_at_screen": GREEN,',
        '    "open_path": ORANGE, "web_fetch": GREEN,\n}',
        '    "open_path": ORANGE, "web_fetch": GREEN,\n'
        '    "look_at_screen": GREEN,\n'
        '    "mouse_move": ORANGE, "mouse_click": ORANGE, "mouse_scroll": ORANGE,\n'
        '    "type_text": ORANGE, "press_keys": ORANGE,\n}',
    ),
    (
        'def _control_blocked():',
        'def _fn(name, desc, props, req=None):',
        '''def _control_blocked():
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


def _fn(name, desc, props, req=None):''',
    ),
    (
        '_fn("look_at_screen"',
        '''    _fn("web_fetch", "Fetch a web page and return its readable text.",
        {"url": S, "max_chars": I}, ["url"]),
]''',
        '''    _fn("web_fetch", "Fetch a web page and return its readable text.",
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
]''',
    ),
    (
        "look_at_screen (it screenshots and describes it)",
        '''- Keep replies short and concrete. If unsure what the user wants, ask one short question.
"""''',
        '''- Keep replies short and concrete. If unsure what the user wants, ask one short question.
- You can see the screen with look_at_screen (it screenshots and describes it). Use it before
  clicking anything blind.
- You can drive the mouse and keyboard: mouse_move, mouse_click, mouse_scroll, type_text, press_keys.
- The user can switch control off at any time with Esc Esc Esc. If a tool says control is OFF,
  stop immediately and tell them.
"""''',
    ),
]

# ---------------------------------------------------------------- bridge
BRIDGE_EDITS = [
    (
        "start_panic_watch",
        '    out({"type": "ready"})\n    out({"type": "conversations", "items": onyx_core.conv_list()})',
        '    out({"type": "ready"})\n    out({"type": "conversations", "items": onyx_core.conv_list()})\n'
        '    onyx_core.start_panic_watch(lambda enabled: out({"type": "control", "enabled": enabled}))\n'
        '    out({"type": "control", "enabled": onyx_core.CONTROL_ENABLED})',
    ),
    (
        'kind == "control"',
        '        elif kind == "list_chats":\n            out({"type": "conversations", "items": onyx_core.conv_list()})',
        '        elif kind == "list_chats":\n            out({"type": "conversations", "items": onyx_core.conv_list()})\n\n'
        '        elif kind == "control":\n'
        '            onyx_core.set_control(bool(msg.get("enabled")))\n'
        '            out({"type": "control", "enabled": onyx_core.CONTROL_ENABLED})',
    ),
]

# ------------------------------------------------------------------ html
HTML_EDITS = [
    (
        'id="ctl"',
        '      <button id="voice-out" class="iconbtn" title="Speak replies">🔊</button>',
        '      <button id="voice-out" class="iconbtn" title="Speak replies">🔊</button>\n'
        '      <button id="ctl" class="iconbtn on" title="Desktop control — Esc Esc Esc stops it">🖱</button>',
    ),
    (
        "var ctlBtn",
        '  var micBtn = $("mic"), voiceBtn = $("voice-out"), attachBtn = $("attach"), fileInput = $("file");',
        '  var micBtn = $("mic"), voiceBtn = $("voice-out"), attachBtn = $("attach"), fileInput = $("file");\n'
        '  var ctlBtn = $("ctl");',
    ),
    (
        'case "control":',
        '      case "error":\n        add("msg err", ev.text || "Unknown error");',
        '      case "control":\n'
        '        ctlBtn.classList.toggle("on", !!ev.enabled);\n'
        '        add("sys", ev.enabled ? "Desktop control ON." : "Desktop control OFF — click 🖱 to re-enable.");\n'
        '        break;\n'
        '      case "error":\n        add("msg err", ev.text || "Unknown error");',
    ),
    (
        "ctlBtn.addEventListener",
        '  attachBtn.addEventListener("click", function () { fileInput.click(); });',
        '  ctlBtn.addEventListener("click", function () {\n'
        '    var on = !ctlBtn.classList.contains("on");\n'
        '    ctlBtn.classList.toggle("on", on);\n'
        '    send({ type: "control", enabled: on });\n'
        '  });\n\n'
        '  attachBtn.addEventListener("click", function () { fileInput.click(); });',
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
    ok = patch(CORE, CORE_EDITS, "onyx_core.py")
    patch(BRIDGE, BRIDGE_EDITS, "onyx_bridge.py")
    patch(HTML, HTML_EDITS, "dist/index.html")

    if ok:
        import py_compile
        try:
            py_compile.compile(str(CORE), doraise=True)
            print("core syntax OK")
        except Exception as exc:
            print("SYNTAX ERROR -", exc)
            sys.exit(1)

    print("patch v4 done.")


if __name__ == "__main__":
    main()