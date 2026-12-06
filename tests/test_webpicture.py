from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from laptop_agent.safety import ApprovalDenied, ApprovalGate, RiskLevel
from laptop_agent.tools.webpicture import MAX_BYTES, WebPictureTool

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
THUMB = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Fox.jpg/800px-Fox.jpg"


def page(index: int, mime: str = "image/jpeg", thumb: str = THUMB, source: str = "") -> dict:
    return {
        "index": index,
        "title": "File:Red_fox_in_snow.jpg",
        "imageinfo": [
            {
                "mime": mime,
                "thumburl": thumb,
                "url": thumb,
                "descriptionurl": source or "https://commons.wikimedia.org/wiki/File:Red_fox_in_snow.jpg",
                "extmetadata": {
                    "Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:Ann">Ann &amp; Bo</a>'},
                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                },
            }
        ],
    }


class Web:
    """A Commons API and media host that answer from fixtures and count every call."""

    def __init__(self, pages: list[dict], body: bytes = JPEG, kind: str = "image/jpeg") -> None:
        self.pages, self.body, self.kind = pages, body, kind
        self.searches: list[str] = []
        self.fetched: list[str] = []

    def get(self, url: str) -> dict:
        self.searches.append(url)
        return {"query": {"pages": {str(i): p for i, p in enumerate(self.pages)}}}

    def fetch(self, url: str) -> tuple[str, bytes]:
        self.fetched.append(url)
        return self.kind, self.body


class WebPictureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())

    def tool(self, web: Web, gate: ApprovalGate | None = None) -> WebPictureTool:
        return WebPictureTool(self.dir, transport=web.get, fetch=web.fetch, approval_gate=gate)

    def test_a_found_picture_is_saved_with_its_credit(self) -> None:
        # The first result is a vector file the page cannot use, so the second is taken.
        web = Web([page(1, mime="image/svg+xml"), page(2)])
        result = self.tool(web).find("red fox")
        self.assertTrue(result.ok, result.message)
        self.assertRegex(result.data["name"], r"^web-[0-9a-f]{16}\.jpg$")
        self.assertEqual((self.dir / result.data["name"]).read_bytes(), JPEG)
        self.assertEqual(result.data["title"], "Red fox in snow")
        self.assertEqual(result.data["credit"], "Ann & Bo")
        self.assertEqual(result.data["license"], "CC BY-SA 4.0")
        self.assertEqual(result.data["source"], "https://commons.wikimedia.org/wiki/File:Red_fox_in_snow.jpg")
        self.assertIn("filetype%3Abitmap", web.searches[0])

    def test_only_wikimedia_media_hosts_are_ever_fetched(self) -> None:
        for url in (
            "https://evil.example/fox.jpg",
            "http://thumb.wikimedia.org/fox.jpg",
            "https://thumb.wikimedia.org:8443/fox.jpg",
            "https://thumb.wikimedia.org.evil.example/fox.jpg",
            "file:///C:/Windows/win.ini",
        ):
            with self.subTest(url=url):
                web = Web([page(1, thumb=url)])
                self.assertFalse(self.tool(web).find("fox " + url).ok)
                self.assertEqual(web.fetched, [])

    def test_a_source_link_off_commons_is_dropped(self) -> None:
        web = Web([page(1, source="https://evil.example/wiki/File:Fox.jpg")])
        self.assertEqual(self.tool(web).find("fox").data["source"], "")

    def test_a_body_that_is_not_the_picture_it_claims_is_refused(self) -> None:
        for kind, body in (
            ("text/html", b"<html>login</html>"),
            ("image/jpeg", b"<html>not a jpeg</html>"),
            ("image/jpeg", JPEG + b"\x00" * MAX_BYTES),
        ):
            with self.subTest(kind=kind, size=len(body)):
                web = Web([page(1)], body=body, kind=kind)
                self.assertFalse(self.tool(web).find(f"fox {kind} {len(body)}").ok)
        self.assertEqual([p.name for p in self.dir.iterdir()], [])

    def test_a_query_already_fetched_is_answered_from_disk(self) -> None:
        asked: list[object] = []
        gate = ApprovalGate(ask=lambda request: asked.append(request.risk) or True)
        web = Web([page(1)])
        first = self.tool(web, gate).find("Red  Fox")
        again = self.tool(web, gate).find("red fox")
        self.assertEqual(first.data, again.data)
        self.assertEqual(len(web.searches), 1)
        self.assertEqual(asked, [RiskLevel.MEDIUM])

    def test_a_refused_lookup_never_reaches_the_network(self) -> None:
        web = Web([page(1)])
        with self.assertRaises(ApprovalDenied):
            self.tool(web, ApprovalGate(ask=lambda request: False)).find("fox")
        self.assertEqual(web.searches, [])

    def test_an_unreachable_commons_is_a_failure_not_a_crash(self) -> None:
        def down(url: str) -> dict:
            raise OSError("network unreachable")

        result = WebPictureTool(self.dir, transport=down, fetch=Web([]).fetch).find("fox")
        self.assertFalse(result.ok)
        self.assertIn("Wikimedia Commons", result.message)

    def test_an_empty_query_asks_what(self) -> None:
        web = Web([page(1)])
        self.assertFalse(self.tool(web).find("   ").ok)
        self.assertEqual(web.searches, [])


if __name__ == "__main__":
    unittest.main()
