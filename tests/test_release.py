import json
import re
import tempfile
import unittest
from pathlib import Path

from scripts import collect_installers, signing
from tests.helpers import ROOT
from vibe_relay import __version__


def read(path):
    return (ROOT / path).read_text("utf-8")


@unittest.skipUnless((ROOT / "desktop" / "package.json").exists(), "пакет установлен без исходников приложения")
class ReleaseTest(unittest.TestCase):
    def test_one_version_everywhere(self):
        """Приложение отказывается работать с демоном другой версии, поэтому они обязаны совпадать."""
        versions = {
            "pyproject.toml": re.search(r'^version = "(.+)"', read("pyproject.toml"), re.MULTILINE).group(1),
            "package.json": json.loads(read("desktop/package.json"))["version"],
            "Cargo.toml": re.search(r'^version = "(.+)"', read("desktop/src-tauri/Cargo.toml"), re.MULTILINE).group(1),
        }
        self.assertEqual(versions, dict.fromkeys(versions, __version__))
        self.assertEqual(json.loads(read("desktop/src-tauri/tauri.conf.json"))["version"], "../package.json")

    def test_signing_is_optional_but_never_half_configured(self):
        self.assertEqual(signing.prepare({"WINDOWS_SIGN_COMMAND": ""}, "win32")[:2], ({}, {}))
        config, export, _ = signing.prepare(
            {"WINDOWS_SIGN_COMMAND": "sign %1", "AZURE_CLIENT_ID": "i", "AZURE_CLIENT_SECRET": "s", "AZURE_TENANT_ID": "t"},
            "win32")
        self.assertEqual((config["bundle"]["windows"]["signCommand"], len(export)), ("sign %1", 3))
        with self.assertRaises(SystemExit):
            signing.prepare({"WINDOWS_SIGN_COMMAND": "sign everything"}, "win32")
        config, export, note = signing.prepare(dict.fromkeys(signing.CERTIFICATE + signing.NOTARIZATION, ""), "darwin")
        self.assertEqual((config["bundle"]["macOS"]["signingIdentity"], export), ("-", {}), "пустые секреты не мешают сборке")
        config, export, note = signing.prepare(dict.fromkeys(signing.CERTIFICATE, "x"), "darwin")
        self.assertEqual((config, sorted(export)), ({}, sorted(signing.CERTIFICATE)))
        self.assertIn("not notarized", note)
        with self.assertRaises(SystemExit) as caught:
            signing.prepare({"APPLE_CERTIFICATE": "x"}, "darwin")
        self.assertIn("APPLE_CERTIFICATE_PASSWORD", str(caught.exception))

    def test_installers_get_clear_names(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle, target = Path(folder) / "bundle", Path(folder) / "out"
            for name in ("nsis/vibe-relay_%s_x64-setup.exe", "msi/vibe-relay_%s_x64_en-US.msi", "msi/vibe-relay_0.9.0_%s.txt"):
                path = bundle / (name % __version__)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            (bundle / "msi" / "vibe-relay_0.9.0_x64_en-US.msi").write_bytes(b"old")
            names = collect_installers.collect(bundle, target, "windows-x64")
            self.assertEqual(names, ["vibe-relay-%s-windows-x64-setup.exe" % __version__, "vibe-relay-%s-windows-x64.msi" % __version__])
            self.assertEqual(sorted(path.name for path in target.iterdir()), sorted(names))
            with self.assertRaises(SystemExit):
                collect_installers.collect(target, target, "windows-x64")

    def test_linux_packages_get_clear_names(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "bundle"
            for name in ("deb/vibe-relay_%s_amd64.deb", "appimage/vibe-relay_%s_amd64.AppImage"):
                path = bundle / (name % __version__)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            self.assertEqual(collect_installers.collect(bundle, Path(folder) / "out", "linux-x64"),
                             ["vibe-relay-%s-linux-x64.deb" % __version__, "vibe-relay-%s-linux-x64.AppImage" % __version__])

    def test_one_repository_address_everywhere(self):
        """Адрес стоит в README и в настройках сайта. Форк меняет его поиском с заменой и ничего не забудет."""
        found = set(re.findall(r"github\.com/([\w.-]+/vibe-relay)\b", read("README.md") + read("CONTRIBUTING.md")))
        found |= set(re.findall(r'"([\w.-]+/vibe-relay)"', read("landing/site.mjs")))
        self.assertEqual(len(found), 1, found)

    def test_no_unfinished_places_in_product_code(self):
        bad = re.compile(r"\b(TODO|FIXME|XXX|Lorem ipsum)\b")
        found = []
        for folder, pattern in (("vibe_relay", "**/*.py"), ("desktop/src", "**/*.ts*"), ("desktop/src-tauri/src", "**/*.rs"),
                                ("landing/src", "**/*.*")):
            for path in sorted((ROOT / folder).glob(pattern)):
                if ".test." not in path.name and "/test/" not in path.as_posix() and path.suffix not in (".png", ".webp", ".woff2"):
                    found += ["%s: %s" % (path.name, m.group(0)) for m in bad.finditer(path.read_text("utf-8"))]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
