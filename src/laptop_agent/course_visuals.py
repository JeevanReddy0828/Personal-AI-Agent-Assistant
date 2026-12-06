"""What each line of a course lesson does, for the Code page to animate as the learner types it.

For every line of a lesson's code there is a list of *executions* (a loop body runs several
times), each the state of the program right after that line ran:

- ``vars``: the variables in scope, as boxes the page draws (name, type, value, items, fields);
- ``frame``: a function's own variables when the line ran inside a call;
- ``out``: what the line printed; ``note``: one sentence on what happened.

Python is traced for real: the lesson runs under ``sys.settrace`` with a ``print`` of its own,
so nothing reaches the server's stdout. It is the course's fixed code, never the learner's.
SQL is run on SQLite: after each statement the page gets the tables and the result, which rows
of the tables made it into the result, and the clauses in the order SQL runs them. JavaScript and
Rust are written by hand below (no engine to trace them here); a test runs those lessons and
checks the scenes print exactly what the code prints, in order.
"""

from __future__ import annotations

import dis
import functools
import json
import re
import sqlite3
import sys
import threading
from collections.abc import Callable
from types import CodeType, FrameType, FunctionType, GeneratorType, ModuleType
from typing import Any

from laptop_agent.course import COURSE, SQL_SETUP

MAX_RUNS = 6  # executions kept per line: a long loop shows its first few passes
_TRACING = threading.Lock()  # one lesson in sys.modules["__lesson__"] at a time
_SHORT = 48
_LESSON_FILE = "<lesson>"

Execution = dict[str, Any]


def _short(text: str) -> str:
    return text if len(text) <= _SHORT else text[: _SHORT - 1] + "…"


def box(name: str, value: Any, lang: str = "python") -> dict[str, Any]:
    """One variable as the page draws it."""
    item: dict[str, Any] = {"name": name}
    if isinstance(value, _Shape):
        item.update(value.encode(lang))
    elif isinstance(value, bool):
        item.update(type="bool", value=str(value) if lang == "python" else str(value).lower())
    elif value is None:
        item.update(type="none", value="None" if lang == "python" else "null")
    elif isinstance(value, int):
        item.update(type="int", value=str(value))
    elif isinstance(value, float):
        item.update(type="float", value=repr(value))
    elif isinstance(value, str):
        item.update(type="str", value=_short(repr(value) if lang == "python" else json.dumps(value)))
    elif isinstance(value, (list, tuple)):
        item.update(type="list", value=f"{len(value)} items", items=[_short(_text(v, lang)) for v in value][:12])
    elif isinstance(value, dict):
        pairs = [[_short(_text(k, lang)), _short(_text(v, lang))] for k, v in list(value.items())[:10]]
        item.update(type="dict", value=f"{len(value)} keys", pairs=pairs)
    elif isinstance(value, type):
        item.update(type="class", value="class")
    elif isinstance(value, FunctionType) or callable(value) and not hasattr(value, "__dict__"):
        item.update(type="function", value="function")
    elif isinstance(value, GeneratorType):
        item.update(type="generator", value="generator")
    elif hasattr(value, "__dict__"):
        fields = [[k, _short(_text(v, lang))] for k, v in vars(value).items() if not k.startswith("_")][:8]
        item.update(type="object", value=type(value).__name__, fields=fields)
    else:
        item.update(type="other", value=_short(repr(value)))
    return item


def _text(value: Any, lang: str) -> str:
    if isinstance(value, _Shape):
        return str(value.encode(lang)["value"])
    if isinstance(value, str):
        return repr(value) if lang == "python" else json.dumps(value)
    if isinstance(value, bool) and lang != "python":
        return str(value).lower()
    return repr(value)


class _Shape:
    """A value written by hand for a JavaScript or Rust scene."""

    def __init__(self, kind: str, label: str = "", fields: dict[str, Any] | None = None) -> None:
        self.kind, self.label, self.fields = kind, label, fields or {}

    def encode(self, lang: str) -> dict[str, Any]:
        if self.kind == "object":
            return {
                "type": "object",
                "value": self.label,
                "fields": [[k, _short(_text(v, lang))] for k, v in self.fields.items()],
            }
        return {"type": self.kind, "value": self.label or self.kind}


def Fn(label: str = "function") -> _Shape:  # noqa: N802 - reads as a value in the scenes below
    return _Shape("function", label)


def Obj(label: str, **fields: Any) -> _Shape:  # noqa: N802
    return _Shape("object", label, fields)


def Gen() -> _Shape:  # noqa: N802
    return _Shape("generator", "generator")


def Cls(label: str = "class") -> _Shape:  # noqa: N802
    return _Shape("class", label)


# ---------------------------------------------------------------- Python, traced for real


def _executable_lines(code: CodeType) -> set[int]:
    lines: set[int] = set()
    stack = [code]
    while stack:
        current = stack.pop()
        lines.update(line for _, line in dis.findlinestarts(current) if line)
        stack.extend(c for c in current.co_consts if isinstance(c, CodeType))
    return lines


def _visible(namespace: dict[str, Any]) -> list[dict[str, Any]]:
    shown = []
    for name, value in namespace.items():
        if name.startswith("_") or isinstance(value, ModuleType) or name == "print":
            continue
        if callable(value) and getattr(value, "__module__", None) != "__lesson__":
            continue  # an import (dataclass, contextmanager): the lesson's own names only
        shown.append(box(name, value))
    return shown


def trace_python(code: str) -> list[list[Execution]]:
    lines = code.split("\n")
    runs: list[list[Execution]] = [[] for _ in lines]
    compiled = compile(code, _LESSON_FILE, "exec")
    # A real module, because @dataclass looks its class's module up in sys.modules.
    module = ModuleType("__lesson__")
    namespace: dict[str, Any] = module.__dict__
    current: dict[int, int] = {}  # frame id -> the line it is running
    pending: dict[int, list[str]] = {}  # line -> what it printed while running
    order = [0]
    active = [0]

    def lesson_print(*args: Any, sep: str = " ", end: str = "\n", **_: Any) -> None:
        text = sep.join(str(a) for a in args) + end
        pending.setdefault(active[0], []).extend(text.rstrip("\n").split("\n") if text.strip("\n") else [""])

    namespace["print"] = lesson_print

    def finish(frame: FrameType, extra: dict[str, Any] | None = None) -> None:
        line = current.get(id(frame))
        if not line or len(runs[line - 1]) >= MAX_RUNS:
            pending.pop(line or 0, None)
            return
        record: Execution = {"seq": order[0], "vars": _visible(namespace), "out": pending.pop(line, [])}
        order[0] += 1
        if frame.f_code.co_name != "<module>":
            local = {k: v for k, v in frame.f_locals.items() if not k.startswith((".", "__"))}
            label = ("class " if _class_body(frame) else "") + frame.f_code.co_name
            record["frame"] = {"name": label, "vars": [box(k, v) for k, v in local.items()]}
        record.update(extra or {})
        runs[line - 1].append(record)

    def local_trace(frame: FrameType, event: str, arg: Any) -> Callable[..., Any] | None:
        if event == "line":
            finish(frame)
            current[id(frame)] = frame.f_lineno
            active[0] = frame.f_lineno
        elif event == "exception":
            kind, error = arg[0], arg[1]
            finish(frame, {"note": f"raises {kind.__name__}: {error}"})
            current.pop(id(frame), None)
        elif event == "return":
            called = frame.f_code.co_name != "<module>" and not _class_body(frame)
            note = {"note": f"returns {_short(repr(arg))}"} if called else None
            finish(frame, note)
            current.pop(id(frame), None)
            caller = frame.f_back
            if caller is not None and id(caller) in current:
                active[0] = current[id(caller)]
        return local_trace

    def global_trace(frame: FrameType, event: str, arg: Any) -> Callable[..., Any] | None:
        return local_trace if frame.f_code.co_filename == _LESSON_FILE else None

    with _TRACING:
        previous = sys.gettrace()
        sys.modules["__lesson__"] = module
        sys.settrace(global_trace)
        try:
            exec(compiled, namespace)  # noqa: S102 - the course's own fixed lessons, see the module note
        finally:
            sys.settrace(previous)
            sys.modules.pop("__lesson__", None)
    executable = _executable_lines(compiled)
    for number, line in enumerate(lines, start=1):
        line_runs = runs[number - 1]
        if not line_runs and number in executable and line.strip():
            runs[number - 1] = [{"seq": -1, "skipped": True, "vars": [], "out": []}]
        elif len(line_runs) > 1 and line.lstrip().startswith(("for ", "while ")):
            last = line_runs[-1]
            if not last["out"] and "note" not in last and last["vars"] == line_runs[-2]["vars"]:
                last["note"] = "nothing left to go round: the loop ends"
    return runs


def _class_body(frame: FrameType) -> bool:
    return "__qualname__" in frame.f_locals and frame.f_code.co_name != "<module>"


# ---------------------------------------------------------------- SQL, run on SQLite

# The order SQL runs a query in, which is not the order it is written.
SQL_STAGES = ("FROM", "JOIN", "WHERE", "GROUP BY", "HAVING", "SELECT", "ORDER BY", "LIMIT")
# The cells that name a row, to find which rows of a table reached the result.
_ROW_LABELS = {"people": ("name",), "orders": ("item", "amount"), "tags": ("label",)}


def _tables(db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid")]
    tables = {}
    for name in names:
        cursor = db.execute(f"SELECT * FROM {name} ORDER BY rowid")  # noqa: S608 - names from sqlite_master
        tables[name] = {
            "cols": [c[0] for c in cursor.description],
            "rows": [[_sql_cell(v) for v in row] for row in cursor.fetchall()],
        }
    return tables


def _sql_cell(value: Any) -> str:
    return "NULL" if value is None else str(value)


def _reached(tables: dict[str, dict[str, Any]], result: dict[str, Any]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    result_rows = [set(row) for row in result["rows"]]
    for name, table in tables.items():
        label = [table["cols"].index(c) for c in _ROW_LABELS.get(name, ()) if c in table["cols"]]
        if not label:
            continue
        hits = [
            index
            for index, row in enumerate(table["rows"])
            if any(all(row[i] in cells for i in label) for cells in result_rows)
        ]
        if hits:
            found[name] = hits
    return found


def stages_of(statement: str) -> list[str]:
    upper = re.sub(r"'[^']*'", "''", statement.upper())
    present = []
    for stage in SQL_STAGES:
        if re.search(r"\b" + stage.replace(" ", r"\s+") + r"\b", upper):
            present.append(stage)
    return present


def trace_sql(code: str) -> list[list[Execution]]:
    lines = code.split("\n")
    runs: list[list[Execution]] = [[] for _ in lines]
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(SQL_SETUP)
        statement = ""
        for index, line in enumerate(lines):
            statement += line + "\n"
            if not sqlite3.complete_statement(statement):
                continue
            cursor = db.execute(statement)
            record: Execution = {"seq": index, "vars": [], "out": [], "stages": stages_of(statement)}
            if cursor.description:
                result = {
                    "cols": [c[0] for c in cursor.description],
                    "rows": [[_sql_cell(v) for v in row] for row in cursor.fetchall()],
                }
                record["result"] = result
                record["tables"] = _tables(db)
                record["reached"] = _reached(record["tables"], result)
                record["note"] = f"{len(result['rows'])} row{'s' if len(result['rows']) != 1 else ''} came back"
            else:
                record["tables"] = _tables(db)
                verb = statement.strip().split(None, 1)[0].upper()
                record["note"] = {
                    "INSERT": "a row was added",
                    "UPDATE": "matching rows were changed",
                    "DELETE": "matching rows were removed",
                    "CREATE": "the database now has it",
                }.get(verb, "done")
            runs[index].append(record)
            statement = ""
    finally:
        db.close()
    return runs


def sql_start_tables() -> dict[str, dict[str, Any]]:
    """The course database before any lesson touches it."""
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(SQL_SETUP)
        return _tables(db)
    finally:
        db.close()


# What a learner's own SQL may do: read and change the in-memory course database, never reach a
# file (ATTACH, VACUUM INTO), change how SQLite behaves (PRAGMA) or load code.
_SQL_ALLOWED = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_INSERT,
    sqlite3.SQLITE_UPDATE,
    sqlite3.SQLITE_DELETE,
    sqlite3.SQLITE_CREATE_TABLE,
    sqlite3.SQLITE_CREATE_INDEX,
    sqlite3.SQLITE_DROP_TABLE,
    sqlite3.SQLITE_DROP_INDEX,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
    sqlite3.SQLITE_TRANSACTION,
    sqlite3.SQLITE_ALTER_TABLE,
}
_SQL_ROWS = 200
_SQL_STEPS = 2_000_000  # VM steps before a runaway query is stopped (a recursive CTE without end)
_SQL_MAX_CHARS = 5000


def run_learner_sql(code: str) -> dict[str, Any]:
    """Run the learner's SQL on a fresh copy of the course database and say what came back."""
    if len(code) > _SQL_MAX_CHARS:
        return {"ok": False, "error": f"That is over {_SQL_MAX_CHARS} characters; keep it to one exercise."}
    db = sqlite3.connect(":memory:")
    steps = [0]

    def authorize(action: int, *_: Any) -> int:
        return sqlite3.SQLITE_OK if action in _SQL_ALLOWED else sqlite3.SQLITE_DENY

    def too_long() -> int:
        steps[0] += 1000
        return 1 if steps[0] > _SQL_STEPS else 0

    try:
        db.executescript(SQL_SETUP)
        db.set_authorizer(authorize)
        db.set_progress_handler(too_long, 1000)
        cursor = None
        statement = ""
        # Split at each ; that really ends a statement: one inside a quoted value does not complete one.
        for piece in re.split(r"(;)", code):
            statement += piece
            if piece == ";" and sqlite3.complete_statement(statement):
                cursor = db.execute(statement)
                statement = ""
        if statement.strip():
            cursor = db.execute(statement)  # the last statement may leave out its ;
        db.set_authorizer(None)
        result: dict[str, Any] = {"ok": True, "tables": _tables(db)}
        if cursor is not None and cursor.description:
            result["cols"] = [c[0] for c in cursor.description]
            result["rows"] = [[_sql_cell(v) for v in row] for row in cursor.fetchmany(_SQL_ROWS)]
            result["reached"] = _reached(result["tables"], {"rows": result["rows"]})
        return result
    except sqlite3.Error as exc:
        message = str(exc)
        if "interrupted" in message:
            message = "the query ran too long and was stopped"
        elif "not authorized" in message:
            message = "that statement is not allowed in the practice database"
        return {"ok": False, "error": message}
    finally:
        db.close()


# ---------------------------------------------------------------- JavaScript and Rust, by hand

# A scene: for a line of the lesson (found by a piece of text only that line contains), the
# executions it shows, each a list of steps:
#   ("var", name, value)  sets a variable   ("frame", name, {var: value})  a call's own variables
#   ("out", text)         prints a line     ("note", text)                 says what happened
#   ("drop", name)        a variable ends
Step = tuple[Any, ...]
Scene = list[tuple[str, list[list[Step]]]]

_JS: dict[str, Scene] = {
    "js-log": [("console.log", [[("out", "Hello, world!"), ("note", "console.log wrote the text to the output")]])],
    "js-variables": [
        ('const name = "Ada";', [[("var", "name", "Ada")]]),
        ("let age = 36;", [[("var", "age", 36)]]),
        ("age += 1;", [[("var", "age", 37), ("note", "age += 1 means age = age + 1")]]),
        ("console.log", [[("out", "Ada is 37")]]),
    ],
    "js-conditions": [
        ("const n = 7;", [[("var", "n", 7)]]),
        ("console.log", [[("note", '7 % 2 is 1, so the test is false and it picks "odd"'), ("out", "odd")]]),
    ],
    "js-loops": [
        ("const nums", [[("var", "nums", [3, 1, 2])]]),
        ("for (const n of nums)", [[("note", "n takes each value of nums in turn")]]),
        (
            "console.log(n * 2);",
            [[("var", "n", 3), ("out", "6")], [("var", "n", 1), ("out", "2")], [("var", "n", 2), ("out", "4")]],
        ),
    ],
    "js-functions": [
        ("function add(a, b) {", [[("var", "add", Fn())]]),
        ("return a + b;", [[("frame", "add", {"a": 2, "b": 3}), ("note", "when called with 2 and 3 it returns 5")]]),
        ("const double", [[("var", "double", Fn("arrow function"))]]),
        ("console.log", [[("out", "5 8")]]),
    ],
    "js-objects": [
        ("const user", [[("var", "user", Obj("object", name="Kim", langs=["js", "rust"]))]]),
        ("user.age = 30;", [[("var", "user", Obj("object", name="Kim", langs=["js", "rust"], age=30))]]),
        ("console.log", [[("note", "3 keys: name, langs and age"), ("out", "Kim 2 3")]]),
    ],
    "js-array-methods": [
        ("const nums", [[("var", "nums", [1, 2, 3, 4])]]),
        ("const evens", [[("var", "evens", [2, 4]), ("note", "filter kept the values where n % 2 === 0")]]),
        ("const total", [[("var", "total", 100), ("note", "map made [10, 20, 30, 40]; reduce added them up")]]),
        ("console.log", [[("out", "[2,4] 100")]]),
    ],
    "js-destructuring": [
        ("const point", [[("var", "point", Obj("object", x=1, y=2))]]),
        ("const { x, y }", [[("var", "x", 1), ("var", "y", 2), ("note", "copied point.x and point.y out")]]),
        ("const moved", [[("var", "moved", Obj("object", x=6, y=2)), ("note", "spread point, then x: 6 won")]]),
        ("console.log", [[("out", '1 2 {"x":6,"y":2}')]]),
    ],
    "js-classes": [
        ("class Counter {", [[("var", "Counter", Cls())]]),
        ("this.#count += 1;", [[("note", "each tick adds 1 to this object's own #count")]]),
        ("const c = new Counter();", [[("var", "c", Obj("Counter", **{"#count": 0}))]]),
        ("c.tick();", [[("var", "c", Obj("Counter", **{"#count": 1}))]]),
        ("console.log", [[("var", "c", Obj("Counter", **{"#count": 2})), ("out", "2")]]),
    ],
    "js-closures": [
        ("function makeCounter() {", [[("var", "makeCounter", Fn())]]),
        ("let count = 0;", [[("frame", "makeCounter", {"count": 0}), ("note", "each call makes a fresh count")]]),
        ("const next = makeCounter();", [[("var", "next", Fn("closure")), ("note", "next still sees count = 0")]]),
        ("next();", [[("note", "count is now 1")]]),
        ("console.log(next(), next());", [[("note", "count went to 2, then 3"), ("out", "2 3")]]),
    ],
    "js-async": [
        ("const wait", [[("var", "wait", Fn("arrow function"))]]),
        ("async function main() {", [[("var", "main", Fn("async function"))]]),
        ("await wait(10);", [[("note", "main pauses here for 10 ms while everything else keeps running")]]),
        ('console.log("done waiting");', [[("out", "done waiting")]]),
        ("main();", [[("note", "calling main starts it; it finishes after the wait")]]),
    ],
    "js-errors": [
        ("JSON.parse", [[("note", "throws: that text is not valid JSON, so the rest of try is skipped")]]),
        ("catch (err)", [[("var", "err", Obj("SyntaxError", name="SyntaxError"))]]),
        ("console.log(err.name);", [[("out", "SyntaxError")]]),
    ],
    "js-generators": [
        ("function* ids() {", [[("var", "ids", Fn("generator function"))]]),
        ("while (true) yield id++;", [[("note", "each next() runs to the next yield and pauses there")]]),
        ("const gen = ids();", [[("var", "gen", Gen()), ("note", "nothing has run yet")]]),
        ("console.log", [[("out", "1 2")]]),
    ],
}

_RUST: dict[str, Scene] = {
    "rs-hello": [('println!("Hello, world!");', [[("out", "Hello, world!")]])],
    "rs-variables": [
        ("let x = 5;", [[("var", "x", 5)]]),
        ("let mut y = x + 1;", [[("var", "y", 6), ("note", "mut: y is allowed to change")]]),
        ("y *= 2;", [[("var", "y", 12)]]),
        ("println!", [[("out", "x = 5, y = 12")]]),
    ],
    "rs-functions": [
        ("fn area(", [[("var", "area", Fn("fn(u32, u32) -> u32"))]]),
        ("    w * h", [[("frame", "area", {"w": 3, "h": 4}), ("note", "no semicolon: 12 is the returned value")]]),
        ("println!", [[("out", "12")]]),
    ],
    "rs-control": [
        (
            "if n % 2 == 0 {",
            [
                [("var", "n", 1), ("note", "1 % 2 is 1: the else branch"), ("out", "1 is odd")],
                [("var", "n", 2), ("note", "2 % 2 is 0: the if branch"), ("out", "2 is even")],
                [("var", "n", 3), ("note", "3 % 2 is 1: the else branch"), ("out", "3 is odd")],
            ],
        ),
    ],
    "rs-vec": [
        ("let mut names", [[("var", "names", ["ada"])]]),
        ("names.push", [[("var", "names", ["ada", "ben"])]]),
        ("println!", [[("out", '["ada", "ben"] 2')]]),
    ],
    "rs-borrowing": [
        ("    s.to_uppercase()", [[("frame", "shout", {"s": "hi"}), ("note", "s is borrowed; a new String is made")]]),
        ("let word", [[("var", "word", "hi")]]),
        ("let loud", [[("var", "loud", "HI"), ("note", "&word lent it: word still belongs to main")]]),
        ("println!", [[("out", "hi HI")]]),
    ],
    "rs-structs": [
        ("struct Rect {", [[("var", "Rect", Cls("struct"))]]),
        ("self.w * self.h", [[("frame", "area", {"self": Obj("Rect", w=2.0, h=3.5)}), ("note", "2.0 x 3.5 = 7")]]),
        ("let r = Rect", [[("var", "r", Obj("Rect", w=2.0, h=3.5))]]),
        ("println!", [[("out", "7")]]),
    ],
    "rs-enums": [
        ("enum Shape {", [[("var", "Shape", Cls("enum"))]]),
        ("Shape::Square(a) => a * a,", [[("frame", "area", {"a": 3.0}), ("note", "matched Square, so a = 3.0")]]),
        ("println!", [[("out", "9")]]),
    ],
    "rs-option": [
        ("v.iter()", [[("frame", "first_even", {"v": [3, 5, 8]}), ("note", "8 is the first even: Some(8)")]]),
        ('Some(n) => println!("found {n}"),', [[("var", "n", 8), ("out", "found 8")]]),
    ],
    "rs-result": [
        ("Ok(a.parse", [[("note", 'with "x" the parse fails and ? returns that Err at once')]]),
        ('println!("{:?}"', [[("out", "Ok(42)")]]),
        ('println!("{}", parse_sum', [[("out", "true")]]),
    ],
    "rs-traits": [
        ("struct Dog;", [[("var", "Dog", Cls("struct"))]]),
        ("impl Speak for Dog {", [[("note", "Dog keeps the Speak promise")]]),
        ("println!", [[("out", "woof")]]),
    ],
    "rs-iterators": [
        (".filter(", [[("var", "evens", [2, 4, 6, 8, 10]), ("note", "only even numbers pass")]]),
        (".map(", [[("var", "squares", [4, 16, 36, 64, 100]), ("note", "each one squared")]]),
        (".sum();", [[("var", "total", 220)]]),
        ("println!", [[("out", "220")]]),
    ],
    "rs-generics": [
        ("best = item;", [[("frame", "largest", {"best": 9}), ("note", "9 beat 3; 2 does not beat 9")]]),
        ("println!", [[("out", "9 1.5")]]),
    ],
    "rs-lifetimes": [
        ("if a.len()", [[("frame", "longer", {"a": "rust", "b": "go"}), ("note", "4 letters beat 2: returns a")]]),
        ("println!", [[("out", "rust")]]),
    ],
    "rs-hashmap": [
        ("let mut counts", [[("var", "counts", {})]]),
        (
            "or_insert(0) += 1;",
            [
                [("var", "counts", {"a": 1})],
                [("var", "counts", {"a": 1, "b": 1})],
                [("var", "counts", {"a": 2, "b": 1})],
                [("var", "counts", {"a": 2, "b": 1, "c": 1})],
                [("var", "counts", {"a": 3, "b": 1, "c": 1})],
            ],
        ),
        ("println!", [[("out", "3")]]),
    ],
    "rs-threads": [
        ("thread::spawn", [[("note", "three threads start, computing 10, 20 and 30")]]),
        ("let sum", [[("var", "sum", 60), ("note", "join waited for each thread")]]),
        ("println!", [[("out", "60")]]),
    ],
}


def _scene_runs(code: str, scene: Scene, lang: str) -> list[list[Execution]]:
    lines = code.split("\n")
    runs: list[list[Execution]] = [[] for _ in lines]
    state: dict[str, dict[str, Any]] = {}
    seq = 0
    for marker, executions in scene:
        matches = [i for i, line in enumerate(lines) if marker in line]
        if len(matches) != 1:
            raise ValueError(f"scene marker {marker!r} matches {len(matches)} lines")
        for steps in executions:
            record: Execution = {"seq": seq, "out": []}
            seq += 1
            for step in steps:
                kind = step[0]
                if kind == "var":
                    state[step[1]] = box(step[1], step[2], lang)
                elif kind == "drop":
                    state.pop(step[1], None)
                elif kind == "out":
                    record["out"].append(step[1])
                elif kind == "note":
                    record["note"] = step[1]
                elif kind == "frame":
                    record["frame"] = {"name": step[1], "vars": [box(k, v, lang) for k, v in step[2].items()]}
            record["vars"] = list(state.values())
            runs[matches[0]].append(record)
    return runs


@functools.cache
def lesson_visuals() -> dict[str, list[list[Execution]]]:
    """Every lesson's runs, by lesson id. Built once: the lessons never change while running."""
    visuals: dict[str, list[list[Execution]]] = {}
    for lesson in COURSE["python"]:
        visuals[lesson.id] = trace_python(lesson.code)
    for lesson in COURSE["sql"]:
        visuals[lesson.id] = trace_sql(lesson.code)
    for lesson in COURSE["javascript"]:
        visuals[lesson.id] = _scene_runs(lesson.code, _JS.get(lesson.id, []), "javascript")
    for lesson in COURSE["rust"]:
        visuals[lesson.id] = _scene_runs(lesson.code, _RUST.get(lesson.id, []), "rust")
    return visuals


def printed_in_order(runs: list[list[Execution]]) -> list[str]:
    """Everything the runs print, in the order it was printed."""
    executions = sorted((run for line in runs for run in line if run.get("seq", -1) >= 0), key=lambda r: r["seq"])
    return [text for run in executions for text in run["out"]]
