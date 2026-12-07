from __future__ import annotations

import io
import json
import shutil
import sys
import unittest
from contextlib import redirect_stdout

from test_course import run_javascript, run_rust

from laptop_agent.course import COURSE
from laptop_agent.course_visuals import _JS, _RUST, lesson_visuals, printed_in_order, stages_of, trace_python


class VisualTraceTests(unittest.TestCase):
    """What the page animates must be what the code does."""

    def test_every_line_of_every_lesson_has_a_slot(self) -> None:
        visuals = lesson_visuals()
        for lessons in COURSE.values():
            for lesson in lessons:
                with self.subTest(lesson=lesson.id):
                    self.assertEqual(len(visuals[lesson.id]), len(lesson.code.split("\n")))
                    json.dumps(visuals[lesson.id])  # sent to the page as it is

    def test_each_lessons_visual_prints_what_the_lesson_prints_in_order(self) -> None:
        visuals = lesson_visuals()
        for language in ("python", "javascript", "rust"):
            for lesson in COURSE[language]:
                with self.subTest(lesson=lesson.id):
                    self.assertEqual(printed_in_order(visuals[lesson.id]), lesson.output.split("\n"))

    def test_every_javascript_and_rust_lesson_has_a_scene(self) -> None:
        self.assertEqual(set(_JS), {lesson.id for lesson in COURSE["javascript"]})
        self.assertEqual(set(_RUST), {lesson.id for lesson in COURSE["rust"]})

    def test_a_loop_shows_each_pass_and_a_branch_not_taken_is_skipped(self) -> None:
        loop = lesson_visuals()["py-for"]
        self.assertEqual([run["out"] for run in loop[1]], [["1 1"], ["2 4"], ["3 9"]])
        self.assertEqual([run["vars"][0]["value"] for run in loop[1]], ["1", "2", "3"])
        self.assertIn("loop ends", loop[0][-1]["note"])
        branches = lesson_visuals()["py-if"]
        self.assertEqual(branches[2][0]["out"], ["Hot"])
        self.assertTrue(branches[4][0]["skipped"], "print('Warm') ran in the visual")
        self.assertTrue(branches[6][0]["skipped"], "print('Cold') ran in the visual")

    def test_a_call_shows_its_own_variables_and_what_it_returns(self) -> None:
        body = lesson_visuals()["py-functions"][1]
        self.assertEqual(body[0]["frame"]["name"], "greet")
        self.assertEqual(
            {v["name"]: v["value"] for v in body[0]["frame"]["vars"]}, {"name": "'Sam'", "greeting": "'Hello'"}
        )
        self.assertEqual(body[0]["note"], "returns 'Hello, Sam!'")

    def test_a_traced_lesson_prints_nothing_to_the_servers_stdout(self) -> None:
        captured = io.StringIO()
        before = sys.gettrace()
        with redirect_stdout(captured):
            runs = trace_python('print("only in the lesson")')
        self.assertEqual(captured.getvalue(), "")
        self.assertEqual(runs[0][0]["out"], ["only in the lesson"])
        self.assertIs(sys.gettrace(), before, "the tracer was left on")
        self.assertNotIn("__lesson__", sys.modules)

    def test_sql_shows_its_tables_the_rows_that_reached_the_result_and_its_run_order(self) -> None:
        where = lesson_visuals()["sql-where"][0][0]
        self.assertEqual(where["result"]["rows"], [["Ada", "36"], ["Cy", "41"]])
        self.assertEqual(where["reached"], {"people": [0, 2]})
        self.assertEqual(where["stages"], ["FROM", "WHERE", "SELECT"])
        self.assertEqual(
            stages_of("SELECT a FROM t JOIN u ON x WHERE y GROUP BY a HAVING n ORDER BY a LIMIT 1"),
            ["FROM", "JOIN", "WHERE", "GROUP BY", "HAVING", "SELECT", "ORDER BY", "LIMIT"],
        )
        self.assertEqual(stages_of("SELECT 'ORDER BY' FROM t"), ["FROM", "SELECT"], "a keyword in a string counted")
        changes = lesson_visuals()["sql-modify"]
        after_delete = changes[2][0]["tables"]["people"]["rows"]
        self.assertNotIn("Rome", [row[2] for row in after_delete])


class SceneAgreesWithRealOutputTests(unittest.TestCase):
    """The hand-written scenes print what the real programs print, run for real where possible."""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_javascript_scenes_match_node(self) -> None:
        for lesson in COURSE["javascript"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(printed_in_order(lesson_visuals()[lesson.id]), run_javascript(lesson.code).split("\n"))

    @unittest.skipUnless(shutil.which("rustc"), "rustc is not installed")
    def test_rust_scenes_match_rustc(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as raw:
            for lesson in COURSE["rust"]:
                with self.subTest(lesson=lesson.id):
                    printed = run_rust(lesson.code, Path(raw), lesson.id.replace("-", "_"))
                    self.assertEqual(printed_in_order(lesson_visuals()[lesson.id]), printed.split("\n"))


if __name__ == "__main__":
    unittest.main()
