from __future__ import annotations

import importlib
import io
import json
import os
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

PASSCODE = "test-passcode-123"


def _reload_webui(**env: str):
    """Import webui with a given environment. HOST and the passcode are read at import."""
    saved = {
        key: os.environ.get(key) for key in ("LAPTOP_AGENT_HOST", "LAPTOP_AGENT_PORT", "LAPTOP_AGENT_LAN_PASSCODE")
    }
    for key, value in env.items():
        os.environ[key] = value
    for key in saved:
        if key not in env:
            os.environ.pop(key, None)
    try:
        import laptop_agent.webui as webui

        return importlib.reload(webui)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class BindGuardTests(unittest.TestCase):
    """Binding to the network hands anyone on the same wifi a page carrying the API token,
    which is shell, files and mail on this laptop. It is refused without a passcode."""

    @classmethod
    def tearDownClass(cls):
        _reload_webui()  # leave the module back on its loopback defaults

    def test_a_network_bind_without_a_passcode_is_refused(self) -> None:
        with self.assertRaises(ValueError) as caught:
            _reload_webui(LAPTOP_AGENT_HOST="0.0.0.0")
        self.assertIn("LAPTOP_AGENT_LAN_PASSCODE", str(caught.exception))

    def test_a_short_passcode_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            _reload_webui(LAPTOP_AGENT_HOST="0.0.0.0", LAPTOP_AGENT_LAN_PASSCODE="abc")

    def test_loopback_needs_no_passcode(self) -> None:
        webui = _reload_webui(LAPTOP_AGENT_HOST="127.0.0.1")
        self.assertFalse(webui.LAN_MODE)


class AddressLiteralTests(unittest.TestCase):
    """Only an IP is accepted as a Host in LAN mode. DNS rebinding needs a name the
    attacker controls, so names stay refused."""

    def setUp(self) -> None:
        self.webui = _reload_webui(LAPTOP_AGENT_HOST="127.0.0.1")

    def test_an_ip_is_an_address_literal(self) -> None:
        self.assertTrue(self.webui._is_address_literal("192.168.4.68:8770"))
        self.assertTrue(self.webui._is_address_literal("10.0.0.2"))
        self.assertTrue(self.webui._is_address_literal("[::1]:8770"))

    def test_a_name_is_not(self) -> None:
        self.assertFalse(self.webui._is_address_literal("evil.example.com:8770"))
        self.assertFalse(self.webui._is_address_literal("jarvis.local:8770"))
        self.assertFalse(self.webui._is_address_literal(""))


class LanGateTests(unittest.TestCase):
    """A device that is not this machine must present the passcode before it is served
    anything at all."""

    @classmethod
    def setUpClass(cls):
        cls.webui = _reload_webui(LAPTOP_AGENT_HOST="0.0.0.0", LAPTOP_AGENT_LAN_PASSCODE=PASSCODE)
        cls.metrics = patch.object(
            cls.webui, "system_metrics", return_value={"cpu_percent": 1, "ram_percent": 2, "gpus": []}
        )
        cls.metrics.start()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.webui.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.metrics.stop()
        _reload_webui()

    def setUp(self) -> None:
        self.webui._LAN_SESSIONS.clear()
        self.webui._LAN_FAILURES.clear()
        # The test server is reached over loopback, which the gate correctly treats as
        # this machine. Every case below is about a device that is NOT this machine.
        remote = patch.object(self.webui.Handler, "_client_is_local", lambda self: False)
        remote.start()
        self.addCleanup(remote.stop)

    def request(self, path="/", method="GET", body=None, host=None, cookie=None):
        host = host or f"192.168.4.68:{self.port}"
        headers = {"Host": host}
        if cookie:
            headers["Cookie"] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = f"http://127.0.0.1:{self.port}{path}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            with exc:  # else Python warns about the unclosed error response
                return exc.code, exc.read(), exc.headers

    def test_a_new_device_gets_the_unlock_page_not_the_app(self) -> None:
        status, body, headers = self.request("/")
        self.assertEqual(status, 401)
        self.assertIn(b"Passcode", body)
        self.assertNotIn(b"J.A.R.V.I.S", body, "the lock screen must not say what it guards")
        self.assertEqual(headers.get("Cache-Control"), "no-store")

    def test_an_api_call_without_the_passcode_is_refused(self) -> None:
        status, _body, _ = self.request("/api/health")
        self.assertEqual(status, 401)

    def test_the_wrong_passcode_is_refused(self) -> None:
        status, _body, _ = self.request("/api/pair", method="POST", body={"passcode": "nope"})
        self.assertEqual(status, 403)

    def test_a_body_that_is_not_an_object_is_a_wrong_passcode(self) -> None:
        """`[]` is valid JSON with no .get: the handler thread died and the phone got no answer."""
        status, _body, _ = self.request("/api/pair", method="POST", body=["x"])
        self.assertEqual(status, 403)
        self.assertEqual(sum(self.webui._LAN_FAILURES.values()), 1, "it counts as a guess")

    def test_a_guess_with_an_accent_is_answered_and_counted(self) -> None:
        """compare_digest raises on a non-ASCII str: the guess was never answered or counted."""
        status, _body, _ = self.request("/api/pair", method="POST", body={"passcode": "pässwörd"})
        self.assertEqual(status, 403)
        self.assertEqual(sum(self.webui._LAN_FAILURES.values()), 1)

    def test_the_right_passcode_opens_the_app(self) -> None:
        status, _body, headers = self.request("/api/pair", method="POST", body={"passcode": PASSCODE})
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

        status, body, _ = self.request("/", cookie=cookie.split(";")[0])
        self.assertEqual(status, 200)
        self.assertIn(b"J.A.R.V.I.S", body)

    def test_a_named_host_is_refused_even_with_a_session(self) -> None:
        """DNS rebinding: a name the attacker controls, resolved to this machine."""
        _s, _b, headers = self.request("/api/pair", method="POST", body={"passcode": PASSCODE})
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        status, _body, _ = self.request("/api/health", host=f"evil.example.com:{self.port}", cookie=cookie)
        self.assertEqual(status, 403)

    def test_guessing_is_rate_limited(self) -> None:
        for _ in range(10):
            self.request("/api/pair", method="POST", body={"passcode": "nope"})
        status, body, _ = self.request("/api/pair", method="POST", body={"passcode": PASSCODE})
        self.assertEqual(status, 429, "a correct passcode after 10 failures should still be locked out")
        self.assertIn(b"Too many attempts", body)

    def _paired_token(self) -> tuple[str, str]:
        _s, _b, headers = self.request("/api/pair", method="POST", body={"passcode": PASSCODE})
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        return cookie, cookie.partition("=")[2]

    def test_the_session_cookie_says_how_long_it_lasts(self) -> None:
        _s, _b, headers = self.request("/api/pair", method="POST", body={"passcode": PASSCODE})
        self.assertIn(f"Max-Age={self.webui._LAN_SESSION_LIFETIME}", headers.get("Set-Cookie", ""))

    def test_a_session_ends_after_its_lifetime(self) -> None:
        cookie, token = self._paired_token()
        now = time.monotonic()
        self.webui._LAN_SESSIONS[token] = (now - self.webui._LAN_SESSION_LIFETIME - 1, now)
        status, _body, _ = self.request("/api/health", cookie=cookie)
        self.assertEqual(status, 401, "a month-old session is still in use daily, yet it must end")
        self.assertNotIn(token, self.webui._LAN_SESSIONS)

    def test_an_idle_session_ends(self) -> None:
        cookie, token = self._paired_token()
        now = time.monotonic()
        self.webui._LAN_SESSIONS[token] = (now, now - self.webui._LAN_SESSION_IDLE - 1)
        status, _body, _ = self.request("/api/health", cookie=cookie)
        self.assertEqual(status, 401)

    def test_using_a_session_keeps_it_alive(self) -> None:
        cookie, token = self._paired_token()
        now = time.monotonic()
        self.webui._LAN_SESSIONS[token] = (now, now - self.webui._LAN_SESSION_IDLE + 60)
        status, _body, _ = self.request("/api/health", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(self.webui._LAN_SESSIONS[token][1], now)

    def test_sessions_are_capped(self) -> None:
        now = time.monotonic()
        for n in range(self.webui._LAN_MAX_SESSIONS):
            self.webui._LAN_SESSIONS[f"old-{n}"] = (now, now - 1000 + n)
        cookie, token = self._paired_token()
        self.assertLessEqual(len(self.webui._LAN_SESSIONS), self.webui._LAN_MAX_SESSIONS)
        self.assertNotIn("old-0", self.webui._LAN_SESSIONS, "the least recently used one goes")
        status, _body, _ = self.request("/api/health", cookie=cookie)
        self.assertEqual(status, 200)


class PairBurstTests(unittest.TestCase):
    """Every guess must be counted before it is compared. The count used to be checked and
    only raised after a failed compare, so a burst of concurrent POSTs all read zero and each
    got a free guess past the limit of 10."""

    @classmethod
    def setUpClass(cls):
        cls.webui = _reload_webui(LAPTOP_AGENT_HOST="0.0.0.0", LAPTOP_AGENT_LAN_PASSCODE=PASSCODE)

    @classmethod
    def tearDownClass(cls):
        _reload_webui()

    def test_a_concurrent_burst_gets_at_most_ten_guesses(self) -> None:
        webui = self.webui
        webui._LAN_FAILURES.clear()
        burst = 30
        barrier = threading.Barrier(burst)
        compares: list[int] = []
        statuses: list[int] = []
        lock = threading.Lock()
        real_same_secret = webui._same_secret

        def slow_compare(supplied: str, expected: str) -> bool:
            with lock:
                compares.append(1)
            time.sleep(0.3)  # widen the window between the check and the count
            return real_same_secret(supplied, expected)

        def guess() -> None:
            handler = webui.Handler.__new__(webui.Handler)
            handler.client_address = ("192.168.4.99", 5555)
            body = json.dumps({"passcode": "wrong-guess"}).encode("utf-8")
            handler.headers = {"Content-Length": str(len(body))}
            handler.rfile = io.BytesIO(body)
            handler._body_read = 0

            def record(status: int, _payload: dict, **_kw: object) -> None:
                with lock:
                    statuses.append(status)

            handler._json = record
            barrier.wait()
            handler._pair()

        with patch.object(webui, "_same_secret", slow_compare):
            threads = [threading.Thread(target=guess) for _ in range(burst)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertLessEqual(len(compares), 10, f"{len(compares)} guesses were compared")
        self.assertEqual(statuses.count(403), len(compares))
        self.assertEqual(statuses.count(429), burst - len(compares))
        self.assertEqual(webui._LAN_FAILURES["192.168.4.99"], 10)


class SocketTimeoutTests(unittest.TestCase):
    """A client that sends half a request held a handler thread forever: the handler had no
    socket timeout, so the request line was waited for without end."""

    def test_the_handler_has_a_socket_timeout(self) -> None:
        import laptop_agent.webui as webui

        self.assertIsNotNone(webui.Handler.timeout)
        self.assertLessEqual(webui.Handler.timeout, 60)

    def test_a_partial_request_is_dropped(self) -> None:
        import laptop_agent.webui as webui

        with patch.object(webui.Handler, "timeout", 0.5):
            server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with socket.create_connection(("127.0.0.1", server.server_port), timeout=10) as client:
                    client.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n")
                    started = time.monotonic()
                    self.assertEqual(client.recv(1024), b"", "the server should close the connection")
                    self.assertLess(time.monotonic() - started, 5)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def _serve(self, webui, payload: bytes):
        def do_GET(handler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        return server, thread, do_GET

    def test_a_response_write_is_not_bounded_by_the_request_timeout(self) -> None:
        """The timeout bounded the response write too, and `sendall` counts it over the whole
        buffer: a recording or document sent to a slow phone was dropped mid-download.
        Windows loopback buffers more than 64 MB, so this reads the socket's timeout while
        the response is written rather than starving a real download."""
        import laptop_agent.webui as webui

        seen: list[float | None] = []
        with patch.object(webui.Handler, "timeout", 0.3):
            server, thread, write = self._serve(webui, b"ok")

            def do_GET(handler) -> None:
                seen.append(handler.connection.gettimeout())
                write(handler)

            with patch.object(webui.Handler, "do_GET", do_GET):
                thread.start()
                try:
                    with socket.create_connection(("127.0.0.1", server.server_port), timeout=10) as client:
                        client.sendall(b"GET /big HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                        while client.recv(1024):
                            pass
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()
        self.assertEqual(seen, [None])

    def test_an_idle_keep_alive_connection_is_still_dropped(self) -> None:
        import laptop_agent.webui as webui

        with patch.object(webui.Handler, "timeout", 0.5), patch.object(webui.Handler, "protocol_version", "HTTP/1.1"):
            server, thread, do_GET = self._serve(webui, b"ok")
            with patch.object(webui.Handler, "do_GET", do_GET):
                thread.start()
                try:
                    with socket.create_connection(("127.0.0.1", server.server_port), timeout=10) as client:
                        client.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                        received = b""
                        while not received.endswith(b"ok"):
                            received += client.recv(1024)
                        started = time.monotonic()
                        self.assertEqual(client.recv(1024), b"", "the server should close an idle connection")
                        self.assertLess(time.monotonic() - started, 5)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()


class ThisMachineTests(unittest.TestCase):
    """The laptop itself never sees the lock screen, LAN mode or not."""

    @classmethod
    def setUpClass(cls):
        cls.webui = _reload_webui(LAPTOP_AGENT_HOST="0.0.0.0", LAPTOP_AGENT_LAN_PASSCODE=PASSCODE)
        cls.metrics = patch.object(
            cls.webui, "system_metrics", return_value={"cpu_percent": 1, "ram_percent": 2, "gpus": []}
        )
        cls.metrics.start()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cls.webui.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.metrics.stop()
        _reload_webui()

    def test_loopback_is_served_without_a_passcode(self) -> None:
        self.webui._LAN_SESSIONS.clear()
        port = self.server.server_port
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health", headers={"Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(req, timeout=20) as response:
            self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()
