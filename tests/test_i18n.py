import json
import re
import string
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT, ProjectCase
from vibe_relay import i18n, templates
from vibe_relay.messages import MESSAGES

CYRILLIC = re.compile("[а-яё]", re.IGNORECASE)
# Имена полей vibe.toml и файлов, похожие на коды текстов.
TOML_FIELDS = {"qa.checks", "qa.commands", "worktree.setup", "worktree.link", "worktree.copy", "run.lock", "telemetry.db",
               "daemon.json"}


def fields(text):
    return sorted({name for _, name, _, _ in string.Formatter().parse(text) if name})


class CatalogTest(unittest.TestCase):
    def test_both_languages_have_the_same_fields(self):
        for code, (ru, en) in MESSAGES.items():
            self.assertEqual(fields(ru), fields(en), code)
            self.assertFalse(CYRILLIC.search(en), "русский текст в английском: %s" % code)

    def test_every_code_in_the_sources_exists_and_every_text_is_used(self):
        used = set()
        source = ""
        for path in (ROOT / "vibe_relay").rglob("*.py"):
            if path.name != "messages.py":
                source += path.read_text("utf-8")
        known_prefixes = {code.split(".")[0] for code in MESSAGES}
        for code in re.findall(r'"([a-z]+\.[a-z_]+)"', source):
            if code.split(".")[0] in known_prefixes and code not in TOML_FIELDS:
                used.add(code)
        self.assertEqual(sorted(used - set(MESSAGES)), [], "нет в каталоге")
        self.assertEqual(sorted(set(MESSAGES) - used), [], "не используются")

    def test_prompts_have_the_same_fields(self):
        self.assertEqual(fields(templates.PROMPTS["ru"]["body"]), fields(templates.PROMPTS["en"]["body"]))
        for name, text in templates.FILES["en"].items():
            self.assertFalse(CYRILLIC.search(text), name)


class LanguageTest(ProjectCase):
    def test_project_files_decide(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            self.assertEqual(i18n.project_language(path), i18n.language())
            (path / "TASKS.md").write_text("- [ ] [code] Сделать\n", "utf-8")
            self.assertEqual(i18n.project_language(path), "ru")
            (path / "TASKS.md").write_bytes("- [ ] [code] Сделать\n".encode("utf-16"))
            self.assertEqual(i18n.project_language(path), "ru")
            (path / "AGENTS.md").write_text(templates.AGENTS_MD_EN, "utf-8")
            self.assertEqual(i18n.project_language(path), "en")
            (path / "AGENTS.md").write_text(templates.AGENTS_MD, "utf-8")
            self.assertEqual(i18n.project_language(path), "ru")

    def test_whole_run_in_english(self):
        output = self.vibe("init", VIBE_LANG="en")
        self.assertIn("Next: write your tasks", output)
        self.scenario = {"claude": ["limit"]}
        output += self.vibe("run", VIBE_LANG="en")
        output += self.vibe("status", VIBE_LANG="en")
        self.assertIn("claude hit its limit", output)
        self.assertIn("the work was cut off by a limit", self.read("HANDOFF.md"))
        self.assertIn("YOUR ONLY TASK", self.calls()[0]["stdin"])
        own = "\n".join(line for line in output.splitlines() if "привет от" not in line and str(self.temp) not in line)
        self.assertFalse(CYRILLIC.search(own), CYRILLIC.search(own) and own)

    def test_language_from_the_config(self):
        (self.home / ".vibe_relay_config.json").write_text('{"language": "en"}', "utf-8")
        self.assertIn("Agents", self.vibe("status", VIBE_LANG=""))
        self.assertIn("Агенты", self.vibe("status", VIBE_LANG="ru"))
        (self.home / ".vibe_relay_config.json").write_text('{"language": "de"}', "utf-8")
        self.assertIn("ru or en", self.vibe("status", code=1, VIBE_LANG=""))

    def test_english_is_the_default(self):
        """Чистая установка: ни в командах, ни в справке, ни в созданных файлах нет русского."""
        output = self.vibe("init", VIBE_LANG="")
        config = (self.home / ".vibe_relay_config.json")
        for args in (["status"], ["agents"], ["run", "--dry-run"], ["stats"], ["--help"], ["run", "--help"], ["agents", "--help"]):
            # Широкий экран: иначе справка переносит длинный временный путь, и его не вырезать.
            output += self.vibe(*args, VIBE_LANG="", COLUMNS="1000")
        output = output.replace(str(self.temp), "").replace(self.project.name, "")
        for text in (output, config.read_text("utf-8"), self.read("AGENTS.md"), self.read("TASKS.md"), self.read("HANDOFF.md")):
            self.assertFalse(CYRILLIC.search(text), text)
        self.assertEqual(json.loads(config.read_text("utf-8"))["language"], "en")
        config.write_text('{"language": "ru"}', "utf-8")
        self.assertIn("Агенты", self.vibe("status", VIBE_LANG=""))


if __name__ == "__main__":
    unittest.main()
