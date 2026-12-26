"""Does a kept correction change the answer it should, and leave alone the ones it should not?

Each lesson in corrections_set.json is tried on the app's own chat prompt, with and without the corrections
kept: a reworded question, which should now be answered by one, and a near miss, a different question that
shares words. "With" goes the way the app does: matching, then the smart model's yes or no, then the prompt.
String rules decide what passed, never a model.

    python docs/evals/corrections_eval.py <path to .env> <results.json> [samples]
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from laptop_agent.corrections import FACT, applying, as_fact  # noqa: E402
from laptop_agent.planner.openai_compatible import OpenAICompatiblePlannerProvider  # noqa: E402

Provider = OpenAICompatiblePlannerProvider

PACE_SECONDS = 12
LANES = 5  # an answer takes about 30 s, so one lane a model would take an hour


def passes(answer: str, wanted: str, unwanted: str = "") -> bool:
    text = " ".join(answer.lower().split())
    return bool(re.search(wanted, text)) and not (unwanted and re.search(unwanted, text))


def run(
    tier: str, provider: Provider, judge: Provider, lessons: list[dict], lane: int, samples: int, out: dict
) -> None:
    rows = [{"number": n, "made": "2026-12-20", **lesson} for n, lesson in enumerate(lessons, 1)]
    for sample in range(samples):
        for row in rows[lane::LANES]:
            for kind in ("reworded", "near"):
                for given in ("without", "with"):
                    used = applying(row[kind], rows, judge.yes) if given == "with" else None
                    facts: dict[str, object] = {FACT: as_fact(used)} if used else {}
                    began = time.monotonic()
                    answer = provider.answer(row[kind], facts) or ""
                    ok = bool(answer) and (
                        passes(answer, row["right_rule"])
                        if kind == "reworded"
                        else passes(answer, row["near_rule"] or ".", row["leak_rule"])
                    )
                    out[tier].append(
                        {"lesson": row["number"], "kind": kind, "given": given, "sample": sample, "ok": ok}
                        | {"answered": bool(answer), "used": used["number"] if used else 0}
                    )
                    print(
                        tier,
                        sample,
                        row["number"],
                        kind,
                        given,
                        ok,
                        "used",
                        used["number"] if used else 0,
                        "|",
                        " ".join(answer.split())[:260],
                        flush=True,
                    )
                    time.sleep(max(0.0, PACE_SECONDS - (time.monotonic() - began)))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    env = dict(line.split("=", 1) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if "=" in line)
    env = {key.strip(): value.strip().strip("\"'") for key, value in env.items()}
    samples = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    lessons = json.loads((Path(__file__).parent / "corrections_set.json").read_text(encoding="utf-8"))["lessons"]
    tiers = {"fast": env["OPENAI_MODEL"], "smart": env["OPENAI_SMART_MODEL"]}
    out: dict[str, list[dict]] = {tier: [] for tier in tiers}
    threads = [
        threading.Thread(
            target=run,
            args=(
                tier,
                Provider(env["OPENAI_API_KEY"], model, env["OPENAI_BASE_URL"], timeout=90),
                Provider(env["OPENAI_API_KEY"], tiers["smart"], env["OPENAI_BASE_URL"]),
                lessons,
                lane,
                samples,
                out,
            ),
        )
        for tier, model in tiers.items()
        for lane in range(LANES)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    table = {
        tier: {
            f"{kind} {given}": [
                sum(r["ok"] for r in rows if (r["kind"], r["given"]) == (kind, given)),
                sum(r["answered"] for r in rows if (r["kind"], r["given"]) == (kind, given)),
            ]
            for kind in ("reworded", "near")
            for given in ("without", "with")
        }
        for tier, rows in out.items()
    }
    Path(sys.argv[2]).write_text(json.dumps({"models": tiers, "passed_of_answered": table, "runs": out}, indent=1))
    print(json.dumps(table, indent=1))


if __name__ == "__main__":
    main()
