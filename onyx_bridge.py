"""Onyx <-> Tauri bridge (v2).

One JSON object per line over stdin/stdout.

Incoming:
  {"type":"message","text":"...","mode":"agent"|"chat"}
  {"type":"approval","id":1,"ok":true,"confirm":""}
  {"type":"new_chat"} / {"type":"reset"}
  {"type":"switch_chat","id":3}
  {"type":"rename_chat","id":3,"title":"..."}
  {"type":"delete_chat","id":3}
  {"type":"list_chats"}
  {"type":"speak","text":"..."}
  {"type":"listen","seconds":8}

Outgoing: ready / status / assistant / tool_call / tool_result / approval_request /
          conversation / conversations / error / done / speaking / speak_done /
          listening / listen_result
"""
import json
import sys
import threading

import onyx_core
from onyx_core import Agent

_out_lock = threading.Lock()
_pending = {}
_next_id = 0


def out(obj):
    with _out_lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def emit(ev):
    """Agent callback -> JSON line. Approval objects are flattened onto the wire."""
    global _next_id
    if ev.get("type") == "approval_request":
        req = ev["request"]
        _next_id += 1
        _pending[_next_id] = req
        payload = {"type": "approval_request", "id": _next_id}
        payload.update(req.payload)
        out(payload)
    else:
        out(ev)


def worker(agent, text, mode):
    try:
        agent.run(text, mode=mode)
    except Exception as exc:
        out({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        out({"type": "done"})


def voice_speak(text):
    out({"type": "speaking", "text": text[:200]})
    res = onyx_core.speak(text)
    out({"type": "speak_done", "ok": res == "ok", "error": "" if res == "ok" else res})


def voice_listen(seconds):
    out({"type": "listening"})
    res = onyx_core.listen(seconds)
    res["type"] = "listen_result"
    out(res)


def main():
    try:
        agent = Agent(emit)
    except Exception as exc:
        out({"type": "error", "text": str(exc)})
        return

    out({"type": "ready"})
    out({"type": "conversations", "items": onyx_core.conv_list()})
    onyx_core.start_panic_watch(lambda enabled: out({"type": "control", "enabled": enabled}))
    out({"type": "control", "enabled": onyx_core.CONTROL_ENABLED})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        kind = msg.get("type")

        if kind == "message":
            threading.Thread(
                target=worker,
                args=(agent, msg.get("text", ""), msg.get("mode", "agent")),
                daemon=True,
            ).start()

        elif kind == "approval":
            req = _pending.pop(msg.get("id"), None)
            if req is None:
                continue
            ok = bool(msg.get("ok"))
            # Red tier needs the typed word, checked here as well as in the UI.
            if ok and req.payload.get("tier") == "red":
                if str(msg.get("confirm", "")).strip().upper() != "CONFIRM":
                    ok = False
            req.decision = ok
            req.event.set()

        elif kind in ("reset", "new_chat"):
            threading.Thread(target=agent.new_chat, daemon=True).start()

        elif kind == "switch_chat":
            threading.Thread(target=agent.open_chat, args=(int(msg.get("id") or 0),), daemon=True).start()

        elif kind == "rename_chat":
            threading.Thread(
                target=agent.rename_chat,
                args=(msg.get("id"), str(msg.get("title", ""))),
                daemon=True,
            ).start()

        elif kind == "delete_chat":
            threading.Thread(target=agent.delete_chat, args=(int(msg.get("id") or 0),), daemon=True).start()

        elif kind == "list_chats":
            out({"type": "conversations", "items": onyx_core.conv_list()})

        elif kind == "control":
            onyx_core.set_control(bool(msg.get("enabled")))
            out({"type": "control", "enabled": onyx_core.CONTROL_ENABLED})

        elif kind == "speak":
            threading.Thread(target=voice_speak, args=(str(msg.get("text", "")),), daemon=True).start()

        elif kind == "listen":
            threading.Thread(target=voice_listen, args=(int(msg.get("seconds", 8)),), daemon=True).start()


if __name__ == "__main__":
    main()