"""Onyx patch v6 - make it portable (works from any folder / any PC).

Run from C:\\Onyx:   python patch_v6.py
Patches src-tauri/src/main.rs only.

What it changes:
  - the exe no longer looks for onyx_bridge.py in the folder it was BUILT in
    (that path is baked into the exe). It looks next to the exe first, then a
    few folders up, and only then falls back to the build folder.
  - it tries python, then the py launcher, then python3 - so a machine that
    only has one of them still works.

After this you must rebuild:  cd src-tauri -> cargo build --release -> copy the exe.
"""
import re
import shutil
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "src-tauri" / "src" / "main.rs"

HELPERS = '''fn bridge_root() -> std::path::PathBuf {
    // 1. the folder the exe sits in (works wherever the app was copied)
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let mut probe: Option<&std::path::Path> = Some(dir);
            for _ in 0..4 {
                if let Some(p) = probe {
                    if p.join("onyx_bridge.py").exists() {
                        return p.to_path_buf();
                    }
                    probe = p.parent();
                }
            }
        }
    }
    // 2. last resort: the folder it was built in
    std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| std::path::PathBuf::from("."))
}

fn python_cmd() -> Command {
    for name in ["python", "py", "python3"] {
        let mut probe = Command::new(name);
        probe
            .arg("--version")
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            probe.creation_flags(0x0800_0000);
        }
        if probe.status().map(|s| s.success()).unwrap_or(false) {
            return Command::new(name);
        }
    }
    Command::new("python")
}

'''

NEW_HEAD = '''fn spawn_bridge() -> std::io::Result<std::process::Child> {
    let root = bridge_root();

    let mut cmd = python_cmd();'''

PATTERN = re.compile(
    r'fn spawn_bridge\(\) -> std::io::Result<std::process::Child> \{'
    r'.*?let mut cmd = Command::new\("python"\);',
    re.DOTALL,
)


def main():
    if not MAIN.exists():
        print("! missing:", MAIN)
        return

    src = MAIN.read_text(encoding="utf-8")

    if "bridge_root" in src:
        print("main.rs: already patched, nothing to do")
        return

    if not PATTERN.search(src):
        print("! could not find spawn_bridge() in main.rs - nothing changed")
        print("  send me the file and I will fix it by hand")
        return

    backup = MAIN.with_name("main.rs.bak_%s" % time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(MAIN, backup)

    src = PATTERN.sub(lambda m: HELPERS + NEW_HEAD, src, count=1)

    MAIN.write_text(src, encoding="utf-8")
    print("main.rs: patched")
    print("  braces:", src.count("{"), "{", src.count("}"), "}")
    print("main.rs lines:", len(src.splitlines()))
    print("patch v6 done. Now: cd src-tauri -> cargo build --release -> copy the exe")


if __name__ == "__main__":
    main()