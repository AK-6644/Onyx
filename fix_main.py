"""Repairs src-tauri/src/main.rs after the Phase 3 edit went sideways.

Run from C:\Onyx:   python fix_main.py
- removes duplicate send_reset definitions
- makes sure bridge_send exists
- rebuilds the generate_handler![...] list correctly
"""
import re
import shutil
import sys
import time
from pathlib import Path

MAIN = Path(__file__).resolve().parent / "src-tauri" / "src" / "main.rs"

RESET_BLOCK = re.compile(
    r"#\[tauri::command\]\s*\nfn send_reset\([^\n]*\)\s*->\s*Result<\(\), String> \{\n.*?\n\}\n",
    re.S,
)

BRIDGE_SEND = """#[tauri::command]
fn bridge_send(bridge: State<'_, Bridge>, payload: Value) -> Result<(), String> {
    write_line(&bridge, &payload)
}
"""

HANDLER = """.invoke_handler(tauri::generate_handler![
            send_message,
            send_approval,
            send_reset,
            bridge_send
        ])"""


def main():
    if not MAIN.exists():
        print("main.rs not found at", MAIN)
        sys.exit(1)

    src = MAIN.read_text(encoding="utf-8")
    backup = MAIN.with_name("main.backup_%s.rs" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(MAIN, backup)
    print("backup ->", backup.name)

    # 1. one send_reset only
    spans = [m.span() for m in RESET_BLOCK.finditer(src)]
    print("send_reset blocks found:", len(spans))
    if len(spans) > 1:
        out = []
        last = 0
        for i, (a, b) in enumerate(spans):
            out.append(src[last:a])
            if i == 0:
                out.append(src[a:b])
            last = b
        out.append(src[last:])
        src = "".join(out)
        print("removed", len(spans) - 1, "duplicate(s)")

    # 2. bridge_send present?
    if "fn bridge_send" not in src:
        m = RESET_BLOCK.search(src)
        if not m:
            print("could not find send_reset to anchor bridge_send")
            sys.exit(1)
        src = src[:m.end()] + "\n" + BRIDGE_SEND + src[m.end():]
        print("added bridge_send")
    else:
        print("bridge_send already present")

    # 3. handler list
    new_src, n = re.subn(
        r"\.invoke_handler\(tauri::generate_handler!\[[^\]]*\]\)", HANDLER, src, count=1
    )
    if n:
        src = new_src
        print("handler list rebuilt")
    else:
        print("! could not find invoke_handler block")

    MAIN.write_text(src, encoding="utf-8")

    checks = {
        "fn send_reset": src.count("fn send_reset"),
        "fn bridge_send": src.count("fn bridge_send"),
        "bridge_send in handler": int("bridge_send\n        ])" in src),
    }
    print("checks:", checks)
    if checks["fn send_reset"] != 1 or checks["fn bridge_send"] != 1 or not checks["bridge_send in handler"]:
        print("something still looks off - restoring backup")
        shutil.copy2(backup, MAIN)
        sys.exit(1)

    print("main.rs fixed.")


if __name__ == "__main__":
    main()