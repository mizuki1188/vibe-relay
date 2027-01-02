import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vibe_relay import tasks as tasks_module, templates
from vibe_relay.handoff import latest_entry
from vibe_relay.tasks import TaskFile, count_open_by_tag, is_completed, open_tasks, parse_tasks, read_text, write_text


class ParseTasksTest(unittest.TestCase):
    def test_tags_and_state(self):
        tasks = parse_tasks(
            "- [ ] [arch] План\n"
            "- [x] [code] Готово\n"
            "* [X] Тоже готово\n"
            "  - [ ] **[TEST]** Тесты\n"
            "1. [ ] `[ui]` Экран\n"
            "- [ ] Без тега\n"
            "- [ ] Починить [code] парсер\n"
            "- [ ] [backend] Неизвестный тег\n"
            "- [ ] Ссылка [code](http://x) не тег\n"
            "- [ ]\n"
            "просто текст [ ]\n"
        )
        self.assertEqual(
            [(t.done, t.tag, t.title) for t in tasks],
            [
                (False, "arch", "План"),
                (True, "code", "Готово"),
                (True, None, "Тоже готово"),
                (False, "test", "Тесты"),
                (False, "ui", "Экран"),
                (False, None, "Без тега"),
                (False, "code", "Починить парсер"),
                (False, None, "[backend] Неизвестный тег"),
                (False, None, "Ссылка [code](http://x) не тег"),
            ],
        )
        self.assertEqual(tasks[3].line_no, 4)

    def test_code_blocks_and_comments_are_not_tasks(self):
        tasks = parse_tasks(
            "```\n- [ ] [code] пример\n```\n"
            "~~~md\n- [ ] пример\n```\n- [ ] всё ещё пример\n~~~\n"
            "<!-- - [ ] скрыто -->\n<!--\n- [ ] скрыто\n-->\n"
            "- [ ] [code] настоящая <!-- заметка -->\n"
        )
        self.assertEqual([t.title for t in tasks], ["настоящая"])

    def test_template_has_exactly_one_task(self):
        tasks = open_tasks(parse_tasks(templates.TASKS_MD))
        self.assertEqual([t.tag for t in tasks], ["arch"])

    def test_counts(self):
        counts = count_open_by_tag(parse_tasks("- [ ] [code] а\n- [ ] [code] б\n- [x] [code] в\n- [ ] г\n"))
        self.assertEqual((counts["code"], counts[None], counts["ui"]), (2, 1, 0))

    def test_completion(self):
        before = parse_tasks("- [ ] [code] Сделать А\n- [ ] [code] Сделать Б\n")
        done = parse_tasks("новая строка\n- [x] [code] Сделать А.\n- [ ] [code] Сделать Б\n")
        same = parse_tasks("- [ ] [code] Сделать А\n- [x] [code] Сделать Б\n")
        self.assertTrue(is_completed(before[0], before, done))
        self.assertFalse(is_completed(before[0], before, same))

    def test_completion_with_duplicate_titles(self):
        before = parse_tasks("- [ ] Тест\n- [ ] Тест\n")
        after = parse_tasks("- [x] Тест\n- [ ] Тест\n")
        self.assertTrue(is_completed(before[0], before, after))
        self.assertFalse(is_completed(before[0], before, before))

    def test_reworded_task_is_still_open(self):
        before = parse_tasks("- [ ] [code] Сделать А\n- [ ] [code] Сделать Б\n")
        reworded = parse_tasks("- [ ] [code] Сделать А (осталось проверить)\n- [ ] [code] Сделать Б\n")
        self.assertFalse(is_completed(before[0], before, reworded))
        ticked = parse_tasks("- [x] [code] Сделать А, готово\n- [ ] [code] Сделать Б\n- [ ] [code] Сделать В\n")
        self.assertTrue(is_completed(before[0], before, ticked), "закрыта, хотя добавлена новая")
        removed = parse_tasks("- [ ] [code] Сделать Б\n")
        self.assertTrue(is_completed(before[0], before, removed), "готовую строку агент удалил")

    def test_encodings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "TASKS.md"
            for encoding in ("utf-8", "utf-8-sig", "utf-16"):
                path.write_bytes("- [ ] [code] Привет\r\n".encode(encoding))
                self.assertEqual(parse_tasks(read_text(path))[0].title, "Привет", encoding)

    def test_an_old_windows_file_keeps_its_bytes(self):
        text = "- [ ] [code] Починить вход — «срочно»\r\n- [ ] Ещё\r\n"
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(tasks_module, "_SYSTEM_ENCODING", ()):
            path = Path(folder) / "TASKS.md"
            for encoding, source in (("cp1251", text), ("cp1252", "- [ ] Caf\xe9 \u2013 d\xe9j\xe0 vu\r\n- [ ] B\r\n")):
                path.write_bytes(source.encode(encoding))
                editor = TaskFile(path)
                editor.set_done(editor.tasks[1], True)
                editor.save()
                lines = source.encode(encoding).split(b"\r\n")
                self.assertEqual(path.read_bytes(), b"\r\n".join([lines[0], lines[1].replace(b"[ ]", b"[x]"), b""]))
            path.write_bytes(text.encode("cp1251"))
            write_text(path, read_text(path) + "- [ ] 🚀\n")
            self.assertEqual(path.read_bytes().decode("utf-8"), text + "- [ ] 🚀\r\n", "в cp1251 такого знака нет")

    def test_a_broken_byte_does_not_change_the_encoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "TASKS.md"
            path.write_bytes("- [ ] Привет".encode() + b"\xd0\n")
            self.assertEqual(read_text(path), "- [ ] Привет\ufffd\n")
            path.write_bytes("- [ ] \ufffd\ufffd\n".encode())  # version 2.0.0 left such files behind
            self.assertEqual(read_text(path), "- [ ] \ufffd\ufffd\n")


class LatestEntryTest(unittest.TestCase):
    def test_newest_by_date_wherever_it_is(self):
        text = "# H\n\n## 2026-01-02 10:00 · a\n- новое\n\n## 2026-01-01 · b\n- старое\n"
        self.assertEqual(latest_entry(text)[1], "- новое")
        text += "\n## 2026-01-03 09:00 · c\n- дописано снизу\n"
        self.assertEqual(latest_entry(text)[1], "- дописано снизу")

    def test_same_minute_prefers_top(self):
        text = "## 2026-01-02 10:00 · верх\n- 1\n## 2026-01-02 10:00 · низ\n- 2\n"
        self.assertIn("верх", latest_entry(text)[0])

    def test_free_form_file(self):
        self.assertEqual(latest_entry("заметка без заголовков\n"), ["заметка без заголовков"])

    def test_template_example_is_ignored(self):
        self.assertIn("старт эстафеты", latest_entry(templates.HANDOFF_MD)[0])


if __name__ == "__main__":
    unittest.main()
