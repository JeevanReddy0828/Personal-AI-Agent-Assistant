from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import laptop_agent.webui as webui
from laptop_agent import previews
from laptop_agent.failures import FAILURES
from laptop_agent.previews import document_preview

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def docx(path: Path, *paragraphs: str) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{p[:4]}</w:t></w:r><w:r><w:t>{p[4:]}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {W}><w:body>{body}<w:p/></w:body></w:document>")
    return path


def pptx(path: Path, slides: dict[int, list[str]]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for number, lines in slides.items():
            paras = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in lines)
            archive.writestr(
                f"ppt/slides/slide{number}.xml", f"<p:sld {A} xmlns:p='p'><a:txBody>{paras}</a:txBody></p:sld>"
            )
        archive.writestr("ppt/slides/_rels/slide1.xml.rels", "<Relationships/>")
    return path


class ReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_word_file_is_its_paragraphs_with_runs_joined_and_empties_dropped(self) -> None:
        found = document_preview(docx(self.tmp / "plan.docx", "Quarterly plan", "Ship the calendar"))
        self.assertEqual(
            found, {"kind": "paragraphs", "paragraphs": ["Quarterly plan", "Ship the calendar"], "more": False}
        )

    def test_slides_come_in_number_order_not_name_order(self) -> None:
        found = document_preview(pptx(self.tmp / "deck.pptx", {10: ["Ten"], 2: ["Two", "two b"], 1: ["One"]}))
        self.assertEqual(found["slides"], [["One"], ["Two", "two b"], ["Ten"]])

    def test_a_long_file_stops_at_the_limit_and_says_so(self) -> None:
        with patch.object(previews, "MAX_BLOCKS", 2):
            found = document_preview(docx(self.tmp / "long.docx", "one para", "two para", "three para"))
        self.assertEqual((len(found["paragraphs"]), found["more"]), (2, True))

    def test_an_oversized_part_or_a_broken_file_is_refused_and_recorded(self) -> None:
        FAILURES.clear()
        with patch.object(previews, "MAX_PART", 10):
            self.assertEqual(document_preview(docx(self.tmp / "big.docx", "a long paragraph"))["kind"], "none")
        (self.tmp / "broken.docx").write_bytes(b"not a zip")
        self.assertEqual(document_preview(self.tmp / "broken.docx")["kind"], "none")
        self.assertEqual([entry["where"] for entry in FAILURES.recent(2)], ["preview/document", "preview/document"])

    def test_another_kind_has_no_preview(self) -> None:
        with zipfile.ZipFile(self.tmp / "notes.zip", "w") as archive:
            archive.writestr("a.txt", "x")
        self.assertEqual(document_preview(self.tmp / "notes.zip")["kind"], "none")


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.documents = webui._CONFIG.data_dir / "documents"
        cls.documents.mkdir(parents=True, exist_ok=True)
        (cls.documents / "preview-test.pdf").write_bytes(b"%PDF-1.4 test")
        (cls.documents / "preview-test.md").write_text("# Notes", encoding="utf-8")
        docx(cls.documents / "preview-test.docx", "Hello from Word")
        cls.server = ThreadingHTTPServer((webui.HOST, 0), webui.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://{webui.HOST}:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        for name in ("preview-test.pdf", "preview-test.md", "preview-test.docx"):
            (cls.documents / name).unlink(missing_ok=True)

    def get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        try:
            with urllib.request.urlopen(self.base + path, timeout=15) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_a_pdf_asked_to_view_is_inline_and_frameable_by_this_page_only(self) -> None:
        status, headers, body = self.get("/api/document?name=preview-test.pdf&view=1")
        self.assertEqual((status, body), (200, b"%PDF-1.4 test"))
        self.assertTrue(headers["Content-Disposition"].startswith("inline;"))
        self.assertEqual(headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", headers["Content-Security-Policy"])

    def test_everything_else_stays_a_download_that_no_page_can_frame(self) -> None:
        for path in ("/api/document?name=preview-test.pdf", "/api/document?name=preview-test.md&view=1", "/"):
            status, headers, _ = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers["X-Frame-Options"], "DENY", path)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"], path)
            if path != "/":
                self.assertTrue(headers["Content-Disposition"].startswith("attachment;"), path)

    def test_framing_is_allowed_for_that_one_response_even_on_a_kept_alive_connection(self) -> None:
        import http.client

        # HTTP/1.1 keeps the connection, so one handler answers both requests: the second must not
        # inherit the first one's permission to be framed.
        with patch.object(webui.Handler, "protocol_version", "HTTP/1.1"):
            connection = http.client.HTTPConnection(webui.HOST, self.server.server_address[1], timeout=15)
            self.addCleanup(connection.close)
            seen = []
            for path in ("/api/document?name=preview-test.pdf&view=1", "/api/document/preview?name=preview-test.docx"):
                connection.request("GET", path)
                response = connection.getresponse()
                response.read()
                seen.append((response.getheader("X-Frame-Options"), response.getheader("Connection")))
        self.assertEqual([frame for frame, _ in seen], ["SAMEORIGIN", "DENY"], seen)

    def test_the_word_preview_is_its_text(self) -> None:
        status, _, body = self.get("/api/document/preview?name=preview-test.docx")
        data = json.loads(body)
        self.assertEqual((status, data["kind"], data["paragraphs"]), (200, "paragraphs", ["Hello from Word"]))

    def test_only_our_own_documents_are_previewed(self) -> None:
        for name in ("..%2F..%2Fsecrets.docx", "missing.docx", "preview-test.exe"):
            status, _, _ = self.get("/api/document/preview?name=" + name)
            self.assertEqual(status, 404, name)

    def test_the_page_may_show_uploads_from_the_browsers_own_copy(self) -> None:
        _, headers, _ = self.get("/")
        policy = headers["Content-Security-Policy"]
        self.assertIn("img-src 'self' data: blob:", policy)
        self.assertIn("frame-src 'self' blob:", policy)
        self.assertIn("script-src 'nonce-", policy, "scripts still only with the nonce")


if __name__ == "__main__":
    unittest.main()
