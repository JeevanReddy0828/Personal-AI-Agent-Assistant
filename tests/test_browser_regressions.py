"""Opt-in isolated Chromium checks: JARVIS_BROWSER_TESTS=1 python tests/run_tests.py."""

from __future__ import annotations

import asyncio
import io
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import laptop_agent.webui as webui

NEWLINE = chr(10)
BACKSLASH = chr(92)
from laptop_agent.spoken import MORE_ON_SCREEN
from laptop_agent.tools.base import ToolResult


@unittest.skipUnless(os.environ.get("JARVIS_BROWSER_TESTS") == "1", "Opt-in Chromium checks")
class BrowserRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.metrics_patch = patch.object(
            webui, "system_metrics", return_value={"cpu_percent": 12, "ram_percent": 30, "gpus": []}
        )
        cls.metrics_patch.start()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        cls.server.daemon_threads = False
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.metrics_patch.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 950}, reduced_motion="reduce")
        self.context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort()
        )
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(self.url)

    def wait_js(self, expression, arg=None):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if self.page.evaluate(expression, arg=arg):
                return
            self.page.wait_for_timeout(25)
        self.fail("Browser condition did not complete: " + expression)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def test_gpu_unknown_usage_is_not_zero_and_fallback_is_labelled_3d(self):
        self.page.route(
            "**/api/metrics",
            lambda route: route.fulfill(
                json={
                    "cpu_percent": 12,
                    "ram_percent": 30,
                    "gpus": [
                        {
                            "name": "GPU 2",
                            "util_kind": "3D",
                            "util_percent": None,
                            "mem_used_mb": None,
                            "mem_total_mb": 4096,
                        }
                    ],
                }
            ),
        )
        self.page.locator("#railStatus").click()
        self.wait_js("document.getElementById('metrics').textContent.includes('GPU 2 (3D)')")
        rendered = self.page.locator("#metrics").inner_text()
        self.assertIn("GPU 2 (3D)", rendered)
        self.assertEqual(rendered.count("n/a"), 2)

    def test_overview_and_drawer_distinguish_named_and_unknown_adapters(self):
        gpus = [
            {"name": "AMD Radeon Graphics", "util_kind": "3D", "util_percent": 12},
            {"name": "NVIDIA GeForce RTX 4060", "util_kind": "3D", "util_percent": 37},
        ]
        self.page.route("**/api/metrics", lambda route: route.fulfill(json={"gpus": gpus}))
        self.page.evaluate("async()=>{await loadOverview();await loadMetrics();}")
        for area in ("#ovMetrics", "#metrics"):
            labels = self.page.locator(area + " .top span").all_text_contents()
            self.assertIn("AMD Radeon Graphics (3D)", labels)
            self.assertIn("NVIDIA GeForce RTX 4060 (3D)", labels)
        gpus[:] = [{"util_kind": "3D", "util_percent": None}, {"name": " ", "util_kind": "3D", "util_percent": 0}]
        self.page.evaluate("async()=>{await loadOverview();await loadMetrics();}")
        for area in ("#ovMetrics", "#metrics"):
            labels = self.page.locator(area + " .top span").all_text_contents()
            self.assertIn("GPU 1 (3D)", labels)
            self.assertIn("GPU 2 (3D)", labels)
        gpus[:] = [{"name": "<img src=x onerror=alert(1)>", "util_percent": 0}]
        self.page.evaluate("async()=>{await loadOverview();await loadMetrics();}")
        self.assertEqual(self.page.locator("#ovMetrics img,#metrics img").count(), 0)
        self.assertIn("<img", self.page.locator("#ovMetrics").inner_text())

    def test_four_views_at_mobile_tablet_and_desktop_widths(self):
        for width in (390, 700, 1100, 1440):
            self.page.set_viewport_size({"width": width, "height": 950})
            for view in ("chat", "overview", "jobs", "pipeline"):
                # Jobs and Pipeline are off the nav but still routable, so drive every
                # view through the hash router rather than only the ones with a button.
                self.page.evaluate("v=>{location.hash='#/'+v;}", view)
                self.wait_js("v=>document.body.dataset.view===v", arg=view)
                dims = self.page.evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth})")
                self.assertLessEqual(dims["scroll"], dims["width"], (width, view, dims))
                if view == "chat":
                    box = self.page.locator("#ta").bounding_box()
                    self.assertIsNotNone(box)
                    self.assertGreaterEqual(box["x"], 0)
                    self.assertLessEqual(box["x"] + box["width"], width)
        artifacts = Path(__file__).resolve().parents[1] / "docs" / "review"
        artifacts.mkdir(parents=True, exist_ok=True)
        self.page.evaluate("()=>{location.hash='#/chat';}")
        self.page.screenshot(path=str(artifacts / "desktop.png"))
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.screenshot(path=str(artifacts / "mobile.png"))

    def test_markdown_and_attachment_names_cannot_create_event_attributes(self):
        self.page.evaluate(
            """() => {
            renderMsg('bot', '[click](https://example.com/" onmouseover="window.__xss=1)
                <img src=x onerror=window.__xss=2>'.replace(/\\n\\s+/g,' '));
            renderMsg('user','attachment',['<img src=x onerror=window.__xss=3>']);
        }""".replace("1)\n                ", "1) ")
        )
        self.assertEqual(self.page.locator(".msg [onmouseover],.msg [onerror],.msg img").count(), 0)
        self.assertIsNone(self.page.evaluate("window.__xss"))

    def test_reply_stays_with_original_session_when_chats_switch(self):
        started, release = threading.Event(), threading.Event()

        async def delayed(*args, **kwargs):
            started.set()
            release.wait(5)
            return ToolResult.success("Answer for the first chat")

        with patch.object(webui._orchestrator, "handle", delayed):
            self.page.evaluate("void send('First chat prompt')")
            self.page.expose_function("testStarted", started.is_set)
            self.wait_js("async()=>await testStarted()")
            first = self.page.evaluate("JSON.parse(localStorage.jarvis_sessions)[0].id")
            self.page.evaluate("newSession()")
            release.set()
            self.wait_js(
                "JSON.parse(localStorage.jarvis_sessions).some(s=>s.msgs.some(m=>m.text==='Answer for the first chat'))"
            )
            sessions = self.page.evaluate("JSON.parse(localStorage.jarvis_sessions)")
            self.assertEqual(sessions[0]["msgs"], [])
            original = next(s for s in sessions if s["id"] == first)
            self.assertEqual(original["msgs"][-1]["text"], "Answer for the first chat")

    def test_corrupt_chat_history_does_not_break_composer(self):
        self.page.evaluate("localStorage.jarvis_sessions='{broken'")
        self.page.reload()
        self.page.evaluate("void send('help')")
        # Chats are saved once the page knows whose they are, so the damaged value may still be
        # there for a moment after the send: unparsed yet is not a failure.
        self.wait_js(
            "(()=>{try{return JSON.parse(localStorage.jarvis_sessions)[0].msgs.length===2}catch(e){return false}})()"
        )

    def test_stop_reaches_backend_and_prevents_followup(self):
        from laptop_agent.cancellation import OperationCancelled, check_cancelled

        entered, stopped = threading.Event(), threading.Event()

        async def work(*args, **kwargs):
            entered.set()
            try:
                for _ in range(200):
                    check_cancelled()
                    await asyncio.sleep(0.02)
            except OperationCancelled:
                stopped.set()
                raise
            return ToolResult.success("should not finish")

        with patch.object(webui._orchestrator, "handle", work):
            self.page.evaluate("void send('long task')")
            self.page.expose_function("testEntered", entered.is_set)
            self.wait_js("async()=>await testEntered()")
            self.page.evaluate("stopGen()")
            self.page.expose_function("testStopped", stopped.is_set)
            self.wait_js("async()=>await testStopped()")

    def test_native_voice_end_releases_capture_and_audio(self):
        state = self.page.evaluate("""() => {
            let capture=0,pause=0,revoke=0;
            const nativeRevoke=URL.revokeObjectURL;
            URL.revokeObjectURL=()=>revoke++;
            captureStop=()=>capture++;
            activeAudio={pause:()=>pause++,src:'blob:test'};
            activeAudioURL='blob:test';
            voiceActive=true;
            endVoice();
            URL.revokeObjectURL=nativeRevoke;
            return {capture,pause,revoke,active:voiceActive,audio:activeAudio};
        }""")
        self.assertEqual(state, {"capture": 1, "pause": 1, "revoke": 1, "active": False, "audio": None})

    def test_profile_fields_round_trip_in_pipeline(self):
        self.page.evaluate("()=>{location.hash='#/pipeline';}")
        self.wait_js("document.body.dataset.view==='pipeline' && profileLoaded")
        self.page.get_by_text("Resume contact and certifications", exact=True).click()
        self.page.locator("#rsContact").fill("candidate@example.com · 555-123-4567")
        self.page.locator("#rsCerts").fill("Source certification")
        self.page.locator("#rsProfileSave").click()
        self.wait_js("document.getElementById('pipeMsg').textContent.includes('profile saved')")
        self.page.reload()
        self.wait_js("profileLoaded")
        self.assertEqual(self.page.locator("#rsContact").input_value(), "candidate@example.com · 555-123-4567")

    def test_server_speech_is_preferred_when_the_server_has_an_engine(self):
        state = self.page.evaluate("""() => {
            localStorage.removeItem('jarvis_stt'); sttChosen=false; sttServer=false;
            setSttEngine('riva:parakeet');
            return {use:useServerStt(), note:document.getElementById('sttNote').textContent,
                    checked:document.getElementById('sttServer').getAttribute('aria-checked')};
        }""")
        self.assertTrue(state["use"])
        self.assertEqual(state["checked"], "true")
        self.assertIn("riva:parakeet", state["note"])

    def test_no_server_engine_leaves_the_browser_recognizer_in_charge(self):
        state = self.page.evaluate("""() => {
            localStorage.removeItem('jarvis_stt'); sttChosen=false;
            setSttEngine(null);
            return {use:useServerStt(), disabled:document.getElementById('sttServer').disabled};
        }""")
        self.assertFalse(state["use"])
        self.assertTrue(state["disabled"])

    def test_choosing_the_browser_recognizer_sticks(self):
        state = self.page.evaluate("""() => {
            localStorage.removeItem('jarvis_stt'); sttChosen=false; sttServer=false;
            setSttEngine('riva:parakeet');
            document.getElementById('sttServer').click();
            return {use:useServerStt(), stored:localStorage.getItem('jarvis_stt')};
        }""")
        self.assertFalse(state["use"])
        self.assertEqual(state["stored"], "browser")
        # an explicit choice survives the next health poll
        again = self.page.evaluate("()=>{setSttEngine('riva:parakeet');return useServerStt();}")
        self.assertFalse(again)

    def test_a_table_reply_gets_copy_and_csv_actions(self):
        self.page.evaluate("""() => {
            renderMsg('bot', '| Planet | Moons |\\n|---|---|\\n| Earth | 1 |\\n| Mars, red | 2 |');
        }""")
        self.assertEqual(self.page.locator(".msg .md table").count(), 1)
        labels = self.page.locator(".msg .tableacts .oact").all_text_contents()
        self.assertEqual(labels, ["Copy", "CSV"])
        # a field holding a comma must survive the round trip as one quoted cell
        csv = self.page.evaluate("toCSV(tableToRows(document.querySelector('.msg .md table')))")
        self.assertIn('"Mars, red",2', csv)
        self.assertTrue(csv.startswith("Planet,Moons"))

    def test_a_document_reply_is_a_real_download_link(self):
        self.page.evaluate("""() => {
            renderMsg('bot', '[REST vs GraphQL](/api/document?name=rest-vs-graphql-1.pdf) — PDF ready.');
        }""")
        link = self.page.locator(".msg .md a.doclink")
        self.assertEqual(link.count(), 1)
        self.assertEqual(link.get_attribute("href"), "/api/document?name=rest-vs-graphql-1.pdf")
        self.assertEqual(link.get_attribute("download"), "rest-vs-graphql-1.pdf")
        self.assertEqual(self.page.locator(".msg .md a.doclink .dockind").inner_text(), "PDF")

    def test_a_link_cannot_smuggle_a_javascript_url(self):
        self.page.evaluate("""() => {
            renderMsg('bot', '[click](javascript:alert(1)) and [x](/ok" onclick="window.__xss=1)');
        }""")
        hrefs = self.page.evaluate("[...document.querySelectorAll('.msg .md a')].map(a=>a.getAttribute('href'))")
        self.assertTrue(all(h is None or h.startswith(("/", "http")) for h in hrefs), hrefs)
        self.assertEqual(self.page.locator(".msg .md [onclick]").count(), 0)
        self.assertIsNone(self.page.evaluate("window.__xss"))

    def test_another_site_is_never_rendered_as_one_of_our_own_links(self):
        # "//host/…" starts with a slash, so it rendered as a same-origin link with no rel.
        self.page.evaluate("""() => {
            renderMsg('bot', '[your report](//evil.example/login) and ![x](//evil.example/p.png)');
        }""")
        self.assertEqual(self.page.locator(".msg .md a").count(), 0)
        self.assertEqual(self.page.locator(".msg .md img").count(), 0)

    def test_display_maths_becomes_a_real_fraction(self):
        # A division arrived as literal "\[ \frac{754}{86982} \approx 0.008668 \]".
        block = (
            "Gives:"
            + NEWLINE * 2
            + BACKSLASH
            + "["
            + NEWLINE
            + BACKSLASH
            + "frac{754}{86982} "
            + BACKSLASH
            + "approx 0.008668"
            + NEWLINE
            + BACKSLASH
            + "]"
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        md = self.page.locator(".msg .md")
        self.assertEqual(md.locator(".mathblock .frac").count(), 1)
        self.assertEqual(md.locator(".frac .num").inner_text(), "754")
        self.assertEqual(md.locator(".frac .den").inner_text(), "86982")
        self.assertIn("≈ 0.008668", md.inner_text())
        self.assertNotIn(BACKSLASH, md.inner_text())

    def test_inline_maths_renders_within_a_sentence(self):
        block = "Exact value: " + BACKSLASH + "( " + BACKSLASH + "frac{377}{43491} " + BACKSLASH + ")"
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        md = self.page.locator(".msg .md")
        self.assertEqual(md.locator(".math .frac").count(), 1)
        self.assertIn("Exact value:", md.inner_text())
        self.assertNotIn(BACKSLASH, md.inner_text())

    def test_maths_symbols_and_scripts_convert(self):
        block = (
            BACKSLASH
            + "( 3 "
            + BACKSLASH
            + "times 5 "
            + BACKSLASH
            + "le 20, x^{2}, "
            + BACKSLASH
            + "sqrt{16} "
            + BACKSLASH
            + ")"
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        text = self.page.locator(".msg .md").inner_text()
        for token in ("×", "≤", "x²", "√(16)"):
            self.assertIn(token, text)

    def test_a_windows_path_outside_maths_is_left_alone(self):
        # Conversion is deliberately confined to delimiters: a path is not an equation.
        block = "Open " + BACKSLASH.join(["C:", "new", "table.txt"]) + " to check."
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        self.assertIn(BACKSLASH.join(["C:", "new", "table.txt"]), self.page.locator(".msg .md").inner_text())

    def test_an_er_diagram_is_drawn_as_svg(self):
        block = (
            "```mermaid"
            + NEWLINE
            + "erDiagram"
            + NEWLINE
            + "    USERS {"
            + NEWLINE
            + "        int id PK"
            + NEWLINE
            + "        varchar name"
            + NEWLINE
            + "    }"
            + NEWLINE
            + "    ORDERS {"
            + NEWLINE
            + "        int id PK"
            + NEWLINE
            + "        int user_id FK"
            + NEWLINE
            + "    }"
            + NEWLINE
            + "    USERS ||--o{ ORDERS : places"
            + NEWLINE
            + "```"
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        self.assertEqual(self.page.locator(".msg .dgm svg").count(), 1)
        text = self.page.locator(".msg .dgm").inner_text()
        for token in ("USERS", "ORDERS", "id : int PK", "places"):
            self.assertIn(token, text)
        # the relationship is a real line, not just a label
        self.assertGreaterEqual(self.page.locator(".msg .dgm svg > path").count(), 1)

    def test_a_flowchart_reads_from_its_entry_point(self):
        # A cycle used to invert the layering and put the entry state at the bottom.
        block = (
            "```mermaid"
            + NEWLINE
            + "flowchart TD"
            + NEWLINE
            + "    A[Slow Start] --> B[Congestion Avoidance]"
            + NEWLINE
            + "    B -->|3 dup ACKs| C[Fast Retransmit]"
            + NEWLINE
            + "    C --> B"
            + NEWLINE
            + "    B -->|timeout| A"
            + NEWLINE
            + "```"
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        order = self.page.evaluate("""() => [...document.querySelectorAll('.msg .dgm text')]
            .filter(t=>['Slow Start','Congestion Avoidance','Fast Retransmit'].includes(t.textContent))
            .sort((a,b)=>(+a.getAttribute('y'))-(+b.getAttribute('y')))
            .map(t=>t.textContent)""")
        self.assertEqual(order, ["Slow Start", "Congestion Avoidance", "Fast Retransmit"])

    def test_an_unsupported_diagram_stays_a_readable_code_block(self):
        block = "```mermaid" + NEWLINE + "gantt" + NEWLINE + "    title Plan" + NEWLINE + "```"
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        self.assertEqual(self.page.locator(".msg .dgm").count(), 0)
        self.assertIn("title Plan", self.page.locator(".msg .md pre").inner_text())

    def chart(self, spec):
        import json

        self.page.evaluate(
            "md=>renderMsg('bot', md)",
            "Here it is." + NEWLINE + NEWLINE + "```chart" + NEWLINE + json.dumps(spec) + NEWLINE + "```",
        )
        return self.page.locator(".msg .md")

    def test_a_chart_block_is_drawn_as_a_bar_chart(self):
        md = self.chart(
            {
                "type": "bar",
                "title": "Population, millions",
                "labels": ["India", "China", "USA"],
                "values": [1428, 1425, 340],
            }
        )
        self.assertEqual(md.locator(".dgm.chart svg.bchart").count(), 1)
        self.assertEqual(md.locator(".dgm.chart svg.bchart rect").count(), 3)
        self.assertEqual(md.locator(".dgm.chart .ctitle").inner_text(), "Population, millions")
        self.assertIn("India", md.inner_text())
        self.assertEqual(md.locator("pre").count(), 0)
        # on screen, not merely in the DOM
        self.assertGreater(md.locator(".dgm.chart svg").bounding_box()["height"], 40)

    def test_a_line_chart_draws_one_line_per_series_with_a_legend(self):
        md = self.chart(
            {
                "type": "line",
                "title": "Rainfall",
                "labels": ["Jan", "Feb", "Mar", "Apr"],
                "series": [
                    {"name": "London", "values": [55, 41, 42, 44]},
                    {"name": "Paris", "values": [47, 41, 50, 52]},
                ],
            }
        )
        svg = md.locator(".dgm.chart svg.lchart")
        self.assertEqual(svg.locator("polyline").count(), 2)
        strokes = self.page.evaluate("[...document.querySelectorAll('.msg .lchart polyline')].map(p=>p.style.stroke)")
        self.assertEqual(len(set(strokes)), 2, "two series drawn in one colour")
        for token in ("London", "Paris", "Jan", "Apr"):
            self.assertIn(token, svg.text_content())
        self.assertEqual(svg.locator("circle title").first.text_content(), "London · Jan: 55")

    def test_a_pie_chart_shows_shares_and_folds_the_tail(self):
        labels = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J"]
        md = self.chart({"type": "pie", "labels": labels, "values": [40, 20, 10, 8, 7, 5, 4, 3, 2, 1]})
        svg = md.locator(".dgm.chart svg.pchart")
        self.assertEqual(svg.locator("path").count(), 8)
        text = svg.text_content()
        self.assertIn("40%", text)
        self.assertIn("Other", text)
        self.assertNotIn("J", text)

    def test_a_chart_that_does_not_add_up_stays_a_code_block(self):
        for spec in (
            {"type": "bar", "labels": ["a", "b"], "values": [1]},
            {"type": "bar", "labels": ["a", "b"], "values": [1, None]},
            {"type": "bar", "labels": ["a", "b"], "values": [1, "lots"]},
            {"type": "pie", "labels": ["a", "b"], "values": [3, -1]},
            {"type": "radar", "labels": ["a", "b"], "values": [1, 2]},
        ):
            with self.subTest(spec=spec):
                md = self.chart(spec)
                self.assertEqual(md.last.locator("svg").count(), 0)
                self.assertEqual(md.last.locator("pre").count(), 1)
        self.page.evaluate("md=>renderMsg('bot', md)", "```chart" + NEWLINE + "{type: bar}" + NEWLINE + "```")
        self.assertEqual(self.page.locator(".msg .md").last.locator("pre").count(), 1)

    def test_a_chart_label_is_text_not_markup(self):
        md = self.chart(
            {
                "type": "bar",
                "title": "<img src=x onerror=window.__xss=1>",
                "labels": ["<img src=x onerror=window.__xss=2>", "b"],
                "values": [1, 2],
            }
        )
        self.assertEqual(md.locator("img").count(), 0)
        self.assertIsNone(self.page.evaluate("window.__xss"))
        self.assertIn("<img", md.locator(".ctitle").inner_text())

    def test_a_sequence_diagram_is_drawn_as_svg(self):
        block = NEWLINE.join(
            [
                "```mermaid",
                "sequenceDiagram",
                "    participant B as Browser",
                "    participant S as Server",
                "    B->>S: GET /login",
                "    S-->>B: 200 OK",
                "    Note over B,S: TLS throughout",
                "    S->>S: log it",
                "```",
            ]
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        dgm = self.page.locator(".msg .dgm")
        self.assertEqual(dgm.locator("svg").count(), 1)
        for token in ("Browser", "Server", "GET /login", "200 OK", "TLS throughout", "log it"):
            self.assertIn(token, dgm.inner_text())
        # the browser column is to the left of the server column, and the reply is dashed
        xs = self.page.evaluate("""() => [...document.querySelectorAll('.msg .dgm text')]
            .filter(t=>['Browser','Server'].includes(t.textContent)).map(t=>+t.getAttribute('x'))""")
        self.assertLess(xs[0], xs[1])
        self.assertEqual(dgm.locator("line[stroke-dasharray='5 4']").count(), 1)

    def test_a_mermaid_pie_is_drawn_as_a_pie_chart(self):
        block = (
            "```mermaid"
            + NEWLINE
            + "pie title Votes"
            + NEWLINE
            + '    "Yes" : 30'
            + NEWLINE
            + '    "No" : 10'
            + NEWLINE
            + "```"
        )
        self.page.evaluate("md=>renderMsg('bot', md)", block)
        self.assertEqual(self.page.locator(".msg .dgm svg.pchart path").count(), 2)
        self.assertEqual(self.page.locator(".msg .dgm .ctitle").inner_text(), "Votes")
        self.assertIn("75%", self.page.locator(".msg .dgm").inner_text())

    def pictures(self, pages):
        from test_webpicture import Web

        from laptop_agent.tools.webpicture import WebPictureTool

        # A real 1x1 PNG: the page drops a picture the browser cannot decode.
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d494844520000000100000001080600000"
            "01f15c4890000000a49444154789c6360000002000100ffff0300000600"
            "0557bfabd40000000049454e44ae426082"
        )
        web = Web(pages, body=png, kind="image/png")
        webui._PICTURES = WebPictureTool(webui._CONFIG.data_dir / "images", transport=web.get, fetch=web.fetch)
        self.addCleanup(setattr, webui, "_PICTURES", None)
        asked = []
        self.page.on("request", lambda r: asked.append(r.url) if "/api/picture" in r.url else None)
        return asked

    def test_a_picture_block_shows_a_credited_photo(self):
        from test_webpicture import page

        self.pictures([page(1)])
        self.page.evaluate(
            "md=>renderMsg('bot', md)",
            "An axolotl:" + NEWLINE + NEWLINE + "```picture" + NEWLINE + "axolotl in a tank" + NEWLINE + "```",
        )
        self.wait_js(
            "(()=>{const i=document.querySelector('.msg .webpic img');return i&&i.complete&&i.naturalWidth>0;})()"
        )
        pic = self.page.locator(".msg .webpic")
        self.assertIn("Photo: Ann & Bo", pic.locator(".credit").inner_text())
        self.assertIn("CC BY-SA 4.0", pic.locator(".credit").inner_text())
        link = pic.locator(".credit a")
        self.assertEqual(link.get_attribute("href"), "https://commons.wikimedia.org/wiki/File:Red_fox_in_snow.jpg")
        self.assertEqual(link.get_attribute("rel"), "noopener noreferrer")
        self.assertEqual(pic.locator(".figure .oact").inner_text(), "Save")
        self.assertGreater(pic.locator("img").bounding_box()["height"], 0)
        self.assertEqual(self.page.locator(".msg .md pre").count(), 0)

    def test_a_phrase_with_no_picture_leaves_nothing_behind(self):
        self.pictures([])
        self.page.evaluate(
            "md=>renderMsg('bot', md)",
            "Text first." + NEWLINE + NEWLINE + "```picture" + NEWLINE + "zzqxv nothing at all" + NEWLINE + "```",
        )
        self.wait_js("document.querySelectorAll('.msg .webpic').length===0")
        self.assertEqual(self.page.locator(".msg .md img").count(), 0)
        self.assertIn("Text first.", self.page.locator(".msg .md").inner_text())

    def test_a_reply_that_re_renders_asks_for_its_picture_once(self):
        from test_webpicture import page

        asked = self.pictures([page(1)])
        block = "```picture" + NEWLINE + "red fox asked once" + NEWLINE + "```"
        self.page.evaluate(
            """md => { renderMsg('bot', md);
            const el = document.querySelector('.msg:last-child .md') || document.querySelectorAll('.msg .md')[0];
            for (let i = 0; i < 5; i++) setMd(el, 'Streaming ' + i + String.fromCharCode(10) + String.fromCharCode(10) + md); }""",
            block,
        )
        self.wait_js("(()=>{const i=document.querySelector('.msg .webpic img');return i&&i.complete;})()")
        self.page.wait_for_timeout(200)
        self.assertEqual(len(asked), 1, asked)

    def test_a_picture_phrase_is_text_not_markup(self):
        self.pictures([])
        self.page.evaluate(
            "md=>renderMsg('bot', md)",
            "```picture" + NEWLINE + '"><img src=x onerror=window.__xss=1>' + NEWLINE + "```",
        )
        self.page.wait_for_timeout(300)
        self.assertIsNone(self.page.evaluate("window.__xss"))

    def test_a_model_cannot_smuggle_a_base64_image(self):
        # One reply arrived carrying a fabricated data:image/png;base64 blob.
        self.page.evaluate("""() => {
            renderMsg('bot', '![fake](data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==)');
        }""")
        self.assertEqual(self.page.locator(".msg .md img").count(), 0)

    def test_a_broken_generated_image_leaves_no_phantom_save(self):
        # A model sometimes writes its own image link to a file that was never generated.
        # That rendered as a zero-height image with a Save control and nothing to save.
        self.page.evaluate("""() => {
            renderMsg('bot', '![diagram](/api/image?name=does-not-exist-123.png)\\n\\nHere is a diagram.');
        }""")
        self.wait_js("document.querySelectorAll('.msg .md img').length===0")
        self.assertEqual(self.page.locator(".msg .md .figure").count(), 0)
        self.assertEqual(self.page.locator(".msg .md .oact").count(), 0)
        self.assertIn("Here is a diagram.", self.page.locator(".msg .md").inner_text())

    def test_a_picture_reply_gets_a_save_action(self):
        from laptop_agent.webui import _CONFIG

        directory = (_CONFIG.data_dir / "images").resolve()
        directory.mkdir(parents=True, exist_ok=True)
        picture = directory / "fox-1.png"
        # a 1x1 PNG, so the image actually loads and keeps its Save control
        picture.write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d494844520000000100000001080600000"
                "01f15c4890000000a49444154789c6360000002000100ffff0300000600"
                "0557bfabd40000000049454e44ae426082"
            )
        )
        self.addCleanup(picture.unlink, True)
        self.page.evaluate("""() => {
            renderMsg('bot', '![a fox](/api/image?name=fox-1.png)\\n\\nHere is a fox.');
        }""")
        self.assertEqual(self.page.locator(".msg .md .figure img").count(), 1)
        self.assertEqual(self.page.locator(".msg .md .figure .oact").inner_text(), "Save")

    def test_decorating_twice_does_not_stack_actions(self):
        self.page.evaluate("""() => {
            renderMsg('bot', '| A |\\n|---|\\n| 1 |');
            decorate(document.querySelector('.msg .md'));
            decorate(document.querySelector('.msg .md'));
        }""")
        self.assertEqual(self.page.locator(".msg .tableacts").count(), 1)

    def test_a_deleted_chat_leaves_storage_and_opens_another(self):
        self.page.evaluate("""() => {
            sessions=[{id:'a',title:'First',msgs:[{role:'user',text:'one'}]},
                      {id:'b',title:'Second',msgs:[{role:'user',text:'two'}]}];
            current='b'; saveSessions(); renderSessions();
        }""")
        self.page.locator(".sessrow", has_text="Second").locator(".sessdel").click()
        stored = self.page.evaluate("JSON.parse(localStorage.jarvis_sessions).map(s=>s.id)")
        self.assertEqual(stored, ["a"])
        # deleting the open chat must leave a chat on screen, not a blank panel
        self.assertEqual(self.page.evaluate("current"), "a")

    def test_an_incognito_chat_is_never_written_to_storage(self):
        self.page.evaluate("()=>{sessions=[];current=null;saveSessions();}")
        self.page.locator("#newGhost").click()
        self.page.evaluate("""() => {
            const s=curSession(); s.title='Secret'; s.msgs.push({role:'user',text:'private'}); saveSessions();
        }""")
        stored = self.page.evaluate("JSON.parse(localStorage.jarvis_sessions||'[]')")
        self.assertEqual(stored, [])
        self.assertTrue(self.page.evaluate("document.body.classList.contains('ghosting')"))
        # …but it is a usable chat while it is open
        self.assertEqual(self.page.evaluate("curSession().msgs.length"), 1)

    def test_an_ordinary_chat_is_still_saved_alongside_an_incognito_one(self):
        self.page.evaluate("()=>{sessions=[];current=null;saveSessions();}")
        self.page.locator("#newGhost").click()
        self.page.locator("#newChat").click()
        self.page.evaluate("()=>{curSession().title='Kept';saveSessions();}")
        stored = self.page.evaluate("JSON.parse(localStorage.jarvis_sessions).map(s=>s.title)")
        self.assertEqual(stored, ["Kept"])
        self.assertFalse(self.page.evaluate("document.body.classList.contains('ghosting')"))

    def test_mobile_chat_drawer_and_new_chat_suggestions(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator("#mobileChats").click()
        self.assertTrue(self.page.locator("#newChat").is_visible())
        self.page.locator("#newChat").click()
        self.assertFalse(self.page.locator("#newChat").is_visible())
        self.page.locator(".scard").first.click()
        self.wait_js("JSON.parse(localStorage.jarvis_sessions)[0].msgs.length===2")

    def test_pdf_is_one_page_and_overflow_preserves_previous_file(self):
        # Run async PDF export in a separate thread from Playwright's sync loop.
        from concurrent.futures import ThreadPoolExecutor

        from pypdf import PdfReader

        from laptop_agent.copilot import render_resume_html
        from laptop_agent.tools.resume_pdf import render_html_to_pdf

        with tempfile.TemporaryDirectory() as raw, ThreadPoolExecutor(max_workers=1) as pool:
            path = Path(raw) / "resume.pdf"
            html = render_resume_html(
                "Test Candidate",
                "test@example.com",
                "",
                {"summary": "Python developer", "experiences": [{"company": "Acme", "bullets": ["Built Python APIs"]}]},
            )
            result = pool.submit(lambda: asyncio.run(render_html_to_pdf(html, path))).result()
            self.assertTrue(result.ok, result.message)
            previous = path.read_bytes()
            self.assertEqual(len(PdfReader(io.BytesIO(previous)).pages), 1)
            self.assertIn("test@example.com", PdfReader(io.BytesIO(previous)).pages[0].extract_text())
            overflow = html.replace("Built Python APIs", "<br>".join(["Long evidence line"] * 250))
            result = pool.submit(lambda: asyncio.run(render_html_to_pdf(overflow, path))).result()
            self.assertFalse(result.ok)
            self.assertEqual(path.read_bytes(), previous)

    def test_speakable_matches_the_server_word_for_word(self):
        """`clean_for_speech` (Python) and `speakable()` (JS) implement the same rules and
        had already drifted: "- a bullet point" kept its marker on the client and lost it
        on the server, so the two halves of the voice loop said different things about the
        same reply. Both sides now assert against tests/data/speech_cases.json."""
        import json

        shared = json.loads(
            (Path(__file__).resolve().parent / "data" / "speech_cases.json").read_text(encoding="utf-8")
        )["cases"]
        produced = self.page.evaluate(
            "cases => Object.fromEntries(cases.map(c => [c, speakable(c)]))",
            arg=list(shared.keys()),
        )
        mismatched = {
            case: {"server": expected, "client": produced.get(case)}
            for case, expected in shared.items()
            if produced.get(case) != expected
        }
        self.assertEqual(mismatched, {}, f"speakable() has drifted from clean_for_speech: {mismatched}")

    def test_the_echo_guard_rejects_our_own_voice_and_keeps_the_users(self):
        """Reading an image URL aloud produced "slash api slash image question mark name
        equals…", which the echo guard could not match, so the microphone heard it, counted
        it as a spoken interruption, and drew the picture again — one request became four."""
        outcome = self.page.evaluate(
            """() => {
                rememberSpoken('Here is a red fox in snow.');
                rememberSpoken('The weather in Kurnool is overcast.');
                return {
                    exact:      isEcho('Here is a red fox in snow'),
                    partial:    isEcho('here is a red fox'),
                    mostWords:  isEcho('here is a red fox in the snow'),
                    userSpeech: isEcho('stop and draw a cat instead'),
                    shortWord:  isEcho('stop'),
                    empty:      isEcho(''),
                    // The microphone does not hear sentence boundaries: the end of one
                    // sentence and the start of the next arrive as one transcript.
                    straddle:   isEcho('red fox in snow the weather'),
                    userAbout:  isEcho('what is the weather in hyderabad tomorrow')
                };
            }"""
        )
        self.assertTrue(outcome["exact"], "our own sentence must be recognised as echo")
        self.assertTrue(outcome["partial"], "a fragment of our own sentence is still echo")
        self.assertTrue(outcome["mostWords"], "a near-match of our own sentence is echo")
        self.assertFalse(outcome["userSpeech"], "the user's own interruption must get through")
        self.assertFalse(outcome["shortWord"], "a single word must not be eaten as echo")
        self.assertFalse(outcome["empty"])
        # Straddling two of our sentences matched neither well enough, so the reply was
        # answered as if the user had said it - the loop, reported twice.
        self.assertTrue(outcome["straddle"], "a transcript spanning two of our sentences is echo")
        self.assertFalse(outcome["userAbout"], "a user question sharing a few of our words is theirs")

    def test_sending_works_without_a_secure_context(self):
        """Reached over http on a LAN address — how a phone reaches it — the page is not a
        secure context and `crypto.randomUUID` is undefined. send() called it on its first
        line, threw, and the send button did nothing: no request, no error, no clue."""
        outcome = self.page.evaluate(
            """async () => {
                // randomUUID lives on Crypto.prototype, so `delete crypto.randomUUID` does
                // nothing and the test passes against the bug. Shadow it on the instance.
                const saved = Object.getPrototypeOf(crypto).randomUUID;
                Object.defineProperty(crypto, 'randomUUID', {value: undefined, configurable: true});
                if (typeof crypto.randomUUID === 'function') {
                    return { wellFormed: false, threw: 'could not simulate an insecure context', reachedTheServer: null, id: '' };
                }
                const id = uuid();
                let called = null;
                const realFetch = window.fetch;
                window.fetch = (url, opts) => {
                    if (String(url).indexOf('/api/stream') >= 0) {
                        called = String(url);
                        return Promise.resolve(new Response('', {status: 200}));
                    }
                    return realFetch(url, opts);
                };
                let threw = null;
                try { await send('hello'); } catch (e) { threw = String(e); }
                window.fetch = realFetch;
                Object.defineProperty(crypto, 'randomUUID', {value: saved, configurable: true});
                return { id: id, wellFormed: /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id),
                         reachedTheServer: called, threw: threw };
            }"""
        )
        self.assertTrue(outcome["wellFormed"], "uuid() fallback produced " + repr(outcome["id"]))
        self.assertIsNone(outcome["threw"], "send() threw without crypto.randomUUID")
        self.assertIsNotNone(outcome["reachedTheServer"], "the message never left the page")

    def test_a_forecast_is_drawn_with_its_band_only_when_measured(self):
        """ANALYTICS-03's chart: a forecast result is drawn from its numbers, and the band
        only when every lower and upper bound exists. Drives the real send() loop against a
        synthetic stream, and asserts a box on screen rather than an attribute."""
        outcome = self.page.evaluate(
            """async () => {
                const NL = String.fromCharCode(10);
                const realFetch = window.fetch;
                const done = (bounded) => ({type: 'done', ok: true, message: '**Revenue: the next 3 months**',
                    data: {labels: ['2025-01', '2025-02', '2025-03'],
                           series: {labels: ['2024-10', '2024-11', '2024-12'], values: [10, 12, 11], period: 'month'},
                           forecast: {enough_data: true, points: [12, 13, 14],
                                      lower: bounded ? [11, 11.5, 12] : [11, 11.5, 12],
                                      upper: bounded ? [13, 14.5, 16] : [13, null, 16]}}});
                const turn = async (bounded) => {
                    window.fetch = (url, opts) => String(url).indexOf('/api/stream') >= 0
                        ? Promise.resolve(new Response('data: ' + JSON.stringify(done(bounded)) + NL + NL, {status: 200}))
                        : realFetch(url, opts);
                    try { await send('forecast revenue in sales.csv'); } finally { window.fetch = realFetch; }
                    const charts = document.querySelectorAll('.msg .fchart');
                    const chart = charts[charts.length - 1];
                    if (!chart) return null;
                    const box = chart.getBoundingClientRect();
                    return {height: box.height, width: box.width, band: !!chart.querySelector('.fband'),
                            line: !!chart.querySelector('.fline'), history: !!chart.querySelector('.fhist')};
                };
                return {bounded: await turn(true), partial: await turn(false),
                        charts: document.querySelectorAll('.msg .fchart').length};
            }"""
        )
        self.assertIsNotNone(outcome["bounded"], "no chart was drawn for a forecast")
        self.assertGreater(outcome["bounded"]["height"], 50)
        self.assertTrue(outcome["bounded"]["band"] and outcome["bounded"]["line"] and outcome["bounded"]["history"])
        self.assertIsNotNone(outcome["partial"])
        self.assertFalse(outcome["partial"]["band"], "a band was drawn with an upper bound missing")
        self.assertEqual(outcome["charts"], 2)
        self.assertEqual(self.errors, [])

    def test_a_one_step_range_shows_and_huge_flat_values_stay_finite(self):
        """Codex's review of #161. A one-step range drawn as a polygon had two corners at the
        same x, so it had no area and did not show; and a flat series at 1e20 drew every
        point at NaN, because 1e20 + 1 is 1e20 again and the scale divided by zero."""
        outcome = self.page.evaluate(
            """() => {
                const draw = (values, point, low, high) => {
                    const chart = forecastChart({labels: ['next'],
                        series: {labels: values.map((_, i) => 'p' + i), values},
                        forecast: {enough_data: true, points: [point], lower: [low], upper: [high]}});
                    document.body.appendChild(chart);
                    const band = chart.querySelector('.fband');
                    const box = band ? band.getBBox() : null;
                    const result = {area: box ? box.width * box.height : 0,
                                    finite: !/NaN|Infinity/.test(chart.outerHTML)};
                    chart.remove();
                    return result;
                };
                const small = forecastChart({labels: ['next'], series: {labels: ['a', 'b', 'c'],
                    values: [0.0031, 0.0029, 0.0034]}, forecast: {enough_data: true, points: [0.0032],
                    lower: [null], upper: [null]}});
                const ticks = [...small.querySelectorAll('text[text-anchor="end"]')]
                    .filter(t => +t.getAttribute('x') < 52).map(t => t.textContent);   // the y-axis gutter
                return {oneStep: draw([10, 12, 11], 12, 9, 15), huge: draw([1e20, 1e20], 1e20, 1e20, 1e20), ticks};
            }"""
        )
        self.assertGreater(outcome["oneStep"]["area"], 0, "a one-step range has no visible area")
        self.assertTrue(outcome["oneStep"]["finite"])
        self.assertTrue(outcome["huge"]["finite"], "a flat series at 1e20 drew NaN coordinates")
        # Review of #159: two decimals labelled every gridline of a small series 0.
        self.assertEqual(outcome["ticks"], ["0.0029", "0.00315", "0.0034"])
        self.assertEqual(self.errors, [])

    def test_a_reopened_chat_draws_its_forecast_again(self):
        """A saved message kept only the tool digest, cut at 2,000 characters, so reopening a
        chat lost every forecast chart. It now keeps the chart's own small payload."""
        outcome = self.page.evaluate(
            """async () => {
                const NL = String.fromCharCode(10), realFetch = window.fetch;
                const values = Array.from({length: 200}, (_, i) => 100 + i + (i % 7));
                const done = {type: 'done', ok: true, message: '**Revenue: the next 3 months**',
                    data: {labels: ['n1', 'n2', 'n3'],
                           series: {labels: values.map((_, i) => 'p' + i), values, period: 'month'},
                           forecast: {enough_data: true, points: [301, 302, 303],
                                      lower: [290, 291, 292], upper: [310, 312, 314]}}};
                window.fetch = (url, opts) => String(url).indexOf('/api/stream') >= 0
                    ? Promise.resolve(new Response('data: ' + JSON.stringify(done) + NL + NL, {status: 200}))
                    : realFetch(url, opts);
                try { await send('forecast Revenue in sales.csv'); } finally { window.fetch = realFetch; }
                const drawn = () => { const charts = document.querySelectorAll('.msg .fchart');
                    return charts.length ? charts[charts.length - 1].textContent : null; };
                const live = drawn();
                const saved = curSession().msgs.filter(m => m.chart).pop();
                loadSession(current);
                return {live, reopened: drawn(), kept: saved ? saved.chart.series.values.length : null,
                        size: saved ? JSON.stringify(saved.chart).length : null};
            }"""
        )
        self.assertIn("last 24 of 200", outcome["live"])
        self.assertEqual(outcome["reopened"], outcome["live"], "the reopened chat drew a different chart, or none")
        self.assertEqual(outcome["kept"], 48)
        self.assertLess(outcome["size"], 4000)
        self.assertEqual(self.errors, [])

    def test_a_breakdown_draws_its_bars_with_names_as_text(self):
        """ "total revenue by region in sales.csv" answers with a bar per group, drawn from the
        numbers the tool computed. A group's name comes from the user's file, so it is text in
        the chart, never markup, and a reopened chat draws the bars again."""
        outcome = self.page.evaluate(
            """async () => {
                const NL = String.fromCharCode(10), realFetch = window.fetch;
                const hostile = '<img src=x onerror="window.__bar=1">';
                const done = {type: 'done', ok: true, message: '**Total Revenue by Region** · sales.csv, 10 rows',
                    data: {stat: 'sum', groups: [], chart: {kind: 'bar', title: 'Total Revenue by Region',
                           labels: ['North', 'South', hostile], values: [4870, 2240, -30], time: false}}};
                window.fetch = (url, opts) => String(url).indexOf('/api/stream') >= 0
                    ? Promise.resolve(new Response('data: ' + JSON.stringify(done) + NL + NL, {status: 200}))
                    : realFetch(url, opts);
                try { await send('total revenue by region in sales.csv'); } finally { window.fetch = realFetch; }
                const last = () => { const charts = document.querySelectorAll('.msg .bchart');
                    return charts.length ? charts[charts.length - 1] : null; };
                const chart = last();
                if (!chart) return null;
                const live = {bars: chart.querySelectorAll('rect').length, height: chart.getBoundingClientRect().height,
                              text: chart.textContent, images: chart.querySelectorAll('img').length,
                              finite: !/NaN|Infinity/.test(chart.outerHTML)};
                loadSession(current);
                const again = last();
                return {live, reopened: again ? again.textContent : null, injected: window.__bar || 0};
            }"""
        )
        self.assertIsNotNone(outcome, "no bar chart was drawn for a breakdown")
        live = outcome["live"]
        self.assertEqual(live["bars"], 3)
        self.assertGreater(live["height"], 40)
        self.assertIn('<img src=x onerror="window.__bar=1">'[:21], live["text"])
        self.assertEqual((live["images"], outcome["injected"]), (0, 0), "a name from the file was read as markup")
        self.assertTrue(live["finite"])
        self.assertEqual(outcome["reopened"], live["text"], "the reopened chat drew a different chart, or none")
        self.assertEqual(self.errors, [])

    def test_copying_works_without_a_secure_context(self):
        """navigator.clipboard is also absent outside a secure context. One Copy button
        used it unguarded and reported 'Blocked' on a phone."""
        outcome = self.page.evaluate(
            """async () => {
                const saved = navigator.clipboard;
                try {
                    Object.defineProperty(navigator, 'clipboard', {value: undefined, configurable: true});
                    const ok = await copyText('some text');
                    return { returned: typeof ok, threw: null };
                } catch (e) {
                    return { returned: null, threw: String(e) };
                } finally {
                    Object.defineProperty(navigator, 'clipboard', {value: saved, configurable: true});
                }
            }"""
        )
        self.assertIsNone(outcome["threw"], "copyText threw without navigator.clipboard")
        self.assertEqual(outcome["returned"], "boolean")

    def test_stopping_speech_stops_the_rest_of_the_answer(self):
        """Pressing Space silenced the sentence being spoken and then carried straight on
        with the next one: the turn was still streaming, and clearing the queue did nothing
        about the `tts` events still arriving. Drives the real send() loop against a
        synthetic stream, so the epoch gate in the shipped code is what is under test."""
        outcome = self.page.evaluate(
            """async () => {
                const NL = String.fromCharCode(10);
                const spoken = [];
                speechSynthesis.speak = (u) => { spoken.push(u.text); setTimeout(() => { if (u.onend) u.onend(); }, 5); };
                listen = () => {};                       // the microphone is not what this tests
                let push = null, close = null;
                const realFetch = window.fetch;
                window.fetch = (url, opts) => {
                    if (String(url).indexOf('/api/stream') >= 0) {
                        const body = new ReadableStream({ start(c) {
                            const enc = new TextEncoder();
                            push = (ev) => c.enqueue(enc.encode('data: ' + JSON.stringify(ev) + NL + NL));
                            close = () => { try { c.close(); } catch (e) {} };
                        }});
                        return Promise.resolve(new Response(body, { status: 200 }));
                    }
                    return realFetch(url, opts);
                };
                voiceActive = true;
                const turn = send('explain csv files');
                await new Promise(r => setTimeout(r, 200));
                push({ type: 'tts', text: 'First sentence of the answer.' });
                await new Promise(r => setTimeout(r, 200));
                const beforeStop = spoken.length;

                interruptNow();                          // Space / the Interrupt button

                push({ type: 'tts', text: 'Second sentence that must never be spoken.' });
                push({ type: 'tts', text: 'Third sentence that must never be spoken.' });
                push({ type: 'done', ok: true, message: 'A whole reply that must not be spoken either.' });
                close();
                await new Promise(r => setTimeout(r, 400));
                try { await turn; } catch (e) {}
                await new Promise(r => setTimeout(r, 300));
                window.fetch = realFetch; voiceActive = false;
                return { beforeStop: beforeStop, after: spoken.length, spoken: spoken };
            }"""
        )
        self.assertEqual(outcome["beforeStop"], 1, "the first sentence should have been spoken")
        self.assertEqual(
            outcome["after"],
            1,
            "speech continued after the stop: " + repr(outcome["spoken"]),
        )

    def test_server_speech_can_be_interrupted_by_talking(self):
        """Server STT records instead of running the browser recognizer, so `bargeStart`
        returned immediately whenever `useServerStt()` was true — which is the default as
        soon as the server has an engine. Nothing could interrupt by voice at all. Barge-in
        now watches the microphone level, learning how loud our own output leaks past echo
        cancellation before treating anything as the user."""
        outcome = self.page.evaluate(
            """async () => {
                const FRAME = 4096, RATE = 48000;
                navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {} }] });
                let proc = null;
                window.AudioContext = function () {
                    this.sampleRate = RATE;
                    this.createMediaStreamSource = () => ({ connect() {}, disconnect() {} });
                    this.createGain = () => ({ gain: { value: 0 }, connect() {}, disconnect() {} });
                    this.createScriptProcessor = () => { proc = { onaudioprocess: null, connect() {}, disconnect() {} }; return proc; };
                    this.close = () => {};
                };
                window.webkitAudioContext = window.AudioContext;
                const feed = (peak, frames) => {
                    if (!proc || !proc.onaudioprocess) return;   // not listening at this moment
                    for (let i = 0; i < frames; i++) {
                        const ch = new Float32Array(FRAME);
                        for (let j = 0; j < FRAME; j++) ch[j] = (j % 2) ? peak : -peak;
                        proc.onaudioprocess({ inputBuffer: { getChannelData: () => ch } });
                    }
                };
                sttServer = true; sttChosen = true; sttEngine = 'test-engine';   // the server-STT path
                voiceActive = true; speaking = true; bargeReset();
                bargeStart();
                await new Promise(r => setTimeout(r, 60));
                const armed = !!proc;
                if (!armed) { voiceActive = false; speaking = false;
                    return { armed: false, heldThroughOurOwnVoice: false, stopped: false }; }
                const epoch0 = ttsEpoch;
                const sent = [];
                const realSend = send, realFetch = window.fetch;
                send = async (q) => { sent.push(q); };
                let heard = 'G men.';
                window.fetch = async (url, init) => (String(url).includes('/api/transcribe')
                    ? { ok: true, json: async () => ({ ok: true, text: heard }) }
                    : realFetch(url, init));
                const wait = ms => new Promise(r => setTimeout(r, ms));
                // The reply is still being fetched: the room is quiet. Learning here set
                // the bar at the floor, and our own voice then cleared it - the loop.
                feed(0.001, 8);
                const audio = { paused: false, currentTime: 0.5, src: '',
                                pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } };
                activeAudio = audio;                 // playback starts
                feed(0.06, 6);                       // our own voice, learned as the floor
                feed(0.06, 6);                       // still only us: must not trigger
                const heldThroughOurOwnVoice = (ttsEpoch === epoch0 && speaking === true && !audio.paused);
                feed(0.35, 4);                       // something loud
                const pausedNotKilled = (audio.paused && ttsEpoch === epoch0 && speaking === true);
                await wait(1100); feed(0.001, 1);    // silence ends it; it transcribes as noise
                await wait(150);
                const resumedOnNoise = (!audio.paused && ttsEpoch === epoch0 && speaking === true && sent.length === 0);
                await wait(80);                      // listening again for a real interruption
                heard = 'stop and tell me the weather';
                feed(0.06, 6); feed(0.35, 4);        // the user talks over the reply
                await wait(1100); feed(0.001, 1);
                await wait(150);
                const stopped = (ttsEpoch > epoch0 && speaking === false && sent[0] === heard);
                try { bargeStop(); } catch (e) {}
                send = realSend; window.fetch = realFetch;
                activeAudio = null; voiceActive = false; speaking = false;
                return { armed: armed, heldThroughOurOwnVoice: heldThroughOurOwnVoice, pausedNotKilled: pausedNotKilled,
                         resumedOnNoise: resumedOnNoise, stopped: stopped, sent: sent };
            }"""
        )
        self.assertTrue(outcome["armed"], "barge-in never armed in server-STT mode")
        self.assertTrue(
            outcome["heldThroughOurOwnVoice"],
            "our own speech leaking into the mic triggered a barge-in",
        )
        # A loud moment only pauses: the recipe used to end at "cilant" and "G men." was
        # answered as a question.
        self.assertTrue(outcome["pausedNotKilled"], "a loud moment killed the reply instead of pausing it")
        self.assertTrue(
            outcome["resumedOnNoise"], "a garbled two-word transcript was answered: " + repr(outcome["sent"])
        )
        self.assertTrue(outcome["stopped"], "talking over the reply did not stop it: " + repr(outcome["sent"]))

    # A fake microphone for the server-STT voice paths, left on window.__rig. `feed` pushes
    # 4096-sample frames into whichever capture is listening and says whether one took
    # them - checked per frame, since a capture can stop part way through. /api/transcribe
    # answers with `rig.heard`, and send() is recorded rather than run.
    _VOICE_RIG = """() => {
        const FRAME = 4096, RATE = 48000;
        const rig = { proc: null, heard: '', sent: [] };
        navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {} }] });
        window.AudioContext = function () {
            this.sampleRate = RATE;
            this.createMediaStreamSource = () => ({ connect() {}, disconnect() {} });
            this.createGain = () => ({ gain: { value: 0 }, connect() {}, disconnect() {} });
            this.createScriptProcessor = () => { rig.proc = { onaudioprocess: null, connect() {}, disconnect() {} }; return rig.proc; };
            this.close = () => {};
        };
        window.webkitAudioContext = window.AudioContext;
        rig.feed = (peak, frames) => {
            let took = false;
            for (let i = 0; i < frames; i++) {
                if (!rig.proc || !rig.proc.onaudioprocess) break;
                const ch = new Float32Array(FRAME);
                for (let j = 0; j < FRAME; j++) ch[j] = (j % 2) ? peak : -peak;
                rig.proc.onaudioprocess({ inputBuffer: { getChannelData: () => ch } });
                took = true;
            }
            return took;
        };
        rig.wait = ms => new Promise(r => setTimeout(r, ms));
        // Sound, then the second of quiet that ends an utterance and sends it to be heard.
        rig.say = async (peak, frames) => {
            rig.feed(peak, frames);
            await rig.wait(1100); rig.feed(0.001, 1); await rig.wait(200);
        };
        const realFetch = window.fetch;
        window.fetch = async (url, init) => (String(url).includes('/api/transcribe')
            ? { ok: true, json: async () => (rig.reply || { ok: true, text: rig.heard }) }
            : realFetch(url, init));
        send = async (q) => { rig.sent.push(q); };
        sttServer = true; sttChosen = true; sttEngine = 'test-engine';
        // The page re-reads its engine from /api/health on load and every 12s. CI has no
        // engine, so an answer landing mid-test sent listen() and bargeStart() to the
        // browser recognizer and nothing reached this microphone; a laptop with an engine
        // never shows it. Keep the server path for the whole test.
        setSttEngine = () => {};
        window.__rig = rig;
    }"""

    def test_a_cough_is_not_an_interruption(self):
        """A loud moment only pauses the reply until its words are heard, but it counted
        toward the three-in-25s switch as if it had interrupted: three coughs during one
        reply switched voice interruption off for the session - silently, since the
        notice goes to the hidden voice panel. Only an interruption that goes through
        counts now. False pauses get their own limit instead: every sentence re-arms
        barge-in, so an echo that kept clearing the bar would pause the reply to its end."""
        self.page.evaluate(self._VOICE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const rig = window.__rig;
                const playing = () => ({ paused: false, currentTime: 0.5, src: '',
                    pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } });
                voiceActive = true; speaking = true; bargeReset();
                let audio = activeAudio = playing();
                const coughs = [];
                for (let i = 0; i < 3; i++) {
                    bargeStart(); await rig.wait(60);   // each sentence arms barge-in again
                    rig.feed(0.06, 6);                  // our own voice, learned as the floor
                    const heard = rig.feed(0.35, 4);    // a cough, which transcribes as nothing
                    const paused = audio.paused;
                    await rig.say(0.001, 1);
                    coughs.push({ heard: heard, paused: paused, resumed: !audio.paused });
                }
                const offAfterCoughs = bargeOff;
                // The next reply, and this time the user really does cut in.
                voiceTurnReset(); speaking = true;      // what send() does as a voice turn starts
                audio = activeAudio = playing();
                bargeStart(); await rig.wait(60);
                rig.heard = 'stop and tell me the weather';
                rig.feed(0.06, 6);
                await rig.say(0.35, 4);
                const out = { coughs: coughs, offAfterCoughs: offAfterCoughs, sent: rig.sent.slice(),
                              stoppedForTheUser: speaking === false };
                try { bargeStop(); } catch (e) {}
                activeAudio = null; voiceActive = false; speaking = false;
                return out;
            }"""
        )
        coughs = outcome["coughs"]
        self.assertFalse(outcome["offAfterCoughs"], "coughs switched voice interruption off: " + repr(coughs))
        for cough in coughs[:2]:
            self.assertTrue(
                cough["paused"] and cough["resumed"], "a cough should pause the reply, then resume it: " + repr(coughs)
            )
        self.assertFalse(
            coughs[2]["heard"] or coughs[2]["paused"],
            "a third false pause in one reply: the rest of the reply should play through: " + repr(coughs),
        )
        self.assertEqual(outcome["sent"], ["stop and tell me the weather"], "the next reply could not be interrupted")
        self.assertTrue(outcome["stoppedForTheUser"], "the interruption was sent but the reply kept speaking")

    def test_clicks_seconds_apart_are_not_speech(self):
        """Server-STT listening waits for a quarter second of sound before it treats the
        room as speech, but it added loud frames up across any gap, so three clicks
        seconds apart - typing, a mouse - reached 256ms, were transcribed ("Properly.")
        and answered. A quiet gap over 250ms now starts the count again, the rule
        barge-in already used."""
        self.page.evaluate(self._VOICE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const rig = window.__rig;
                speechEndedAt = performance.now() - 5000;   // nothing of ours is still in the air
                voiceActive = true; speaking = false; recognizing = false;
                rig.heard = 'Properly.';
                listen(); await rig.wait(60);
                const listening = rig.feed(0.001, 1);
                for (let i = 0; i < 3; i++) { rig.feed(0.3, 1); await rig.wait(400); rig.feed(0.001, 1); }
                await rig.say(0.001, 1);
                const afterClicks = rig.sent.slice();
                rig.heard = 'what is the weather tomorrow';
                await rig.say(0.3, 4);                      // the same loudness, held a third of a second
                const out = { listening: listening, afterClicks: afterClicks, afterSpeech: rig.sent.slice() };
                try { if (captureStop) captureStop(); } catch (e) {}
                voiceActive = false; recognizing = false;
                return out;
            }"""
        )
        self.assertTrue(outcome["listening"], "server-STT listening never opened the microphone")
        self.assertEqual(outcome["afterClicks"], [], "clicks seconds apart were answered as speech")
        self.assertEqual(outcome["afterSpeech"], ["what is the weather tomorrow"], "a real sentence was not heard")

    def test_server_listening_does_not_answer_our_own_words(self):
        """The browser recognizer always dropped a transcript that was really our own
        voice. The server-STT listening turn had no such check, so anything it caught of
        us - a reminder read aloud, the tail of a reply - was answered as the user."""
        self.page.evaluate(self._VOICE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const rig = window.__rig;
                speechEndedAt = performance.now() - 5000;
                voiceActive = true; speaking = false; recognizing = false;
                rememberSpoken('Your reminder: call the dentist about Thursday.');
                listen(); await rig.wait(60);
                rig.heard = 'your reminder call the dentist about thursday';
                await rig.say(0.3, 4);                      // us, heard back
                rig.heard = 'what time is it in london';
                await rig.say(0.3, 4);                      // the user, heard only if it listened again
                const out = { sent: rig.sent.slice() };
                try { if (captureStop) captureStop(); } catch (e) {}
                voiceActive = false; recognizing = false;
                return out;
            }"""
        )
        self.assertNotIn(
            "your reminder call the dentist about thursday",
            outcome["sent"],
            "our own reminder, heard back, was answered as the user",
        )
        self.assertEqual(outcome["sent"], ["what time is it in london"], "the user's own question was not heard")

    def test_server_listening_skips_the_tail_of_our_reply(self):
        """Speakers - Bluetooth ones especially - are still playing our last words for a
        few hundred ms after the browser reports playback ended. The browser path always
        ignored that window; the server-STT path heard it, and a tail garbled past the
        echo check ("Properly.") was answered."""
        self.page.evaluate(self._VOICE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const rig = window.__rig;
                voiceActive = true; speaking = false; recognizing = false;
                listen(); await rig.wait(60);
                speechEndedAt = performance.now();          // our reply has only just ended
                rig.heard = 'Properly.';
                await rig.say(0.3, 4);                      // ...and is still in the air
                const afterTail = rig.sent.slice();
                rig.heard = 'and what about tomorrow';
                await rig.say(0.3, 4);                      // the user, once it has passed
                const out = { afterTail: afterTail, afterUser: rig.sent.slice() };
                try { if (captureStop) captureStop(); } catch (e) {}
                voiceActive = false; recognizing = false;
                return out;
            }"""
        )
        self.assertEqual(outcome["afterTail"], [], "the tail of our own reply was answered as the user")
        self.assertEqual(outcome["afterUser"], ["and what about tomorrow"], "the user was not heard after the tail")

    def _magpie_tab(self, engine="riva:magpie", query=""):
        """The page as a browser tab sees it when /api/health names `engine` as the server's
        voice. The recognizer is inert (`window.__recs` holds each one made) and the speech
        engine stays the browser's, so nothing here touches a real microphone."""
        self.page.add_init_script("""
            window.SpeechRecognition = window.webkitSpeechRecognition = class {
                constructor() { (window.__recs = window.__recs || []).push(this); }
                start() {} stop() {} abort() {}
            };""")

        def health(route):
            response = route.fetch()
            body = response.json()
            body["tts"] = {"engine": engine}
            body["stt"] = {"engine": None}
            route.fulfill(response=response, json=body)

        self.page.route("**/api/health", health)
        self.page.goto(self.url + "/" + query)
        self.wait_js("e => ttsEngine === e", arg=engine)

    # /api/tts and the audio element, faked and left on window.__tab: each request is logged
    # as `ask <text>` and answered after `tab.delay` ms (503 for a text in `tab.fail`); each
    # audio element made is kept in `tab.audios` with the text it carries, and plays until
    # the test ends it. The browser's own voice logs `browser <text>` and ends at once.
    _MAGPIE_RIG = """() => {
        const tab = { log: [], audios: [], delay: 50, fail: new Set(), hold: new Set(), held: {}, refuse: false };
        tab.wait = ms => new Promise(r => setTimeout(r, ms));
        const realFetch = window.fetch;
        window.fetch = (url, init) => {
            if (String(url).indexOf('/api/tts') < 0) return realFetch(url, init);
            const text = JSON.parse(init.body).text;
            tab.log.push('ask ' + text);
            const answer = () => tab.fail.has(text)
                ? new Response('{"ok":false}', { status: 503 })
                : new Response(text, { status: 200 });
            // A held sentence is answered only when the test releases it: `tab.held[text]()`.
            if (tab.hold.has(text)) return new Promise(r => { tab.held[text] = () => r(answer()); });
            return new Promise(r => setTimeout(() => r(answer()),
                typeof tab.delay === 'function' ? tab.delay(text) : tab.delay));
        };
        // Which sentence an audio element carries: its bytes are the text, read as the blob is made.
        const RealBlob = window.Blob, realCreate = URL.createObjectURL, named = {};
        window.Blob = function (parts, opts) {
            const blob = new RealBlob(parts, opts);
            try { blob.text_ = new TextDecoder().decode(parts[0]); } catch (e) {}
            return blob;
        };
        URL.createObjectURL = blob => { const url = realCreate(blob); named[url] = blob.text_; return url; };
        window.Audio = function (src) {
            const a = { src: src, text: named[src], paused: true, currentTime: 0, onended: null, onerror: null,
                play() {
                    if (tab.refuse) return Promise.reject(new DOMException('no gesture', 'NotAllowedError'));
                    if (this.currentTime === 0) tab.log.push('play ' + this.text);   // not a resume
                    this.paused = false; this.currentTime = 0.1;
                    return Promise.resolve();
                },
                pause() { this.paused = true; } };
            tab.audios.push(a);
            return a;
        };
        tab.end = i => { const a = tab.audios[i]; if (a && a.onended) a.onended(); };
        speechSynthesis.speak = u => { tab.log.push('browser ' + u.text); setTimeout(() => { if (u.onend) u.onend(); }, 5); };
        listen = () => { tab.log.push('listen'); };
        window.__tab = tab;
    }"""

    def test_a_tab_speaks_through_magpie_and_fetches_the_next_sentence_ahead(self):
        """A tab spoke with speechSynthesis even when the server had NVIDIA's Magpie, which
        only the app window used. Each Magpie sentence costs ~0.7s, so the next one is
        fetched while the current one plays instead of after it ends."""
        self._magpie_tab()
        self.page.evaluate(self._MAGPIE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const tab = window.__tab;
                voiceActive = true; voiceTurnReset();
                enqueueTTS('First sentence.'); enqueueTTS('Second sentence.'); enqueueTTS('Third sentence.');
                voiceTurnDone('', ttsEpoch);
                await tab.wait(200);
                const whilePlayingFirst = tab.log.slice();
                tab.end(0); await tab.wait(10);    // the second is already here: no wait for it
                const rightAfterFirst = tab.log.slice();
                tab.end(1); await tab.wait(200); tab.end(2); await tab.wait(1000);
                const out = { whilePlayingFirst, rightAfterFirst, log: tab.log.slice() };
                voiceActive = false;
                return out;
            }"""
        )
        self.assertEqual(
            outcome["whilePlayingFirst"], ["ask First sentence.", "ask Second sentence.", "play First sentence."]
        )
        self.assertEqual(
            outcome["rightAfterFirst"][-2:],
            ["ask Third sentence.", "play Second sentence."],
            "the second sentence waited to be fetched: " + repr(outcome["rightAfterFirst"]),
        )
        self.assertEqual(
            outcome["log"],
            [
                "ask First sentence.",
                "ask Second sentence.",
                "play First sentence.",
                "ask Third sentence.",
                "play Second sentence.",
                "play Third sentence.",
                "listen",
            ],
        )

    def test_the_voice_follows_the_server_engine(self):
        """Magpie is used in a tab; the offline pyttsx3 voice is not (the browser's are
        better), so a tab keeps its own voice. The app window has no other voice at all."""
        cases = {}
        for engine, query in (("pyttsx3", ""), (None, "?app=1")):
            self._magpie_tab(engine, query)
            self.page.evaluate(self._MAGPIE_RIG)
            cases[(engine, query)] = self.page.evaluate(
                """async () => {
                    const tab = window.__tab;
                    voiceActive = true; voiceTurnReset();
                    enqueueTTS('Hello there.');
                    await tab.wait(150);
                    voiceActive = false;
                    return tab.log;
                }"""
            )
        self.assertEqual(cases[("pyttsx3", "")], ["browser Hello there."])
        self.assertEqual(cases[(None, "?app=1")], ["ask Hello there.", "play Hello there."])

    def test_a_sentence_magpie_cannot_voice_is_said_by_the_browser(self):
        """A failed /api/tts used to skip the sentence, which is all the app window can do.
        A tab has a voice of its own, so that one sentence is said in it, and the next goes
        back to Magpie. The same when the tab refuses to play audio at all."""
        self._magpie_tab()
        self.page.evaluate(self._MAGPIE_RIG)
        outcome = self.page.evaluate(
            """async () => {
                const tab = window.__tab;
                tab.fail.add('Second sentence.');
                voiceActive = true; voiceTurnReset();
                enqueueTTS('First sentence.'); enqueueTTS('Second sentence.'); enqueueTTS('Third sentence.');
                await tab.wait(200); tab.end(0);
                await tab.wait(200); tab.end(1);
                await tab.wait(200);
                const failed = tab.log.filter(l => !l.startsWith('ask '));
                tab.log.length = 0; tab.refuse = true; voiceTurnReset();
                enqueueTTS('Autoplay is refused.');
                await tab.wait(200);
                const refused = tab.log.filter(l => !l.startsWith('ask '));
                voiceActive = false;
                return { failed, refused, speaking };
            }"""
        )
        self.assertEqual(
            outcome["failed"], ["play First sentence.", "browser Second sentence.", "play Third sentence."]
        )
        self.assertEqual(outcome["refused"], ["browser Autoplay is refused."])

    def test_a_stop_drops_hosted_audio_already_on_its_way(self):
        """Space cleared the queue and moved the epoch on, but the sentence whose audio was
        still being fetched was not checked against either, so it played after the stop,
        over the listening turn. Holds in the app window too, which had the same gap."""
        for query in ("", "?app=1"):
            with self.subTest(window=query or "tab"):
                self._magpie_tab("riva:magpie", query)
                self.page.evaluate(self._MAGPIE_RIG)
                outcome = self.page.evaluate(
                    """async () => {
                        const tab = window.__tab;
                        voiceActive = true; voiceTurnReset();
                        tab.delay = 200;
                        enqueueTTS('A sentence still being made.');
                        await tab.wait(50);
                        interruptNow();                   // Space, while its audio is on the way
                        await tab.wait(400);
                        const duringFetch = tab.log.filter(l => l.startsWith('play') || l.startsWith('browser'));
                        tab.delay = 30; voiceTurnReset();
                        enqueueTTS('One sentence playing.'); enqueueTTS('The next, already fetched.');
                        await tab.wait(150);
                        const playing = tab.audios[tab.audios.length - 1];
                        interruptNow();                   // Space, while it plays
                        await tab.wait(300);
                        const out = { duringFetch, paused: playing.paused, speaking,
                                      played: tab.log.filter(l => l.startsWith('play') || l.startsWith('browser')) };
                        voiceActive = false;
                        return out;
                    }"""
                )
                self.assertEqual(outcome["duringFetch"], [], "audio fetched before the stop was played after it")
                self.assertTrue(outcome["paused"])
                self.assertFalse(outcome["speaking"])
                self.assertEqual(outcome["played"], ["play One sentence playing."])

    def test_talking_over_magpie_in_a_tab_stops_it(self):
        """Barge-in both ways while Magpie plays in a tab: the browser recognizer, and the
        server-STT microphone level, which pauses the audio element and resumes it on noise.
        The sentence fetched ahead must not play after either."""
        self._magpie_tab()
        self.page.evaluate(self._MAGPIE_RIG)
        recognizer = self.page.evaluate(
            """async () => {
                const tab = window.__tab, sent = [];
                send = async q => { sent.push(q); };
                voiceActive = true; voiceTurnReset(); bargeReset();
                enqueueTTS('The first sentence of a long answer.'); enqueueTTS('A second that must never play.');
                await tab.wait(150);
                barge.onresult({ results: [[{ transcript: 'stop and tell me the weather' }]] });
                await tab.wait(400);
                const out = { paused: tab.audios[0].paused, speaking, sent,
                              played: tab.log.filter(l => l.startsWith('play') || l.startsWith('browser')) };
                voiceActive = false;
                return out;
            }"""
        )
        self.assertEqual(recognizer["sent"], ["stop and tell me the weather"])
        self.assertTrue(recognizer["paused"])
        self.assertFalse(recognizer["speaking"])
        self.assertEqual(recognizer["played"], ["play The first sentence of a long answer."])

        self._magpie_tab()
        self.page.evaluate(self._VOICE_RIG)
        self.page.evaluate(self._MAGPIE_RIG)
        level = self.page.evaluate(
            """async () => {
                const rig = window.__rig, tab = window.__tab;
                voiceActive = true; voiceTurnReset(); bargeReset();
                enqueueTTS('Here is the first part of the recipe.'); enqueueTTS('And this part must never play.');
                await rig.wait(150);
                const audio = tab.audios[0];
                rig.feed(0.06, 6);                       // our own voice, learned as the floor
                rig.feed(0.35, 4);                       // something loud
                const paused = audio.paused && speaking;
                rig.heard = 'G men.'; await rig.say(0.001, 1);
                const resumed = !audio.paused && speaking;
                await rig.wait(80);
                rig.heard = 'stop and tell me the weather';
                rig.feed(0.06, 6); await rig.say(0.35, 4);
                await rig.wait(300);
                const out = { paused, resumed, stopped: audio.paused && !speaking, sent: rig.sent.slice(),
                              played: tab.log.filter(l => l.startsWith('play') || l.startsWith('browser')) };
                try { bargeStop(); } catch (e) {}
                voiceActive = false;
                return out;
            }"""
        )
        self.assertTrue(level["paused"], "a loud moment did not pause Magpie's audio")
        self.assertTrue(level["resumed"], "noise did not resume the reply")
        self.assertTrue(level["stopped"], "talking over the reply did not stop it")
        self.assertEqual(level["sent"], ["stop and tell me the weather"])
        self.assertEqual(level["played"], ["play Here is the first part of the recipe."])

    def test_a_real_hosted_reply_plays_to_the_end_in_a_tab(self):
        """End to end in Chromium, nothing faked on the page: the real /api/tts returns a
        real WAV and a real audio element plays each sentence through and moves on."""
        import wave

        asked = []

        def backend(text):
            asked.append(text)
            out = io.BytesIO()
            with wave.open(out, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(22050)
                wav.writeframes(b"\x00\x08" * 5512)  # a quarter second
            return out.getvalue()

        with patch.object(webui, "_TTS_BACKEND", backend):
            self._magpie_tab()
            self.page.locator("#ta").click()  # a real gesture, as clicking Voice would be
            outcome = self.page.evaluate(
                """async () => {
                    const log = [];
                    speechSynthesis.speak = u => { log.push('browser ' + u.text); setTimeout(() => { if (u.onend) u.onend(); }, 5); };
                    listen = () => { log.push('listen'); };
                    voiceActive = true; voiceTurnReset();
                    enqueueTTS('First sentence.'); enqueueTTS('Second sentence.');
                    voiceTurnDone('', ttsEpoch);
                    const t0 = performance.now();
                    while (!log.includes('listen') && performance.now() - t0 < 5000) await new Promise(r => setTimeout(r, 25));
                    voiceActive = false;
                    return { log, ms: Math.round(performance.now() - t0) };
                }"""
            )
        # Both requests are out at once (the second is fetched ahead), so the threaded server may
        # take either first; the order they PLAY in is the queue's, held by the fake-rig test.
        self.assertEqual(sorted(asked), ["First sentence.", "Second sentence."])
        self.assertEqual(outcome["log"], ["listen"], "a sentence did not play through: " + repr(outcome))

    def test_long_tool_reply_uses_server_chunks_with_prefetch_and_browser_fallback(self):
        """A real voice SSE turn hands each final-result sentence to the existing page queue."""
        first = "The first section records the work completed and the tests that passed."
        second = "The second section explains the remaining risk and who will review it."
        third = "The third section gives the next action and the expected user result."
        fourth = "The final section confirms that every relevant sentence was heard in order."
        reply = " ".join((first, second, third, fourth, first, third))

        async def instant(*args, **kwargs):
            return ToolResult.success(reply)

        self._magpie_tab()
        self.page.evaluate(self._MAGPIE_RIG)
        with patch.object(webui._orchestrator, "handle", instant):
            outcome = self.page.evaluate(
                """async ({reply, second}) => {
                    const tab=window.__tab;
                    tab.delay=text=>20+2*text.length;
                    tab.fail.add(second);
                    tab.hold.add(second);       // answered only after the first sentence is heard
                    voiceActive=true;
                    const ending=setInterval(()=>{
                      for(const a of tab.audios){
                        if(!a.paused&&!a.ended){a.ended=true;setTimeout(()=>{if(a.onended)a.onended();},70);}
                      }
                    },5);
                    const t0=performance.now();
                    const turn=send('offline tool result');
                    while(!tab.log.some(l=>l.startsWith('play '))&&performance.now()-t0<5000)
                      await tab.wait(5);
                    const firstMs=Math.round(performance.now()-t0), duringFirst=tab.log.slice();
                    const secondPending=typeof tab.held[second]==='function';
                    if(secondPending)tab.held[second]();
                    await turn;
                    while(!tab.log.includes('listen')&&performance.now()-t0<9000)await tab.wait(10);
                    clearInterval(ending);
                    const spoken=tab.log.filter(l=>l.startsWith('play ')||l.startsWith('browser '))
                                        .map(l=>l.replace(/^(play|browser) /,''));
                    const result={firstMs, duringFirst, secondPending, spoken, log:tab.log.slice()};
                    voiceActive=false;return result;
                }""",
                {"reply": reply, "second": second},
            )
        # The second sentence's synthesis is held open, so the first can only be heard if playback
        # does not wait for it: a page that waited would deadlock until the hang bound. This was
        # "under 800ms", which a shared CI runner missed at 817 with everything in order (Codex
        # suggested the hold, review of #256).
        self.assertLess(outcome["firstMs"], 4000, outcome)
        self.assertTrue(outcome["secondPending"], outcome)
        # About SPOKEN_WORDS are said aloud, then the pointer to the screen (spoken.py, #298).
        heard = (first, second, third, fourth, MORE_ON_SCREEN)
        self.assertEqual(
            [entry for entry in outcome["log"] if entry.startswith("ask ")],
            ["ask " + sentence for sentence in heard],
            "the final done message was synthesized again",
        )
        self.assertIn("ask " + second, outcome["duringFirst"], "the next sentence was not prefetched")
        self.assertIn("browser " + second, outcome["log"], "a failed sentence lost its fallback")
        self.assertEqual(" ".join(outcome["spoken"]).split(), " ".join(heard).split())

    def test_stop_drops_a_long_tool_reply_whose_first_chunk_is_still_fetching(self):
        reply = "A long tool result should be spoken sentence by sentence. " * 12

        async def instant(*args, **kwargs):
            return ToolResult.success(reply)

        self._magpie_tab()
        self.page.evaluate(self._MAGPIE_RIG)
        with patch.object(webui._orchestrator, "handle", instant):
            outcome = self.page.evaluate(
                """async () => {
                    const tab=window.__tab;
                    tab.delay=300;
                    voiceActive=true;
                    const turn=send('offline tool result');
                    while(!tab.log.some(l=>l.startsWith('ask ')))await tab.wait(5);
                    interruptNow();
                    await turn;await tab.wait(450);
                    const result={log:tab.log.slice(), speaking, queued:ttsQueue.length};
                    voiceActive=false;return result;
                }"""
            )
        self.assertTrue(any(entry.startswith("ask ") for entry in outcome["log"]))
        self.assertFalse(any(entry.startswith(("play ", "browser ")) for entry in outcome["log"]))
        self.assertFalse(outcome["speaking"])
        self.assertEqual(outcome["queued"], 0)

    # The voice notice, if one is showing: its text, and whether it is really on screen -
    # a box, inside the window, and not painted over by anything else.
    _VOICE_NOTICE = """() => {
        const card = document.querySelector('#remtray [data-voice-notice]');
        if (!card) return null;
        const r = card.getBoundingClientRect();
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return { text: card.textContent, height: r.height,
                 inside: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight,
                 uncovered: !!hit && card.contains(hit),
                 count: document.querySelectorAll('#remtray [data-voice-notice]').length };
    }"""

    def test_a_voice_notice_is_on_screen_in_every_layout(self):
        """Voice notices were written into #vtrans, inside a panel that has been display:none
        since June, so voice interruption switching itself off told nobody. They go to the
        reminder tray now, which is fixed to the window. Asserted as a real, uncovered box in
        every layout - not `hidden === false`, which is how the meter shipped invisible."""
        self.page.evaluate(
            "() => { voiceActive = true; bargeReset(); bargeAllowed(); bargeAllowed(); bargeAllowed(); voiceActive = false; }"
        )
        layouts = (
            ("1440", {"width": 1440, "height": 950}, ""),
            ("1440 compact", {"width": 1440, "height": 950}, "setCompact(true)"),
            ("1440 orb focus", {"width": 1440, "height": 950}, "setCompact(false); setOrbFocus(true, false, true)"),
            ("1000", {"width": 1000, "height": 800}, "setOrbFocus(false, false, true)"),
            ("700", {"width": 700, "height": 900}, ""),
            ("390", {"width": 390, "height": 844}, ""),
        )
        for name, size, setup in layouts:
            with self.subTest(layout=name):
                self.page.set_viewport_size(size)
                if setup:
                    self.page.evaluate("() => { " + setup + "; }")
                seen = self.page.evaluate(self._VOICE_NOTICE)
                self.assertIsNotNone(seen, name + ": voice interruption switched off with no notice at all")
                self.assertIn("voice interruption is off", seen["text"])
                self.assertGreater(seen["height"], 0, name + ": the notice has no box on screen")
                self.assertTrue(seen["inside"], name + ": the notice runs off the window")
                self.assertTrue(seen["uncovered"], name + ": something is drawn over the notice")

        self.page.set_viewport_size({"width": 1440, "height": 950})
        self.page.evaluate("() => { voiceNotice('first'); voiceNotice('second'); }")
        self.assertEqual(self.page.evaluate(self._VOICE_NOTICE)["count"], 1, "notices stacked instead of replacing")
        self.page.click("#remtray [data-voice-notice] .apbtn")
        self.assertIsNone(self.page.evaluate(self._VOICE_NOTICE), "Dismiss left the notice up")
        self.page.evaluate("() => { voiceNotice('stale'); bargeReset(); }")
        self.assertIsNone(
            self.page.evaluate(self._VOICE_NOTICE), "restarting voice, or Space, left a notice that no longer holds"
        )

    def test_a_blocked_microphone_says_so(self):
        """The server-STT listening turn wrote "Microphone permission is needed" into the
        hidden panel, and voice just went quiet."""
        self.page.evaluate(self._VOICE_RIG)
        self.page.evaluate("""async () => {
            navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('denied', 'NotAllowedError'); };
            voiceActive = true; speaking = false; recognizing = false;
            listen(); await window.__rig.wait(60);
            voiceActive = false; recognizing = false;
        }""")
        seen = self.page.evaluate(self._VOICE_NOTICE)
        self.assertIsNotNone(seen, "a blocked microphone left no notice on screen")
        self.assertIn("Microphone permission is needed for voice.", seen["text"])
        self.assertGreater(seen["height"], 0)

    def test_a_broken_speech_engine_says_so_and_silence_does_not(self):
        """/api/transcribe answers `ok: false` both when it heard nothing and when there is
        no engine at all. Only the second deserves a notice - surfacing every `ok: false`
        would put a card up after every quiet moment."""
        self.page.evaluate(self._VOICE_RIG)
        outcome = self.page.evaluate("""async () => {
            const rig = window.__rig;
            speechEndedAt = performance.now() - 5000;
            voiceActive = true; speaking = false; recognizing = false;
            rig.reply = { ok: false, text: '', message: 'Transcribed voice.wav: no speech found.', failed: false };
            listen(); await rig.wait(60);
            await rig.say(0.3, 4);                          // heard nothing
            const afterSilence = !!document.querySelector('#remtray [data-voice-notice]');
            rig.reply = { ok: false, text: '', message: 'Speech-to-text needs an engine: pip install laptop-agent[stt]', failed: true };
            await rig.say(0.3, 4);                          // there is no engine
            const out = { afterSilence: afterSilence, sent: rig.sent.slice() };
            try { if (captureStop) captureStop(); } catch (e) {}
            voiceActive = false; recognizing = false;
            return out;
        }""")
        self.assertFalse(outcome["afterSilence"], "hearing nothing put up a notice")
        seen = self.page.evaluate(self._VOICE_NOTICE)
        self.assertIsNotNone(seen, "a missing speech engine left no notice on screen")
        self.assertIn("pip install", seen["text"])
        self.assertEqual(outcome["sent"], [], "a failed transcription was answered")

    def test_the_browser_recognizer_says_why_voice_stopped(self):
        """A blocked microphone ends voice mode, and the only sign was the Voice pill
        turning off - the reason went to the hidden panel."""
        # SR is captured when the page loads, so the fake has to exist before the script runs.
        self.page.add_init_script("""
            window.SpeechRecognition = window.webkitSpeechRecognition = class {
                start() { if (window.__recThrows) throw new Error('the device is busy'); }
                stop() {} abort() {}
            };""")
        self.page.reload()
        outcome = self.page.evaluate("""() => {
            sttServer = false; sttChosen = true;            // the browser recognizer, whatever /api/health says
            voiceActive = true; speaking = false; recognizing = false;
            listen();
            rec.onerror({ error: 'not-allowed' });
            const blocked = document.querySelector('#remtray [data-voice-notice]');
            const out = { blocked: blocked ? blocked.textContent : null, endedVoice: voiceActive === false };
            voiceNotice('');                                // so the next notice has to be the new one
            window.__recThrows = true;
            voiceActive = true; recognizing = false;
            listen();
            const busy = document.querySelector('#remtray [data-voice-notice]');
            out.busy = busy ? busy.textContent : null;
            voiceActive = false; recognizing = false;
            return out;
        }""")
        self.assertIsNotNone(outcome["blocked"], "a blocked microphone ended voice with no notice")
        self.assertIn("Microphone blocked", outcome["blocked"])
        self.assertTrue(outcome["endedVoice"])
        self.assertIsNotNone(outcome["busy"], "a microphone that would not start left no notice")
        self.assertIn("Could not start the microphone: the device is busy", outcome["busy"])

    def test_voice_panel_shows_the_microphone_level_against_the_threshold(self):
        """Barge-in was fixed twice and still reported as not working, because the level it
        needs was a constant inside a closure — nobody could see what the microphone heard.
        The voice panel now meters it live, and the floor under the threshold is a slider,
        so the number can be tuned from the room instead of from source."""
        outcome = self.page.evaluate(
            """async () => {
                const FRAME = 4096, RATE = 48000;
                navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {} }] });
                let proc = null;
                window.AudioContext = function () {
                    this.sampleRate = RATE;
                    this.createMediaStreamSource = () => ({ connect() {}, disconnect() {} });
                    this.createGain = () => ({ gain: { value: 0 }, connect() {}, disconnect() {} });
                    this.createScriptProcessor = () => { proc = { onaudioprocess: null, connect() {}, disconnect() {} }; return proc; };
                    this.close = () => {};
                };
                window.webkitAudioContext = window.AudioContext;
                // One frame every ~85ms, the cadence a 4096-sample buffer really arrives at.
                // Fed back to back the meter's paint throttle would swallow all but the first.
                const feed = async (peak, frames) => {
                    for (let i = 0; i < frames; i++) {
                        const ch = new Float32Array(FRAME);
                        for (let j = 0; j < FRAME; j++) ch[j] = (j % 2) ? peak : -peak;
                        proc.onaudioprocess({ inputBuffer: { getChannelData: () => ch } });
                        await new Promise(r => setTimeout(r, 90));
                    }
                };
                const box = document.getElementById('vmeter');
                const now = () => document.getElementById('vmnow').textContent;
                const trig = () => document.getElementById('vmtrig').textContent;
                const width = () => document.getElementById('vmfill').style.width;
                const over = () => document.getElementById('vmfill').parentNode.classList.contains('over');

                // The slider sets the floor, and says so in the popover.
                const range = document.getElementById('bargeRange');
                range.value = '80';
                range.dispatchEvent(new Event('input'));
                const label = document.getElementById('bargeVal').textContent;

                // On screen, not merely hidden=false. The meter used to live inside
                // #voice, which has been display:none since f6a145d dropped the written
                // overlay — so it reported itself shown while rendering nothing at all,
                // and this test passed throughout.
                const onScreen = () => box.getBoundingClientRect().height > 0
                    && getComputedStyle(box).visibility !== 'hidden';

                const hiddenBefore = box.hidden;
                sttServer = true; sttChosen = true; sttEngine = 'test-engine';
                voiceActive = true; speaking = true; bargeReset();
                bargeStart();
                await new Promise(r => setTimeout(r, 60));
                if (!proc) { voiceActive = false; speaking = false;
                    return { armed: false }; }
                const shownWhileArmed = !box.hidden;
                const paintedWhileArmed = onScreen();
                const threshold = trig();

                await feed(0.02, 6);                 // our own voice, learned as the leak
                const quiet = { now: now(), width: width(), over: over() };
                await feed(0.30, 1);                 // someone talking, but not yet 220ms
                const loud = { now: now(), width: width(), over: over() };

                try { bargeStop(); } catch (e) {}
                const hiddenAfter = box.hidden;
                voiceActive = false; speaking = false;
                return { armed: true, label: label, threshold: threshold,
                         hiddenBefore: hiddenBefore, shownWhileArmed: shownWhileArmed,
                         paintedWhileArmed: paintedWhileArmed, paintedAfter: onScreen(),
                         hiddenAfter: hiddenAfter, quiet: quiet, loud: loud };
            }"""
        )
        self.assertTrue(outcome["armed"], "barge-in never armed in server-STT mode")
        self.assertTrue(outcome["hiddenBefore"], "the meter is on screen when nothing is listening")
        self.assertTrue(outcome["shownWhileArmed"], "the meter stayed hidden while barge-in listened")
        self.assertTrue(outcome["paintedWhileArmed"], "the meter reported itself shown but rendered nothing on screen")
        self.assertFalse(outcome["paintedAfter"], "the meter was still drawn after the microphone went")
        self.assertTrue(outcome["hiddenAfter"], "the meter outlived the microphone")
        self.assertEqual(outcome["label"], "0.080", "the slider does not report the level it set")
        self.assertEqual(
            outcome["threshold"],
            "0.080",
            "the meter shows a threshold the slider did not set: " + repr(outcome["threshold"]),
        )
        self.assertEqual(outcome["quiet"]["now"], "0.020", "the meter misreports a quiet room")
        self.assertFalse(outcome["quiet"]["over"], "our own leakage was shown as loud enough to cut in")
        self.assertEqual(outcome["loud"]["now"], "0.300", "the meter misreports a raised voice")
        self.assertTrue(outcome["loud"]["over"], "a voice well over the threshold was not shown as over it")
        self.assertGreater(
            float(outcome["loud"]["width"].rstrip("%")),
            float(outcome["quiet"]["width"].rstrip("%")),
            "the bar did not grow when the room got louder",
        )

    def test_the_microphone_meter_is_readable_where_the_presence_panel_is_not(self):
        """#121 finally put the meter on screen — at the foot of `.stage`. But `.stage` is
        display:none under `body.compact` and at both width breakpoints, so the number the
        0.045 barge-in floor has to be tuned against was still unreadable on a small laptop,
        on a phone, and for anyone using the compact-layout toggle. The dock is fixed to the
        viewport now and moves to sit above the composer wherever the presence panel is not
        on screen. Asserts a real box, not `hidden === false`: an element inside a
        display:none parent reports `hidden` as false, which is exactly how the meter
        shipped invisible for three months."""
        armed = self.page.evaluate(
            """async () => {
                navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {} }] });
                let proc = null;
                window.AudioContext = function () {
                    this.sampleRate = 48000;
                    this.createMediaStreamSource = () => ({ connect() {}, disconnect() {} });
                    this.createGain = () => ({ gain: { value: 0 }, connect() {}, disconnect() {} });
                    this.createScriptProcessor = () => { proc = { onaudioprocess: null, connect() {}, disconnect() {} }; return proc; };
                    this.close = () => {};
                };
                window.webkitAudioContext = window.AudioContext;
                sttServer = true; sttChosen = true; sttEngine = 'test-engine';
                voiceActive = true; speaking = true; bargeReset(); bargeStart();
                await new Promise(r => setTimeout(r, 80));
                return !!proc;
            }"""
        )
        self.assertTrue(armed, "barge-in never armed in server-STT mode")
        geometry = """() => {
            const meter = document.getElementById('vmeter');
            const box = document.querySelector('.composer .box');
            const m = meter.getBoundingClientRect(), b = box.getBoundingClientRect();
            return { height: m.height, width: m.width, top: m.top, bottom: m.bottom,
                     left: m.left, right: m.right, boxTop: b.top,
                     visibility: getComputedStyle(meter).visibility,
                     stage: getComputedStyle(document.querySelector('.stage')).display,
                     stageRect: document.querySelector('.stage').getBoundingClientRect().toJSON() };
        }"""
        try:
            # The orb-centred layout keeps the stage as a band above the chat at every
            # width, so the meter docks above the composer in every layout; the compact
            # toggle is the one that takes the stage away entirely.
            for label, width, height, compact in (
                ("compact toggle", 1440, 950, True),
                ("tablet width", 1000, 900, False),
                ("phone width", 390, 844, False),
                ("desktop width", 1440, 950, False),
            ):
                self.page.set_viewport_size({"width": width, "height": height})
                self.page.evaluate("on => setCompact(on)", arg=compact)
                self.page.wait_for_timeout(120)
                seen = self.page.evaluate(geometry)
                if compact:
                    self.assertEqual(seen["stage"], "none", f"{label}: compact layout still shows the orb")
                self.assertGreater(seen["height"], 0, f"{label}: the meter has no box on screen")
                self.assertGreater(seen["width"], 0, f"{label}: the meter has no box on screen")
                self.assertNotEqual(seen["visibility"], "hidden", f"{label}: the meter is invisible")
                # Readable means not sitting on top of the composer, and not off the edge.
                self.assertLessEqual(seen["bottom"], seen["boxTop"] + 1, f"{label}: the meter covers the composer")
                self.assertGreaterEqual(seen["left"], 0, f"{label}: the meter runs off the left edge")
                self.assertLessEqual(seen["right"], width, f"{label}: the meter runs off the right edge")
                self.assertGreater(seen["top"], 0, f"{label}: the meter is above the top of the window")
                if not compact:
                    # inside the chat column, not over the rail
                    self.assertGreaterEqual(
                        seen["left"], seen["stageRect"]["x"], f"{label}: the meter spilled over the rail"
                    )
        finally:
            self.page.set_viewport_size({"width": 1440, "height": 950})
            self.page.evaluate("setCompact(false)")
            self.page.evaluate("try{bargeStop();}catch(e){} voiceActive=false; speaking=false;")

    def _motion_page(self):
        """A page that actually animates. The shared context is reduced_motion="reduce",
        where orb focus deliberately jumps straight to the end state."""
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 950}, reduced_motion="no-preference")
        ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort())
        page = ctx.new_page()
        page.goto(self.url)
        self.addCleanup(ctx.close)
        # The stage is tall over an empty chat and docks small once a message exists, and
        # the page's own greeting can arrive mid-test. Start from a conversation, with the
        # stage's height transition finished, so the docked size cannot change under a test.
        page.evaluate("() => { clearEmpty(); renderMsg('user', 'hello'); }")
        page.wait_for_timeout(700)
        return page

    # Records the drawn sphere per frame: drawSphere clears the canvas, then plots every
    # particle with arc(), so the spread of those x values is the sphere's width on screen
    # and their midpoint is its centre. That is the thing the eye follows, and the only
    # thing that actually animates — the layout underneath snaps.
    _TRACK_ORB = """() => {
        const cv = document.getElementById('core'), ctx = cv.getContext('2d');
        const arc = ctx.arc.bind(ctx), clear = ctx.clearRect.bind(ctx);
        let lo = 1e9, hi = -1e9;
        window.__frames = [];
        ctx.arc = (x, y, r, a, b) => { if (x < lo) lo = x; if (x > hi) hi = x; return arc(x, y, r, a, b); };
        ctx.clearRect = (a, b, c, d) => {
            if (hi > -1e9) window.__frames.push({ w: hi - lo, cx: (hi + lo) / 2 });
            lo = 1e9; hi = -1e9; return clear(a, b, c, d);
        };
    }"""

    def test_orb_focus_hides_the_chat_and_grows_the_orb_smoothly(self):
        """Hiding the chat has to grow the orb into the window, and back again. Chromium
        will not interpolate this grid (measured: the stage jumped 374px -> 1440px in one
        frame with a 500ms transition on it), so the sphere's centre and radius are eased
        in the canvas loop instead. This asserts it passes through the middle rather than
        cutting to the end."""
        page = self._motion_page()
        page.evaluate(self._TRACK_ORB)
        page.wait_for_timeout(200)
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                const last = () => window.__frames[window.__frames.length - 1];
                const stage = document.querySelector('.stage');
                const btn = document.getElementById('orbBtn');
                const docked = last();
                const dockedPos = getComputedStyle(stage).position;

                btn.click();
                const mark = window.__frames.length;
                await wait(900);
                const focused = last();
                const focusedPos = getComputedStyle(stage).position;
                const during = window.__frames.slice(mark, window.__frames.length - 2);
                const chatHidden = getComputedStyle(document.querySelector('main.chatcol')).opacity;
                const railHidden = getComputedStyle(document.querySelector('.left')).opacity;

                btn.click();
                await wait(900);
                const back = last();

                // frames strictly between the two end states, on width and on centre
                const lo = docked.w + (focused.w - docked.w) * 0.15;
                const hi = docked.w + (focused.w - docked.w) * 0.85;
                const tween = during.filter(f => f.w > lo && f.w < hi).length;
                const jumps = [];
                for (let i = 1; i < during.length; i++) jumps.push(Math.abs(during[i].w - during[i-1].w));
                return {
                    docked: docked, focused: focused, back: back,
                    dockedPos: dockedPos, focusedPos: focusedPos,
                    chatHidden: chatHidden, railHidden: railHidden,
                    tween: tween, frames: during.length,
                    biggestJump: jumps.length ? Math.max.apply(null, jumps) : 0,
                    classAfter: document.body.classList.contains('orbfocus'),
                };
            }"""
        )
        self.assertEqual(outcome["dockedPos"], "relative", "the stage was already an overlay")
        self.assertEqual(outcome["focusedPos"], "fixed", "the stage did not take over the window")
        self.assertEqual(outcome["chatHidden"], "0", "the chat is still visible in orb focus")
        self.assertEqual(outcome["railHidden"], "0", "the rail is still visible in orb focus")
        self.assertGreater(
            outcome["focused"]["w"],
            outcome["docked"]["w"] * 1.6,
            "the orb barely grew: " + repr((outcome["docked"], outcome["focused"])),
        )
        # Three, not six: this counts rendered frames, so it scales with whatever frame
        # rate the machine manages. A 60fps desktop puts ~13 frames in this band; the CI
        # runner draws ~34fps and put 5 there, failing a threshold tuned on a laptop.
        # Cutting straight to the end gives 0, so 3 still separates the two decisively,
        # and the largest-jump assertion below is the real guard on smoothness.
        self.assertGreaterEqual(
            outcome["tween"],
            3,
            "the orb cut to its new size instead of easing there — only "
            + str(outcome["tween"])
            + " intermediate frames of "
            + str(outcome["frames"]),
        )
        self.assertLess(
            outcome["biggestJump"],
            (outcome["focused"]["w"] - outcome["docked"]["w"]) * 0.5,
            "one frame moved most of the distance, so the growth is not smooth",
        )
        self.assertFalse(outcome["classAfter"], "orb focus did not come back off")
        self.assertLess(
            abs(outcome["back"]["w"] - outcome["docked"]["w"]),
            outcome["docked"]["w"] * 0.15,
            "the orb did not return to its docked size: " + repr((outcome["docked"], outcome["back"])),
        )

    def test_the_focused_orb_is_no_busier_than_the_docked_one(self):
        """Orb mode once drew three times the docked points, each twinkling on its own
        clock, and at full-window size it read as static (Jeevan, 2026-12-06). The focused
        sphere draws the docked set and flickers less, frame to frame, not more."""
        page = self._motion_page()
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                const cv = document.getElementById('core'), ctx = cv.getContext('2d');
                const arc = ctx.arc.bind(ctx), clear = ctx.clearRect.bind(ctx);
                let n = 0, alphas = [], frames = [];
                ctx.arc = (...a) => { n++; alphas.push(ctx.fillStyle); return arc(...a); };
                ctx.clearRect = (...a) => { if (n) frames.push({ n: n, a: alphas }); n = 0; alphas = []; return clear(...a); };
                // How much the same point's alpha moves between two frames, averaged.
                const flicker = (f1, f2) => {
                    const al = s => parseFloat(String(s).split(',')[3]) || 0;
                    let sum = 0; const k = Math.min(f1.a.length, f2.a.length);
                    for (let i = 0; i < k; i++) sum += Math.abs(al(f1.a[i]) - al(f2.a[i]));
                    return sum / k;
                };
                await wait(300);
                const d = frames.slice(-3);
                document.getElementById('orbBtn').click();
                await wait(1200);
                const f = frames.slice(-3);
                document.getElementById('orbBtn').click();
                return { docked: d[1].n, focused: f[1].n, dockedFlicker: flicker(d[0], d[1]), focusedFlicker: flicker(f[0], f[1]) };
            }"""
        )
        self.assertLessEqual(
            outcome["focused"], outcome["docked"], "orb mode draws more points than docked: " + repr(outcome)
        )
        self.assertLess(
            outcome["focusedFlicker"], outcome["dockedFlicker"], "orb mode flickers more than docked: " + repr(outcome)
        )

    def test_orb_focus_lands_even_when_no_frame_is_ever_drawn(self):
        """requestAnimationFrame is throttled to nothing when the window is occluded
        (measured in a real embedded pane: 0 frames in 300ms with visibilityState still
        'visible'). The easing runs in the canvas loop, so without a timer of its own the
        class would stay on with the chat faded to zero and no way back."""
        page = self._motion_page()
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                const btn = document.getElementById('orbBtn');
                const real = window.requestAnimationFrame;
                window.requestAnimationFrame = () => 0;      // nothing will be drawn again
                await wait(80);
                btn.click();
                await wait(900);
                const onClass = document.body.classList.contains('orbfocus');
                btn.click();
                await wait(900);
                const offClass = document.body.classList.contains('orbstage');
                // The class comes off when the orb lands; the chat then fades back over
                // its own transition, so wait for that rather than guessing a total.
                const col = document.querySelector('main.chatcol');
                let chat = getComputedStyle(col).opacity;
                for (let i = 0; i < 40 && chat !== '1'; i++) { await wait(50); chat = getComputedStyle(col).opacity; }
                window.requestAnimationFrame = real;
                return { onClass: onClass, offClass: offClass, chat: chat };
            }"""
        )
        self.assertTrue(outcome["onClass"], "orb focus never engaged")
        self.assertFalse(
            outcome["offClass"],
            "the overlay was stuck on with no frames to end it",
        )
        self.assertEqual(outcome["chat"], "1", "the chat never came back")

    def test_leaving_the_chat_view_while_focused_does_not_strand_the_page(self):
        """The other views hide the stage, so the canvas loop stops and the easing would
        never finish — leaving the body class on and the chat at opacity 0 on a page with
        no orb to explain why. Switching away has to land the layout immediately."""
        page = self._motion_page()
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                document.getElementById('orbBtn').click();
                await wait(700);
                const focused = document.body.classList.contains('orbfocus');
                location.hash = '#/overview';
                await wait(300);
                const away = { cls: document.body.className,
                               chat: getComputedStyle(document.querySelector('main.chatcol')).opacity,
                               btn: document.getElementById('orbBtn').style.display };
                location.hash = '#/chat';
                await wait(700);
                const col = document.querySelector('main.chatcol');
                let chat = getComputedStyle(col).opacity;
                for (let i = 0; i < 40 && chat !== '1'; i++) { await wait(50); chat = getComputedStyle(col).opacity; }
                return { focused: focused, away: away, backCls: document.body.className, backChat: chat };
            }"""
        )
        self.assertTrue(outcome["focused"], "orb focus never engaged")
        self.assertEqual(
            outcome["away"]["cls"],
            "",
            "orb focus survived a view switch that hides the orb: " + repr(outcome["away"]),
        )
        self.assertEqual(outcome["away"]["btn"], "none", "the orb button is offered on a view with no orb")
        self.assertEqual(outcome["backCls"], "", "orb focus came back on by itself")
        self.assertEqual(outcome["backChat"], "1", "the chat stayed hidden after returning to it")

    def test_escape_leaves_orb_focus(self):
        """Orb focus hides the chat and the rail, so the only things on screen are the orb
        and the header. Esc is the habitual way out of a mode, and it must not need the
        user to find the one small header button again."""
        page = self._motion_page()
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                document.getElementById('orbBtn').click();
                await wait(700);
                const before = document.body.classList.contains('orbfocus');
                document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
                await wait(900);
                const col = document.querySelector('main.chatcol');
                let chat = getComputedStyle(col).opacity;
                for (let i = 0; i < 40 && chat !== '1'; i++) { await wait(50); chat = getComputedStyle(col).opacity; }
                let saved = null; try { saved = localStorage.getItem('hudOrbFocus'); } catch (e) {}
                return { before: before, after: document.body.className, chat: chat, saved: saved };
            }"""
        )
        self.assertTrue(outcome["before"], "orb focus never engaged")
        self.assertEqual(outcome["after"], "", "Escape did not leave orb focus")
        self.assertEqual(outcome["chat"], "1", "the chat did not come back")
        self.assertEqual(outcome["saved"], "0", "leaving by Escape did not stick for the next load")

    def test_leaving_orb_focus_costs_the_same_as_entering_it(self):
        """One class used to carry both the intent and the overlay, and it only came off
        once the sphere had landed. Measured: entering faded the chat out over 500ms, but
        leaving sat still for 520ms and only then brought it back, finishing at 1100ms —
        and the ambient glow, sized as a percentage of a stage whose box changes when the
        overlay drops, snapped 760px to 248px in one frame on the way out."""
        page = self._motion_page()
        outcome = page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                const col = document.querySelector('main.chatcol');
                const stage = document.querySelector('.stage');
                const glow = () => parseFloat(getComputedStyle(stage, '::before').width);
                const btn = document.getElementById('orbBtn');
                const overlaid = () => document.body.classList.contains('orbstage');

                btn.click();
                await wait(900);
                const focusedGlow = glow();

                btn.click();
                const trail = [];
                for (let i = 0; i < 30; i++) {
                    trail.push({ t: i * 50, op: +getComputedStyle(col).opacity,
                                 glow: glow(), over: overlaid() });
                    await wait(50);
                }
                const drop = trail.findIndex(r => !r.over);      // overlay released here
                return { focusedGlow: focusedGlow, drop: drop,
                         beforeDrop: drop > 0 ? trail[drop - 1] : null,
                         settled: trail[trail.length - 1],
                         atHalf: trail[Math.min(5, trail.length - 1)] };
            }"""
        )
        self.assertGreater(outcome["drop"], 0, "the overlay never came off")
        before, settled = outcome["beforeDrop"], outcome["settled"]
        self.assertEqual(settled["op"], 1, "the chat never came back")
        # The chat has to move WITH the orb, not wait for it: by the time the overlay is
        # released it should be nearly back, not still invisible.
        self.assertGreater(
            before["op"],
            0.85,
            "the chat was still hidden when the orb landed, so leaving takes twice as long "
            "as entering: " + repr(before),
        )
        # And the glow must already be its docked size, or releasing the overlay pops it.
        self.assertLess(
            abs(before["glow"] - settled["glow"]),
            20,
            "the ambient glow jumped when the overlay was released: " + repr((before["glow"], settled["glow"])),
        )
        self.assertGreater(
            outcome["focusedGlow"],
            settled["glow"] * 1.5,
            "the glow did not grow with the orb at all",
        )

    def test_voice_can_be_started_while_the_orb_is_focused(self):
        """Orb focus hides the whole chat column, and the Voice pill lives in the composer.
        So voice could be ENDED from orb focus — Interrupt and End voice are in the stage —
        but never started: a click at the pill's own coordinates landed on the canvas."""
        outcome = self.page.evaluate(
            """async () => {
                const wait = ms => new Promise(r => setTimeout(r, ms));
                const hit = el => {
                    const r = el.getBoundingClientRect();
                    const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                    return t === el || el.contains(t);
                };
                const label = el => [...el.querySelectorAll('.vlabel')]
                    .filter(s => getComputedStyle(s).display !== 'none')
                    .map(s => s.textContent).join('');
                document.getElementById('orbBtn').click();
                await wait(400);
                const pill = document.getElementById('voiceBtn');
                const orbBtn = document.getElementById('orbVoiceBtn');
                const reachable = !!orbBtn && hit(orbBtn);
                const offLabel = label(orbBtn);
                orbBtn.click();
                await wait(150);
                const voicing = document.body.classList.contains('voicing');
                const onLabel = label(orbBtn);
                const stillReachable = hit(orbBtn);
                orbBtn.click();
                await wait(150);
                return { focused: document.body.classList.contains('orbfocus'),
                         pillReachable: hit(pill),
                         orbBtnReachable: reachable,
                         voicing: voicing, offLabel: offLabel, onLabel: onLabel,
                         stillReachable: stillReachable,
                         endedAgain: document.body.classList.contains('voicing'),
                         pillTracks: pill.classList.contains('on') };
            }"""
        )
        self.assertTrue(outcome["focused"], "orb focus never engaged")
        self.assertFalse(
            outcome["pillReachable"], "the composer pill is reachable in orb focus — this test proves nothing"
        )
        self.assertTrue(outcome["orbBtnReachable"], "the orb-focus voice button cannot be clicked")
        self.assertTrue(outcome["voicing"], "clicking it did not start voice")
        self.assertEqual(outcome["offLabel"], "Start voice")
        self.assertEqual(outcome["onLabel"], "End voice")
        # It toggles both ways rather than handing off to the .voice panel, which has been
        # display:none since f6a145d dropped the written overlay — End voice and Interrupt
        # are in that panel, so there is nothing on screen to hand off to.
        self.assertTrue(outcome["stillReachable"], "it vanished once voice was on, stranding the mode")
        self.assertFalse(outcome["endedAgain"], "a second click did not end voice")
        self.assertFalse(outcome["pillTracks"], "the composer pill did not follow the same state")

    def test_the_orb_stays_drawn_while_its_band_docks(self):
        """The stage shrinks from a tall row to a 104px band when a conversation starts, and a
        ResizeObserver refits the canvas. That callback runs after the frame's
        requestAnimationFrame has drawn, and resizing a canvas clears it, so every frame of
        the docking reached the screen blank (10 of 10 sampled) until the callback redrew."""
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 950}, reduced_motion="no-preference")
        ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort())
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.goto(self.url)
        page.evaluate("document.getElementById('newChat').click()")
        page.wait_for_timeout(700)
        blank = page.evaluate(
            """async () => {
                const cv = document.getElementById('core'), c = cv.getContext('2d');
                const lit = () => { const w = cv.width, h = cv.height, d = c.getImageData(w/2 - 20, h/2 - 20, 40, 40).data;
                                    let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 40) n++; return n; };
                renderMsg('user', 'hello');
                let blank = 0;
                // sampled between frames: after the ResizeObserver, before the next draw
                for (let i = 0; i < 24; i++) { await new Promise(r => setTimeout(r, 20)); if (lit() < 10) blank++; }
                return blank;
            }"""
        )
        self.assertEqual(blank, 0, f"the orb was blank in {blank} of 24 samples while its band docked")

    def test_the_orb_swells_with_the_loudness_of_its_voice(self):
        """While speaking, the sphere's radius follows the loudness envelope read from the
        server's WAV bytes, so it looks like it is talking rather than just glowing."""
        import math
        import struct

        rate = 16000
        samples = [
            int((0.9 if 0.2 < i / rate < 0.45 else 0.04) * 32767 * math.sin(2 * math.pi * 220 * i / rate))
            for i in range(int(rate * 0.6))
        ]
        data = struct.pack(f"<{len(samples)}h", *samples)
        wav = (
            b"RIFF"
            + struct.pack("<I", 36 + len(data))
            + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data"
            + struct.pack("<I", len(data))
            + data
        )
        env = self.page.evaluate(
            "b => { const e = wavEnvelope(new Uint8Array(b).buffer); return e && Array.from(e.v); }", list(wav)
        )
        self.assertIsNotNone(env, "a 16-bit PCM WAV gave no envelope")
        self.assertLess(env[5], 0.2, "silence read as loud")
        self.assertGreater(env[15], 0.8, "the loud syllable read as quiet")
        widths = self.page.evaluate(
            """async () => {
                const cv = document.getElementById('core'), c = cv.getContext('2d'), arc = c.arc.bind(c);
                const measure = async lvl => {
                    talkAudio = {paused: false, currentTime: 0}; talkEnv = {step: 0.02, v: new Float32Array([lvl])};
                    setCore('speaking');
                    for (let i = 0; i < 40; i++) talkLevel(0);       // let the smoothing settle
                    let lo = 1e9, hi = -1e9;
                    c.arc = (x, y, r, a, b) => { if (x < lo) lo = x; if (x > hi) hi = x; return arc(x, y, r, a, b); };
                    drawSphere(1); c.arc = arc; return hi - lo;
                };
                const quiet = await measure(0), loud = await measure(1);
                talkAudio = null; talkEnv = null; setCore('idle');
                return {quiet, loud};
            }"""
        )
        self.assertGreater(
            widths["loud"], widths["quiet"] * 1.12, "the orb did not swell with a loud voice: " + repr(widths)
        )

    def test_slash_menu_fills_the_composer_and_runs_actions(self):
        page = self.page
        page.focus("#ta")
        page.keyboard.type("/tr")
        self.assertFalse(page.locator("#slash").is_hidden(), "typing / did not open the command menu")
        self.assertIn("/translate", page.locator("#slash").inner_text())
        page.keyboard.press("Enter")
        value, caret = page.eval_on_selector("#ta", "e => [e.value, e.selectionStart]")
        self.assertEqual(value, "translate  to Spanish", "Enter sent or mangled the template")
        self.assertEqual(caret, len("translate "), "the caret is not where the words go")
        self.assertTrue(page.locator("#slash").is_hidden())
        self.assertEqual(page.locator(".msg.user").count(), 0, "picking a command sent a message")
        # every template is a phrase the instant router knows; spot-check it reaches the page
        page.fill("#ta", "")
        page.keyboard.type("/new")
        page.keyboard.press("Enter")
        self.assertEqual(page.eval_on_selector("#ta", "e => e.value"), "", "an action left its name in the composer")

    def test_reply_actions_regenerate_only_the_last_reply(self):
        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession();
            s.msgs.push({role:'user', text:'first question', at:Date.now()}, {role:'bot', text:'first answer', at:Date.now()});
            loadSession(s.id); window.__sent = []; send = t => { window.__sent.push(t); }; }""")
        self.assertEqual(page.locator(".msg.bot .regenbtn").count(), 1)
        self.assertEqual(page.locator(".msg.user .editbtn").count(), 1)
        page.locator(".msg.bot .regenbtn").click()
        self.assertEqual(
            page.evaluate("window.__sent"), ["first question"], "regenerate did not ask the question again"
        )
        self.assertEqual(page.locator(".msg").count(), 0, "the old question and answer stayed on screen")
        self.assertEqual(page.evaluate("curSession().msgs.length"), 0, "the old turn stayed in the saved chat")

    def test_correct_this_answer_starts_the_sentence_on_the_last_reply_only(self):
        from laptop_agent.corrections import correction_in

        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession();
            for (const n of ['first','second']) s.msgs.push({role:'user', text:n+' question', at:Date.now()}, {role:'bot', text:n+' answer', at:Date.now()});
            loadSession(s.id); window.__sent = []; send = t => { window.__sent.push(t); }; }""")
        page.locator(".msg.bot .wrongbtn").first.click()
        self.assertEqual(page.input_value("#ta"), "", "an older reply was offered a correction that lands on the last")
        page.locator(".msg.bot .wrongbtn").last.click()
        page.keyboard.type("Canberra")
        self.assertEqual(page.evaluate("window.__sent"), [], "it was sent before the user finished it")
        self.assertEqual(correction_in(page.input_value("#ta")), "it's Canberra", "the server would not keep it")

    def test_chat_search_filters_by_what_was_said(self):
        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession(); s.title = 'Weekend plans';
            s.msgs.push({role:'user', text:'what about spacetime curvature', at:Date.now()}); saveSessions(); renderSessions(); }""")
        page.fill("#chatSearch", "curvature")
        self.assertIn(
            "Weekend plans", page.locator("#sessions").inner_text(), "a match inside the messages was not found"
        )
        page.fill("#chatSearch", "no-such-words-here")
        self.assertIn("No chats match", page.locator("#sessions").inner_text())
        page.fill("#chatSearch", "")
        self.assertIn("Weekend plans", page.locator("#sessions").inner_text())

    # A reply streamed by the test, event by event, so the page can be read between events.
    STREAM_JS = """
        window.__events = (route) => {
            const NL = String.fromCharCode(10), enc = new TextEncoder(), realFetch = window.fetch;
            let ctl; const body = new ReadableStream({start(c) { ctl = c; }});
            window.__sent = null;
            window.fetch = (url, opts) => {
                if (String(url).indexOf(route) < 0) return realFetch(url, opts);
                window.__sent = JSON.parse(opts.body); window.fetch = realFetch;
                return Promise.resolve(new Response(body, {status: 200}));
            };
            return {
                send: ev => ctl.enqueue(enc.encode('data: ' + JSON.stringify(ev) + NL + NL)),
                close: () => ctl.close(),
            };
        };
        window.__tick = () => new Promise(r => setTimeout(r, 60));
        window.__lastBot = () => [...document.querySelectorAll('.msg.bot')].pop();
    """

    def test_live_thinking_is_open_while_the_model_thinks_and_folds_when_it_answers(self):
        self.page.evaluate("() => {" + self.STREAM_JS + "}")
        outcome = self.page.evaluate(
            """async () => {
                const s = __events('/api/stream'), turn = send('how do rainbows form');
                await __tick();
                s.send({type: 'reasoning', text: 'Light bends '});
                s.send({type: 'reasoning', text: 'in each drop.'});
                await __tick();
                const box = () => __lastBot().querySelector('.thinkblk');
                const during = {open: box().open, text: box().querySelector('.thinktext').textContent,
                                aboveReply: box().nextElementSibling === __lastBot().querySelector('.md')};
                s.send({type: 'token', text: 'Sunlight is refracted.'});
                await __tick();
                const answering = {open: box().open, summary: box().querySelector('summary').textContent};
                s.send({type: 'done', ok: true, message: 'Sunlight is refracted.', data: {}}); s.close();
                await turn;
                return {during, answering, reply: __lastBot().querySelector('.md').textContent,
                        blocks: __lastBot().querySelectorAll('.thinkblk').length};
            }"""
        )
        self.assertEqual(outcome["during"], {"open": True, "text": "Light bends in each drop.", "aboveReply": True})
        self.assertFalse(outcome["answering"]["open"], "the Thinking block stayed open once the answer started")
        self.assertRegex(outcome["answering"]["summary"], r"^Thought for \d+s$")
        self.assertEqual(outcome["reply"], "Sunlight is refracted.", "the reasoning leaked into the reply")
        self.assertEqual(outcome["blocks"], 1)

    def test_a_reply_without_reasoning_shows_no_thinking_block(self):
        self.page.evaluate("() => {" + self.STREAM_JS + "}")
        count = self.page.evaluate(
            """async () => {
                const s = __events('/api/stream'), turn = send('hello');
                await __tick();
                s.send({type: 'token', text: 'Hi there.'});
                s.send({type: 'done', ok: true, message: 'Hi there.', data: {}}); s.close();
                await turn;
                return document.querySelectorAll('.thinkblk').length;
            }"""
        )
        self.assertEqual(count, 0, "a Thinking block appeared for a model that sent no reasoning")

    def test_team_slash_command_runs_a_team_and_names_each_steps_agent(self):
        page = self.page
        page.evaluate("() => {" + self.STREAM_JS + "}")
        page.focus("#ta")
        page.keyboard.type("/team")
        page.keyboard.press("Enter")
        self.assertTrue(page.evaluate("agentMode && teamMode"), "/team did not turn team mode on")
        outcome = page.evaluate(
            """async () => {
                const s = __events('/api/agent'), turn = send('compare the weather in Paris and Tokyo');
                await __tick();
                s.send({type: 'start', goal: 'compare', team: true});
                s.send({type: 'step', step: {index: 0, thought: 'look', command: 'weather in Paris', status: 'ok',
                                             message: 'Sunny', agent: 'a1', depth: 1, tier: 'fast'}});
                s.send({type: 'step', step: {index: 0, thought: 'split', command: 'delegate fast weather in Paris',
                                             status: 'ok', message: 'Sunny', agent: '', depth: 0, tier: 'ultra'}});
                s.send({type: 'done', ok: true, message: 'Paris is sunny.', data: {}}); s.close();
                await turn;
                const rows = [...__lastBot().querySelectorAll('.tstep')];
                return {sent: window.__sent, roles: rows.map(r => r.querySelector('.trole').textContent),
                        sub: rows.map(r => r.classList.contains('sub')),
                        head: __lastBot().querySelector('.thead').textContent.trim()};
            }"""
        )
        self.assertIs(outcome["sent"]["team"], True, "the page did not ask /api/agent for a team run")
        self.assertEqual(outcome["roles"], ["Helper a1 · fast", "Planner · ultra"])
        self.assertEqual(outcome["sub"], [True, False])
        self.assertEqual(outcome["head"], "Team · done")
        page.keyboard.type("/agent")
        page.keyboard.press("Enter")
        self.assertFalse(page.evaluate("agentMode || teamMode"), "/agent did not leave team mode")
        page.evaluate("() => { document.body.dataset.role = 'personal'; }")
        page.fill("#ta", "")
        page.keyboard.type("/te")
        self.assertNotIn("/team", page.locator("#slash").inner_text() if page.locator("#slash").is_visible() else "")

    def run_code(self, code: str, until: str) -> list[dict]:
        self.page.evaluate("code => { ideCode.value = code; ideEdited(); ideRunCode(); }", code)
        self.wait_js("t => document.getElementById('ideOut').textContent.includes(t)", arg=until)
        return self.page.evaluate(
            "() => [...document.querySelectorAll('#ideOut .ideln')].map(r => ({kind: r.className.split(' ')[1], text: r.textContent}))"
        )

    def test_the_code_playground_runs_javascript_sealed_off_from_the_app(self):
        page = self.page
        page.focus("#ta")
        page.keyboard.type("/code")
        page.keyboard.press("Enter")
        self.wait_js("() => document.body.dataset.view === 'code'")
        self.assertTrue(page.locator("#ideCode").is_visible())
        lines = self.run_code(
            NEWLINE.join(
                [
                    'console.log("hi", {a: 1});',
                    'console.warn("</script><b>careful</b>");',
                    'try { parent.document.title; console.log("reached the page"); } catch (e) { console.log("page blocked"); }',
                    # no-cors: the page's inherited policy alone would let this through; the frame's own must not
                    'fetch("/api/health", {mode: "no-cors"}).then(() => console.log("network reached"), () => console.log("network blocked"));',
                    "nope();",
                ]
            ),
            "network blocked",
        )
        texts = [line["text"] for line in lines]
        self.assertEqual(lines[0], {"kind": "log", "text": "hi {" + NEWLINE + '  "a": 1' + NEWLINE + "}"})
        self.assertEqual(lines[1], {"kind": "warn", "text": "</script><b>careful</b>"})
        self.assertIn("page blocked", texts)
        self.assertNotIn("reached the page", texts)
        self.assertNotIn("network reached", texts)
        self.assertIn({"kind": "error", "text": "ReferenceError: nope is not defined (line 5)"}, lines)
        self.assertTrue(any(text.startswith("Finished in") for text in texts), texts)
        self.assertEqual(
            page.evaluate("document.querySelector('#ideHost iframe').getAttribute('sandbox')"), "allow-scripts"
        )
        self.assertEqual(page.locator("#ideOut b").count(), 0, "output was read as markup")
        # A syntax error names its line too, and a new run replaces the old frame and output.
        lines = self.run_code("const a = 1;" + NEWLINE + "const = 2;", "Finished")
        self.assertEqual(lines[0]["kind"], "error")
        self.assertIn("(line 2)", lines[0]["text"])
        self.assertEqual(page.locator("#ideHost iframe").count(), 1)
        page.locator("#ideStop").click()
        self.assertEqual(page.locator("#ideHost iframe").count(), 0)

    def open_lesson(self, lesson: str, language: str) -> None:
        self.page.evaluate("() => { localStorage.removeItem('jarvisCourse'); location.hash = '#/code/course'; }")
        self.wait_js("() => typeof course !== 'undefined' && course !== null")
        self.page.evaluate("([lesson, lang]) => { cLang = lang; cRenderLangs(); cOpen(lesson); }", [lesson, language])

    def test_a_lesson_teaches_then_plays_its_example_a_line_at_a_time(self):
        page = self.page
        self.open_lesson("py-if", "python")
        self.assertTrue(page.locator("#cLearn").is_visible())
        self.assertGreater(page.locator("#cTeach pre").count(), 0, "the lesson teaches without a worked example")
        self.assertFalse(page.locator("#cExample").is_visible())
        page.click("#cToExample")
        page.click("#cStepBtn")
        self.wait_js("() => document.querySelector('#cMem .vname') !== null")
        self.assertEqual(page.inner_text("#cMem .vname"), "temperature")
        self.assertEqual(page.inner_text("#cMem .front"), "31")
        self.assertIn("made temperature = 31", page.inner_text("#cCaption"))
        for _ in range(3):
            page.click("#cStepBtn")
        self.wait_js("() => document.getElementById('cCaption').textContent.includes('skipped')")
        self.assertEqual(page.inner_text("#cTermOut"), "Hot")
        self.assertIn("skip", page.locator("#cCode .cl").nth(3).get_attribute("class"))
        # SQL lights the order it really runs in and the rows that made it.
        self.open_lesson("sql-where", "sql")
        page.click("#cToExample")
        page.click("#cStepBtn")
        self.wait_js("() => document.querySelector('#cSql .isresult') !== null")
        lit = page.evaluate("() => [...document.querySelectorAll('#cSql .cchip.lit')].map(c => c.dataset.stage)")
        self.assertEqual(lit, ["FROM", "WHERE", "SELECT"])
        self.assertEqual(page.locator("#cSql .ctable:not(.isresult) tr.hit").count(), 2)

    def test_your_turn_points_at_a_mistake_and_shows_the_fix_on_the_third_try(self):
        page = self.page
        self.open_lesson("py-if", "python")
        page.click(".cstep[data-step=try]")
        page.evaluate("() => { cEditor.value = ''; cEditor.dispatchEvent(new Event('input')); cLastLine = -1; }")
        page.focus("#cEditor")
        page.keyboard.type("score = 72")
        page.keyboard.press("Enter")
        page.keyboard.type("if score >= 90")
        page.keyboard.press("Enter")
        issues = lambda: page.inner_text("#cIssues")  # noqa: E731
        self.assertIn("Line 2: this line starts a block", issues())
        self.assertIn("2 more goes", issues())
        self.assertNotIn("Put : at the end", issues(), "the fix was shown on the first try")
        for shown in ("1 more go", "Put : at the end"):
            page.keyboard.press("ArrowUp")
            page.keyboard.press("ArrowDown")
            self.assertIn(shown, issues())
        self.assertIn("met", page.locator("#cGoals li").first.get_attribute("class"))
        page.keyboard.press("ArrowUp")
        page.keyboard.press("End")
        page.keyboard.type(":")
        page.keyboard.press("ArrowDown")
        self.assertNotIn("Line 2", issues())
        page.keyboard.press("End")
        page.keyboard.type('pirnt("A")')
        page.keyboard.press("Enter")
        self.assertIn('"pirnt" is not a word Python knows', issues())
        self.assertNotIn('meant "print"', issues())
        page.click("#cHint")
        self.assertEqual(page.locator("#cHintBox li").count(), 1)
        self.assertEqual(page.inner_text("#cHint"), "Hint (2 left)")

    def test_your_turn_runs_javascript_and_sql_and_marks_the_lesson_done(self):
        page = self.page
        set_code = "c => { cEditor.value = c; cEditor.dispatchEvent(new Event('input')); }"
        self.open_lesson("js-log", "javascript")
        page.click(".cstep[data-step=try]")
        page.evaluate(set_code, 'console.log("I am learning JavaScript");' + NEWLINE + "console.log(6 * 7);")
        page.click("#cCheck")
        self.wait_js("() => !document.getElementById('cNext').hidden")
        self.assertEqual(page.inner_text("#cTryOutText"), "I am learning JavaScript" + NEWLINE + "42")
        self.assertEqual(page.evaluate("cSaved.done['js-log'].stars"), 3)
        self.assertGreater(page.evaluate("cSaved.xp"), 0)
        self.open_lesson("sql-where", "sql")
        page.click(".cstep[data-step=try]")
        page.evaluate(set_code, "SELECT name FROM people;")
        page.click("#cCheck")
        self.wait_js("() => document.getElementById('cTutor').textContent.includes('asked for')")
        self.assertTrue(page.locator("#cNext").is_hidden())
        page.evaluate(set_code, "SELECT name, city FROM people WHERE age > 30;")
        page.click("#cCheck")
        self.wait_js("() => !document.getElementById('cNext').hidden")
        self.assertIn("Exactly the rows", page.inner_text("#cTutor"))
        page.locator(".clang", has_text="Rust").click()
        levels = [text.lower() for text in page.locator("#cLessons .clvl").all_inner_texts()]
        self.assertEqual(levels, ["basics", "intermediate", "advanced"])
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            dims = page.evaluate("({width: innerWidth, scroll: document.documentElement.scrollWidth})")
            self.assertLessEqual(dims["scroll"], dims["width"], (width, dims))

    def test_the_code_editor_indents_numbers_lines_and_lets_focus_leave(self):
        page = self.page
        page.evaluate("() => { location.hash = '#/code/playground'; }")
        self.wait_js("() => document.body.dataset.view === 'code'")
        page.evaluate("() => { ideCode.value = ''; ideEdited(); }")
        page.focus("#ideCode")
        page.keyboard.type("if (x) {")
        page.keyboard.press("Enter")
        page.keyboard.press("Tab")
        page.keyboard.type("go();")
        page.keyboard.press("Enter")
        page.keyboard.type("y")
        value = page.eval_on_selector("#ideCode", "e => e.value")
        self.assertEqual(value, "if (x) {" + NEWLINE + "  go();" + NEWLINE + "  y")
        self.assertEqual(page.locator("#ideGutter").inner_text().split(), ["1", "2", "3"])
        page.keyboard.press("Escape")
        page.keyboard.press("Tab")
        self.assertNotEqual(page.evaluate("document.activeElement.id"), "ideCode", "Tab could not leave the editor")
        self.assertEqual(page.eval_on_selector("#ideCode", "e => e.value"), value)
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            dims = page.evaluate("({width: innerWidth, scroll: document.documentElement.scrollWidth})")
            self.assertLessEqual(dims["scroll"], dims["width"], (width, dims))

    def test_explain_streams_an_explanation_of_the_code_and_its_error(self):
        page = self.page
        page.evaluate("() => { location.hash = '#/code/playground'; }")
        self.wait_js("() => document.body.dataset.view === 'code'")
        self.run_code("nope();", "Finished")
        page.evaluate("() => {" + self.STREAM_JS + "}")
        outcome = page.evaluate(
            """async () => {
                const s = __events('/api/explain'), asked = ideExplain();
                await __tick();
                const stop = ideExplainBtn.textContent;
                s.send({type: 'token', text: '**Line 1** calls '});
                s.send({type: 'token', text: '`nope`, which does not exist.'});
                s.send({type: 'done', ok: true, message: '**Line 1** calls `nope`, which does not exist.', data: {}}); s.close();
                await asked;
                return {sent: window.__sent, stop, html: document.getElementById('ideExplainOut').innerHTML,
                        button: ideExplainBtn.textContent};
            }"""
        )
        self.assertEqual(outcome["sent"]["code"], "nope();")
        self.assertEqual(outcome["sent"]["error"], "ReferenceError: nope is not defined (line 1)")
        self.assertEqual(outcome["stop"], "Stop")
        self.assertIn("<strong>Line 1</strong>", outcome["html"])
        self.assertEqual(outcome["button"], "Explain")

    def test_a_javascript_block_in_a_reply_opens_in_the_code_playground(self):
        page = self.page
        fence = "```"
        page.evaluate(
            "t => renderMsg('bot', t)",
            f"Try this:{NEWLINE}{fence}js{NEWLINE}console.log(1 + 1);{NEWLINE}{fence}{NEWLINE}"
            f"Or in Python:{NEWLINE}{fence}python{NEWLINE}print(2){NEWLINE}{fence}",
        )
        buttons = page.locator(".msg.bot .codeacts .oact")
        self.assertEqual(buttons.count(), 1, "only the JavaScript block can open in the playground")
        self.assertEqual(buttons.first.inner_text(), "Open in IDE")
        buttons.first.click()
        self.wait_js("() => document.body.dataset.view === 'code'")
        self.assertEqual(page.eval_on_selector("#ideCode", "e => e.value"), "console.log(1 + 1);")

    def test_an_unlabelled_block_opens_in_the_playground_only_when_it_reads_as_javascript(self):
        fence = "```"
        self.page.evaluate(
            "t => renderMsg('bot', t)",
            f"Install it:{NEWLINE}{fence}{NEWLINE}pip install requests{NEWLINE}{fence}{NEWLINE}"
            f"Then:{NEWLINE}{fence}{NEWLINE}const n = 2;{NEWLINE}console.log(n * 2);{NEWLINE}{fence}",
        )
        buttons = self.page.locator(".msg.bot .codeacts .oact")
        self.assertEqual(buttons.count(), 1, "a shell command was offered to the JavaScript playground")

    def test_explain_never_sends_an_error_from_code_since_edited(self):
        self.page.evaluate("location.hash = '#/code/playground'")
        self.run_code("nope();", "nope")
        self.assertIn("nope", self.page.evaluate("ideError"))
        self.page.focus("#ideCode")
        self.page.keyboard.press("End")
        self.page.keyboard.type(" // fixed")
        self.assertEqual(self.page.evaluate("ideError"), "", "an edit kept the old code's error for Explain")

    def test_the_playground_runs_a_unicode_regular_expression_for_a_comment_opener(self):
        self.page.evaluate("location.hash = '#/code/playground'")
        lines = self.run_code(
            "const re = /<!--(.*?)-->/u;" + NEWLINE + "console.log('matched', re.test('<!--a-->'));", "Finished"
        )
        texts = [line["text"] for line in lines]
        self.assertIn("matched true", texts, texts)

    def test_regenerate_refuses_a_turn_that_was_never_saved(self):
        """A wake-word turn is shown but not saved; regenerating it must not resend (and
        delete) the saved question before it."""
        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession();
            s.msgs.push({role:'user', text:'first question', at:Date.now()}, {role:'bot', text:'first answer', at:Date.now()});
            loadSession(s.id); renderMsg('user', 'turn off the wake word'); renderMsg('bot', 'Okay.');
            window.__sent = []; send = t => { window.__sent.push(t); }; }""")
        page.locator(".msg.bot .regenbtn").last.click()
        self.assertEqual(page.evaluate("window.__sent"), [], "regenerate resent an older question")
        self.assertEqual(page.evaluate("curSession().msgs.length"), 2, "the saved turn before it was deleted")
        self.assertEqual(page.locator(".msg").count(), 4)

    def test_regenerate_answers_a_chat_reply_as_chat_in_agent_mode(self):
        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession();
            s.msgs.push({role:'user', text:'first question', at:Date.now()}, {role:'bot', text:'first answer', at:Date.now()});
            loadSession(s.id); setAgentMode(true);
            window.__sent = []; send = t => { window.__sent.push([t, agentMode]); }; }""")
        page.locator(".msg.bot .regenbtn").click()
        sent, still_on = page.evaluate("[window.__sent, agentMode]")
        page.evaluate("setAgentMode(false)")
        self.assertEqual(sent, [["first question", False]], "a chat reply was regenerated as an agent goal")
        self.assertTrue(still_on, "regenerating turned agent mode off")

    def test_regenerate_redoes_an_agent_reply_as_one_agent_in_team_mode(self):
        page = self.page
        page.evaluate("""() => { newSession(); const s = curSession();
            s.msgs.push({role:'user', text:'tidy my downloads', at:Date.now()}, {role:'bot', text:'Done.', at:Date.now()});
            loadSession(s.id); const t = document.createElement('div'); t.className = 'trace';
            document.querySelector('.msg.bot .md').appendChild(t); setAgentMode(true, true);
            window.__sent = []; send = q => { window.__sent.push([q, agentMode, teamMode]); }; }""")
        page.locator(".msg.bot .regenbtn").click()
        sent, team_after = page.evaluate("[window.__sent, teamMode]")
        page.evaluate("setAgentMode(false)")
        self.assertEqual(sent, [["tidy my downloads", True, False]], "a single-agent reply was redone as a team run")
        self.assertTrue(team_after, "regenerating turned team mode off")

    def test_read_aloud_leaves_voice_mode_speech_alone(self):
        page = self.page
        page.evaluate("""() => { renderMsg('bot', 'A reply to read.'); window.__cancels = 0;
            const real = speechSynthesis.cancel.bind(speechSynthesis);
            speechSynthesis.cancel = () => { window.__cancels++; real(); }; voiceActive = true; }""")
        page.locator(".msg.bot .speakbtn").last.click()
        cancels, said = page.evaluate("[window.__cancels, hint.textContent]")
        page.evaluate("voiceActive = false")
        self.assertEqual(cancels, 0, "Read aloud cancelled voice mode's speech")
        self.assertIn("End voice mode", said)

    def test_read_aloud_releases_every_chunk_of_audio(self):
        import struct

        data = b"\0\0" * 800
        wav = (
            b"RIFF"
            + struct.pack("<I", 36 + len(data))
            + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
            + b"data"
            + struct.pack("<I", len(data))
            + data
        )
        left = self.page.evaluate(
            """async b => {
                const made = new Set(), mk = URL.createObjectURL, rv = URL.revokeObjectURL;
                URL.createObjectURL = o => { const u = mk(o); made.add(u); return u; };
                URL.revokeObjectURL = u => { made.delete(u); rv(u); };
                useServerTts = () => true; fetchTTS = async () => new Uint8Array(b).buffer;
                const text = ('One sentence that is long enough to matter here. ').repeat(12);
                const btn = renderMsg('bot', text).querySelector('.speakbtn');
                const done = readAloud(text, btn);
                await Promise.race([done, new Promise(r => setTimeout(r, 8000))]);
                URL.createObjectURL = mk; URL.revokeObjectURL = rv;
                return made.size;
            }""",
            list(wav),
        )
        self.assertEqual(left, 0, f"{left} audio blob URL(s) were never released")

    def test_slash_menu_lets_an_ime_commit_its_word(self):
        page = self.page
        page.evaluate("window.__sent = []; send = t => { window.__sent.push(t); };")
        page.focus("#ta")
        page.keyboard.type("/tr")
        page.evaluate("""() => document.getElementById('ta').dispatchEvent(new KeyboardEvent('keydown',
            {key: 'Enter', isComposing: true, bubbles: true, cancelable: true}))""")
        self.assertFalse(
            page.eval_on_selector("#ta", "e => e.value").startswith("translate"),
            "Enter that commits an IME word picked a command",
        )


@unittest.skipUnless(os.environ.get("JARVIS_BROWSER_TESTS") == "1", "Opt-in Chromium checks")
class RecordingBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(
            headless=True, args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
        )

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        from dataclasses import replace

        from laptop_agent.tools.transcribe import TranscribeTool

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.speech_calls = []

        def speech(path):
            self.speech_calls.append(Path(path))
            return {"text": "Remember to buy milk", "engine": "fixture", "segments": []}

        self.config_patch = patch.object(webui, "_CONFIG", replace(webui._CONFIG, data_dir=self.root))
        self.speech_patch = patch.object(
            webui._orchestrator,
            "context",
            replace(webui._orchestrator.context, transcribe=TranscribeTool(asr_backend=speech)),
        )
        self.metrics_patch = patch.object(
            webui, "system_metrics", return_value={"cpu_percent": 0, "ram_percent": 0, "gpus": []}
        )
        for fixture in (self.config_patch, self.speech_patch, self.metrics_patch):
            fixture.start()
            self.addCleanup(fixture.stop)
        self.context = self.browser.new_context(permissions=["microphone"], reduced_motion="reduce")
        self.context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort()
        )
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(self.url)

    wait_js = BrowserRegressions.wait_js

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def start(self, text="record 1"):
        self.page.evaluate("text=>void send(text)", text)
        self.page.locator(".recorder-live").wait_for(state="visible")
        self.wait_js("()=>document.querySelector('.recorder-live p').textContent.startsWith('Recording')")
        box = self.page.locator(".recorder-live").bounding_box()
        self.assertGreater(box["width"], 100)
        self.assertGreater(box["height"], 25)

    def saved(self):
        self.page.locator(".recording-card audio").wait_for(state="visible")
        files = list((self.root / "recordings").glob("*.wav"))
        self.assertEqual(len(files), 1)
        self.assertEqual(self.page.locator(".recorder-live").count(), 0)
        self.assertEqual(self.speech_calls, [])
        return files[0]

    def test_timeout_saves_one_clip_then_explicit_transcription_joins_history(self):
        import wave

        self.start()
        target = self.saved()
        with wave.open(str(target), "rb") as audio:
            self.assertGreater(audio.getnframes() / audio.getframerate(), 0.3)
            self.assertLessEqual(audio.getnframes() / audio.getframerate(), 1)
        self.page.get_by_role("button", name="Transcribe recording").click()
        self.wait_js("()=>chat.textContent.includes('Remember to buy milk')")
        self.assertEqual(len(self.speech_calls), 1)
        self.assertTrue(self.speech_calls[0].samefile(target))
        history = self.page.evaluate("sessionHistory(curSession())")
        self.assertTrue(any(turn["role"] == "assistant" and "Remember to buy milk" in turn["text"] for turn in history))
        original = self.page.evaluate("current")
        self.page.reload()
        # Saved chats load once /api/me says whose they are (AUTH-01), as the rail fills for a person.
        self.wait_js("()=>chatKey!==null")
        self.page.evaluate("id=>loadSession(id)", original)
        self.page.locator(".recording-card audio").wait_for(state="visible")
        self.assertIn("Remember to buy milk", self.page.locator("#chat").inner_text())

    def test_card_controls_are_readable_on_the_dark_page(self):
        self.start()
        self.saved()
        self.page.mouse.move(0, 0)
        contrast = self.page.evaluate("""()=>{
            const rgb=s=>s.match(/[\\d.]+/g).map(Number);
            const lum=([r,g,b])=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(r)+.7152*f(g)+.0722*f(b)};
            const ratio=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
            const card=document.querySelector('.recording-card');
            const pair=(el,bgEl)=>ratio(rgb(getComputedStyle(el).color),rgb(getComputedStyle(bgEl).backgroundColor));
            const button=card.querySelector('button');
            return {link:pair(card.querySelector('a'),card),button:pair(button,button)};
        }""")
        self.assertGreaterEqual(contrast["link"], 4.5, "Save WAV is not readable on the card")
        self.assertGreaterEqual(contrast["button"], 4.5, "Transcribe recording is not readable on its own button")

    def test_transcription_failure_says_why_in_a_sentence(self):
        self.start()
        self.saved()
        note = self.page.locator(".recording-note")
        button = self.page.get_by_role("button", name="Transcribe recording")
        for outcome, expected in (
            (lambda route: route.abort(), "The server could not be reached."),
            (
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body='{"ok": false, "text": "", "message": "No readable text in this recording"}',
                ),
                "No readable text in this recording.",
            ),
            (
                lambda route: route.fulfill(status=500, content_type="text/html", body="<h1>oops</h1>"),
                "The server replied with an error (500).",
            ),
        ):
            self.page.route("**/api/recordings/transcribe", outcome)
            button.click()
            self.wait_js("()=>document.querySelector('.recording-note').textContent.startsWith('Transcription failed')")
            self.assertEqual(note.inner_text(), f"Transcription failed: {expected} The recording is still saved.")
            self.page.unroute("**/api/recordings/transcribe")
            self.wait_js("()=>!document.querySelector('.recording-card button').disabled")
            self.page.evaluate("()=>{document.querySelector('.recording-note').textContent='ready'}")
        self.assertEqual(self.speech_calls, [])

    def test_manual_stop_saves_partial_clip_only_once(self):
        import wave

        self.start("record my voice for 20 seconds")
        self.page.wait_for_timeout(350)
        self.page.locator(".recorder-live button").click()
        target = self.saved()
        self.page.keyboard.press("Space")
        with wave.open(str(target), "rb") as audio:
            self.assertGreater(audio.getnframes(), 0)
            self.assertLess(audio.getnframes() / audio.getframerate(), 5)
        self.assertEqual(len(list((self.root / "recordings").glob("*.wav"))), 1)

    def test_space_stop_survives_switching_chats_and_keeps_original_ownership(self):
        self.start("record 20")
        first = self.page.evaluate("current")
        self.page.evaluate("newSession()")
        self.assertTrue(self.page.locator(".recorder-live").is_visible())
        self.page.wait_for_timeout(350)
        self.page.keyboard.press("Space")
        self.wait_js("()=>activeRecording===null")
        self.assertEqual(self.page.locator(".recording-card").count(), 0)
        self.page.evaluate("id=>loadSession(id)", first)
        self.saved()
        self.page.get_by_role("button", name="Transcribe recording").click()
        self.wait_js("()=>chat.textContent.includes('Remember to buy milk')")

    def test_unavailable_microphone_is_visible_and_saves_nothing(self):
        self.page.evaluate("Object.defineProperty(navigator,'mediaDevices',{value:undefined,configurable:true})")
        self.page.evaluate("void send('record 1')")
        self.wait_js("()=>chat.textContent.includes('secure connection')")
        box = self.page.locator(".msg.bot .md").last.bounding_box()
        self.assertGreater(box["height"], 10)
        self.assertFalse((self.root / "recordings").exists())
        self.assertIsNone(self.page.evaluate("activeRecording"))

    def test_cancel_while_permission_pending_stops_late_stream_without_saving(self):
        self.page.evaluate("""()=>{
            const real=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia=opts=>new Promise(resolve=>{
                window.releaseRecordingMic=async()=>{window.lateStream=await real(opts);resolve(window.lateStream);};
            });
        }""")
        self.page.evaluate("void send('record 1')")
        self.page.locator(".recorder-live button").click()
        self.page.evaluate("releaseRecordingMic()")
        self.wait_js("()=>window.lateStream.getTracks().every(t=>t.readyState==='ended')")
        self.assertFalse((self.root / "recordings").exists())
        self.assertIn("No audio was saved", self.page.locator("#chat").inner_text())
