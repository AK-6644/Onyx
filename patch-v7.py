"""Onyx patch v7 - model auto-fallback.

Run from C:\\Onyx:   python patch_v7.py
Patches onyx_core.py only. No rebuild needed - just restart Onyx.

If Groq retires the model name (404) or rate-limits it (429), Onyx now retries
with the next model on the list instead of showing an error.
Change the list in .env if you like:   ONYX_FALLBACK_MODELS=a,b,c
"""
import re
import shutil
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE / "onyx_core.py"

BLOCK = '''# ------------------------------------------------------------- model fallback
# If Groq retires or refuses the model name, retry with the next one instead
# of dying. Set ONYX_FALLBACK_MODELS in .env to change the list (comma separated).
FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "ONYX_FALLBACK_MODELS",
    "openai/gpt-oss-120b,llama-3.3-70b-versatile,llama-3.1-8b-instant,"
    "meta-llama/llama-4-scout-17b-16e-instruct",
).split(",") if m.strip()]

_ACTIVE_MODEL = {"name": MODEL}
_VISION_HINTS = ("llama-4", "vision", "scout", "maverick")


def _wants_image(messages):
    for m in messages or []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and part.get("type") in ("image_url", "input_image"):
                    return True
    return False


def _model_candidates(messages, wanted):
    names = []
    for n in [wanted] + FALLBACK_MODELS + [MODEL]:
        if n and n not in names:
            names.append(n)
    if _wants_image(messages):
        vis = [n for n in names if any(h in n.lower() for h in _VISION_HINTS)]
        if vis:
            return vis
    return names


def _note_fallback(text):
    print("onyx: " + text, file=sys.stderr, flush=True)
    try:
        with open(ONYX_DIR / "fallback.log", "a", encoding="utf-8") as f:
            f.write("%s  %s\\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _can_switch(exc):
    code = getattr(exc, "status_code", None)
    text = str(exc).lower()
    if code in (404, 429, 500, 502, 503):
        return True
    if code == 400 and ("model" in text or "decommission" in text):
        return True
    return False


def _install_model_fallback():
    try:
        import openai
    except Exception:
        return
    base = getattr(openai, "OpenAI", None)
    if base is None or getattr(base, "_onyx_wrapped", False):
        return

    class _Completions:
        def __init__(self, inner):
            self._inner = inner

        def create(self, **kw):
            msgs = kw.get("messages")
            wanted = kw.get("model") or _ACTIVE_MODEL["name"]
            err = None
            for name in _model_candidates(msgs, wanted):
                kw["model"] = name
                try:
                    out = self._inner.create(**kw)
                    if name != _ACTIVE_MODEL["name"]:
                        _note_fallback("using model " + name)
                        _ACTIVE_MODEL["name"] = name
                    return out
                except Exception as exc:
                    err = exc
                    if not _can_switch(exc):
                        raise
                    _note_fallback("model %s failed (%s)" % (name, type(exc).__name__))
            raise err

    class _Chat:
        def __init__(self, completions):
            self.completions = _Completions(completions)

    class OpenAI(base):
        _onyx_wrapped = True

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.chat = _Chat(self.chat.completions)

    openai.OpenAI = OpenAI


_install_model_fallback()


'''

MARK = "_install_model_fallback"


def main():
    if not CORE.exists():
        print("! missing:", CORE)
        return

    src = CORE.read_text(encoding="utf-8")

    if MARK in src:
        print("onyx_core.py: already patched, nothing to do")
        return

    m = re.search(r'^if __name__ == ["\']__main__["\']:', src, re.M)
    if not m:
        print("! could not find the __main__ line in onyx_core.py - nothing changed")
        return

    backup = CORE.with_name("onyx_core.py.bak_%s" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(CORE, backup)

    src = src[:m.start()] + BLOCK + src[m.start():]
    CORE.write_text(src, encoding="utf-8")

    print("onyx_core.py: patched")
    print("  lines:", len(src.splitlines()))
    try:
        compile(src, "onyx_core.py", "exec")
        print("  syntax: ok")
    except SyntaxError as e:
        print("  ! syntax error:", e)
    print("patch v7 done. Restart Onyx (no rebuild needed).")


if __name__ == "__main__":
    main()