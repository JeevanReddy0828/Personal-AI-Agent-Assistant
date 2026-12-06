from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from test_webpicture import JPEG, Web, page

import laptop_agent.webui as webui
from laptop_agent.safety import ApprovalGate
from laptop_agent.tools.webpicture import WebPictureTool


class PictureApiTests(unittest.TestCase):
    """/api/picture against a live server, with Commons answered from fixtures."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://{webui.HOST}:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        webui._PICTURES = None

    def use(self, web: Web, gate: ApprovalGate | None = None) -> None:
        webui._PICTURES = WebPictureTool(
            webui._CONFIG.data_dir / "images", transport=web.get, fetch=web.fetch, approval_gate=gate
        )

    def call(self, path: str, payload: dict | None = None) -> tuple[str, bytes]:
        request = urllib.request.Request(
            self.base + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "X-Jarvis-Token": webui._API_TOKEN},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return str(response.headers.get("Content-Type")), response.read()

    def test_a_found_picture_is_served_from_the_images_route(self) -> None:
        self.use(Web([page(1)]))
        _, body = self.call("/api/picture", {"query": "red fox in the web route test"})
        data = json.loads(body)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["credit"], "Ann & Bo")
        kind, picture = self.call("/api/image?name=" + data["name"])
        self.assertEqual((kind, picture), ("image/jpeg", JPEG))

    def test_a_refused_lookup_says_so(self) -> None:
        self.use(Web([page(1)]), ApprovalGate(ask=lambda request: False))
        data = json.loads(self.call("/api/picture", {"query": "a fox nobody may look up"})[1])
        self.assertFalse(data["ok"])
        self.assertIn("blocked", data["message"])

    def test_a_personal_account_may_ask_for_a_picture(self) -> None:
        self.assertIn("/api/picture", webui._PERSONAL_ROUTES)


if __name__ == "__main__":
    unittest.main()
