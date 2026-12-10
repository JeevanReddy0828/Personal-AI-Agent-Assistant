from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_everyday_requests import Everyday

from laptop_agent import app, ollama
from laptop_agent.config import OLLAMA_BASE_URL, OLLAMA_KEY, _backup_pool, load_config
from laptop_agent.failures import FAILURES
from laptop_agent.health import _offline_row
from laptop_agent.planner.openai_compatible import OpenAICompatiblePlannerProvider

HOSTED = {
    "LAPTOP_AGENT_LLM_PROVIDER": "ollama",
    "OPENAI_BASE_URL": "https://integrate.api.nvidia.com/v1",
    "OPENAI_API_KEY": "hosted-key",
    "OPENAI_MODEL": "hosted/fast",
    "OPENAI_SMART_MODEL": "hosted/smart",
    "OPENAI_ULTRA_MODEL": "hosted/ultra",
    "OPENAI_VISION_MODEL": "hosted/vision",
}


def _env(**values: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("OLLAMA_", "OPENAI_"))}
    env.update(HOSTED)
    env.update(values)
    return env


class OfflineProviderTests(unittest.TestCase):
    def test_every_tier_points_at_the_laptop_and_no_hosted_name_or_key_is_carried(self) -> None:
        with patch.dict(os.environ, _env(), clear=True):
            config = load_config()
        self.assertEqual(config.llm_base_url, OLLAMA_BASE_URL)
        self.assertEqual(config.llm_api_key, OLLAMA_KEY)
        self.assertEqual(config.llm_model, "llama3.2")
        self.assertIsNone(config.llm_smart_model)
        self.assertIsNone(config.llm_ultra_model)
        self.assertIsNone(config.llm_vision_model)
        self.assertIsNone(config.llm_embed_api_key)

    def test_the_local_names_are_honoured(self) -> None:
        local = {
            "OLLAMA_BASE_URL": "http://127.0.0.1:9999/v1",
            "OLLAMA_MODEL": "qwen3:4b",
            "OLLAMA_SMART_MODEL": "qwen3:14b",
            "OLLAMA_VISION_MODEL": "llava",
            "OLLAMA_EMBED_MODEL": "nomic-embed-text",
        }
        with patch.dict(os.environ, _env(**local), clear=True):
            config = load_config()
        self.assertEqual(
            (config.llm_base_url, config.llm_model, config.llm_smart_model, config.llm_vision_model),
            ("http://127.0.0.1:9999/v1", "qwen3:4b", "qwen3:14b", "llava"),
        )
        self.assertEqual((config.llm_embed_api_key, config.llm_embed_model), (OLLAMA_KEY, "nomic-embed-text"))

    def test_a_hosted_provider_is_untouched(self) -> None:
        with patch.dict(os.environ, _env(LAPTOP_AGENT_LLM_PROVIDER="openai-compatible"), clear=True):
            config = load_config()
        self.assertEqual(
            (config.llm_base_url, config.llm_api_key, config.llm_model, config.llm_ultra_model),
            ("https://integrate.api.nvidia.com/v1", "hosted-key", "hosted/fast", "hosted/ultra"),
        )

    def test_ollama_counts_as_a_configured_model(self) -> None:
        with patch.dict(os.environ, _env(), clear=True):
            config = load_config()
        self.assertTrue(app._has_llm(config))
        provider = app._build_planner(config).provider
        self.assertIsInstance(provider, OpenAICompatiblePlannerProvider)
        self.assertEqual(provider.base_url, OLLAMA_BASE_URL)

    def test_ollamas_own_host_setting_moves_both_the_chat_model_and_the_backup(self) -> None:
        cases = {
            "127.0.0.1:11435": "http://127.0.0.1:11435/v1",
            "0.0.0.0": "http://127.0.0.1:11434/v1",
            "0.0.0.0:8080": "http://127.0.0.1:8080/v1",
            "http://gpu-box:11434/": "http://gpu-box:11434/v1",
            "https://ollama.example": "https://ollama.example:11434/v1",
        }
        for host, url in cases.items():
            with (
                self.subTest(host=host),
                patch.dict(os.environ, _env(OLLAMA_HOST=host, LAPTOP_AGENT_BACKUP_POOL="ollama"), clear=True),
            ):
                self.assertEqual((load_config().llm_base_url, _backup_pool()[0].base_url), (url, url))
                self.assertEqual(ollama.base_url(), url)

    def test_an_explicit_base_url_wins_over_ollamas_host(self) -> None:
        env = _env(OLLAMA_HOST="127.0.0.1:11435", OLLAMA_BASE_URL="http://127.0.0.1:9999/v1")
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(load_config().llm_base_url, "http://127.0.0.1:9999/v1")

    def test_ollama_can_be_the_backup_when_the_hosted_tiers_are_down(self) -> None:
        with patch.dict(os.environ, _env(LAPTOP_AGENT_BACKUP_POOL="ollama"), clear=True):
            (member,) = _backup_pool()
        self.assertEqual(
            (member.name, member.api_key, member.model, member.base_url, member.daily_requests),
            ("ollama", OLLAMA_KEY, "llama3.2", OLLAMA_BASE_URL, None),
        )


class _FakeOllama(BaseHTTPRequestHandler):
    seen: list[dict[str, object]] = []

    def do_POST(self) -> None:  # noqa: N802 - the stdlib's name
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeOllama.seen.append({"path": self.path, "model": body.get("model")})
        reply = json.dumps({"choices": [{"message": {"role": "assistant", "content": "Hello from the laptop."}}]})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(reply.encode())

    def log_message(self, *args: object) -> None:
        pass


class LocalWireTests(unittest.TestCase):
    def test_a_reply_comes_back_from_a_server_on_the_laptop(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        with patch.dict(os.environ, _env(OLLAMA_BASE_URL=base_url, OLLAMA_MODEL="qwen3:4b"), clear=True):
            config = load_config()
        provider = app._build_planner(config).provider
        reply = provider.answer("hi", {})
        self.assertEqual(reply, "Hello from the laptop.")
        self.assertEqual(_FakeOllama.seen[-1], {"path": "/v1/chat/completions", "model": "qwen3:4b"})


def _tags(*names: str):
    def fetch(url: str, timeout: float) -> bytes:
        fetch.seen.append(url)  # type: ignore[attr-defined]
        return json.dumps({"models": [{"name": name} for name in names]}).encode()

    fetch.seen = []  # type: ignore[attr-defined]
    return fetch


def _refused(url: str, timeout: float) -> bytes:
    raise ConnectionRefusedError("connection refused")


class StatusTests(unittest.TestCase):
    def test_the_pulled_models_come_from_ollamas_own_list(self) -> None:
        fetch = _tags("llama3.2:latest", "qwen3:4b")
        self.assertEqual(ollama.installed("http://127.0.0.1:11434/v1", fetch), ["llama3.2:latest", "qwen3:4b"])
        self.assertEqual(fetch.seen, ["http://127.0.0.1:11434/api/tags"])

    def test_a_stopped_ollama_is_none_and_the_reason_is_recorded(self) -> None:
        FAILURES.clear()
        self.assertIsNone(ollama.installed(None, _refused))
        self.assertEqual(FAILURES.recent(1)[0]["where"], "ollama/tags")

    def test_an_untagged_setting_matches_the_latest_pull_only(self) -> None:
        self.assertTrue(ollama.has_model(["llama3.2:latest"], "llama3.2"))
        self.assertTrue(ollama.has_model(["qwen3:4b"], "qwen3:4b"))
        self.assertFalse(ollama.has_model(["llama3.2:1b"], "llama3.2"))

    def test_the_advice_names_the_one_thing_to_do(self) -> None:
        self.assertIn("Start the Ollama app", ollama.advice("llama3.2", None) or "")
        self.assertIn("`ollama pull llama3.2`", ollama.advice("llama3.2", ["qwen3:4b"]) or "")
        self.assertIsNone(ollama.advice("llama3.2", ["llama3.2:latest"]))


def _config(provider: str = "ollama", pool: tuple[str, ...] = ()) -> SimpleNamespace:
    members = tuple(SimpleNamespace(name=name, model="llama3.2") for name in pool)
    return SimpleNamespace(llm_provider=provider, llm_model="llama3.2", backup_pool=members)


def _never() -> list[str] | None:
    raise AssertionError("Ollama was asked although it is not configured")


class SetupRowTests(unittest.TestCase):
    def test_no_row_when_ollama_is_not_configured_and_nothing_is_probed(self) -> None:
        self.assertIsNone(_offline_row(_config("openai-compatible", ("openrouter",)), _never))

    def test_a_stopped_ollama_says_start_it(self) -> None:
        row = _offline_row(_config(), lambda: None)
        self.assertEqual((row or {}).get("state"), "missing")
        self.assertIn("ollama serve", str((row or {}).get("next")))

    def test_a_missing_model_says_pull_it_without_naming_the_model(self) -> None:
        row = _offline_row(_config(), lambda: ["qwen3:4b"]) or {}
        self.assertEqual(row["state"], "missing")
        self.assertIn("ollama pull", str(row["next"]))
        self.assertNotIn("llama3.2", str(row["next"]) + str(row["detail"]))

    def test_ready_as_the_chat_model_or_as_the_backup(self) -> None:
        main = _offline_row(_config(), lambda: ["llama3.2:latest"]) or {}
        backup = _offline_row(_config("openai-compatible", ("openrouter", "ollama")), lambda: ["llama3.2:latest"]) or {}
        self.assertEqual((main["state"], backup["state"]), ("ready", "ready"))
        self.assertIn("Every reply", str(main["detail"]))
        self.assertIn("cannot", str(backup["detail"]))


class UnreachableReplyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.everyday = Everyday(Path(tmp.name), llm="dead")

    def _on_ollama(self) -> None:
        provider = self.everyday.orchestrator.planner.provider
        provider.base_url, provider.model = ollama.base_url(), "llama3.2"

    def test_a_stopped_ollama_is_named_instead_of_a_generic_failure(self) -> None:
        self._on_ollama()
        with patch.object(ollama, "installed", return_value=None):
            result, _ran = self.everyday.say("what is photosynthesis", stream=False)
        self.assertIn("Ollama isn't running", result.message)

    def test_an_unpulled_model_says_which_to_pull(self) -> None:
        self._on_ollama()
        with patch.object(ollama, "installed", return_value=["qwen3:4b"]):
            result, _ran = self.everyday.say("what is photosynthesis", stream=False)
        self.assertIn("`ollama pull llama3.2`", result.message)

    def test_a_hosted_provider_keeps_the_general_wording_and_ollama_is_not_asked(self) -> None:
        with patch.object(ollama, "installed", side_effect=AssertionError("probed")):
            result, _ran = self.everyday.say("what is photosynthesis", stream=False)
        self.assertIn("couldn't reach any configured language model", result.message)


if __name__ == "__main__":
    unittest.main()
