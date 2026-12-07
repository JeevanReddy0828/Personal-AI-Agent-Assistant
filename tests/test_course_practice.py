from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from test_course import run_javascript, run_python, run_rust

from laptop_agent.course import COURSE, course_payload
from laptop_agent.course_practice import CHALLENGES, TEACH
from laptop_agent.course_visuals import run_learner_sql


def _goal_regex(pattern: str, language: str) -> re.Pattern[str]:
    """The page reads each goal as a JavaScript RegExp: (?m) becomes the m flag, SQL ignores case."""
    flags = re.IGNORECASE if language == "sql" else 0
    if pattern.startswith("(?m)"):
        pattern, flags = pattern[4:], flags | re.MULTILINE
    return re.compile(pattern, flags)


class PracticeContentTests(unittest.TestCase):
    def lessons(self):
        return [(language, lesson) for language, lessons in COURSE.items() for lesson in lessons]

    def test_every_lesson_teaches_and_sets_a_challenge(self) -> None:
        ids = {lesson.id for _, lesson in self.lessons()}
        self.assertEqual(set(TEACH), ids)
        self.assertEqual(set(CHALLENGES), ids)
        for _, lesson in self.lessons():
            with self.subTest(lesson=lesson.id):
                self.assertIn("```", TEACH[lesson.id], "the teaching has no worked example")
                self.assertGreaterEqual(len(TEACH[lesson.id].split()), 45, "the teaching is too thin")
                self.assertEqual(len(CHALLENGES[lesson.id].hints), 3)
                self.assertNotEqual(
                    CHALLENGES[lesson.id].solution.strip(), lesson.code.strip(), "the task is the example"
                )

    def test_the_reference_solution_meets_every_goal(self) -> None:
        # A goal the right answer cannot tick would never tick for the learner either.
        for language, lesson in self.lessons():
            challenge = CHALLENGES[lesson.id]
            for label, pattern in challenge.goals:
                with self.subTest(lesson=lesson.id, goal=label):
                    self.assertRegex(challenge.solution, _goal_regex(pattern, language))

    def test_python_solutions_print_the_expected_output(self) -> None:
        for lesson in COURSE["python"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(run_python(CHALLENGES[lesson.id].solution), CHALLENGES[lesson.id].output)

    def test_sql_solutions_run_and_return_rows(self) -> None:
        for lesson in COURSE["sql"]:
            with self.subTest(lesson=lesson.id):
                result = run_learner_sql(CHALLENGES[lesson.id].solution)
                self.assertTrue(result["ok"], result.get("error"))
                self.assertTrue(result.get("rows"), "the expected result is empty")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_javascript_solutions_print_the_expected_output(self) -> None:
        for lesson in COURSE["javascript"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(run_javascript(CHALLENGES[lesson.id].solution), CHALLENGES[lesson.id].output)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is not installed")
    def test_rust_solutions_print_the_expected_output(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            for lesson in COURSE["rust"]:
                with self.subTest(lesson=lesson.id):
                    printed = run_rust(CHALLENGES[lesson.id].solution, Path(raw), "c_" + lesson.id.replace("-", "_"))
                    self.assertEqual(printed, CHALLENGES[lesson.id].output)

    def test_the_page_never_gets_a_solution(self) -> None:
        # The last hint is the line that solves the step, shown only when asked for a third time;
        # everything else the page gets must not hold the answer.
        payload = json.loads(json.dumps(course_payload()))
        for entry in payload["languages"]:
            for lesson in entry["lessons"]:
                lesson["challenge"]["hints"] = []
        text = json.dumps(payload)
        for lesson_id, challenge in CHALLENGES.items():
            with self.subTest(lesson=lesson_id):
                self.assertNotIn(json.dumps(challenge.solution)[1:-1], text)
        sql = next(entry for entry in course_payload()["languages"] if entry["id"] == "sql")
        where = next(lesson for lesson in sql["lessons"] if lesson["id"] == "sql-where")
        self.assertEqual(
            where["challenge"]["expected"], {"cols": ["name", "city"], "rows": [["Ada", "London"], ["Cy", "London"]]}
        )


class LearnerSqlTests(unittest.TestCase):
    def test_a_query_runs_on_a_fresh_copy_each_time(self) -> None:
        changed = run_learner_sql("DELETE FROM people; SELECT COUNT(*) AS n FROM people;")
        self.assertEqual(changed["rows"], [["0"]])
        self.assertEqual(run_learner_sql("SELECT COUNT(*) AS n FROM people")["rows"], [["4"]])

    def test_nothing_reaches_a_file_or_changes_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "leak.db"
            for statement in (
                f"ATTACH DATABASE '{target}' AS x;",
                "PRAGMA table_info(people);",
                f"VACUUM INTO '{target}';",
            ):
                with self.subTest(statement=statement.split()[0]):
                    self.assertFalse(run_learner_sql(statement)["ok"])
            self.assertFalse(target.exists(), "a practice query wrote a file")

    def test_a_runaway_query_is_stopped(self) -> None:
        result = run_learner_sql(
            "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) FROM c;"
        )
        self.assertEqual(result, {"ok": False, "error": "the query ran too long and was stopped"})

    def test_a_mistake_comes_back_in_sqlites_own_words(self) -> None:
        result = run_learner_sql("SELEC name FROM people;")
        self.assertFalse(result["ok"])
        self.assertIn("syntax error", result["error"])


class ReviewTests(unittest.TestCase):
    def orchestrator(self, root: Path, asked: list[str], reply: str):
        import test_orchestrator

        from laptop_agent.planner import Planner

        class _Tutor:
            def answer(self, text, memory_profile, model=None, history=None):
                asked.append(text)
                return reply

        orchestrator = test_orchestrator.OrchestratorTests("test_reminder_flow").build(root)
        orchestrator.smart_planner = Planner(_Tutor())
        return orchestrator

    def test_reading_along_names_mistakes_without_the_answer(self) -> None:
        asked: list[str] = []
        with tempfile.TemporaryDirectory() as raw:
            result = self.orchestrator(Path(raw), asked, "Line 2 needs a colon.").review_course_code(
                "py-if", "score = 72\nif score >= 90", final=False
            )
        self.assertTrue(result.ok)
        self.assertFalse(result.data["passed"])
        self.assertIn("never reveal", asked[0])
        self.assertIn("Never write out the solution", asked[0])
        self.assertIn("  2 | if score >= 90", asked[0])
        self.assertIn(CHALLENGES["py-if"].task, asked[0])

    def test_a_check_passes_only_on_pass(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            passed = self.orchestrator(Path(raw), [], "PASS - well done.").review_course_code("py-if", "x", final=True)
            not_yet = self.orchestrator(Path(raw), [], "NOT YET: line 3.").review_course_code("py-if", "x", final=True)
        self.assertTrue(passed.data["passed"])
        self.assertFalse(not_yet.data["passed"])

    def test_an_unknown_lesson_or_empty_code_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            orchestrator = self.orchestrator(Path(raw), [], "PASS")
            self.assertFalse(orchestrator.review_course_code("no-such", "x").ok)
            self.assertFalse(orchestrator.review_course_code("py-if", "   ").ok)


class PracticeRouteTests(unittest.TestCase):
    def test_practice_sql_runs_over_http_and_a_personal_account_may(self) -> None:
        import laptop_agent.webui as webui

        server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(
                f"http://{webui.HOST}:{server.server_address[1]}/api/course/sql",
                data=json.dumps({"code": "SELECT name FROM people WHERE age > 40;"}).encode(),
                headers={"Content-Type": "application/json", "X-Jarvis-Token": webui._API_TOKEN},
            )
            body = json.loads(urllib.request.urlopen(request, timeout=15).read())
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(body["rows"], [["Cy"]])
        self.assertIn("/api/course/sql", webui._PERSONAL_ROUTES)
        self.assertIn("/api/course/review", webui._PERSONAL_ROUTES)


if __name__ == "__main__":
    unittest.main()
