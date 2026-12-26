"""contract/api.json against both sides: the server's code and the page's.

The page and the server are edited apart, and nothing said when they stopped agreeing: the
server sent agent mode an approval request the page never showed. Both sides are read here
(webui.py as a syntax tree, the page as the text a browser gets), so neither can gain, lose or
rename a route or a stream event without the contract saying so.
"""

from __future__ import annotations

import ast
import json
import re
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import laptop_agent.webui as webui
from laptop_agent.accounts import AccountStore
from laptop_agent.sessions import SessionStore
from laptop_agent.webui_page import PAGE, SIGNIN_PAGE

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((ROOT / "contract" / "api.json").read_text(encoding="utf-8"))
SERVER = Path(webui.__file__).read_text(encoding="utf-8")
FUNCTIONS = {node.name: node for node in ast.walk(ast.parse(SERVER)) if isinstance(node, ast.FunctionDef)}
PAGES = "\n".join((PAGE, SIGNIN_PAGE, webui._UNLOCK_PAGE))
ROUTE = re.compile(r"/(?:(?:api|auth)/[a-z/-]+|index\.html)?")


def path_tests(function: ast.AST) -> list[tuple[ast.Compare, set[str]]]:
    """Each comparison in a dispatcher that names routes, with the routes it names."""
    found = []
    for node in ast.walk(function):
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.Eq, ast.In)):
            names = {
                leaf.value
                for leaf in ast.walk(node.comparators[0])
                if isinstance(leaf, ast.Constant) and isinstance(leaf.value, str) and ROUTE.fullmatch(leaf.value)
            }
            if names:
                found.append((node, names))
    return found


def server_routes() -> set[str]:
    dispatchers = (("GET", "_do_get"), ("POST", "_do_post"), ("POST", "_dispatch_post"))
    return {
        f"{method} {path}" for method, name in dispatchers for _, paths in path_tests(FUNCTIONS[name]) for path in paths
    }


def page_routes() -> set[str]:
    """Every route the page asks for. A path is a GET unless its own call names a method."""
    calls = set()
    for match in re.finditer(r"""['"`(](/(?:api|auth)/[a-z/-]*[a-z])(?=['"`?)])""", PAGES):
        method = re.match(r"[^;)]*?method:\s*['\"](\w+)", PAGES[match.end() :])
        calls.add(f"{method[1] if method else 'GET'} {match[1]}")
    # google_auth.js: post('start', …) adds the last part of the path at run time.
    calls |= {f"POST /auth/google/{name}" for name in re.findall(r"\bpost\('([a-z]+)'", PAGES)}
    return calls


def stream_handlers() -> dict[str, ast.FunctionDef]:
    """The function answering each route that streams, found through the dispatcher."""
    found = {}
    for node in ast.walk(FUNCTIONS["_dispatch_post"]):
        if not isinstance(node, ast.If):
            continue
        for _, paths in path_tests(node.test):
            called = [
                n.func.attr for n in ast.walk(node.body[0]) if isinstance(n, ast.Call) and hasattr(n.func, "attr")
            ]
            for name in called:
                if name in FUNCTIONS and "text/event-stream" in ast.unparse(FUNCTIONS[name]):
                    found[f"POST {paths.pop()}"] = FUNCTIONS[name]
    return found


def events_sent(function: ast.FunctionDef) -> set[tuple[str, tuple[str, ...]]]:
    """(type, its fields) for every event a handler can send."""
    sources: list[ast.AST] = [function]
    if "_approval_bridge" in ast.unparse(function):
        sources.append(FUNCTIONS["_approval_bridge"])
    found = set()
    for source in sources:
        for node in ast.walk(source):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "emit"):
                continue
            keys = [ast.literal_eval(key) for key in node.args[0].keys]  # type: ignore[attr-defined]
            kind = ast.literal_eval(node.args[0].values[keys.index("type")])  # type: ignore[attr-defined]
            found.add((kind, tuple(sorted(set(keys) - {"type"}))))
    return found


def page_reader(route: str) -> str:
    """The page's code from asking for a stream to its next request: the reader of that stream."""
    start = PAGE.index(f"fetch('{route.split()[1]}'")
    end = PAGE.find("fetch('", start + 7)
    return PAGE[start:end]


class RouteTests(unittest.TestCase):
    def test_the_contract_lists_exactly_the_routes_the_server_answers(self) -> None:
        self.assertEqual(sorted(CONTRACT["routes"]), sorted(server_routes()))

    def test_the_page_asks_only_for_routes_marked_as_its_own(self) -> None:
        marked = {route for route, entry in CONTRACT["routes"].items() if entry["page"]}
        self.assertEqual(sorted(marked), sorted(page_routes() | {"GET /"}))

    def test_personal_routes_match_the_servers_allow_list(self) -> None:
        for route, entry in CONTRACT["routes"].items():
            path = route.split()[1]
            with self.subTest(route=route):
                self.assertIn(entry["who"], {"anyone", "personal", "dev"})
                if entry["who"] != "anyone":
                    self.assertEqual(entry["who"] == "personal", path in webui._PERSONAL_ROUTES)


class SignedOutTests(unittest.TestCase):
    """`anyone` is asked of the running server: with accounts on and no session, those routes
    answer for themselves and every other one says to sign in."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        accounts = AccountStore(Path(scratch.name) / "accounts.json", cost=(2**10, 8, 1))
        accounts.create("owner", "dev", "correct horse battery")
        for name, value in (
            ("ACCOUNTS", accounts),
            ("SESSIONS", SessionStore(Path(scratch.name) / "sessions.json")),
        ):
            patcher = patch.object(webui, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_only_routes_marked_anyone_answer_without_a_sign_in(self) -> None:
        for route, entry in CONTRACT["routes"].items():
            method, path = route.split()
            connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
            headers = {"X-Jarvis-Token": webui._API_TOKEN, "Content-Type": "application/json"}
            connection.request(method, path, b"{}" if method == "POST" else None, headers)
            reply = connection.getresponse()
            body = reply.read()
            connection.close()
            asked = reply.status == 401 and (b'"signin": true' in body or b"<html" in body)
            with self.subTest(route=route, status=reply.status):
                self.assertEqual(asked, entry["who"] != "anyone")


class StreamTests(unittest.TestCase):
    def test_every_streaming_route_is_in_the_contract(self) -> None:
        self.assertEqual(sorted(CONTRACT["streams"]), sorted(stream_handlers()))

    def test_each_stream_sends_exactly_the_events_listed(self) -> None:
        for route, handler in stream_handlers().items():
            listed = {(kind, tuple(sorted(CONTRACT["events"][kind]))) for kind in CONTRACT["streams"][route]}
            with self.subTest(route=route):
                self.assertEqual(events_sent(handler), listed)

    def test_the_page_handles_every_event_not_marked_ignored(self) -> None:
        for route, events in CONTRACT["streams"].items():
            self.assertLessEqual(set(events.values()), {"handled", "ignored"})
            handled = {kind for kind, page in events.items() if page == "handled"}
            with self.subTest(route=route):
                self.assertEqual(set(re.findall(r"ev\.type==='([a-z]+)'", page_reader(route))), handled)

    def test_the_page_reads_only_fields_an_event_has(self) -> None:
        for route, events in CONTRACT["streams"].items():
            fields = {field for kind in events for field in CONTRACT["events"][kind]} | {"type"}
            with self.subTest(route=route):
                self.assertLessEqual(set(re.findall(r"\bev\.(\w+)", page_reader(route))), fields)


class HeaderAndInputTests(unittest.TestCase):
    def test_both_sides_use_the_headers_listed(self) -> None:
        listed = sorted(CONTRACT["headers"])
        self.assertEqual(sorted(set(re.findall(r"X-Jarvis-\w+", SERVER))), listed)
        self.assertEqual(sorted(set(re.findall(r"X-Jarvis-\w+", PAGE))), listed)

    def test_the_server_fills_exactly_the_inputs_the_page_asks_for(self) -> None:
        listed = sorted(CONTRACT["page_inputs"])
        self.assertEqual(sorted(set(re.findall(r"\{\{([A-Z_]+)\}\}", PAGE))), listed)
        self.assertEqual(re.findall(rb"\{\{[A-Z_]+\}\}", webui._rendered_page()[0]), [])


if __name__ == "__main__":
    unittest.main()
