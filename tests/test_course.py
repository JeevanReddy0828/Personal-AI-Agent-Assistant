from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from laptop_agent.course import COURSE, LANGUAGES, LEVELS, SQL_SETUP, Lesson, course_payload


def run_sql(code: str) -> str:
    """The lesson's statements on a fresh copy of the course database, printed like the page
    prints them: a header of column names, then one line per row, cells joined by ' | '."""
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(SQL_SETUP)
        cursor = None
        statement = ""
        for line in code.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                cursor = db.execute(statement)
                statement = ""
        assert cursor is not None and cursor.description, "a lesson ends with a query"
        rows = [" | ".join(column[0] for column in cursor.description)]
        rows += [" | ".join(str(value) for value in row) for row in cursor.fetchall()]
        return "\n".join(rows)
    finally:
        db.close()


def run_python(code: str) -> str:
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.rstrip("\n")


def run_javascript(code: str) -> str:
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.rstrip("\n")


def run_rust(code: str, workdir: Path, name: str) -> str:
    source = workdir / f"{name}.rs"
    binary = workdir / (name + (".exe" if sys.platform == "win32" else ""))
    source.write_text(code, encoding="utf-8")
    built = subprocess.run(
        ["rustc", "--edition", "2021", "-o", str(binary), str(source)], capture_output=True, text=True, timeout=120
    )
    if built.returncode:
        raise AssertionError(built.stderr)
    done = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise AssertionError(done.stderr)
    return done.stdout.rstrip("\n")


class CourseShapeTests(unittest.TestCase):
    def lessons(self) -> list[tuple[str, Lesson]]:
        return [(language, lesson) for language, lessons in COURSE.items() for lesson in lessons]

    def test_every_language_runs_from_basics_to_advanced(self) -> None:
        self.assertEqual(set(COURSE), set(LANGUAGES))
        for language, lessons in COURSE.items():
            levels = [LEVELS.index(lesson.level) for lesson in lessons]
            self.assertEqual(levels, sorted(levels), f"{language} lessons are out of level order")
            self.assertEqual(set(levels), {0, 1, 2}, f"{language} misses a level")
            self.assertGreaterEqual(len(lessons), 12, f"{language} is too short to be a curriculum")

    def test_lesson_ids_are_unique(self) -> None:
        ids = [lesson.id for _, lesson in self.lessons()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_lesson_can_be_typed_on_a_plain_keyboard(self) -> None:
        # The page checks every key against the code: a tab, a trailing space or a character
        # no keyboard has would be a step the learner cannot get right.
        for _, lesson in self.lessons():
            with self.subTest(lesson=lesson.id):
                self.assertTrue(lesson.code.isascii(), "not ASCII")
                self.assertNotIn("\t", lesson.code)
                self.assertFalse(any(line != line.rstrip() for line in lesson.code.splitlines()), "trailing space")
                self.assertEqual(lesson.code, lesson.code.strip("\n"), "blank line at an end")
                self.assertTrue(lesson.explain and lesson.output and lesson.title)

    def test_the_payload_carries_every_lesson_and_the_hints(self) -> None:
        payload = course_payload()
        self.assertEqual([entry["id"] for entry in payload["languages"]], list(LANGUAGES))
        self.assertEqual(sum(len(entry["lessons"]) for entry in payload["languages"]), len(self.lessons()))
        self.assertEqual(set(payload["keywords"]), set(LANGUAGES))
        self.assertIn(":", payload["language_symbols"]["python"])


class CourseOutputTests(unittest.TestCase):
    """A lesson's stated output is what its code prints: every lesson is run."""

    def test_python_lessons_print_their_output(self) -> None:
        for lesson in COURSE["python"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(run_python(lesson.code), lesson.output)

    def test_sql_lessons_return_their_output(self) -> None:
        for lesson in COURSE["sql"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(run_sql(lesson.code), lesson.output)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_javascript_lessons_print_their_output(self) -> None:
        for lesson in COURSE["javascript"]:
            with self.subTest(lesson=lesson.id):
                self.assertEqual(run_javascript(lesson.code), lesson.output)

    @unittest.skipUnless(shutil.which("rustc"), "rustc is not installed")
    def test_rust_lessons_print_their_output(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            for lesson in COURSE["rust"]:
                with self.subTest(lesson=lesson.id):
                    self.assertEqual(run_rust(lesson.code, Path(raw), lesson.id.replace("-", "_")), lesson.output)


class CourseRouteTests(unittest.TestCase):
    def test_the_page_reads_the_course_and_a_personal_account_may(self) -> None:
        import json
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        import laptop_agent.webui as webui

        server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(
                f"http://{webui.HOST}:{server.server_address[1]}/api/course",
                headers={"X-Jarvis-Token": webui._API_TOKEN},
            )
            body = json.loads(urllib.request.urlopen(request, timeout=15).read())
        finally:
            server.shutdown()
            server.server_close()
        self.assertTrue(body["ok"])
        self.assertEqual([entry["id"] for entry in body["languages"]], list(LANGUAGES))
        self.assertIn("/api/course", webui._PERSONAL_ROUTES)


if __name__ == "__main__":
    unittest.main()
