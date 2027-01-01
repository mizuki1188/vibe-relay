"""Prepares code signing from whatever is set in the build environment.

    python scripts/signing.py

Writes desktop/src-tauri/signing.json for "tauri build --config". Tauri would take empty variables
for real ones, so in GitHub Actions only the filled ones go on to the next steps.
With nothing set, Windows installers are unsigned, and macOS gets the ad-hoc signature "-": without
any signature an app does not start on Apple Silicon at all.
"""

import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "desktop" / "src-tauri" / "signing.json"
CERTIFICATE = ("APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD")
NOTARIZATION = ("APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID")
AZURE = ("AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_TENANT_ID")


def filled(env, names, what):
    """All variables of a group or none: a half means a typo in the settings."""
    found = {name: env[name].strip() for name in names if env.get(name, "").strip()}
    if found and len(found) < len(names):
        raise SystemExit("%s: %s not set" % (what, ", ".join(name for name in names if name not in found)))
    return found


def prepare(env, platform):
    """Build settings, variables for the next steps and a line for the log."""
    if platform == "win32":
        command = env.get("WINDOWS_SIGN_COMMAND", "").strip()
        if command and "%1" not in command:
            raise SystemExit("WINDOWS_SIGN_COMMAND: there is no %1 in the command, so there is nothing to sign")
        config = {"bundle": {"windows": {"signCommand": command}}} if command else {}
        return config, filled(env, AZURE, "Azure") if command else {}, "the sign command is set" if command else "unsigned"
    if platform == "darwin":
        export = filled(env, CERTIFICATE, "Apple certificate")
        if not export:
            return {"bundle": {"macOS": {"signingIdentity": "-"}}}, {}, "ad-hoc signature, no certificate"
        if env.get("APPLE_SIGNING_IDENTITY", "").strip():
            export["APPLE_SIGNING_IDENTITY"] = env["APPLE_SIGNING_IDENTITY"].strip()
        notarization = filled(env, NOTARIZATION, "Notarization")
        export.update(notarization)
        return {}, export, "Apple certificate" + (" and notarization" if notarization else ", not notarized")
    return {}, {}, "not needed on this system"


def main():
    config, export, note = prepare(os.environ, sys.platform)
    TARGET.write_text(json.dumps(config, indent=2), "utf-8")
    if export and os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8", newline="\n") as handle:
            for name, value in export.items():
                end = "END_%s" % uuid.uuid4().hex  # a certificate has line breaks in it
                handle.write("%s<<%s\n%s\n%s\n" % (name, end, value, end))
    print("Signing: %s" % note)


if __name__ == "__main__":
    main()
