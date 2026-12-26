"""What the user says a chat answer got wrong, kept in their words and handed back with a similar question.

The hosted models cannot be trained from here. What can change is what the app sends them, so "that's
wrong, it's 7 days" is kept beside the question it corrects, and when that question comes again, in these
words or others, both go along with it. No model decides what was wrong, or what is right: asked twice,
the same model often disagrees with itself (docs/evals/tier_outcome_labels.md).

Finding the question again is in two steps: a distinctive word in common ("Halden", not "time") proposes a
correction, and a model is asked in one word whether it answers what is asked now. It judges what a correction
is about, never whether it is true. Both steps, and what happened without the second, are measured in
docs/evals/corrections.md.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime

from laptop_agent.audit import redact
from laptop_agent.context import _STOPWORDS, normalize_history
from laptop_agent.memory import MemoryStore
from laptop_agent.terms import content_terms, words
from laptop_agent.tools.learn import _SECRET_VALUE

KEPT = 200
MAX_QUESTION = 300
MAX_RIGHT = 500
MATCHES = 2
FACT = "corrections_the_user_made"
# Words too common in questions to say what one is about, beyond the shared stopwords.
_EVERYDAY = frozenset(
    "ask back bad best better big buy call change come cost day different do end fast feel find first get give go good"
    " great happen help high hour keep know last learn leave less life like live long look lot low make mean minute"
    " month more most move much name need new next number old open part pay people person place point possible put"
    " question read really right run same say second see set show side small start stop sure take talk tell thing"
    " think time today tomorrow tonight try turn type understand use version want way week well word work world"
    " write wrong year".split()
)

_LEAD = r"^\s*(?:(?:no|nope|sorry|actually|hmm|um|hey|jarvis)\b[\s,.!-]*)*"
_WRONG = re.compile(
    _LEAD
    + r"(?:(?:that|this|it|the\s+answer|your\s+(?:last\s+)?answer)(?:\s*'?s|\s+is|\s+was)|you(?:\s*'?re|\s+are|\s+were)"
    r"|you\s+got\s+(?:that|it|this))\s+(?:still\s+|just\s+|completely\s+|totally\s+)?"
    r"(?:wrong|incorrect|mistaken|false|not\s+(?:right|correct|true))\b"
    r"(?:\s*[,.;:!\u2013\u2014-]+\s*|\s+(?=(?:it|the\s+(?:right|correct|real|actual))\b))(?P<right>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)
_RIGHT_IS = re.compile(
    _LEAD + r"(?P<right>the\s+(?:right|correct|real|actual)\s+(?:answer|one|name|number|value|spelling|date|year"
    r"|word|term|command|shortcut|way)\s+(?:is|are|was|were)\s+\S.*)$",
    re.IGNORECASE | re.DOTALL,
)
# After "that's wrong", what asks for another go rather than saying what is right.
_ASKS_AGAIN = re.compile(
    r"^(?:please\s+)?(?:try|check|look|redo|do\s+(?:it|that)|fix|search|google|think|explain|why|how|what|who|where|when"
    r"|are\s+you|can\s+you|could\s+you|again|i\s+(?:don'?t|do\s+not)\s+(?:think|know)|you\s+(?:should|need\s+to)\s+(?:check|look))\b"
    r"|\?\s*$",
    re.IGNORECASE,
)


def correction_in(text: str) -> str:
    """What the user says is right, when the whole message says an answer was wrong and what it should be."""
    said = _WRONG.match(text or "") or _RIGHT_IS.match(text or "")
    right = " ".join(said.group("right").split()) if said else ""
    return "" if not right or _ASKS_AGAIN.search(right) else right


def corrected_question(history: list[dict[str, str]] | None) -> str:
    """The question a correction is about: the last one that was answered, past any earlier correction of it."""
    turns = normalize_history(history)
    if not turns or turns[-1][0] != "assistant":
        return ""
    return next((text for role, text in reversed(turns) if role == "user" and not correction_in(text)), "")


def _stem(word: str) -> str:
    for ending in ("ing", "ion", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def key_words(text: str) -> set[str]:
    return {_stem(word) for word in content_terms(re.sub(r"['\u2019]s\b", "", text), _STOPWORDS)}


def says_enough(question: str) -> bool:
    """Whether a question can be found again on its own; "and in Austria?" cannot."""
    return len(key_words(question)) >= 2


def matching(question: str, rows: list[dict]) -> list[dict]:
    asked = key_words(question)
    found = []
    for row in rows:
        kept = key_words(str(row["question"]))
        shared = asked & kept
        if shared - _EVERYDAY or shared == asked == kept:
            found.append((len(shared) / len(asked | kept), int(row["number"]), row))
    return [row for *_, row in sorted(found, key=lambda item: item[:2], reverse=True)[:MATCHES]]


_APPLIES = """A note about the question "{question}" says: "{right}"

New question: "{asked}"

Does the note give what is needed to answer the new question? A note about a different subject, or a different \
detail of the same subject, does not. Reply with one word, YES or NO."""


def applying(question: str, rows: list[dict], yes: Callable[[str], bool | None] | None) -> dict | None:
    """The one correction that answers this question. Shared words only propose it; `yes` asks a model whether
    it is about the same thing, because with one that is not in view a model answers worse than with none."""
    for row in matching(question, rows):
        if words(str(row["question"])) == words(question):
            return row
        said = yes(_APPLIES.format(question=row["question"], right=row["right"], asked=question)) if yes else None
        if said is None:  # no judge, or it did not answer: the next question to it would only cost the same wait
            return None
        if said:
            return row
    return None


def as_fact(row: dict) -> str:
    return (
        f'[you were asked "{row["question"]}" before and answered wrongly; the user said: "{row["right"]}"] '
        "(Answer by what the user said, as plain fact, without mentioning the correction.)"
    )


def why_not(question: str, right: str) -> str:
    """Why a correction cannot be kept, or ""."""
    if len(question) > MAX_QUESTION or len(right) > MAX_RIGHT:
        return f"it's too long: up to {MAX_QUESTION} characters for the question and {MAX_RIGHT} for the answer"
    both = f"{question} {right}"
    if _SECRET_VALUE.search(both) or redact(both) != both:
        return "it looks like it holds a password, key or card number"
    return ""


def keep(memory: MemoryStore, question: str, right: str) -> dict:
    """Keeps one, in place of an earlier one for the same question."""
    today = datetime.now().astimezone().date().isoformat()
    question, right = " ".join(question.split()), " ".join(right.split())
    return memory.keep_correction(
        {"question": question, "right": right, "made": today},
        lambda row: words(str(row["question"])) == words(question),
        KEPT,
    )
