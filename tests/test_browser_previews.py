"""Opt-in Chromium checks of upload previews and Quick look: JARVIS_BROWSER_TESTS=1."""

from __future__ import annotations

import os
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

from test_previews import docx

import laptop_agent.webui as webui

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a73"
    "0000001649444154789c63f8cfc0f01f0c18fe33303030000025fe05fd2f6a7d8e0000000049454e44ae426082"
)


@unittest.skipUnless(os.environ.get("JARVIS_BROWSER_TESTS") == "1", "Opt-in Chromium checks")
class PreviewBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls.documents = webui._CONFIG.data_dir / "documents"
        cls.documents.mkdir(parents=True, exist_ok=True)
        (cls.documents / "ql-test.pdf").write_bytes(b"%PDF-1.4 test")
        docx(cls.documents / "ql-test.docx", "Hello from Word", "Second paragraph")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        cls.server.daemon_threads = False
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        for name in ("ql-test.pdf", "ql-test.docx"):
            (cls.documents / name).unlink(missing_ok=True)

    def setUp(self) -> None:
        self.context = self.browser.new_context(viewport={"width": 1366, "height": 900}, reduced_motion="reduce")
        self.context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort()
        )
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(self.url)

    def tearDown(self) -> None:
        self.context.close()
        self.assertEqual(self.errors, [])

    def wait_js(self, expression: str) -> None:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.page.evaluate(expression):
                return
            self.page.wait_for_timeout(25)
        self.fail("Browser condition did not complete: " + expression)

    def attach(self, name: str, mime: str, data: bytes) -> None:
        before = self.page.locator("#chips .chip").count()
        self.page.set_input_files("#file", files=[{"name": name, "mimeType": mime, "buffer": data}])
        self.wait_js(f"document.querySelectorAll('#chips .chip').length > {before}")

    def test_an_uploaded_picture_shows_a_thumbnail_and_opens_in_quick_look(self) -> None:
        self.attach("photo.png", "image/png", PNG)
        self.wait_js("!!document.querySelector('#chips .chip img.thumb')")
        self.page.click("#chips .chip.previewable")
        self.wait_js("document.getElementById('quickLook')?.open")
        src = self.page.evaluate("document.querySelector('#quickLook .qlbody img').src")
        self.assertTrue(src.startswith("blob:"), src)
        self.assertEqual(self.page.inner_text("#quickLook .qlname"), "photo.png")
        self.page.keyboard.press("Escape")
        self.wait_js("!document.getElementById('quickLook').open")

    def test_a_text_and_a_csv_upload_preview_as_text_never_as_markup(self) -> None:
        hostile = "<img src=x onerror=window.__xss=1>.txt"
        self.attach(hostile, "text/plain", b"<script>window.__xss=2</script> plain words")
        self.assertNotIn("<", self.page.inner_text("#chips .chip .attname"), "the server cleans the name")
        self.page.click("#chips .chip.previewable")
        self.wait_js("!!document.querySelector('#quickLook pre.qltext')")
        self.assertIn("<script>", self.page.inner_text("#quickLook pre.qltext"))
        injected = self.page.evaluate("document.querySelectorAll('#chips img:not(.thumb), #quickLook script').length")
        self.assertEqual(injected, 0)
        self.assertIsNone(self.page.evaluate("window.__xss"))
        self.page.keyboard.press("Escape")

        self.attach("sales.csv", "text/csv", b'region,total\n"North, east",12\n<b>South</b>,9\n')
        self.page.locator("#chips .chip.previewable").last.click()
        self.wait_js("!!document.querySelector('#quickLook .qltable table')")
        rows = self.page.evaluate(
            "[...document.querySelectorAll('#quickLook tr')].map(r=>[...r.cells].map(c=>c.textContent))"
        )
        self.assertEqual(rows, [["region", "total"], ["North, east", "12"], ["<b>South</b>", "9"]])
        self.assertEqual(self.page.locator("#quickLook .qltable b").count(), 0, "a cell is text, never markup")

    def test_a_sent_upload_keeps_its_preview_in_the_message(self) -> None:
        self.page.route(
            "**/api/stream", lambda route: route.fulfill(status=200, body='{"type":"done","message":"ok"}\n')
        )
        self.attach("photo.png", "image/png", PNG)
        self.page.fill("#ta", "what is this")
        self.page.keyboard.press("Enter")
        self.wait_js("!!document.querySelector('.msg.user .att img.thumb')")
        self.page.click(".msg.user .att.previewable")
        self.wait_js("document.getElementById('quickLook')?.open")
        saved = self.page.evaluate("JSON.stringify(sessions[0].msgs[0].atts)")
        self.assertIn('"thumb":"data:image/jpeg', saved)
        self.assertNotIn("blob:", saved, "a blob URL dies with the page and is never saved")

    def test_a_generated_document_gets_quick_look_beside_its_download_link(self) -> None:
        self.page.evaluate(
            "renderMsg('bot', '[Plan](/api/document?name=ql-test.pdf) and [Notes](/api/document?name=ql-test.docx)')"
        )
        buttons = self.page.locator(".msg .md a.doclink + .oact")
        self.assertEqual(buttons.all_text_contents(), ["Quick look", "Quick look"])
        buttons.first.click()
        self.wait_js("!!document.querySelector('#quickLook iframe')")
        self.assertEqual(self.page.get_attribute("#quickLook iframe", "src"), "/api/document?name=ql-test.pdf&view=1")
        self.assertEqual(self.page.get_attribute("#quickLook a.qlbtn", "href"), "/api/document?name=ql-test.pdf")
        self.page.click("#quickLook .qlclose")
        buttons.last.click()
        self.wait_js("document.querySelectorAll('#quickLook .qldoc p').length===2")
        self.assertEqual(self.page.inner_text("#quickLook .qldoc p >> nth=0"), "Hello from Word")


if __name__ == "__main__":
    unittest.main()
