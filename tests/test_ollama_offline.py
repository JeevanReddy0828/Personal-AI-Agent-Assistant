from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from laptop_agent import app
from laptop_agent.config import OLLAMA_BASE_URL, OLLAMA_KEY, _backup_pool, load_config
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


if __name__ == "__main__":
    unittest.main()
