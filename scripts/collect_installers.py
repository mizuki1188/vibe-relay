"""Puts the finished installers into one folder under clear names.

    python scripts/collect_installers.py FOLDER windows-x64|macos-arm64|macos-x64|linux-x64
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "desktop" / "src-tauri" / "target" / "release" / "bundle"
KINDS = ("nsis/*-setup.exe", "msi/*.msi", "dmg/*.dmg", "deb/*.deb", "appimage/*.AppImage")
sys.path.insert(0, str(ROOT))

from vibe_relay import __version__  # noqa: E402


def collect(bundle, target, platform):
    names = []
    target.mkdir(parents=True, exist_ok=True)
    for pattern in KINDS:
        found = [path for path in sorted(bundle.glob(pattern)) if __version__ in path.name]
        if len(found) > 1:
            raise SystemExit("More than one file for %s: %s" % (pattern, ", ".join(path.name for path in found)))
        for path in found:
            kind = "-setup.exe" if pattern.startswith("nsis") else path.suffix
            name = "vibe-relay-%s-%s%s" % (__version__, platform, kind)
            shutil.copy2(str(path), str(target / name))
            names.append(name)
    if not names:
        raise SystemExit("There are no installers of version %s in %s. First run: npm run tauri build" % (__version__, bundle))
    return names


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    for made in collect(BUNDLE, Path(sys.argv[1]).resolve(), sys.argv[2]):
        print(made)
