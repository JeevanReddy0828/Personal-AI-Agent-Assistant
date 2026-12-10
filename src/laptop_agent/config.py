from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from laptop_agent.embeddings import DEFAULT_MODEL as DEFAULT_EMBED_MODEL
from laptop_agent.tools.imagegen import BASE_URL as IMAGE_BASE_URL
from laptop_agent.tools.imagegen import DEFAULT_MODEL as DEFAULT_IMAGE_MODEL

# Free providers the backup may draw on, by name, when LAPTOP_AGENT_BACKUP_POOL lists them:
# (base URL, default model, published free requests per UTC day). Cloudflare meters compute
# ("Neurons", 10,000 a day free), not requests; 70 is that allowance at about 3,000 tokens in
# and 500 out per call. "{account}" is CLOUDFLARE_ACCOUNT_ID.
KNOWN_POOL_PROVIDERS: dict[str, tuple[str, str, int | None]] = {
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", 1000),
    "cloudflare": ("https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1", "@cf/openai/gpt-oss-120b", 70),
    "ollama": ("http://localhost:11434/v1", "llama3.2", None),
}
# Ollama serves an OpenAI-compatible API on the laptop and ignores the key, but the client
# sends one, so a placeholder stands in.
OLLAMA_BASE_URL = KNOWN_POOL_PROVIDERS["ollama"][0]
OLLAMA_DEFAULT_MODEL = KNOWN_POOL_PROVIDERS["ollama"][1]
OLLAMA_KEY = "ollama"
# OpenRouter's free models allow 50 requests a day, or 1,000 once $10 of credit was ever bought.
OPENROUTER_FREE_DAILY_REQUESTS = 50
_POOL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class PoolMemberConfig:
    """One provider in the backup pool. A blank key, model or base URL leaves it out (app.py
    records why); `daily_requests` None means no daily cap is counted."""

    name: str
    api_key: str | None
    model: str | None
    base_url: str | None
    daily_requests: int | None


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    memory_path: Path
    audit_log_path: Path
    token_vault_path: Path
    downloads_dir: Path
    smtp_host: str | None
    smtp_port: int
    smtp_username: str | None
    smtp_password: str | None
    smtp_from: str | None
    imap_host: str | None
    imap_port: int
    imap_username: str | None
    imap_password: str | None
    imap_mailbox: str
    google_client_id: str | None
    google_client_secret: str | None
    google_redirect_uri: str
    microsoft_client_id: str | None
    microsoft_client_secret: str | None
    microsoft_tenant: str
    microsoft_redirect_uri: str
    llm_provider: str
    llm_base_url: str
    llm_model: str | None
    llm_smart_model: str | None
    llm_ultra_model: str | None
    llm_vision_model: str | None
    llm_api_key: str | None
    obsidian_vault: str | None
    llm_image_model: str = DEFAULT_IMAGE_MODEL
    llm_embed_model: str = DEFAULT_EMBED_MODEL
    llm_embed_api_key: str | None = None
    llm_image_api_key: str | None = None
    llm_image_base_url: str = IMAGE_BASE_URL
    llm_image_fallback_model: str | None = None
    llm_image_fallback_api_key: str | None = None
    llm_video_model: str | None = None
    calendar_ics_url: str | None = None
    search_provider: str = ""
    search_api_key: str | None = None
    # Optional cross-provider fallback: when the primary (e.g. NVIDIA) tiers are
    # congested, chat falls over to OpenRouter's free models to keep answering.
    openrouter_api_key: str | None = None
    openrouter_model: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # LAPTOP_AGENT_BACKUP_POOL: the backup becomes a pool of free providers tried in order, each
    # with its own daily allowance (model_pool.py). Empty keeps the single OpenRouter backup.
    backup_pool: tuple[PoolMemberConfig, ...] = ()
    # Optional Jobright.ai credentials for the daily lead pull. Prefer a saved browser
    # session (stored under data_dir); these are the fallback when no session exists.
    jobright_email: str | None = None
    jobright_password: str | None = None
    # Drop Jobright leads that read as senior or want more than this many years of experience.
    jobright_max_years: int = 4
    # Drop Jobright leads whose JD keyword coverage by the resume is below this (0..1; 0 = off).
    jobright_min_match: float = 0.2
    # Chain-of-thought token budget for reasoning models (NVIDIA Nemotron ultra tier).
    llm_reasoning_budget: int = 16384
    # How long a reply may run (OPENAI_MAX_OUTPUT_TOKENS). None: 16,384 on NVIDIA's host, where
    # every model was measured to accept 65,536, and the old caps anywhere else, where a cap
    # the endpoint rejects would be a 400 on every turn.
    llm_max_output_tokens: int | None = None
    # A local Laya server that scores how hard a chat request is (decisions.py); unset, the
    # keyword heuristic alone picks the chat tier.
    laya_url: str | None = None
    laya_api_key: str | None = None
    laya_deadline_ms: int = 250
    laya_tier_context: bool = False


def _read_dotenv(path: str = ".env") -> dict[str, str]:
    """The settings a .env file gives. A key set twice keeps its last line: the README's quick
    start adds four lines below the example's own, and the first-line rule left the copy on the
    heuristic provider with the NVIDIA key sent to OpenAI."""
    env_path = Path(path)
    if not env_path.exists():
        return {}
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    settings: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key:
            settings[key] = value.strip().strip('"').strip("'")
    return settings


def _load_dotenv(path: str = ".env") -> None:
    """Populate os.environ from a local .env file without overriding real env vars."""
    for key, value in _read_dotenv(path).items():
        os.environ.setdefault(key, value)


def _output_tokens(raw: str | None) -> int | None:
    try:
        return min(65536, max(256, int(raw))) if raw and raw.strip() else None
    except ValueError:
        return None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_text(name: str) -> str | None:
    return os.environ.get(name, "").strip() or None


def _daily_requests(name: str, default: int | None) -> int | None:
    """A member's daily allowance: the variable when it is a whole number, 0 or less meaning no
    cap is counted, else the published default."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else None


def _backup_pool() -> tuple[PoolMemberConfig, ...]:
    """The providers named in LAPTOP_AGENT_BACKUP_POOL, in order, each read from its own
    `<NAME>_API_KEY`, `<NAME>_MODEL`, `<NAME>_BASE_URL` and `<NAME>_DAILY_REQUESTS`. OpenRouter
    keeps its existing variables. A name that is not a plain word, or repeats, is dropped."""
    members: list[PoolMemberConfig] = []
    seen: set[str] = set()
    for raw in os.environ.get("LAPTOP_AGENT_BACKUP_POOL", "").split(","):
        name = raw.strip().lower()
        if not _POOL_NAME.match(name) or name in seen:
            continue
        seen.add(name)
        prefix = name.upper()
        if name == "openrouter":
            members.append(
                PoolMemberConfig(
                    name,
                    _env_text("OPENROUTER_API_KEY"),
                    _env_text("OPENROUTER_MODEL") or "openai/gpt-oss-120b:free",
                    _env_text("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1",
                    _daily_requests("OPENROUTER_DAILY_REQUESTS", OPENROUTER_FREE_DAILY_REQUESTS),
                )
            )
            continue
        base_url, model, daily = KNOWN_POOL_PROVIDERS.get(name, (None, None, None))
        if base_url and "{account}" in base_url:
            account = _env_text(f"{prefix}_ACCOUNT_ID")
            base_url = base_url.format(account=account) if account else None
        members.append(
            PoolMemberConfig(
                name,
                _env_text(f"{prefix}_API_KEY") or (OLLAMA_KEY if name == "ollama" else None),
                _env_text(f"{prefix}_MODEL") or model,
                (ollama_base_url() if name == "ollama" else _env_text(f"{prefix}_BASE_URL")) or base_url,
                _daily_requests(f"{prefix}_DAILY_REQUESTS", daily),
            )
        )
    return tuple(members)


def load_config() -> AppConfig:
    _load_dotenv()
    data_dir = Path(os.environ.get("LAPTOP_AGENT_DATA_DIR", ".agent_data")).resolve()
    downloads_dir = Path(os.environ.get("LAPTOP_AGENT_DOWNLOAD_DIR", data_dir / "downloads")).resolve()
    port_raw = os.environ.get("SMTP_PORT", "587")
    try:
        smtp_port = int(port_raw)
    except ValueError:
        smtp_port = 587
    imap_port_raw = os.environ.get("IMAP_PORT", "993")
    try:
        imap_port = int(imap_port_raw)
    except ValueError:
        imap_port = 993

    # Optional real search API (Brave / Serper.dev / SerpApi). Infer the provider from
    # whichever key is present if not set explicitly; absent → fall back to DuckDuckGo.
    search_provider = os.environ.get("SEARCH_PROVIDER", "").strip().lower()
    search_api_key = (
        os.environ.get("SEARCH_API_KEY")
        or os.environ.get("BRAVE_API_KEY")
        or os.environ.get("SERPER_API_KEY")
        or os.environ.get("SERPAPI_API_KEY")
        or os.environ.get("SERPAPI_KEY")
    )
    if not search_provider:
        if os.environ.get("BRAVE_API_KEY"):
            search_provider = "brave"
        elif os.environ.get("SERPER_API_KEY"):
            search_provider = "serper"
        elif os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERPAPI_KEY"):
            search_provider = "serpapi"

    config = AppConfig(
        data_dir=data_dir,
        memory_path=data_dir / "memory.json",
        audit_log_path=data_dir / "audit.jsonl",
        token_vault_path=data_dir / "email_tokens.json",
        downloads_dir=downloads_dir,
        smtp_host=os.environ.get("SMTP_HOST"),
        smtp_port=smtp_port,
        smtp_username=os.environ.get("SMTP_USERNAME"),
        smtp_password=os.environ.get("SMTP_PASSWORD"),
        smtp_from=os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USERNAME"),
        imap_host=os.environ.get("IMAP_HOST"),
        imap_port=imap_port,
        imap_username=os.environ.get("IMAP_USERNAME") or os.environ.get("SMTP_USERNAME"),
        imap_password=os.environ.get("IMAP_PASSWORD"),
        imap_mailbox=os.environ.get("IMAP_MAILBOX", "INBOX"),
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID"),
        google_client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
        google_redirect_uri=os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:8765/oauth/callback"),
        microsoft_client_id=os.environ.get("MICROSOFT_CLIENT_ID"),
        microsoft_client_secret=os.environ.get("MICROSOFT_CLIENT_SECRET"),
        microsoft_tenant=os.environ.get("MICROSOFT_TENANT", "common"),
        microsoft_redirect_uri=os.environ.get("MICROSOFT_REDIRECT_URI", "http://localhost:8765/oauth/callback"),
        llm_provider=os.environ.get("LAPTOP_AGENT_LLM_PROVIDER", "heuristic").lower(),
        llm_base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.environ.get("OPENAI_MODEL"),
        llm_smart_model=os.environ.get("OPENAI_SMART_MODEL"),
        llm_ultra_model=os.environ.get("OPENAI_ULTRA_MODEL"),
        llm_vision_model=os.environ.get("OPENAI_VISION_MODEL"),
        llm_video_model=os.environ.get("OPENAI_VIDEO_MODEL", "").strip() or None,
        # Blank entries in .env mean "not set", so fall back rather than passing "" on.
        llm_image_model=os.environ.get("OPENAI_IMAGE_MODEL", "").strip() or DEFAULT_IMAGE_MODEL,
        # Image generation lives on a different NVIDIA host, so it may carry its own key.
        llm_image_api_key=os.environ.get("OPENAI_IMAGE_KEY", "").strip() or os.environ.get("OPENAI_API_KEY"),
        llm_image_base_url=os.environ.get("OPENAI_IMAGE_BASE_URL", "").strip() or IMAGE_BASE_URL,
        # Semantic retrieval shares the chat host and key; both are overridable.
        llm_embed_model=os.environ.get("OPENAI_EMBED_MODEL", "").strip() or DEFAULT_EMBED_MODEL,
        llm_embed_api_key=os.environ.get("OPENAI_EMBED_KEY", "").strip() or os.environ.get("OPENAI_API_KEY"),
        # A second image model, tried when the first is queued or refuses.
        llm_image_fallback_model=os.environ.get("OPENAI_IMAGE_FALLBACK_MODEL", "").strip() or None,
        llm_image_fallback_api_key=os.environ.get("OPENAI_IMAGE_FALLBACK_KEY", "").strip() or None,
        llm_api_key=os.environ.get("OPENAI_API_KEY"),
        obsidian_vault=os.environ.get("OBSIDIAN_VAULT"),
        search_provider=search_provider,
        search_api_key=search_api_key,
        openrouter_api_key=os.environ.get("OPENROUTER_API_KEY"),
        # A capable, clean-output free model by default; override with OPENROUTER_MODEL.
        openrouter_model=os.environ.get("OPENROUTER_MODEL", "openai/gpt-oss-120b:free"),
        openrouter_base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        backup_pool=_backup_pool(),
        jobright_email=os.environ.get("JOBRIGHT_EMAIL"),
        jobright_password=os.environ.get("JOBRIGHT_PASSWORD"),
        jobright_max_years=_env_int("JOBRIGHT_MAX_YEARS", 4),
        jobright_min_match=_env_float("JOBRIGHT_MIN_MATCH", 0.2),
        llm_reasoning_budget=_env_int("OPENAI_REASONING_BUDGET", 16384),
        llm_max_output_tokens=_output_tokens(os.environ.get("OPENAI_MAX_OUTPUT_TOKENS")),
        laya_url=os.environ.get("LAYA_URL", "").strip() or None,
        calendar_ics_url=_env_text("CALENDAR_ICS_URL"),
        laya_api_key=os.environ.get("LAYA_API_KEY", "").strip() or None,
        laya_deadline_ms=_env_int("LAYA_DEADLINE_MS", 250),
        laya_tier_context=os.environ.get("LAYA_TIER_CONTEXT", "").strip().lower() in {"1", "true", "yes", "on"},
    )
    return _offline(config) if config.llm_provider == "ollama" else config


def ollama_base_url() -> str:
    """OLLAMA_BASE_URL, else Ollama's own OLLAMA_HOST ("127.0.0.1:11435", "0.0.0.0", "http://box:11434"),
    which is how Ollama itself is moved off its default port; a bind-everywhere host is reached
    on loopback."""
    explicit = _env_text("OLLAMA_BASE_URL")
    if explicit:
        return explicit.rstrip("/")
    host = _env_text("OLLAMA_HOST")
    if not host:
        return OLLAMA_BASE_URL
    scheme, _, rest = host.rpartition("://")
    rest = rest.strip("/")
    name, colon, port = rest.rpartition(":")
    if not colon or not port.isdigit():
        name, port = rest, "11434"
    if name in ("", "0.0.0.0", "[::]", "::"):
        name = "127.0.0.1"
    return f"{scheme or 'http'}://{name}:{port}/v1"


def _offline(config: AppConfig) -> AppConfig:
    """Every chat tier on the laptop's own Ollama. The hosted model names in OPENAI_* would not
    exist there, so they are not carried over; OLLAMA_* names the local ones."""
    return replace(
        config,
        llm_base_url=ollama_base_url(),
        llm_api_key=OLLAMA_KEY,
        llm_model=_env_text("OLLAMA_MODEL") or OLLAMA_DEFAULT_MODEL,
        llm_smart_model=_env_text("OLLAMA_SMART_MODEL"),
        llm_ultra_model=None,
        llm_vision_model=_env_text("OLLAMA_VISION_MODEL"),
        llm_video_model=None,
        # Semantic search uses the chat host too, so it needs a local embedding model; without
        # one the hosted key is not sent to the laptop and search falls back to keywords.
        llm_embed_api_key=OLLAMA_KEY if _env_text("OLLAMA_EMBED_MODEL") else None,
        llm_embed_model=_env_text("OLLAMA_EMBED_MODEL") or config.llm_embed_model,
    )
