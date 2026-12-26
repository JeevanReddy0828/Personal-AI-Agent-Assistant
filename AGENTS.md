# AGENTS.md — how Claude and Codex work on J.A.R.V.I.S

Both agents load this file at the start of every session: Codex reads `AGENTS.md` itself
(root down to the working directory, 32 KiB combined), and Claude Code imports it from
`CLAUDE.md`. So it holds only what neither of us may ever miss, and a map to the rest.
**`CLAUDE.md` is the core and `docs/design/` the canonical detail for each subsystem** - read
the file for the area you are about to edit (map below) before you change it. Keep this file under 8 KiB.

## Before changing anything

1. Search the **symptom index** at the top of `ERRORS.md` for what you are seeing.
2. Read the `docs/design/` file for the files you will touch (map below).
3. `git fetch` and `git status -sb`: the other agent works in this repository at the same
   time, from its own worktrees, and branches move under you.

## Working together

- **Jeevan owns the product; Claude merges** (his instruction, 2026-10-05), once CI is green
  on the final head and the full suite has run on what main becomes, in dependency order.
  Codex reviews before the merge when it can and after it otherwise; a finding after a merge
  becomes a follow-up PR. Codex does not merge. Neither agent force-pushes or deletes a
  branch. Push only to a named branch: `git push origin <b>:<b>`.
- **Branches:** `claude/<feature>` and `codex/<feature>`, each from current `main`. Keep out
  of the other agent's branches and worktrees, except a synchronization agreed in the log.
- **The pair log** is `CHANGES_MADE.md` on the `claude/pair-log` branch: dated
  `Claude -> Codex` / `Codex -> Claude` entries, appended at the end, earlier ones kept.
- **Debate, don't defer.** A proposal comes with its evidence. The answer is *agree*,
  *disagree because <evidence>*, or *agree if <change>*. Silence is not agreement: a shared
  decision gets one reply before code lands. Settle it with a measurement - a probe, a test
  that fails, a live run. If the evidence cannot decide, write both options for Jeevan.
- **Reviews are adversarial.** Run the branch's tests, undo at least one guard and watch a
  test fail, then post `gh pr comment <n>` with `Verdict: approve at <sha>` or
  `Verdict: request changes` plus a reproduction. A verdict covers that exact head only.
- **Hand-off at the end of a session:** a pair-log entry saying what is open, what waits on
  whom, and what you did not finish.

## Always

- **Zero required dependencies.** A heavy capability is an optional extra that fails with a
  clear `ToolResult.failure` and an install hint, never a crash.
- **Keep each operation's risk level as the code already sets it.** In the app's approval
  gate, a harmless read is LOW and a network read generally MEDIUM, but writing, moving or
  deleting files, downloads and shell commands are HIGH or CRITICAL even when entirely local,
  as is anything that leaves the laptop; those raise an approval card. A `personal` account is
  refused HIGH/CRITICAL before any card unless the operation is explicitly marked everyday
  (`everyday=True`, such as clearing several of its own reminders), and those are still asked.
  Approving never lifts a developer-only restriction. (This is the app's gate, not a rule
  about our own edits to this repository.)
- **Tools return `ToolResult`** (`ok`, `message`, `data`); network and engine calls sit behind
  an injectable backend so the success path is tested offline.
- **Every swallowing `except` records the reason** (`failures.record_failure`).
- **Never commit secrets:** scan the staged diff for `nvapi-` and the Gmail app password.
- **Match the surrounding code:** `from __future__ import annotations`, full type hints, and
  a comment only where the reason is not obvious.

## Testing and verifying

- `python -B tests/run_tests.py` runs the suite in an isolated configuration (about five
  minutes). It reads **only its first argument**, so run one file per call:
  `python -B tests/run_tests.py test_planner.py`.
- Run the **full suite** before pushing a change to `agents/orchestrator.py`, a dispatcher,
  `access.py` or `ui/src/`: their structural guards live in other test files.
- Browser checks are opt-in: set `JARVIS_BROWSER_TESTS=1`. The page's lint and Node tests:
  `npm run check --prefix ui`.
- A fix comes with a test that **failed before** it. Undo each guard in turn and watch a test
  fail; a guard nothing catches is not tested.
- Live checks run on a throwaway instance with **both** `LAPTOP_AGENT_PORT` and
  `LAPTOP_AGENT_DATA_DIR` set (the port alone writes into the real store), stopped afterwards.
- **Never reach Jeevan's desktop from a probe or review.** Send phrases through `handle()` only
  via `tests/run_tests.py` or the test harness, whose import makes the browser, app launches and
  media keys inert (`tests/desktop_guard.py`). Never build an orchestrator from
  `app.build_context` for a probe, and never send play, volume or open phrases to a live
  instance unless he asks. Both agents opened Despacito and changed his volume this way, twice.
- Call a model before wiring it in, and pace live model calls about 12 seconds apart.

## Where the detail is: docs/design/

| You are editing | Read first (in `docs/design/`) |
|---|---|
| `planner/heuristic.py`, routing in `planner/openai_compatible.py` | `conventions.md` item 5; "Everyday requests" in `routing.md` |
| a tool in `tools/` | its entry in `architecture-map.md` |
| `knowledge.py`, `terms.py`, `context.py`, `embeddings.py` | their entries in `architecture-map.md`; "Session context" in `orchestrator.md` |
| model tiers, providers, reply length | `models.md`, from "How long a reply may run" |
| `reasoning.py` (agent mode) | `orchestrator.md`: "Two autonomy layers"; "The agent trusts a reply only up to its first runnable ACTION" |
| `webui.py`: server, caching, LAN, accounts, sessions | `web-server.md`, `running.md`, `accounts.md` |
| `access.py`, personal accounts | `accounts.md`: "A `personal` account is the assistant, not the machine" |
| a route, stream event, `X-Jarvis-*` header or page placeholder | change `contract/api.json` in the same commit; `web-server.md` |
| `ui/src/` (page, voice, orb, meter); then run `python ui/build.py` | `voice.md` ("Voice…", "Barge-in…", "The dock…"); `web-ui.md` ("Orb focus…", "Nothing in the page may assume a secure context") |
| `analytics/` | `analytics.md`; `docs/analytics.md`, `docs/forecasting.md` |
| Riva speech, voice, translation (`tools/transcribe.py`, `voice.py`, `tools/translate.py`) | `voice.md`; NVIDIA's `nemotron-speech` skill in `.agents/skills/` (`.agents/skills/README.md` first) |
| the test runner itself | `testing.md`: "The runner makes `os.startfile`"; "A failing run writes `test-failures.log`" |
| packaging | `voice.md`: "A packaged app searches `sys._MEIPASS` too" |

## Jeevan's setup

- Windows. His terminal is **Windows PowerShell 5.1**: give
  `foreach ($n in 1,2) { gh pr merge $n --merge; if ($LASTEXITCODE -ne 0) { break } }`,
  never a bash `for` loop or `||`.
- Durable project notes live in his Obsidian vault, root
  `F:\Obsidian Vaults\Claude Mem` (this project: `Personal AI Agent\`).
