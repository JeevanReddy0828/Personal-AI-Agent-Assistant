from __future__ import annotations

import ipaddress
from collections.abc import Callable
from urllib.parse import urlparse

from laptop_agent.agents.orchestrator import AgentContext, AgentOrchestrator
from laptop_agent.audit import AuditLogger
from laptop_agent.autopilot import AutopilotTracker
from laptop_agent.config import AppConfig, load_config
from laptop_agent.decisions import DEFAULT_DEADLINE_MS, TierDecider
from laptop_agent.embeddings import Embedder
from laptop_agent.failures import record_failure
from laptop_agent.jobs import JobTracker
from laptop_agent.knowledge import KnowledgeBase
from laptop_agent.memory import MemoryStore
from laptop_agent.model_pool import POOL_RETRY_STATUSES, Member, ModelPool, QuotaLedger
from laptop_agent.planner import HeuristicPlannerProvider, OpenAICompatiblePlannerProvider, Planner
from laptop_agent.reasoning import AgentRunTracker
from laptop_agent.reminders import ReminderStore
from laptop_agent.safety import ApprovalGate, ApprovalRequest
from laptop_agent.scheduler import SchedulerStore
from laptop_agent.tasks import TaskTracker
from laptop_agent.tools.browser import BrowserAutomationTool
from laptop_agent.tools.desktop import DesktopTool
from laptop_agent.tools.email import EmailTool
from laptop_agent.tools.files import FileTool
from laptop_agent.tools.jobright import JobrightTool
from laptop_agent.tools.music import MusicTool
from laptop_agent.tools.obsidian import ObsidianVault
from laptop_agent.tools.research import ResearchTool
from laptop_agent.tools.terminal import TerminalTool
from laptop_agent.tools.transcribe import TranscribeTool
from laptop_agent.tools.web import WebTool
from laptop_agent.tools.webcam import WebcamTool
from laptop_agent.tools.websearch import WebSearchTool, build_search_backend
from laptop_agent.tools.windows import WindowTool
from laptop_agent.workflows import WorkflowTracker


def build_context(
    config: AppConfig,
    approval_callback: Callable[[ApprovalRequest], bool] | None = None,
) -> AgentContext:
    """Wire every tool and store the agent uses. One place, deliberately.

    `AgentContext` has 24 fields and both the app and the test suite used to list all of
    them, so adding one meant editing two files - and forgetting the second turned every
    test that builds an orchestrator into the same TypeError. CLAUDE.md called that "the
    usual source of a wave of failures after a merge". The tests now start from this
    wiring and replace only the handful they need to fake, so a new field reaches them
    without being mentioned twice.

    Safe to call in a test: measured at 21ms with a temp config, touching no network and
    creating only lock files.
    """
    config.data_dir.mkdir(parents=True, exist_ok=True)

    audit = AuditLogger(config.audit_log_path)
    approval_gate = ApprovalGate(approval_callback, audit)
    files = FileTool(approval_gate)
    web = WebTool(approval_gate, config.downloads_dir)
    desktop = DesktopTool(approval_gate)
    # A real search API (Brave/Serper) when a key is configured, else DuckDuckGo. Shared
    # by web search, news grounding, and research so all three get the reliable path.
    search_backend = build_search_backend(config.search_provider, config.search_api_key)

    context = AgentContext(
        memory=MemoryStore(config.memory_path),
        files=files,
        web=web,
        websearch=WebSearchTool(approval_gate, search_backend=search_backend),
        browser=BrowserAutomationTool(approval_gate),
        desktop=desktop,
        windows=WindowTool(approval_gate),
        email=EmailTool(approval_gate, config),
        music=MusicTool(approval_gate, desktop, web),
        research=ResearchTool(approval_gate, search_backend=search_backend),
        terminal=TerminalTool(approval_gate),
        transcribe=TranscribeTool(approval_gate=approval_gate),
        webcam=WebcamTool(),
        audit=audit,
        autopilot=AutopilotTracker(config.data_dir / "autopilot.json"),
        agent_runs=AgentRunTracker(config.data_dir / "agent_runs.json"),
        scheduler=SchedulerStore(config.data_dir / "scheduler.json"),
        tasks=TaskTracker(config.data_dir / "tasks.json"),
        workflows=WorkflowTracker(config.data_dir / "workflows.json"),
        reminders=ReminderStore(config.data_dir / "reminders.json"),
        knowledge=KnowledgeBase(
            config.data_dir / "knowledge.json",
            embedder=Embedder(
                api_key=config.llm_embed_api_key,
                model=config.llm_embed_model,
                base_url=config.llm_base_url,
            ),
        ),
        obsidian=ObsidianVault(config.obsidian_vault),
        jobs=JobTracker(config.data_dir / "jobs.json"),
        jobright=JobrightTool(
            approval_gate,
            email=config.jobright_email or "",
            password=config.jobright_password or "",
            session_path=config.data_dir / "jobright_session.json",
            max_years_experience=config.jobright_max_years,
            min_match=config.jobright_min_match,
        ),
    )
    return context


def build_orchestrator(
    approval_callback: Callable[[ApprovalRequest], bool] | None = None,
    config: AppConfig | None = None,
    recording_enabled: bool = False,
) -> AgentOrchestrator:
    config = config or load_config()
    context = build_context(config, approval_callback)
    return AgentOrchestrator(
        context,
        _build_planner(config),
        _build_smart_planner(config),
        _build_vision_planner(config),
        _build_ultra_planner(config),
        _build_openrouter_planner(config),
        video_planner=_build_video_planner(config),
        tier_decider=_build_tier_decider(config),
        data_dir=config.data_dir,
        recording_enabled=recording_enabled,
    )


def _has_llm(config: AppConfig) -> bool:
    return (
        config.llm_provider in {"openai", "openai-compatible", "ollama"}
        and bool(config.llm_api_key)
        and bool(config.llm_model)
    )


def _output_tokens(config: AppConfig) -> int | None:
    """The reply-length cap for the primary host: the configured one, else 16,384 on NVIDIA's,
    where every model was measured to accept 65,536, else None (the provider's old caps)."""
    if config.llm_max_output_tokens:
        return config.llm_max_output_tokens
    return 16384 if "nvidia.com" in (config.llm_base_url or "") else None


def _build_planner(config: AppConfig) -> Planner:
    if _has_llm(config):
        return Planner(
            OpenAICompatiblePlannerProvider(
                config.llm_api_key, config.llm_model, config.llm_base_url, max_output_tokens=_output_tokens(config)
            )
        )
    return Planner(HeuristicPlannerProvider())


def _build_smart_planner(config: AppConfig) -> Planner | None:
    # The smart model handles moderately complex questions.
    if not _has_llm(config):
        return None
    smart_model = config.llm_smart_model or config.llm_model
    return Planner(
        OpenAICompatiblePlannerProvider(
            config.llm_api_key, smart_model, config.llm_base_url, timeout=90, max_output_tokens=_output_tokens(config)
        )
    )


def _build_ultra_planner(config: AppConfig) -> Planner | None:
    # The ultra model handles the hardest questions; large models are slow, so
    # it gets a long timeout. Requires an explicit ultra model.
    if not _has_llm(config) or not config.llm_ultra_model:
        return None
    # The ultra model (e.g. NVIDIA Nemotron) is a reasoning model: let it think, with a
    # token budget for the chain-of-thought it streams in `reasoning_content`.
    return Planner(
        OpenAICompatiblePlannerProvider(
            config.llm_api_key,
            config.llm_ultra_model,
            config.llm_base_url,
            timeout=420,
            reasoning=True,
            reasoning_budget=config.llm_reasoning_budget,
            max_output_tokens=_output_tokens(config),
        )
    )


def _build_vision_planner(config: AppConfig) -> Planner | None:
    # The vision model reads images/screens. Requires an explicit vision model.
    if not _has_llm(config) or not config.llm_vision_model:
        return None
    return Planner(
        OpenAICompatiblePlannerProvider(
            config.llm_api_key, config.llm_vision_model, config.llm_base_url, max_output_tokens=_output_tokens(config)
        )
    )


def _build_video_planner(config: AppConfig) -> Planner | None:
    # Its own slot: video needs a model that takes a clip, which the image model does not.
    if not _has_llm(config) or not config.llm_video_model:
        return None
    return Planner(
        OpenAICompatiblePlannerProvider(
            config.llm_api_key, config.llm_video_model, config.llm_base_url, max_output_tokens=_output_tokens(config)
        )
    )


def _build_tier_decider(config: AppConfig) -> TierDecider | None:
    if config.laya_url is None:
        return None
    parsed = urlparse(config.laya_url)
    try:
        host = parsed.hostname or ""
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if parsed.scheme not in ("http", "https") or not loopback:
        record_failure(
            "decisions/config",
            "LAYA_URL must be a loopback http(s) address",
            url_scheme=parsed.scheme,
            host=parsed.hostname,
        )
        return None
    deadline_ms = config.laya_deadline_ms
    if deadline_ms <= 0:
        record_failure(
            "decisions/config",
            f"LAYA_DEADLINE_MS must be positive; using {DEFAULT_DEADLINE_MS}",
            value=deadline_ms,
        )
        deadline_ms = DEFAULT_DEADLINE_MS
    return TierDecider(
        AgentOrchestrator._complexity,
        config.laya_url,
        api_key=config.laya_api_key,
        deadline_ms=deadline_ms,
        use_context=config.laya_tier_context,
    )


def _build_backup_pool(config: AppConfig) -> ModelPool | None:
    """The providers LAPTOP_AGENT_BACKUP_POOL names, in order. One without a key, model or base
    URL is left out and recorded, never a crash; None when none is complete."""
    members: list[Member] = []
    for entry in getattr(config, "backup_pool", ()):
        missing = [
            label
            for label, value in (("API_KEY", entry.api_key), ("MODEL", entry.model), ("BASE_URL", entry.base_url))
            if not value
        ]
        if missing:
            prefix = entry.name.upper()
            record_failure(
                "llm/pool",
                f"{entry.name} left out of the backup pool: set " + ", ".join(f"{prefix}_{label}" for label in missing),
            )
            continue
        provider = OpenAICompatiblePlannerProvider(
            entry.api_key, entry.model, entry.base_url, timeout=90, retry_statuses=POOL_RETRY_STATUSES
        )
        members.append(Member(entry.name, provider, entry.daily_requests))
    if not members:
        return None
    return ModelPool(members, QuotaLedger(config.data_dir / "model_pool.json"))


def _build_openrouter_planner(config: AppConfig) -> Planner | None:
    # Cross-provider fallback (OpenRouter, OpenAI-compatible). Independent of the
    # primary provider so it can answer even when NVIDIA's tiers are all congested.
    # Opt-in via OPENROUTER_API_KEY; needs a model (defaulted in config). With
    # LAPTOP_AGENT_BACKUP_POOL set it is a pool of free providers instead.
    pool = _build_backup_pool(config)
    if pool is not None:
        return Planner(pool)
    if not config.openrouter_api_key or not config.openrouter_model:
        return None
    return Planner(
        OpenAICompatiblePlannerProvider(
            config.openrouter_api_key, config.openrouter_model, config.openrouter_base_url, timeout=90
        )
    )
