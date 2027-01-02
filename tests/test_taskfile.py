import tempfile
import unittest
from pathlib import Path

from vibe_relay.tasks import TaskEditError, TaskFile, dependencies, newly_closed, parse_tasks, reopen, waiting_for

SAMPLE = """# Бэклог

- [ ] [arch] План {#plan}
      подробность плана

      ещё подробность
- [x] [code] Готово

## Раздел

- [ ] [code] Код {after: plan}
      деталь
Обычный текст
- [ ] Без тега
"""


class IdentityTest(unittest.TestCase):
    def test_ids_survive_moves_and_are_unique(self):
        first = parse_tasks("- [ ] [code] А\n- [ ] [code] Б\n- [ ] [code] А\n")
        self.assertEqual(len({task.id for task in first}), 3)
        moved = parse_tasks("текст\n- [ ] [code] Б\n- [x] [code] А\n")
        self.assertEqual(moved[0].id, first[1].id)
        self.assertEqual(moved[1].id, first[0].id)

    def test_explicit_id_is_not_taken_by_a_hash(self):
        tasks = parse_tasks("- [ ] А {#x}\n- [ ] Б {#x}\n- [ ] В\n")
        self.assertEqual([task.id for task in tasks[:2]], ["x", "x-2"])

    def test_meta_is_not_part_of_the_title(self):
        task = parse_tasks("- [ ] [code] Форма входа {#login after: db, #api}\n")[0]
        self.assertEqual((task.title, task.id, task.after), ("Форма входа", "login", ["db", "api"]))
        self.assertIn("{#login after: db, #api}", task.raw)

    def test_ordinary_braces_stay(self):
        task = parse_tasks("- [ ] Заменить {name} и {} в шаблоне {{x}}\n")[0]
        self.assertEqual(task.title, "Заменить {name} и {} в шаблоне {{x}}")
        self.assertIsNone(task.explicit_id)

    def test_details(self):
        tasks = parse_tasks(SAMPLE)
        self.assertEqual(tasks[0].details, ["подробность плана", "ещё подробность"])
        self.assertEqual(tasks[2].details, ["деталь"])


class DependencyTest(unittest.TestCase):
    def test_names_prev_and_all(self):
        tasks = parse_tasks("- [x] А {#a}\n- [ ] Б {#b}\n- [ ] В {after: a}\n- [ ] Г {after: prev}\n"
                            "- [ ] Д {after: all}\n- [ ] Е {after: нет-такой, zzz}\n")
        self.assertEqual(waiting_for(tasks[2], tasks), [])
        self.assertEqual(waiting_for(tasks[3], tasks), ["В"])
        self.assertEqual(waiting_for(tasks[4], tasks), ["Б", "В", "Г"])
        self.assertEqual(dependencies(tasks[5], tasks)[1], ["нет-такой", "zzz"])


class EditTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "TASKS.md"
        self.path.write_text(SAMPLE, encoding="utf-8")

    def edit(self):
        return TaskFile(self.path)

    def titles(self):
        return [task.title for task in self.edit().tasks]

    def test_update(self):
        editor = self.edit()
        task = editor.update("plan", title="  Новый   план ", tag="review", details="одна строка")
        editor.save()
        self.assertEqual((task.label, task.id, task.details), ("[review] Новый план", "plan", ["одна строка"]))
        text = self.path.read_text("utf-8")
        self.assertIn("- [ ] [review] Новый план {#plan}\n      одна строка\n- [x] [code] Готово\n", text)
        self.assertIn("{after: plan}", text)

    def test_remove_tag_and_dependencies(self):
        editor = self.edit()
        code = next(task for task in editor.tasks if task.title == "Код")
        editor.update(code.id, tag="", after=[])
        editor.save()
        self.assertIn("- [ ] Код\n      деталь\nОбычный текст", self.path.read_text("utf-8"))

    def test_dependency_survives_a_new_title(self):
        """Ссылка на задачу без {#id} записывает id в её строку."""
        self.path.write_text("- [ ] [code] Схема\n- [ ] Форма\n", "utf-8")
        editor = self.edit()
        schema, form = editor.tasks
        editor.update(form.id, after=[schema.id])
        self.assertIn("- [ ] [code] Схема {#%s}" % schema.id, editor.lines)
        editor.update(schema.id, title="Схема базы")
        added = editor.add("Тесты", "test", after=[schema.id])
        self.assertEqual(added.after, [schema.id])
        self.assertEqual([waiting_for(task, editor.tasks) for task in editor.tasks],
                         [[], ["[code] Схема базы"], ["[code] Схема базы"]])

    def test_add_goes_after_the_last_task_or_before_a_given_one(self):
        editor = self.edit()
        editor.add("Последняя", "test", "деталь 1\nдеталь 2")
        editor.add("Первая", before_id="plan")
        editor.save()
        self.assertEqual(self.titles(), ["Первая", "План", "Готово", "Код", "Без тега", "Последняя"])
        self.assertTrue(self.path.read_text("utf-8").endswith("- [ ] [test] Последняя\n      деталь 1\n      деталь 2\n"))

    def test_add_to_a_file_without_tasks(self):
        self.path.write_text("# Бэклог\n", encoding="utf-8")
        editor = self.edit()
        editor.add("Одна", "code")
        editor.save()
        self.assertEqual(self.path.read_text("utf-8"), "# Бэклог\n\n- [ ] [code] Одна\n")

    def test_delete_takes_the_details(self):
        editor = self.edit()
        editor.delete("plan")
        editor.save()
        self.assertEqual(self.titles(), ["Готово", "Код", "Без тега"])
        self.assertNotIn("подробность", self.path.read_text("utf-8"))

    def test_reorder_moves_blocks_and_keeps_headings(self):
        editor = self.edit()
        ids = [task.id for task in editor.tasks]
        editor.reorder([ids[2], ids[1], ids[0], ids[3]])
        editor.save()
        self.assertEqual(self.titles(), ["Код", "Готово", "План", "Без тега"])
        text = self.path.read_text("utf-8")
        self.assertLess(text.index("Готово"), text.index("## Раздел"))
        self.assertLess(text.index("## Раздел"), text.index("План"))
        self.assertIn("План {#plan}\n      подробность плана\n\n      ещё подробность\nОбычный текст", text)

    def test_unusual_line_breaks_do_not_shift_the_edit(self):
        self.path.write_bytes("Текст\u2028из браузера\f\n- [ ] А\u2028хвост\n- [ ] Б\n".encode("utf-8"))
        editor = TaskFile(self.path)
        editor.set_done(editor.tasks[1], True)
        editor.save()
        self.assertEqual(self.path.read_bytes().decode("utf-8").split("\n")[1:3], ["- [ ] А\u2028хвост", "- [x] Б"])

    def test_bad_edits(self):
        for action, code in ((lambda e: e.update("нет"), "task_missing"), (lambda e: e.update("plan", title="  "), "empty_title"),
                             (lambda e: e.update("plan", tag="boss"), "bad_tag"), (lambda e: e.reorder(["plan"]), "order_mismatch")):
            with self.assertRaises(TaskEditError) as caught:
                action(self.edit())
            self.assertEqual(caught.exception.code, code)

    def test_line_break_in_a_title_cannot_add_a_task(self):
        editor = self.edit()
        editor.update("plan", title="Раз\n- [x] Два")
        editor.save()
        self.assertEqual(len(self.titles()), 4)

    def test_reopen(self):
        before = self.edit().tasks
        self.path.write_text(SAMPLE.replace("- [ ] [code] Код", "- [x] [code] Код"), encoding="utf-8")
        closed = newly_closed(before, self.edit().tasks)
        self.assertEqual([task.title for task in closed], ["Код"])
        reopen(self.path, closed)
        self.assertEqual(self.path.read_text("utf-8"), SAMPLE)

    def test_newly_closed_with_equal_titles(self):
        before = parse_tasks("- [x] А\n- [ ] А\n")
        after = parse_tasks("- [x] А\n- [x] А\n")
        self.assertEqual([task.line_no for task in newly_closed(before, after)], [2])


if __name__ == "__main__":
    unittest.main()
