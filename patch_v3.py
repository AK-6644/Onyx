"""Onyx patch v3 - give Chat mode the web tools (web_search + web_fetch) only.

Run from C:\Onyx:   python patch_v3.py
"""
import shutil
import sys
import time
from pathlib import Path

CORE = Path(__file__).resolve().parent / "onyx_core.py"

OLD_LOOP = '''            if self.mode == "agent":
                kwargs["tools"] = TOOL_SCHEMAS
                kwargs["tool_choice"] = "auto"
'''

NEW_LOOP = '''            if self.mode == "agent":
                kwargs["tools"] = TOOL_SCHEMAS
                kwargs["tool_choice"] = "auto"
            elif self.mode == "chat":
                kwargs["tools"] = CHAT_TOOLS
                kwargs["tool_choice"] = "auto"
'''

OLD_SCHEMAS_END = '''        {"url": S, "max_chars": I}, ["url"]),
]'''

NEW_SCHEMAS_END = '''        {"url": S, "max_chars": I}, ["url"]),
]

# Chat mode gets the web only - nothing here touches the PC.
CHAT_TOOLS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in ("web_search", "web_fetch")]'''


def main():
    if not CORE.exists():
        print("onyx_core.py not found next to this script.")
        sys.exit(1)

    src = CORE.read_text(encoding="utf-8")
    backup = CORE.with_name("onyx_core.backup_%s.py" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(CORE, backup)
    print("backup ->", backup.name)

    if "CHAT_TOOLS" in src:
        print("already patched")
    else:
        if OLD_SCHEMAS_END not in src:
            print("! could not find the end of TOOL_SCHEMAS")
            sys.exit(1)
        src = src.replace(OLD_SCHEMAS_END, NEW_SCHEMAS_END, 1)
        print("added CHAT_TOOLS")

        if OLD_LOOP not in src:
            print("! could not find the mode block in _loop")
            sys.exit(1)
        src = src.replace(OLD_LOOP, NEW_LOOP, 1)
        print("chat mode now sends web tools")

        CORE.write_text(src, encoding="utf-8")

    import py_compile
    try:
        py_compile.compile(str(CORE), doraise=True)
        print("syntax OK")
    except Exception as exc:
        print("SYNTAX ERROR -", exc)
        shutil.copy2(backup, CORE)
        sys.exit(1)

    print("done. lines:", len(src.splitlines()))


if __name__ == "__main__":
    main()