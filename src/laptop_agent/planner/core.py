from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class CutOff(str):
    """A reply the model stopped because it reached `max_tokens` (finish_reason "length").

    A `str` in every other respect, so a caller that does not care reads it as text. One that
    acts on a reply checks it: a command cut short is a different command ("ACTION: send email
    to bob@exa"), so the agent never runs one.
    """


class Thought(str):
    """A piece of a model's reasoning (`reasoning_content`), not of its answer.

    `stream_answer` yields these only when asked with ``thoughts=True``, so a caller that joins
    the stream into the reply never receives one.
    """


@dataclass(frozen=True)
class PlanDecision:
    action: str
    confidence: float
    explanation: str
    command: str | None = None
    response: str | None = None
    # Why the model call behind this decision failed, as (DEGRADED|BROKEN, detail), when it
    # did. A decision belongs to one call, so it can carry this where a provider field
    # could not: one provider serves every request thread.
    failure: tuple[str, str] | None = None

    @property
    def is_command(self) -> bool:
        return self.action == "command" and bool(self.command)

    @property
    def is_chat(self) -> bool:
        # A chat decision may carry no text: a router that defers a follow-up to the
        # answerer sends action=chat with response=null.
        return self.action == "chat"


class PlannerProvider(Protocol):
    def plan(
        self,
        text: str,
        available_commands: str,
        memory_profile: dict[str, object],
        history: list[dict[str, str]] | None = None,
    ) -> PlanDecision:
        pass


class Planner:
    def __init__(self, provider: PlannerProvider) -> None:
        self.provider = provider

    def plan(
        self,
        text: str,
        available_commands: str,
        memory_profile: dict[str, object],
        history: list[dict[str, str]] | None = None,
    ) -> PlanDecision:
        try:
            return self.provider.plan(text, available_commands, memory_profile, history)
        except TypeError:
            # Providers that predate the history parameter.
            return self.provider.plan(text, available_commands, memory_profile)

    def narrate(self, user_text: str, result_message: str, result_data: dict[str, object]) -> str | None:
        narrate = getattr(self.provider, "narrate", None)
        if narrate is None:
            return None
        return narrate(user_text, result_message, result_data)
