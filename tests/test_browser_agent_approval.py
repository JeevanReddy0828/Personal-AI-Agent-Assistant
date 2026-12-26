"""Opt-in Chromium check that agent mode shows its approval cards: JARVIS_BROWSER_TESTS=1.

The server sent the request down the agent's stream and the page's agent reader dropped it, so
a risky step waited out the whole timeout and was denied with nothing on screen.
"""

from __future__ import annotations

import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import laptop_agent.webui as webui
from laptop_agent.safety import ApprovalRequest, RiskLevel
from laptop_agent.tools.base import ToolResult


@unittest.skipUnless(os.environ.get("JARVIS_BROWSER_TESTS") == "1", "Opt-in Chromium checks")
class AgentApprovalCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), webui.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        async def run_agent(goal: str, **_: object) -> ToolResult:
            allowed = webui._guarded_approval(
                ApprovalRequest(action="run command: echo hi", risk=RiskLevel.CRITICAL, reason="Runs a shell command")
            )
            return ToolResult.success("The step ran" if allowed else "The step was refused")

        for patcher in (
            patch.object(webui._orchestrator, "run_agent", run_agent),
            # Without a card nobody can answer: give up in seconds, not the real two minutes.
            patch.object(webui._APPROVALS, "timeout", 15.0),
            # The real one starts a process that outlives the test and holds the runner's folder open.
            patch.object(webui, "system_metrics", return_value={"cpu_percent": 1, "ram_percent": 1, "gpus": []}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        context = self.browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        self.addCleanup(context.close)
        context.route(
            "**/*", lambda route: route.continue_() if route.request.url.startswith(self.url) else route.abort()
        )
        self.page = context.new_page()
        self.page.goto(self.url)

    def run_and_answer(self, team: bool, button: str) -> str:
        self.page.evaluate("team => { setAgentMode(true, team); send('tidy up'); }", team)
        card = self.page.locator("#approvals .apcard")
        card.wait_for(state="visible", timeout=8000)
        self.assertIn("run command: echo hi", card.inner_text())
        card.get_by_role("button", name=button, exact=True).click()
        self.page.locator(".trace.done").wait_for(state="visible", timeout=8000)
        self.assertEqual(card.count(), 0, "an answered card must go away")
        return self.page.locator("#chat").inner_text()

    def test_approving_the_card_lets_the_agents_step_run(self) -> None:
        self.assertIn("The step ran", self.run_and_answer(team=False, button="Approve"))

    def test_denying_the_card_refuses_a_team_runs_step(self) -> None:
        self.assertIn("The step was refused", self.run_and_answer(team=True, button="Deny"))

    def test_in_voice_mode_the_agents_reply_is_spoken_and_the_turn_ends(self) -> None:
        errors: list[str] = []
        self.page.on("pageerror", lambda error: errors.append(str(error)))
        self.page.evaluate("""() => {
            window.__spoken = []; speakChunk = text => { window.__spoken.push(text); };
            voiceActive = true; setAgentMode(true, false); send('tidy up'); }""")
        self.page.locator("#approvals .apcard").get_by_role("button", name="Approve", exact=True).click()
        self.page.locator(".trace.done").wait_for(state="visible", timeout=8000)
        self.page.wait_for_timeout(300)
        spoken, finished = self.page.evaluate(
            "() => { voiceActive = false; return [window.__spoken, streamComplete]; }"
        )
        self.assertEqual(errors, [])
        self.assertEqual(spoken, ["The step ran"])
        self.assertTrue(finished, "the turn never ended, so listening would not resume")


if __name__ == "__main__":
    unittest.main()
