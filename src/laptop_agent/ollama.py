"""Ollama on this laptop: whether it is running and which models it has pulled.

Read from Ollama's own `/api/tags` on loopback, so Setup and a failed chat turn can say
"start Ollama" or "pull the model" instead of a generic "could not reach the model"."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable

from .config import ollama_base_url
from .failures import record_failure

Fetch = Callable[[str, float], bytes]


def _fetch(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - loopback, the user's own setting
        return bytes(response.read())


def base_url() -> str:
    return ollama_base_url()


def is_ollama(url: str | None) -> bool:
    return bool(url) and str(url).rstrip("/") == base_url()


def installed(url: str | None = None, fetch: Fetch = _fetch, timeout: float = 1.5) -> list[str] | None:
    """The pulled models' names, or None when Ollama is not answering."""
    root = (url or base_url()).rstrip("/")
    root = root[: -len("/v1")] if root.endswith("/v1") else root
    try:
        data = json.loads(fetch(f"{root}/api/tags", timeout))
    except (OSError, ValueError) as exc:
        record_failure("ollama/tags", exc)
        return None
    models = data.get("models") if isinstance(data, dict) else None
    return [str(m["name"]) for m in models or [] if isinstance(m, dict) and m.get("name")]


def has_model(names: list[str], wanted: str) -> bool:
    # Ollama names an untagged pull "llama3.2:latest"; a setting usually says "llama3.2".
    return wanted in names or (":" not in wanted and f"{wanted}:latest" in names)


def advice(model: str, names: list[str] | None) -> str | None:
    """What the user must do before Ollama can answer, or None when it can."""
    if names is None:
        return "Ollama isn't running on this laptop. Start the Ollama app (or run `ollama serve`), then ask again."
    if not has_model(names, model):
        return f"Ollama is running, but the model {model} isn't pulled yet. Run `ollama pull {model}`, then ask again."
    return None
