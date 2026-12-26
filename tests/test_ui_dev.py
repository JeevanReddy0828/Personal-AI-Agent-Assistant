from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import laptop_agent.webui as webui


class UiDevTests(unittest.TestCase):
    """LAPTOP_AGENT_UI_DEV=1 shows an edited page on refresh, on this laptop only."""

    def setUp(self) -> None:
        self.edited = patch.object(webui, "read_page", return_value="<p>rebuilt-page-probe {{NONCE}}</p>")
        for patcher in (
            patch.dict(os.environ, {"LAPTOP_AGENT_UI_DEV": "1", "LAPTOP_AGENT_HOSTED": ""}),
            patch.object(webui, "_PAGE_RENDERED", None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_rebuilt_page_is_served_on_the_next_load(self) -> None:
        first, first_tag = webui._rendered_page()
        with self.edited:
            second, second_tag = webui._rendered_page()
        self.assertIn(b"rebuilt-page-probe", second)
        self.assertNotIn(b"{{NONCE}}", second, "the page's inputs are still filled in")
        self.assertNotEqual((first, first_tag), (second, second_tag), "the browser would keep the old page")

    def test_it_is_ignored_unless_only_this_laptop_can_reach_the_server(self) -> None:
        cases = {
            "off": (patch.dict(os.environ, {"LAPTOP_AGENT_UI_DEV": ""}),),
            "not 1": (patch.dict(os.environ, {"LAPTOP_AGENT_UI_DEV": "0"}),),
            "LAN": (patch.object(webui, "LAN_MODE", True),),
            "hosted": (patch.dict(os.environ, {"LAPTOP_AGENT_HOSTED": "1"}),),
        }
        for name, (condition,) in cases.items():
            with self.subTest(name), condition, self.edited:
                self.assertNotIn(b"rebuilt-page-probe", webui._rendered_page()[0])


if __name__ == "__main__":
    unittest.main()
