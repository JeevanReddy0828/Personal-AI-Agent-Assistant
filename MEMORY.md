# MEMORY.md — decision log

Permanent architectural facts and decisions. Append when a choice is made that future
sessions must respect. See `CLAUDE.md` for the operating principles and the core, and
`docs/design/` for the full architecture.

## Locked stack / constraints
- Python 3.11+, **zero required runtime dependencies** (`dependencies = []`). New heavy
  capability → optional extra + graceful fallback (clear `ToolResult.failure` + install hint).
- Tools return `ToolResult` (`tools/base.py`). Network/IO behind an **injectable backend**
  so the success path is unit-tested offline.
- Risky actions (send mail, write/move files, downloads, launch apps, shell, browser state)
  go through `safety.ApprovalGate` with the right `RiskLevel`.
- LLM access uses the project's own OpenAI-compatible transport (`planner/openai_compatible.py`),
  **never** the `openai` SDK. Chat escalates fast→smart→ultra→OpenRouter with graceful fallback.
- Persistence is JSON files under `data_dir` (no DB). Web app is one stdlib-served page,
  binds loopback, with per-process browser mutation tokens and origin checks.
- `AgentContext` is a frozen dataclass wired in one place, `app.build_context`; the test
  builder starts from it, so a new field is added there and nowhere else.

## Decisions
- 2026-12-25: **JARVIS does not read the vault's `Claude History` folder** (Jeevan's choice). It holds exported
  Claude chats and sessions: personal, and big enough to bury the curated notes. `ObsidianVault._notes` drops it
  for search, reading, listing and links; the audit still counts its names so links into it are not called broken.
- 2026-12-25: **It learns from what the user corrects, never from its own opinion of its answers** (Jeevan: "start
  on learning from its own answers"). A model asked twice disagrees with itself too often to be the judge
  (`docs/evals/tier_outcome_labels.md`). A typed correction is kept without a card, like `remember`. There is no
  thumbs up or down: a rating that changes no answer is not kept. A change to the matching or the wording
  sent is measured again with `docs/evals/corrections_eval.py`.
- 2026-12-25: **The page and the backend become two projects in this one repository, not two
  repositories** (Jeevan's choice), with one release and one server address. `contract/api.json` is what
  they share, held to both sides by `test_api_contract.py`. The page's source is in `ui/src/`; its
  built copy is committed in `webui_assets/`, so nothing needs a build step to run. Moving the package to
  `backend/` is planned, not started, and needs its own yes from him.
- 2026-12-25: **JARVIS may write a fix for its own code, and only that** (Jeevan: "start on letting it patch
  its own code"). `repair fix <n>` proves it in a sealed Docker container, `repair apply <n>` puts it on a
  branch; he reads it, merges it and restarts. No container means no patch, never a run on the laptop. It may
  not touch `self_patch.PROTECTED`; add a file there when it starts to guard something. Agents, jobs and
  personal accounts cannot start it.
- 2026-12-25: **JARVIS repairs at the moment something fails, never on a timer** (Jeevan: "not every 15
  minutes. Whenever there's any action it wants to do ... diagnose and then repair it and then give me
  an update"). `repair.py`: one repair a turn, chosen by a flag the failing tool sets, never by its
  words; a refusal, Stop, a job's step and anything half done are left alone. A bug in its own code, or
  an action it has no tool for, is **written up**, and nothing is patched unless he asks (above). It
  never merges, pushes or swaps its own code. Learning from its
  answers is still his to choose.
- 2026-12-04: **The backup tier may be a pool of free providers** (Jeevan: "99.99% i want free
  models"). `LAPTOP_AGENT_BACKUP_POOL` lists them in order (OpenRouter, Groq, Cloudflare, or any
  OpenAI-compatible name); each call goes to the first member that is healthy with requests left
  today, failing over within the call. Every member is the backup tier, so untrusted. Unset keeps
  the single OpenRouter backup. Pools inside fast/smart/ultra (Phase 2) wait on Jeevan's decision
  on whether a non-NVIDIA member is trusted there. Gemini's free tier is left out: it trains on
  what it is sent, and Jev sends mail and files.
- 2026-11-20: **Agents may not run wild** (Jeevan's instruction: never hammer a site, never loop off
  each other). Plain rules beyond the breaker: per run 30 web requests (research costs 6), 5 to one
  site, 10 minutes, 30 model calls, 1 message, 3 approval cards; scheduled runs only read and
  compute; 30 runs and 150 steps a day across all runs; one run at a time; scheduled agents at most
  hourly and 5 in all; `agents off` turns everything off until `agents on`. Table in
  `docs/design/multi-agent.md` ("No running wild"). Not an AI judge: a model reading injected text
  can be talked round.
- 2026-11-20: **Multi-agent mode is `agent team <goal>`, and delegation is one supervised step**
  (Jeevan chose this over a fixed plan fanned out by the orchestrator, and over LangGraph: 39
  packages against the zero-dependency rule). The planner leads on the strongest tier configured;
  `delegate <fast|smart> <sub-task>` runs a child agent strictly below the agent's *assigned* tier
  (not the tier that happened to answer), whose answer is the step's observation. Every agent of
  the run shares one `supervisor.RunTree`: taint, refusals and the stop, so delegation launders
  nothing, and any stop anywhere ends the whole tree. The trip breaker is plain rules over the
  tree: 15 steps a minute (below the total, so a burst stops sooner), 20 steps in all, depth 2, 4 agents started; a trip names its rule
  (`breaker:rate|steps|depth|agents`). Hand-offs are `agent_message` audit events; verdicts carry
  `run`, `parent`, `depth`. A child sees its sub-task and the planner's goal, not the conversation.
  Children run one at a time; parallel children and a page view of the tree are not built.
- 2026-11-19: **The chat tier choice is a fixed pipeline in plain Python shaped like LangGraph**
  (`decisions.py`: each step maps state to updates, an edge table names the next step), with
  Laya reached over loopback HTTP under a 250 ms deadline and a 60 s cooldown. Not LangGraph or
  LangChain: 39 packages, and two pipelines to keep in step under the zero-dependency rule. Not
  UTCP or MCP: neither chooses a tier at run time, and an MCP call asks approval each time.
  LangGraph is reconsidered only for agent mode. `LAYA_URL` unset keeps today's heuristic.
- 2026-11-14: **A backup is an allow-list of what to keep, never the data folder minus a
  deny-list** (Claude; new module `backup.py`). Credentials - accounts, sessions, mail tokens,
  the Jobright session - never enter an archive, and `verify_snapshot` refuses a hand-written
  one that contains them, because backups get stored off the machine and must never be a
  password store. Every file is hashed from the bytes actually written, so a same-size change
  is caught. Restore writes only into an absent or empty folder, staged and renamed into place,
  with no overwrite flag: the one time it is used is the one time the path is wrong. Chats are
  not in an archive (the page keeps them in browser storage) and neither are logs, locks or
  downloads. Reached two ways: `backup` in the app (routed by `_dispatch_utilities`,
  developer-only in `access.py`, asked at HIGH before anything is written) and the
  `laptop-agent-backup` script for create/verify/restore.
- 2026-11-11: **Every step of an agent run passes through `supervisor.Supervisor` before it is
  dispatched** (Jeevan asked for surveillance over agent actions). Plain rules, never a model: a run
  that has read outside text (web, files, mail, notes, MCP) is asked before a step that runs with
  no card today and reaches a chosen address, the desktop or what is remembered (`GUARDED`); the
  shell, `code run`/`code fix` and `file delete` are never a step (`DIRECT`, also left out of the
  prompt); the same step a third time or two refusals end the run; every verdict is in the audit
  log. Tool risk levels are unchanged: the supervisor asks through the gate at HIGH itself. A
  command added to `_AGENT_COMMANDS` must be placed in a group (`tests/test_supervisor.py`). Not
  built: the scope rule (a step the goal never named), and an advisory model judge, which may
  only ever raise a verdict. Typed commands and the instant router are not supervised.
- 2026-11-12: **Models have trust tiers** (a friend's review: "who is the governance?"). A step or
  a routed command chosen by a tier in `LAPTOP_AGENT_UNTRUSTED_MODELS` (fast, smart, ultra,
  fallback; unset means the backup alone, empty means none) may read and compute, never act:
  the supervisor refuses anything outside its `safe` and `reads` groups, and a command the
  router's model picks is recorded in the audit log and, from an untrusted tier, answered
  instead of run. A tier nobody named is not trusted. The agent's `decide` names the tier
  that wrote each reply (`decide.tier`); the router's model is always the fast tier.
- 2026-10-16: **The daily briefing's format is one remembered fact, `briefing format`, re-read on every
  run** - what the user said is the record, so it shows in "what do you remember about me",
  "forget my briefing" restores the default, and a section added later reads an old format the
  same way. The briefing is still **developer-only**, as the status briefing it replaced was;
  letting a personal account have it (without mail or the laptop line) is Jeevan's call, not
  made yet. Its network sections run in parallel threads, each in a copy of the turn's context.
- 2026-10-17: **Plugins are the owner's own code, opt-in and always asked.** `LAPTOP_AGENT_PLUGINS=1`
  turns on `<data dir>/plugins/*.py` (COMMAND, DESCRIPTION, RISK, `run`); loading the folder asks
  once (HIGH) because it runs the files, every run asks at HIGH or CRITICAL whatever RISK says, the
  agent loop never calls one, and they are developer-only. Files load as the package
  `jarvis_plugins`, so helpers are imported relatively (`from . import _helper`).
- 2026-10-09: **Nothing an agent runs while working may reach Jeevan's desktop (his
  instruction: "make sure it never happens again").** Probe and review scripts by both agents
  imported the test harness outside `run_tests.py` and opened Despacito in his browser and
  pressed his volume keys, repeatedly. Importing the harness now makes `os.startfile`,
  `webbrowser.open` and `keybd_event` inert (`tests/desktop_guard.py`, held by
  `test_desktop_guard.py`), the fake video id is not a song, and `AGENTS.md` carries the rule
  for both agents: no `handle()` outside the runner or harness, no orchestrator built from
  `app.build_context` for a probe, no play/volume/open phrases to a live instance unless asked.
- 2026-10-07: **A personal account may not use the webcam, even behind an approval card
  (Jeevan's decision).** It stays refused before any card, as `access.py` already does: an
  approval click proves the person asking agreed, not the person in front of the camera, and
  from a phone a personal session would film whoever is at the laptop. Developer accounts keep
  capturing without a card (his 2026-10-06 call). Do not add `everyday=True` for it.
- 2026-10-07: **A browser tab speaks Magpie too (Jeevan's decision, built in #232), and long
  spoken replies are split by the server (#235, Codex).** Whether a very long tool reply
  should be capped when spoken (it is read in full; Space stops it) is undecided - Jeevan
  asked for it to be kept as a to-do, not changed.
- 2026-10-06: **NVIDIA's speech skills: a hosted voice, translation, and the agent skill
  (Jeevan chose all three from build.nvidia.com/skills, Claude built them).** The app
  window speaks with hosted Magpie by default (`LAPTOP_AGENT_TTS=auto`), the offline voice
  behind it; `offline` keeps replies on the laptop. Translation is a tool over
  `riva-translate-1.6b`, MEDIUM like other network reads and everyday for a personal
  account. The service cannot detect a source language, so the tool names it - the
  request, then the script, then English - and asks the fast tier only for Latin-script
  text bound for English; it asks the user rather than guess. NVIDIA's `nemotron-speech`
  skill is vendored unchanged in `.agents/skills/` for both agents.
- 2026-10-06: **CLAUDE.md is the core; the detail is in `docs/design/` (Jeevan's decision,
  done by Claude).** CLAUDE.md was 127 KB and re-read whole by every session. It now keeps the
  operating principles, what the app is, the request-flow diagrams, what works today (only
  features tested on the real app: the webcam, Google sign-in, the Jobright pull and
  recordings are left out until verified), the seven rules, running and testing, and a map.
  Every other paragraph moved unchanged to a topic file in `docs/design/`, checked paragraph
  by paragraph. `AGENTS.md`'s map points there, and `test_agents_md` keeps it honest.
- 2026-10-02: **Docs: one place per kind of knowledge (Claude, at Jeevan's request).**
  Something broken → `ERRORS.md`'s symptom index first (one line per lesson: symptom → cause
  → guard), detail in its dated sessions; a decision → here; how a subsystem works →
  CLAUDE.md; agent hand-offs → `CHANGES_MADE.md` on `claude/pair-log`. After any fix, add
  the index line. CLAUDE.md is re-read whole by every new session and worktree (108 KB), so
  slimming it to an index with topic files is proposed, after the open PRs that edit it merge.
- 2026-10-01: **Retrieval reads documents as lines (#165, #169; Claude).** `terms.sentences`
  is the one sentence splitter: file summaries skip tables and code, knowledge answers keep
  headings, table rows (`cell: cell`) and code lines but never a mermaid source. Two-letter
  function words weigh `FUNCTION_WEIGHT` 0.2 in passage scoring only (swept; 0 broke
  follow-up document choice); document search is unchanged.
- 2026-10-01: **Routing (#166-#168; Claude).** A router command equal to the input that no
  dispatcher ran is answered as conversation. News requests are whole-sentence grammar, and
  news the user shares is not a freshness search. Scheduled-jobs phrasings route instantly
  to `schedule list`, which names each job.
- 2026-10-01: **The chat prompt states rules without quoting the replies it forbids (#164)**:
  quoted, the model copied them (17/25 → 1/25).
- 2026-10-01: **Reminder cards: at most three show (one at ≤700px) plus a "+N more" card
  (reminder-stack PR).** The tray sits under approval cards (69 < 70) and under the header
  while the settings popover is open.
- 2026-09-28: **AUTH-01 phase 1 (accounts, sessions, sign-in; Claude).** Accounts switch
  sign-in on (none = unchanged; any = every request, loopback included); first account is
  loopback-only and `dev`; stdlib scrypt N=2^17; server-side sessions persisted as token
  hashes (7-day idle, 30-day absolute); roles `dev`/`personal`, re-read every request.
  Proposed and debated in CHANGES_MADE.md; Google sign-in and Gmail are phase 2.
- 2026-09-28: **AUTH-01 phase 3 (what a `personal` account may do; Claude).** It is the
  assistant, not the machine: refused at four points, each for a path the others miss — the
  gate (HIGH/CRITICAL, before anyone is asked), the orchestrator (on the command about to be
  dispatched), the approval broker (its own cards only) and the web server (an allow-list of
  routes). After Codex's review, commands are default-deny where they are claimed: only forms
  marked everyday are dispatched for it, so an unclassified command is refused at runtime.
  Both command lists mirror the dispatchers exactly, held there by an AST test.
- 2026-09-28: **Both accounts are the owner's** (Jeevan's answer). A `personal` account is
  the owner in a safer everyday mode, not another person, so per-account data isolation is
  dropped: reminders, lists, facts, pictures and documents stay one store and the chat
  prompt carries the owner's facts. What it is refused limits scope, not privacy. Mail
  stays per account all the same (phase 2b): each account's own Gmail consent, never the
  owner's IMAP/SMTP app password as a fallback, since that reaches the whole mailbox and
  the OAuth grant only reads and sends.
- 2026-06: Adopted **Agent Operating Principles** (CLAUDE.md preamble) as the governing
  doc. Codebase already conformed, so adopted going forward — no refactor.
- 2026-06: **Job-search dashboard** initiative. Web UI became multi-page (header nav +
  hash router: Chat/Overview/Jobs). New `jobs.py` (JobTracker pipeline + `/api/jobs`) and
  `copilot.py` (ATS + grounded tailoring + `/api/copilot`). PRs #30–#32.
- 2026-06: Integrated the Agentic-AI-JOB-CoPilot by **porting its stdlib logic** (ATS
  scoring, keyword/grounding) onto our LLM provider — not bolting on its FastAPI/Next/openai
  stack — to preserve the locked stack. (`copilot.py`)

## Everyday requests (2026-09-26) — branch `claude/compassionate-cerf-etqyta`

- **A value with one right answer is computed, never asked of a model**: arithmetic
  (`calculator`), unit conversion (`tools/units.py`), date counting and holidays
  (`tools/dates.py`), time zones (`clock`), coin/dice/numbers (`tools/chance.py`, `secrets`),
  reminder times (`timeparse`). A model only gets what it can actually answer.
- **Honest about what is not connected.** There is no calendar: "what's on my calendar"
  says so and shows reminders; "add X to my calendar" sets a reminder and says that.
  Currency goes to the live-search answer, **not** a dedicated FX API - none was reachable
  to verify from the dev sandbox. The upgrade path is a tool with an injectable backend,
  once someone has seen an API's real response.
- **Reminders are delivered, not just stored**: the page polls `/api/reminders` (it says
  when to look again via `next_in`) and raises a card, a chime, a notification and, in
  voice mode, speech; the CLI runs a watcher thread. Timers and alarms are reminders.
- **`reminder stop` ≠ `reminder delete`.** Stop touches only what is going off or a running
  timer, never a schedule; delete removes, prefers the ringing one, and removing more than
  one asks first (HIGH). Keep that split for any new "turn off"-like verb.
- **The scheduler has `days`** (0=Monday) on the daily kind: weekdays, weekends, named days.
  Persisted only when non-empty, so older jobs read as every day. Repeating reminders and
  alarms use it; the same request twice is one job.
- **Two requests in one sentence split only where every part starts like a request
  (`_REQUEST_START`) and routes through the heuristic alone.** Free-text commands
  (`_WHOLE_ARGUMENT`) never split. Parts run through `_handle(..., _whole=False)`.
- **Follow-up answers are keyed to our own question strings** ("How long should the timer
  run?", "What should I remind you about", "You haven't told me your …", "Which one? …").
  Rewording one of those questions means updating `_follow_up`. History arrives as
  `{"role", "text"}` from the page and the CLI; read it with `normalize_history`.

## CI and packaging (2026-09-17)

- **CI must be green, and `cancelled` is not passing.** The matrix (ubuntu/windows x
  3.11/3.13 + browser) runs fail-fast, so one red job cancels the rest and hides their
  failures. `main` was red from #84 (Windows only) and from #87 on both platforms, through
  #110 - two stacked bugs, an audit-rotation `tail` and a Windows-only `%-I` strftime
  crash. Green again at #111. Read every job's conclusion before concluding why CI is red.
- **`tzdata` is bundled in packaged builds** (`--collect-all tzdata`, both `packaging/*.ps1`)
  and installed in the CI unit job, because Windows ships no time zone database. This does
  **not** change the locked stack: `dependencies = []` still holds and a test asserts it.
  Bundling is the installer's business; the app still degrades gracefully without it.
- **A response is not delivered until the request body has been read.** See CLAUDE.md
  (`_drain_request_body`). Any new rejecting path must go through `_send`/`_json`, never
  write a status line directly, or it reintroduces the connection reset.

## Review stabilization (2026-09-08)

- User authorized the report's remediation queue. See docs/REVIEW_REPORT.md for the baseline
  and acceptance evidence. Preserve zero required runtime dependencies.
- JSON persistence uses atomic replacement, previous-version backups and cross-process
  file locks. Cached stores reload inside their mutation lock.
- Cancellation is cooperative across request context, planner streams, approval gates
  and autonomous steps. Ordinary exception fallback must not swallow OperationCancelled.
- Exported resume prose consists of source excerpts. Do not restore lexical overlap as
  a factual verification claim. Profile links are sanitized, exports version-checked,
  and a PDF is published only after single-page verification.
- Native webview uses the configured stable port and a persistent profile. Keep the
  mobile composer and chat drawer functional and honor reduced-motion preferences.
- Jobright scraping and the lead stage are already implemented; the old proposal to
  add them was stale. Historical rejected records cannot reconstruct missing stage history.
- Run tests through tests/run_tests.py to isolate personal configuration/data. Browser
  checks are opt-in with JARVIS_BROWSER_TESTS=1 and use mocked external integrations.

## Session context (2026-09-10) — branch `claude/session-context`

- The model never sees raw history any more: every prompt goes through
  `context.build_context(history, query, budget)`. Design follows the documented chat-memory
  hierarchy (recent verbatim → older summarized → rest retrieved): the summary buffer pattern
  (LangChain/Mem0), Anthropic's contextual retrieval (chunks indexed with situating context,
  BM25) and conversational query rewriting (resolve "this" before retrieval/research).
  Small sessions go in verbatim (Anthropic: under ~200k tokens just include everything).
  The rolling summary is an injected callable (`register_summarizer`, the orchestrator uses
  the fast tier) and always runs in the background — a request never waits for it.
  Budgets live in `context.py` (`ROUTE_BUDGET` 2.4k chars, `CHAT_BUDGET` 9k, `AGENT_BUDGET` 6k,
  `ADVISOR_BUDGET` 5k). Raise them there, not per call site.
- A router decision of `action=chat` with no `response` is legitimate (a follow-up deferred to
  the answerer): `PlanDecision.is_chat` means `action == "chat"`, and `_route`'s heuristic
  short-circuit checks `fast.response` explicitly. The fast tier answers a text-less chat turn.
- Provider `answer`/`stream_answer` take `context_query=` for synthesized prompts (grounded
  news) so the session context is ranked on the user's words; `_call_with_query` falls back
  positionally for providers/test doubles without it. `refers_back` ignores messages over 60
  words and short messages that start with a command verb; the advisor skips web research when
  the problem refers back. `build_context` is memoized (16 entries) across the tier ladder.
- Every entry point passes the session: `/api/stream`, `/api/agent` and `/api/command` accept
  `history`; the web client sends up to 80 turns (server cap 100); the CLI keeps its own list.
  Adding a new model-facing path means threading `history` through it.

## Live-testing pass (2026-09-09) — branch `codex/review-stabilization-final`

- **NVIDIA models get retired.** IDs return HTTP 410 (Gone) at end-of-life and 404 ("not for
  this account") when unprovisioned. The current key has the **nemotron-3 generation**
  (`super-120b`, `nano-omni-30b`, `lightning-30b`), `llama-3.2-11b-vision`, and
  `deepseek-v4-pro`. `deepseek-v4-pro` returns empty under the app's ultra **reasoning** params,
  so the ultra tier must be a nemotron. All chat tiers are `nemotron-3-super-120b` for now (the
  only reliably fast + reasoning-capable model on the key); ultra just runs it with reasoning on.
  Model IDs live in `.env` (per-user); `.env` changes need a server restart (config reads at import).
- The per-session **API token** rotates on restart; a stale tab self-heals by reloading once on a
  same-origin 403. Keep the token per-process (security) rather than persisting it.
- **Image attachments** route to the vision model (`describe image`, vision-first with OCR
  fallback), not the OCR-only file processor.
- **Complexity routing:** logic/puzzle/multi-step cues escalate to the reasoning (ultra) tier.
  Reply budgets: advisor 4000 tokens, streaming chat 2048 (900 truncated long answers).
- **Voice barge-in** keeps a recognizer alive while speaking (echo-filtered); the manual
  Interrupt button / Space bar are the reliable fallback. Works best with headphones.
- Known model limits (not code bugs): can't reliably honor hard lexical constraints (e.g. "no
  letter e"); the decision-advisor injects assumptions on non-decision "compare X and Y" prompts.

## UI redesign (2026-09-09) — branch `claude/ui-redesign`

- Direction: a **calm, premium dark workspace** (not a sci-fi HUD). Kept: navy/black base, one
  cyan accent, the J.A.R.V.I.S identity, the animated particle orb as the sole glowing focal point.
  Dropped: scan sweep, HUD grid, corner brackets, liquid-glass/metallic buttons, amber/orange
  action colours, all-caps letter-spaced labels, tiny monospaced UI text.
- Layout: slim left rail (New chat + recent chats + status row) · presence panel (orb, soft
  divider, `body[data-core]` drives its ambient glow) · wide quiet chat column · **System status
  drawer** (`#sysDrawer`) for models/usage/vault + tool panels. Voice mode is a pill inside the
  composer; the send button is cyan. Mobile (≤520px) composer is two rows.
- Typography: sans-serif everywhere (Segoe UI Variable → system stack — the CSP is
  `font-src 'self'` and the app is offline-first, so no web fonts); monospace only for model
  names, timings and diagnostics. Green is reserved for healthy/positive status (health dots, high ATS scores).
- The palette lives only in the `:root` tokens; the JS reads `--accent`/`--violet`/`--violet-2`/
  `--voice` via `getComputedStyle` for the orb, and inline styles use the token names directly.
- `PAGE` is read at import: after editing CSS/JS restart the server, and do a real reload —
  a hash-only navigation (`#/chat`) does not refetch the page.

## 2026-09-28 — REC-01 voice notes

On `codex/record-voice`, based directly on main `ff163fa`: browser recording defaults to
20 seconds and refuses durations above 120. Capture and save are local; transcription is
an explicit action because auto/Riva can be hosted. Playback/download survive a speech
backend failure. Recorded assistant messages retain artifact metadata and transcripts
when their chat is reopened; in-flight work never changes ownership to the selected chat.

The server persists recordings beneath its supplied configuration, validates PCM bytes
and duration, and serves them privately. The app's orchestrator now receives config.data_dir
explicitly so its artifact location also follows the supplied configuration. Existing
VOICE-02/STOP-01 changes are separate branches and are not included here. AUTH ownership,
health/setup UI and reminders were left for Claude. Physical microphone/native-window
verification remains Jeevan's task; fake Chromium media proves the browser flow only.

## 2026-09-28 — VOICE-03 bounded hosted speech

Branch `codex/riva-deadline` starts directly from main `ff163fa`. Default Riva budget:
`min(120, max(10, 5 + WAV_seconds/2))`; optional finite override up to 600 seconds. The
SDK exposes an asynchronous future but its blocking helper has no timeout argument.
Use bounded future waits and cancel the actual RPC, close the channel, and propagate
Stop without local fallback. Explicit Riva reports a timeout; auto chooses its existing
local engine. This bounds only hosted waiting, not local ASR or complete file processing.
No live credentials or provider calls were used in verification. VOICE-02 remains a
separate reviewed fallback fix. REC-01 and AUTH-01 are not stacked into this branch.


## ANALYTICS-01 forecasting core — 2026-10-01

Owner Codex, reviewer Claude: codex/analytics-forecast starts at main ec6a079. The core
accepts finite, ordered, equally spaced numbers, never loads app data, and uses only stdlib.
Model selection and interval calibration are separate chronological blocks, with season
and settings frozen before either. Compare with the better naive baseline; ties retain
it. Zero/unstable MASE scale gives null and consistent MAE comparison, never infinity.
The API and tool integration decisions are in docs/forecasting.md. Date frequency alone
must not force a seasonal period. Per-horizon empirical coverage is not a guarantee.


### ANALYTICS-01 review follow-up — 2026-10-01

The two appended Forecast fields holdout_mae / holdout_baseline_mae default to None
and compare frozen choices on the later calibration origins. They cannot reselect a
model. Because that block also calibrates the bands, these are not independent interval
coverage scores. Under eight selection origins, require more than 10% improvement;
this conservative heuristic is not a statistical-confidence claim.


## 2026-09-28 — Google identity, phase 2a

- AUTH-01 2a is based on Claude's repaired auth-admin 1327dea. Identity uses Google `sub`,
  not email; there is no self-registration or role upgrade. Link/unlink require the
  account's current password in that request, rate limited; Google-only identity changes
  first need the local owner CLI to set a password.
- Browser and native sign-in both complete in the initiating window. An external callback
  gets no app session, even when its browser has different cookies. Account/session
  changes while consent is pending invalidate linking. Unlink before replacement; both
  link and unlink revoke other sessions and rotate the current session.
- Google Desktop clients use a canonical 127.0.0.1 loopback callback derived from app port;
  legacy GOOGLE_REDIRECT_URI is not reused. Mail consent/tokens/permissions remain phase 2b.
- Google errors displayed by the app are fixed safe messages. Codes and token replies must
  never enter failure logs, chats, account JSON or browser storage. Account email is an
  optional verified display label, never the lookup key.


## 2026-10-01 — GPU-01, non-elevated telemetry

- Owner Codex, reviewer Claude; codex/gpu-counters starts at main ec6a079. Scope is
  metrics.py, test_metrics.py and existing docs; health/setup/UI ownership is unchanged.
- NVIDIA stays first. The Windows fallback runs both Get-Counter paths in one hidden,
  six-second-bounded PowerShell call, using an injectable runner and captured samples.
  Sum processes on each physical 3D engine, then use the busiest engine per adapter LUID
  (clamped to 100%). Sum adapter-level dedicated usage, not per-process memory.
- Names/capacity use stdlib ctypes and DXGI EnumAdapters1/GetDesc1 with exact LUID matching.
  Release every COM interface. Do not zip WMI names against counter order. Unknown stays
  None; a real zero stays zero. No new dependency and no elevation request.
- Normal Windows metrics requests return immediately with the prior snapshot; only a
  daemon worker collects. First read is unknown, force=True remains synchronous for
  diagnostics, and other platforms retain the synchronous cache. TTL starts at completion.
- Design references: [DXGI enumeration](https://learn.microsoft.com/en-us/windows/win32/api/dxgi/nf-dxgi-idxgifactory1-enumadapters1),
  [adapter LUID/description](https://learn.microsoft.com/en-us/windows/win32/api/dxgi/ns-dxgi-dxgi_adapter_desc1),
  [independent GPU engines](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/).
  Our fallback deliberately covers only the requested 3D counters, not all Task Manager engines.


### GPU-01 review follow-up (2026-10-01)

Claude found one-shot callers inheriting the async cache: system status/briefing now
force a fresh sample. Only HTTP polling uses stale-while-refresh. Optional util_kind=3D
labels counter data; unknown usage remains unknown through prose and UI formatting.

## ANALYTICS-04 update — 2026-10-01

ANALYTICS-04: codex/analytics-drivers starts at main 766b645; Codex implements and Claude reviews. drivers() fits only the prefix, and anomalies() is a whole-sample diagnostic. Immutable JSON-safe results and consumer rules are documented in docs/analytics.md. Runtime has no extra dependency or IO.
