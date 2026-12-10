"""Model tiers, how hard a question is, and answers grounded in a live search.

One part of `AgentOrchestrator` (agents/orchestrator.py), split out by area; it reads the
rest of the orchestrator through `self`."""

from __future__ import annotations

import contextvars
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime

from laptop_agent import ollama
from laptop_agent.cancellation import check_cancelled
from laptop_agent.context import accepts_context_query, accepts_keyword
from laptop_agent.course import LANGUAGES
from laptop_agent.model_status import DEGRADED
from laptop_agent.planner import Planner
from laptop_agent.planner.core import Thought
from laptop_agent.tools.base import ToolResult
from laptop_agent.tools.clock import asks_the_time
from laptop_agent.tracing import TurnTrace, current_trace, emit_step

# How long a tier may take to start its answer before the next tier is asked instead. Healthy tiers
# started within about 10s in the timing log; on 2026-11-11 two took 23-30s and nothing moved on.
FIRST_WORD_SECONDS = 12.0
# A tier the page watches think may take longer to start its answer, but not for ever: past this it
# is left for the next tier like one that never started.
ANSWER_AFTER_THOUGHT_SECONDS = 90.0
# The code playground's Explain takes a page of code, not a whole project.
MAX_EXPLAIN_CHARS = 20_000


class _NoFirstWord(Exception):
    """The stream had not produced its first word in time."""


class _NoAnswer(_NoFirstWord):
    """The stream was still only thinking when the answer was due."""


def _first_word_within(
    make: Callable[[], Iterable[str]], seconds: float, answer_seconds: float | None = None
) -> Iterator[str]:
    """Yield a stream's tokens, giving up with `_NoFirstWord` if the first is not there in `seconds`.

    The stream is read on its own thread, so a provider waiting on a slow first byte cannot hold the
    turn; tokens are handed back here, so the caller's sink and Stop checks stay on its own thread.
    A `Thought` counts as a first word, but then the answer itself must start within
    `answer_seconds` (`_NoAnswer`). Once it has, there is no deadline: the provider's own timeouts apply."""
    tokens: queue.Queue[object] = queue.Queue()
    abandoned = threading.Event()
    done = object()

    def pump() -> None:
        stream = make()
        try:
            for token in stream:
                if abandoned.is_set():
                    break
                tokens.put(token)
        except BaseException as exc:  # handed to the caller's thread, which raises it as before
            tokens.put(exc)
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()
            tokens.put(done)

    threading.Thread(target=contextvars.copy_context().run, args=(pump,), daemon=True).start()
    began = time.monotonic()
    give_up = began + seconds
    answer_by = None if answer_seconds is None else began + answer_seconds
    started = answered = False
    while True:
        check_cancelled()
        if started and not answered and answer_by is not None and time.monotonic() >= answer_by:
            abandoned.set()
            raise _NoAnswer
        try:
            item = tokens.get(timeout=0.1)
        except queue.Empty:
            if not started and time.monotonic() >= give_up:
                abandoned.set()
                raise _NoFirstWord from None
            continue
        if item is done:
            return
        if isinstance(item, BaseException):
            raise item
        started = True
        answered = answered or not isinstance(item, Thought)
        yield item if isinstance(item, str) else str(item)


class ChatTiers:
    # The page's estimateTier keeps the same two lists to colour the wait;
    # test_page_integrity fails when they differ.
    _ULTRA_CUES = (
        "in depth",
        "in-depth",
        "step by step",
        "step-by-step",
        "comprehensive",
        "thorough",
        "rigorous",
        "deep dive",
        "detailed analysis",
        "full implementation",
        "design a system",
        "from scratch",
        "think hard",
        "deeply",
        "use the big model",
        "ultra",
        # Logic / puzzle / multi-step reasoning cues -> the reasoning tier, which
        # thinks before answering (the non-reasoning tiers ramble on these).
        "puzzle",
        "riddle",
        "brain teaser",
        "logic puzzle",
        "logic problem",
        "measure exactly",
        "show your reasoning",
        "show your work",
        "show the steps",
        "find the flaw",
        "fallacy",
        "how many ways",
        "solve for",
    )
    # Topic words ("explain", "compare", "design", "plan", "prove", ...) were dropped on 2026-11-22: the
    # fast model answered those requests well (docs/evals/tier_outcome_labels.md). "why" stays because
    # the puzzles that need a bigger model ask it.
    _SMART_CUES = (
        "why",
        "debug",
        "refactor",
        "optimi",
        "write code",
        "implement",
        "algorithm",
    )

    @staticmethod
    def _complexity(text: str) -> int:
        """0 = simple (fast model), 1 = complex (smart), 2 = very complex (ultra)."""
        lowered = text.lower()
        words = len(text.split())
        if words > 70 or any(trigger in lowered for trigger in ChatTiers._ULTRA_CUES):
            return 2
        if words > 35 or any(trigger in lowered for trigger in ChatTiers._SMART_CUES):
            return 1
        return 0

    def _chat_level(self, command: str, history_turns: list[dict[str, str]]) -> tuple[int, str]:
        trace = current_trace()
        if self.tier_decider is None:
            if trace is not None:
                trace.tier_source = "heuristic"
            level = self._complexity(command)
            emit_step("tier", level=level, source="heuristic")
            return level, "heuristic"
        decision = self.tier_decider.decide(command, history_turns)
        if trace is not None:
            trace.tier_source = decision.source
            trace.tier_ms = sum(ms for _, ms in decision.steps)
        emit_step("tier", level=decision.level, source=decision.source)
        return decision.level, decision.source

    def _pick_chat_model(self, level: int):
        """Return (planner, label) for the given complexity, falling back down the tiers."""
        if level >= 2 and self.ultra_planner is not None:
            return self.ultra_planner, "ultra"
        if level >= 1 and self.smart_planner is not None:
            return self.smart_planner, "smart"
        if level >= 2 and self.smart_planner is not None:
            return self.smart_planner, "smart"
        return None, "fast"

    def _higher_chat_tiers(self, level: int) -> list[tuple[Planner, str]]:
        """The above-fast tiers to attempt for this complexity, strongest first.

        Lets a congested top tier degrade gracefully: try ultra, then smart, then
        the caller falls back to the fast tier. Empty for simple (level 0) chat."""
        ladder: list[tuple[Planner, str]] = []
        if level >= 2 and self.ultra_planner is not None:
            ladder.append((self.ultra_planner, "ultra"))
        if level >= 1 and self.smart_planner is not None:
            ladder.append((self.smart_planner, "smart"))
        return ladder

    def _recovery_chat_tiers(self, attempted: set[str]) -> list[tuple[Planner, str]]:
        """Usable primary tiers not already chosen by the complexity ladder.

        This handles a bad fast endpoint on simple chat: try smart once, then
        ultra, rather than repeatedly failing the same endpoint per message.
        """
        candidates = ((self.smart_planner, "smart"), (self.ultra_planner, "ultra"))
        return [
            (planner, label)
            for planner, label in candidates
            if planner is not None and label not in attempted and self.model_status.should_attempt(label)
        ]

    @staticmethod
    def _call_with_query(fn, command, profile, history, query, on_failure=None, thoughts: bool = False):
        """Call a provider's answer/stream_answer, passing the optional keywords only when
        the provider accepts them (test doubles and older providers do not).

        ``on_failure`` is how the tier says *why* it produced nothing. Without it every
        cause - a retired model, a rejected key, an unprovisioned id, an overloaded
        endpoint - arrives as the same empty string, and the ladder cannot tell a tier
        that needs a minute from one that needs a human."""
        extra: dict[str, object] = {}
        if query is not None and accepts_context_query(fn):
            extra["context_query"] = query
        if on_failure is not None and accepts_keyword(fn, "on_failure"):
            extra["on_failure"] = on_failure
        if thoughts and accepts_keyword(fn, "thoughts"):
            extra["thoughts"] = True
        return fn(command, profile, None, history, **extra)

    def _record_tier(self, tier: str, reply: str, why: list[tuple[str, str]]) -> None:
        """Record how a tier behaved, keeping the reason it gave.

        A tier that answered is fine. A tier that did not is *busy* unless it said
        otherwise - an unexplained failure is the transient assumption, because guessing
        "broken" would stop trying a tier that was only having a bad minute.
        """
        if reply:
            self.model_status.record(tier, True)
            return
        kind, detail = why[-1] if why else ("", "")
        self.model_status.record(tier, False, reason=kind, detail=detail)

    @classmethod
    def _tier_reply(
        cls, provider, command, profile, history, on_token, query=None, failures: list[tuple[str, str]] | None = None
    ) -> str:
        """One tier's conversational reply: stream when a sink is given (and stream
        is supported), else a plain answer. Returns '' if the tier produced nothing
        (e.g. it was unreachable/congested), which signals the caller to fall back.
        ``query`` ranks the session context when ``command`` is a synthesized prompt."""
        check_cancelled()
        if provider is None:
            return ""
        # A local sink, so one provider shared by every request thread stays safe.
        sink = None if failures is None else (lambda kind, detail: failures.append((kind, detail)))
        streamer = getattr(provider, "stream_answer", None)
        if on_token is not None and streamer is not None:
            chunks: list[str] = []
            # The page shows the model's reasoning live; a thought counts as the stream having
            # started, since the user is watching it think rather than looking at nothing.
            show_thoughts = getattr(on_token, "thoughts", None)
            thought = False

            def forget_thoughts() -> None:
                # The page clears a Thinking block on reset, so the next tier's thinking and answer
                # are not shown under this one's.
                reset = getattr(on_token, "reset", None)
                if thought and not chunks and reset is not None:
                    reset()

            try:
                for token in _first_word_within(
                    lambda: cls._call_with_query(
                        streamer, command, profile, history, query, sink, thoughts=show_thoughts is not None
                    ),
                    FIRST_WORD_SECONDS,
                    ANSWER_AFTER_THOUGHT_SECONDS,
                ):
                    check_cancelled()
                    if isinstance(token, Thought):
                        thought = True
                        if show_thoughts is not None:
                            show_thoughts(str(token))
                        continue
                    chunks.append(token)
                    on_token(token)
            except _NoAnswer:
                forget_thoughts()
                if failures is not None:
                    failures.append(
                        (DEGRADED, f"thought for {ANSWER_AFTER_THOUGHT_SECONDS:.0f}s without starting its answer")
                    )
                return ""
            except _NoFirstWord:
                if failures is not None:
                    failures.append((DEGRADED, f"did not start answering within {FIRST_WORD_SECONDS:.0f}s"))
                return ""
            except (OSError, TimeoutError):
                check_cancelled()
                reset = getattr(on_token, "reset", None)
                if reset:
                    reset()
                return ""
            check_cancelled()
            forget_thoughts()
            return "".join(chunks).strip()
        answer_fn = getattr(provider, "answer", None)
        if answer_fn is not None:
            reply = (cls._call_with_query(answer_fn, command, profile, history, query, sink) or "").strip()
            check_cancelled()
            return reply
        return ""

    @staticmethod
    def _traced_tokens(on_token, trace: TurnTrace):
        """Wrap the stream callback to capture time-to-first-token, preserving .reset."""
        if on_token is None:
            return None

        def traced(text):
            trace.first_token()
            return on_token(text)

        reset = getattr(on_token, "reset", None)
        if reset is not None:
            traced.reset = reset
        thoughts = getattr(on_token, "thoughts", None)
        if thoughts is not None:
            traced.thoughts = thoughts
        return traced

    def _needs_fresh_info(self, text: str) -> bool:
        if self.context.websearch is None:
            return False
        # The time is on the clock, not on the web. Asked "what is the current date and
        # time in EST" this searched, scraped a stale page, and answered 1:00 PM while
        # the machine's own clock read 6:26 PM.
        if asks_the_time(text) or self._NOT_FRESH.search(text):
            return False
        lowered = " " + text.lower()
        if any(keyword in lowered for keyword in self._FRESH_KEYWORDS):
            return True
        return any(re.search(pattern, lowered) for pattern in self._FRESH_PATTERNS)

    def _grounded_news_answer(self, command: str, history_turns, on_token) -> ToolResult | None:
        """Search the web and synthesize a cited answer. Returns None (so the caller falls
        back to normal chat) when there is no LLM or the search yields nothing."""
        provider = (self.smart_planner or self.planner).provider if (self.smart_planner or self.planner) else None
        answer = getattr(provider, "answer", None)
        if answer is None:
            return None  # no LLM to synthesize — let normal chat handle it
        # The free DuckDuckGo endpoint is occasionally rate-limited; one retry turns most
        # transient empty results into a usable answer instead of a silent stale fallback.
        results = None
        for _attempt in range(2):
            search = self.context.websearch.search(command, limit=5)
            results = search.data.get("results") if search.ok else None
            if results:
                break
        if not results:
            return None

        today = datetime.now().astimezone().strftime("%A, %B %d, %Y")
        sources = []
        lines = []
        for i, item in enumerate(results, 1):
            title = str(item.get("title", "")).strip()
            snippet = str(item.get("snippet", "")).strip()
            url = str(item.get("url", "")).strip()
            lines.append(f"[{i}] {title}\n{snippet}\n({url})")
            sources.append({"n": i, "title": title, "url": url})
        context = "\n\n".join(lines)
        prompt = (
            f"Today is {today}. Answer the user's question using the web search results below, "
            f"which are current. Prefer this live information over any prior knowledge, lead with the "
            f"most up-to-date facts, and cite sources inline like [1]. If the results don't clearly "
            f"answer it, say what is and isn't known.\n\n"
            f"QUESTION: {command}\n\nWEB SEARCH RESULTS:\n{context}"
        )
        profile = self.context.memory.get_profile()
        streamer = getattr(provider, "stream_answer", None)
        streamed_live = on_token is not None and streamer is not None
        text = ""
        # The prompt is synthesized; the session context is ranked on the user's words.
        if streamed_live:
            text = self._tier_reply(provider, prompt, profile, history_turns, on_token, query=command)
        if not text:
            text = (self._call_with_query(answer, prompt, profile, history_turns, command) or "").strip()
        if not text:
            return None

        footer = "\n\n**Sources**\n" + "\n".join(
            f"{s['n']}. [{s['title'] or s['url']}]({s['url']})" for s in sources if s["url"]
        )
        if streamed_live and on_token is not None:
            on_token(footer)  # stream the footer so the live view matches the final message
        return ToolResult.success(
            text + footer,
            grounded=True,
            sources=sources,
            query=search.data.get("query", command),
            planner={"source_text": command, "model": "web+llm", "explanation": "Answered from live web search."},
        )

    def _has_language_model(self) -> bool:
        return any(
            planner is not None and type(getattr(planner, "provider", None)).__name__ != "HeuristicPlannerProvider"
            for planner in (self.planner, self.smart_planner, self.ultra_planner, self.fallback_planner)
        )

    def _unreachable_reply(self) -> str:
        """No tier answered. On Ollama the cause is usually on this laptop and has one fix."""
        provider = getattr(self.planner, "provider", None)
        if ollama.is_ollama(getattr(provider, "base_url", None)):
            hint = ollama.advice(str(getattr(provider, "model", "")), ollama.installed(provider.base_url))
            if hint:
                return hint
        return "I couldn't reach any configured language model just now. Please try again in a minute."

    @staticmethod
    def _conversation_fallback(text: str) -> ToolResult:
        # Reached by a command no tool recognised, from a router or an agent step. It used
        # to claim no language model was connected, which was usually untrue.
        shown = " ".join((text or "").split())[:80]
        return ToolResult.failure(
            f"I don't know how to do that yet: “{shown}”. Say 'help' to see what I can do.",
            heard=text,
            unrecognised=True,
        )

    def explain_code(
        self,
        code: str,
        error: str = "",
        on_token: Callable[[str], None] | None = None,
        language: str = "javascript",
        stuck: str = "",
    ) -> ToolResult:
        """Explain the code playground's JavaScript, or the error it raised, line by line; or, for
        the typed course, the one character a learner keeps missing (`stuck`) in a lesson's code.

        Straight to the chat tiers, never through routing: code is full of words a router would
        read as a command ("open", "delete"), and an explanation must never run anything."""
        code, error, stuck = code.strip(), error.strip(), stuck.strip()
        name = LANGUAGES.get(language, "JavaScript")
        if not code:
            return ToolResult.failure("There is no code to explain yet. Write some first.")
        if len(code) > MAX_EXPLAIN_CHARS:
            return ToolResult.failure(
                f"That code is {len(code):,} characters; I explain up to {MAX_EXPLAIN_CHARS:,} at a time. "
                "Select a smaller part.",
                length=len(code),
                limit=MAX_EXPLAIN_CHARS,
            )
        ask = (
            f"It failed with this error:\n{error[:2000]}\nSay what the error means, which line causes it and "
            "how to fix it, then walk through the code line by line."
            if error
            else "Walk through it line by line: what each line does and why, then what it prints."
        )
        prompt = (
            "You are teaching someone to program. Explain this JavaScript, which they run in a browser "
            f"sandbox where console.log prints to an output pane. {ask} Refer to lines by number, keep "
            f"each explanation short and plain, and do not rewrite the whole program.\n\n```javascript\n{code}\n```"
        )
        if stuck:
            prompt = (
                f"You are teaching someone {name} by having them type this program character by character. "
                f"They are stuck: {stuck[:500]} In three or four short sentences, say what the correct "
                "character does at that spot and why the line is written that way. Do not rewrite the "
                f"program.\n\n```{language}\n{code}\n```"
            )
        profile = self._facts()
        for planner, label in (
            (self.smart_planner, "smart"),
            (self.planner, "fast"),
            (self.fallback_planner, "openrouter"),
        ):
            provider = getattr(planner, "provider", None)
            if provider is None or not (hasattr(provider, "stream_answer") or hasattr(provider, "answer")):
                continue
            if not self.model_status.should_attempt(label):
                continue
            why: list[tuple[str, str]] = []
            reply = self._tier_reply(provider, prompt, profile, [], on_token, failures=why)
            self._record_tier(label, reply, why)
            if reply:
                return ToolResult.success(reply, planner={"model": label})
        return ToolResult.failure("No language model answered just now, so I cannot explain it. Try again in a minute.")

    def review_course_code(
        self, lesson_id: str, code: str, final: bool = False, on_token: Callable[[str], None] | None = None
    ) -> ToolResult:
        """Read a learner's attempt at a course challenge, as a tutor sitting beside them.

        The task, its expected output and the solution come from the course, never the page. While
        they type (`final` False) it points at what is already wrong, line by line, and the next
        small step, without giving the answer; asked to check (`final` True) it says whether the
        program does the task, starting PASS or NOT YET, so the page can mark the lesson."""
        from laptop_agent.course import COURSE
        from laptop_agent.course_practice import CHALLENGES

        language = next((key for key, lessons in COURSE.items() if any(item.id == lesson_id for item in lessons)), "")
        challenge = CHALLENGES.get(lesson_id)
        if challenge is None or not language:
            return ToolResult.failure("That is not a lesson in the course.")
        code = code.rstrip()
        if not code.strip():
            return ToolResult.failure("Write some code first, then I will read it.")
        if len(code) > MAX_EXPLAIN_CHARS:
            return ToolResult.failure(f"That is over {MAX_EXPLAIN_CHARS:,} characters; keep it to this exercise.")
        name = LANGUAGES[language]
        numbered = "\n".join(f"{n:>3} | {line}" for n, line in enumerate(code.split("\n"), start=1))
        expected = challenge.output or "(the rows the reference query returns)"
        ask = (
            "They pressed Check. Decide whether this program does the task and would produce exactly the expected "
            "output. Start your reply with the single word PASS or NOT YET. If NOT YET, name the first line that is "
            "wrong and what to change in plain words, without writing the corrected code."
            if final
            else "They are still typing; the last line may be unfinished, so ignore an incomplete last line. If a "
            "finished line has a mistake (a typo, wrong syntax, a wrong name, a wrong value for the task), say which "
            "line and what is wrong in one short sentence each. If everything so far is right, say so in a few words "
            "and suggest the next small step. Never write out the solution."
        )
        prompt = (
            f"You are a patient {name} tutor for a beginner who finds long text hard to follow. Keep it under 70 "
            f"words, friendly, concrete, no headings.\n\nTask: {challenge.task}\nExpected output:\n{expected}\n\n"
            f"Reference solution, for you only, never reveal or quote it:\n{challenge.solution}\n\n"
            f"{ask}\n\nTheir code (line numbers on the left):\n{numbered}"
        )
        profile = self._facts()
        for planner, label in (
            (self.smart_planner, "smart"),
            (self.planner, "fast"),
            (self.fallback_planner, "openrouter"),
        ):
            provider = getattr(planner, "provider", None)
            if provider is None or not (hasattr(provider, "stream_answer") or hasattr(provider, "answer")):
                continue
            if not self.model_status.should_attempt(label):
                continue
            why: list[tuple[str, str]] = []
            reply = self._tier_reply(provider, prompt, profile, [], on_token, failures=why)
            self._record_tier(label, reply, why)
            if reply:
                passed = final and reply.strip().upper().startswith("PASS")
                return ToolResult.success(reply, planner={"model": label}, passed=passed)
        return ToolResult.failure("No language model answered just now, so I cannot read it. Try again in a minute.")
