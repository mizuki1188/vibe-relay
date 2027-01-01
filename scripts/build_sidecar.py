"""Builds the daemon into one program and puts it where Tauri expects it.

    python -m pip install pyinstaller
    python scripts/build_sidecar.py

Nothing but the vibe_relay package from this repository goes into the program.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "desktop" / "src-tauri" / "binaries"
NAME = "vibe-relayd"


def triple():
    """The platform in Rust's notation: Tauri looks for a file with this ending."""
    output = subprocess.run(["rustc", "-vV"], stdout=subprocess.PIPE, check=True).stdout.decode("utf-8")
    return next(line.split(": ", 1)[1].strip() for line in output.splitlines() if line.startswith("host: "))


def main():
    suffix = ".exe" if os.name == "nt" else ""
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "start.py").write_text("from vibe_relay.cli import main\n\nraise SystemExit(main())\n", "utf-8")
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onefile", "--console", "--clean", "--noconfirm", "--name", NAME,
            "--paths", str(ROOT), "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
            "--specpath", str(work), "--log-level", "WARN", str(work / "start.py")], check=True, cwd=str(work))
        built = work / "dist" / (NAME + suffix)
        version = subprocess.run([str(built), "--version"], stdout=subprocess.PIPE, check=True).stdout.decode("utf-8")
        TARGET.mkdir(parents=True, exist_ok=True)
        result = TARGET / ("%s-%s%s" % (NAME, triple(), suffix))
        shutil.copy2(str(built), str(result))
    print("%s: %s" % (result.relative_to(ROOT), version.strip()))


if __name__ == "__main__":
    main()
