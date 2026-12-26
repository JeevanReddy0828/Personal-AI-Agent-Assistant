# J.A.R.V.I.S — Local-First Personal Agent

[![Tests](https://github.com/JeevanReddy0828/Personal-AI-Agent-Assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/JeevanReddy0828/Personal-AI-Agent-Assistant/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Runtime dependencies: 0](https://img.shields.io/badge/runtime%20dependencies-0-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

A **local-first, voice-capable** personal laptop assistant (package `laptop_agent`).
It chats, runs safe laptop tools, reads files, images and screens, researches the web,
handles email, keeps an Obsidian-backed memory, and runs an autonomous task layer — all
behind an **approval gate**, with a tiered LLM "brain" that streams replies.

`Python 3.11+` · **zero required dependencies** (heavy features are optional extras) ·
works offline with a heuristic router, smarter with an LLM key · MIT licensed.

> Not an unrestricted autopilot. Anything that can leak data, send messages, run
> commands, move files, or download goes through an explicit approval gate — in the
> web app it puts an approval card in front of you and waits. No answer means no.

![J.A.R.V.I.S — the chat workspace with the orb](docs/screenshots/chat-home.jpg)

---

## Design decisions

- **Zero required dependencies.** `dependencies = []` on purpose: the assistant runs on a bare Python install, so
  a machine without GPU libraries or API keys still starts. Heavy features (browser, OCR, voice, vision) are
  optional extras; without one, the tool fails with the install command instead of crashing. This is why the
  project does not use FastAPI, LangChain or LangGraph: the web server, router and agent loop are written on
  the standard library.
- **Instant routing first, the model second.** Everyday requests are matched whole-sentence by a heuristic
  router in about 2 ms; only what it cannot place goes to an LLM router. A false match must fall back to the
  router, never act.
- **Risky actions ask first.** Every tool declares a risk level, and anything that changes files, runs a
  command, downloads or leaves the laptop raises an approval card. No answer means no.

**How it is built.** The owner, Jeevan, sets the direction and merges. Claude Code and Codex work as pair
developers on separate branches, under the rules in [AGENTS.md](AGENTS.md), with design notes in
[docs/design/](docs/design/) and a failure log in [ERRORS.md](ERRORS.md).

---

## Contents

[Screenshots](#screenshots) · [Proof](#proof-measured-not-claimed) · [Highlights](#highlights) · [Design decisions](#design-decisions) · [Architecture](#architecture) ·
[How a request flows](#how-a-request-flows) · [Models](#models) · [Quick start](#quick-start) ·
[Capabilities & commands](#capabilities--commands) · [Voice](#voice) ·
[Accounts & sign-in](#accounts--sign-in) · [Security & approvals](#security--approvals) ·
[Configuration](#configuration) · [Optional extras](#optional-extras) · [Web API](#web-api) ·
[Project layout](#project-layout) · [Testing & CI](#testing--ci) ·
[Packaging](#packaging-jarvisexe) · [Reliability notes](#reliability-notes)

---

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/chat-tools.jpg" alt="Instant local answers in the chat"><br>
<sub><b>Instant, local answers.</b> Exact fractions, unit conversions, dates and coin flips are computed on the laptop, not guessed by a model (<code>local · 0.0s</code>).</sub></td>
<td width="50%"><img src="docs/screenshots/diagram.jpg" alt="An ER diagram drawn inside a reply"><br>
<sub><b>Diagrams are drawn, not described.</b> A Mermaid ER diagram from the chat model, rendered inline, with the model and time to first token underneath.</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/system-status.jpg" alt="System status drawer with the Setup list"><br>
<sub><b>System status → Setup.</b> Every capability as ready / off / missing / busy / broken, with the exact setting or install command that fixes it.</sub></td>
<td width="50%"><img src="docs/screenshots/orb-focus.jpg" alt="Orb focus mode"><br>
<sub><b>Orb focus.</b> The chat steps aside and the orb fills the window, with its own voice toggle. Esc comes back.</sub></td>
</tr>
<tr>
<td width="50%" align="center"><img src="docs/screenshots/mobile.jpg" alt="The app on a phone" width="300"><br>
<sub><b>On a phone</b> (LAN mode, behind a passcode or an account).</sub></td>
<td width="50%" align="center"><img src="docs/screenshots/sign-in.png" alt="The sign-in page" width="340"><br>
<sub><b>Optional accounts.</b> Password or Google sign-in; the app and its API token are never sent to anyone signed out.</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/approval-card.jpg" alt="A high-risk approval card for a download"><br>
<sub><b>Risky actions ask first.</b> A download raises a HIGH RISK card with where the file would go. Nothing happens until you press Approve; Deny or no answer means no.</sub></td>
<td width="50%"><img src="docs/screenshots/agents-off.jpg" alt="Agents switched off and an agent run refused"><br>
<sub><b>One switch stops every agent.</b> <code>agents off</code> refuses every agent run, team and scheduled agent, and survives a restart. A run already going stops at its next step.</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/progress-line.jpg" alt="A live progress line while a document is written"><br>
<sub><b>Slow tools say what they are doing.</b> A document, slide deck, picture, or image or video description shows a live line ("Writing the document… 7s") instead of a silent spinner. Stop really stops: nothing is saved afterwards.</sub></td>
<td width="50%"><img src="docs/screenshots/document-ready.jpg" alt="The finished PDF in the reply"><br>
<sub><b>Real output.</b> The same request about 11 s later: a one-page PDF, linked in the reply with its text shown underneath.</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/self-check.jpg" alt="The routing self-check passing"><br>
<sub><b>A self-check that can fail.</b> <code>self check</code> runs 294 phrasings through the real router: each must reach its tool, and none may grab ordinary prose.</sub></td>
<td width="50%"><img src="docs/screenshots/latency.jpg" alt="The latency report"><br>
<sub><b>Measured, in the app.</b> <code>latency</code> reports medians from the turns it traced. Here: commands in 6 ms, and no turn paid an extra model call just to be classified.</sub></td>
</tr>
</table>

All screenshots come from a throwaway instance with its own port and data folder, holding sample data only.

---

## Proof: measured, not claimed

| Claim | Evidence |
|---|---|
| It is tested | **2,900 unit tests** on Windows and Linux × Python 3.11 and 3.13, plus **167 Chromium tests** of the real page, on every pull request ([CI](https://github.com/JeevanReddy0828/Personal-AI-Agent-Assistant/actions/workflows/ci.yml); counts from the 2026-12-07 run on `main`). |
| Everyday requests do not wait on a model | 92% of 300 recorded turns were routed without one; the `latency` screenshot above shows commands at a 6 ms median. |
| Routing keeps its word | `self check`: 294 phrasings, every one reaching its tool, none taking over ordinary chat. It runs in the app, against the real router. |
| A slow model does not hold you up | A tier that has not started answering in **12 s** is left for the next one and skipped for a minute. Live on 2026-11-11, the fast and smart tiers took 23–30 s to start. |
| Agents cannot run wild | Every agent step goes through a rule-based supervisor. No model judges another model. Each limit below has its own test in `tests/test_agent_limits.py`. |
| Risky actions ask first | Every tool has a risk level. Changes, downloads, commands and anything leaving the laptop raise an approval card. A timeout denies. |

**Agent limits** (details in [docs/design/multi-agent.md](docs/design/multi-agent.md)):

| Limit | Value |
|---|---|
| Web requests per run | 30 (a research or `solve` step counts as 6) |
| Steps to one site per run | 5 |
| Time per run | 10 minutes |
| Model calls per run | 30 |
| Messages sent per run | 1 |
| Approval cards per run | 3 |
| Runs and steps per day | 30 runs, 150 steps (fails closed if its record cannot be read) |
| At once | one run; a second is refused |
| Scheduled agents | at most 5, at most hourly, and they only read and compute |
| Helpers in a team | only look things up and work things out; up to 4 helpers, 2 levels deep, 20 steps |
| Kill switch | `agents off` / `agents on` |

---

## Highlights

- ⚡ **Most turns never wait on a model to decide what to do.** Over 300 recorded turns, 92% were routed without one (77% at 0 ms, 15% by the instant router at ~2 ms); only 8% needed the LLM router. Arithmetic, conversions, dates, time zones, timers, lists, reminders and random draws are computed locally.
- 🧠 **Tiered LLM brain** — NVIDIA Nemotron fast → smart → ultra, then an optional OpenRouter backup. It tells a *busy* model (retry in 60 s) from a *broken* one (wrong key, retired model id: skipped, remembered across restarts, and named in Setup). A tier that has not started its answer in 12 s counts as busy, so chat moves on instead of waiting.
- 🧯 **Agents that cannot run wild** — every agent step passes a rule-based supervisor. The rules cover each run's web, site, time, model-call, message and approval-card budgets, a daily cap, one run at a time, helpers that may only read and compute, and the `agents off` switch. No model judges another.
- 🛡️ **Approval gate** — every risky action is risk-classified and confirmed in whichever interface you are using; read-only/local work runs freely. A timeout denies.
- 👥 **Optional accounts** — `dev` and `personal` roles, scrypt passwords, server-side sessions bound to the credentials they were granted under, and Google sign-in.
- 🎙️ **Voice** — hands-free conversation that starts speaking the first sentence while the rest streams, barge-in that tells your voice from its own, hosted Parakeet speech-to-text (~1 s) with offline fallback, and voice notes.
- 🎨 **Real output, not just text** — pictures (FLUX), PDF / Word / PowerPoint / Markdown documents, slide decks, Mermaid diagrams, bar, line and pie charts drawn in the reply, and credited photos from Wikimedia Commons.
- 🗂️ **Obsidian memory** — durable, human-readable notes with link-aware retrieval (`ask vault`) and a health `audit`; a local knowledge index fusing TF-IDF with embeddings.
- 🤖 **Autonomy** — `solve` (researched advisor), `agent run` (plan → act → observe loop), `autopilot` (safe allowlist only), and a scheduler.
- 👁️ **Vision & media** — screen and webcam vision, layout-aware OCR (hosted `nemotron-parse`, Tesseract offline), audio/video transcription, YouTube summaries.
- 🌍 **Free tools, no keys** — real weather, headlines with article text, driving distance and multi-stop trips, maps, places near you.
- 🩺 **Observable** — a Setup panel, per-turn latency traces, a log of every swallowed failure, a routing self-check that can actually fail, and a self-diagnosis (`diagnose`, or Run diagnosis in Setup) that puts it all together and calls each model once.
- 🖥️ **Polished UX** — native desktop window (`JARVIS.exe`), streaming and typewriter replies, a calm dark workspace built around the animated orb, a phone layout, and a System-status drawer with map, trip, vault, schedule and agent-run panels.

---

## Architecture

```mermaid
flowchart TD
  subgraph Interfaces
    APP["Web app · native JARVIS.exe"]
    TERM["CLI · Tkinter"]
  end
  APP --> SRV["Web server (webui.py)<br/>loopback · origin checks · per-process API token<br/>optional accounts, roles and LAN passcode"]
  SRV --> ORC[AgentOrchestrator]
  TERM --> ORC
  ORC --> ROUTE{"Route the message<br/>direct command → instant router → LLM router"}
  ROUTE --> TOOLS["Tools<br/>files · web · research · news · weather · travel · email<br/>vision · OCR · speech · images · documents · calculator<br/>windows · music · terminal · browser"]
  ROUTE --> BRAIN[("Tiered brain<br/>fast → smart → ultra → OpenRouter")]
  ORC --> SUBS["Subsystems<br/>knowledge · advisor · autonomous agent<br/>scheduler · reminders · tasks · control room"]
  TOOLS --> GATE{{"Approval gate<br/>approval cards in the app"}}
  SUBS --> MEM[("Memory<br/>Obsidian vault · profile, facts & lists · knowledge index")]
  ORC -.-> OBS["Observability<br/>latency traces · failure log · model health · Setup"]
```

## How a request flows

```mermaid
flowchart TD
  A[Your message] --> CTX["Session context<br/>recent turns verbatim · older turns summarized · BM25 chunks"]
  CTX --> B{"Exact command?"}
  B -->|yes| LIM{"Allowed for<br/>this account?"}
  B -->|no| C{"Instant router match?<br/>(heuristic, ~2 ms)"}
  C -->|yes| LIM
  C -->|no| Q{"Plain knowledge<br/>question?"}
  Q -->|yes| G
  Q -->|no| D{LLM configured?}
  D -->|no| H0[Heuristic chat reply]
  D -->|yes| E["LLM router<br/>(own 2.5 s deadline)"]
  E -->|command| LIM
  E -->|chat| F{Time-sensitive?}
  LIM -->|yes| GATE{{"Approval gate<br/>by risk level"}}
  LIM -->|no| REF[Refused, with the reason]
  GATE --> RUN[Run the tool]
  RUN --> HUM["Humanize the result locally<br/>(no extra LLM call)"]
  F -->|yes| WEB[Web-grounded answer + citations]
  F -->|no| G["Tiered chat<br/>fast → smart → ultra → OpenRouter"]
  HUM --> OUT([Reply streamed to you])
  WEB --> OUT
  G --> OUT
```

Two requests in one message ("set a timer for 5 minutes and remind me to call mom at 6pm")
are split only where every part starts like a request and routes on its own, and
a reply to the assistant's own question ("How long should the timer run?" → "10 minutes")
completes the original request.

---

## Models

What this install runs, and what each role falls back to. Every hosted model is reached
through an OpenAI-compatible API (NVIDIA's `integrate.api.nvidia.com` here), so any
provider with that API works.

| Role | Model in use | Set with | Notes |
|---|---|---|---|
| Fast tier — routing + simple chat | `nvidia/nemotron-3-super-120b-a12b` | `OPENAI_MODEL` | Kept warm by a background ping; 0.5–1.5 s per chat turn measured |
| Smart tier — complex questions | `nvidia/nemotron-3-super-120b-a12b` | `OPENAI_SMART_MODEL` | Optional |
| Ultra tier — deepest work | `nvidia/nemotron-3-ultra-550b-a55b` | `OPENAI_ULTRA_MODEL` | A reasoning model: thinks first (kept internal), ~20 s |
| Vision — screen and images | `nvidia/nemotron-3.5-super-vl-120b-a12b` (the 11b Llama vision model was retired 2026-11-05) | `OPENAI_VISION_MODEL` | Image attachments go vision-first, OCR as fallback |
| Video — watch a clip | `nvidia/nemotron-3.5-super-vl-120b-a12b` | `OPENAI_VIDEO_MODEL` | Optional; off until set. Same host and `OPENAI_API_KEY` as chat. Reads a clip of up to 8 MB (about 10 s to 35 s per answer) — bigger clips and other formats are converted with ffmpeg if it is installed |
| Pictures (text-to-image) | `black-forest-labs/flux.2-klein-4b` | `OPENAI_IMAGE_MODEL` | Default; ~2 s. Its own host (`ai.api.nvidia.com/v1/genai`) and optional fallback model |
| Embeddings — semantic recall | `nvidia/nemotron-3-embed-1b` | `OPENAI_EMBED_MODEL` | Default. Asymmetric: documents embed as `passage`, questions as `query` |
| OCR — text in images | `nvidia/nemotron-3.5-parse` | `LAPTOP_AGENT_OCR=auto` | Keeps headings, tables and reading order; PNG or JPEG; Tesseract offline |
| Translation | NVIDIA Riva `riva-translate-1.6b` | `RIVA_NMT_FUNCTION_ID` | gRPC, ~0.3 s; 34 languages; the source is named by the request, the script or the fast tier |
| Speech-to-text | NVIDIA Riva **Parakeet** (`parakeet-tdt-0.6b-v2`) | `LAPTOP_AGENT_STT=auto` | gRPC, ~1 s with punctuation; falls back to **Vosk** (~50 MB, offline) or **Whisper** |
| Text-to-speech | NVIDIA Riva **Magpie** (`magpie-tts-multilingual`) · offline `pyttsx3` | `LAPTOP_AGENT_TTS=auto` | The native window speaks through `/api/tts`: Magpie ~0.7 s a sentence, the offline voice when it fails; a browser tab uses its own voice |
| Backup chat | `openai/gpt-oss-120b:free` via OpenRouter | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | Default; only tried after every primary tier |

### How a message picks its model

Only chat is tiered. A command (the time, the weather, a reminder, a file) is sent to a tool by
the instant router or the LLM router and never reaches a chat model, and a time-sensitive question
is answered from a web search first.

For chat, the starting tier comes from a fixed decision pipeline (`decisions.TierDecider`). Each
step either decides or hands on to the next, always in this order, and the trace records which
step decided (`tier_source`) and how long it took. With `LAYA_URL` unset there is no pipeline:
step 4 alone decides, exactly as before Laya was added.

```mermaid
flowchart TD
  M[A chat message] --> C["1 · Context<br/>the previous request; a reply of six words or fewer is a follow-up"]
  C --> Q{"2 · Explicit cue?<br/>think hard · step by step · in depth"}
  Q -->|yes| U[Ultra]
  Q -->|no| L{"3 · Laya<br/>local difficulty score 0–3<br/>(only when LAYA_URL is set)"}
  L -->|"above 2.05"| U
  L -->|"1.55 – 2.05"| S[Smart]
  L -->|"below 1.55"| F[Fast]
  L -->|"not set · over 250 ms · failed · resting · over 2,000 chars"| H{"4 · The word rule<br/>_complexity"}
  H --> U
  H --> S
  H --> F
```

**1 · Context.** The request before this one is found, and a short reply is marked as a
follow-up. Scoring the follow-up together with that request (`LAYA_TIER_CONTEXT`) is off until
its effect is measured.

**2 · Explicit cue.** Asking for depth ("think hard", "step by step", "in depth") goes straight
to the reasoning tier, whatever the score would say.

**3 · Laya, a local difficulty scorer.** A small model served on this laptop by `laya-serve`
reads the request and scores how hard it is, from 0 to 3; two thresholds (1.55 and 2.05) turn
the score into a tier. It has a hard 250 ms deadline on its own thread. A call that is late,
fails or answers without a score is recorded in `failures`, the rule answers, and Laya rests
for 60 s. A request over 2,000 characters skips it, so a pasted document cannot stall every
turn after it. `LAYA_URL` must be a loopback address and redirects are refused, so the key
never leaves the laptop.

**4 · The word rule.** `_complexity` in `agents/chat_tiers.py`, a local rule with no model call.
It is the whole decision when Laya is not set, and the fallback when it is:

| Tier | When | Example |
|---|---|---|
| Ultra (reasoning) | Over 70 words, or a cue for depth or step-by-step reasoning: "step by step", "in depth", "design a system", "from scratch", "think hard", a puzzle or riddle, "show your work", "solve for" | "solve for x: 3x + 2 = 17, step by step" |
| Smart | Over 35 words, or a cue for code or reasoning: "why", "debug", "refactor", "optimize", "write code", "implement", "algorithm" | "debug this segfault in my parser" |
| Fast | Everything else, including "explain", "compare", "prove" and "design": the fast model answered those well when measured ([outcome labels](docs/evals/tier_outcome_labels.md)) | "explain how DNS works" |

**Why Laya, measured.** The rule reads words, not difficulty: "is 1009 prime" stays on the fast
tier and "why is the sky blue" goes to smart. On 120 fresh requests written so that length no
longer gave the answer away, Laya's score at the frozen thresholds chose the right tier for
**62.5%**, against **50.8%** for the rule (McNemar p = 0.049), and sent no fast request to ultra.
A decision takes about **54 ms** (median) on the laptop GPU, against 0.5–1.5 s for asking a chat
model to classify. The experiment and its data: `docs/evals/tier_choice_confirm.md`.

**Why not LangGraph.** The steps are plain Python in LangGraph's shape (state in, updates out,
an edge table naming the next step), so the graph is data and `TierDecider.mermaid()` draws it.
LangGraph itself would add 39 packages against the zero-dependency rule.

**Turning it on.** In its own virtual environment, `pip install "laya[serve]"`, then
`$env:LAYA_HOST="127.0.0.1"; $env:LAYA_MODELS="english"; $env:LAYA_DEVICE="cuda"; laya-serve`,
and add `LAYA_URL=http://127.0.0.1:8000` to `.env`. `LAYA_HOST` keeps it off the network. With
the GPU off (Armoury Crate Eco mode) most calls miss the deadline and the rule decides.
`/api/health` shows the decider's state under `tier_decider`.

**Status.** Tested offline with every guard watched failing; not yet run in the app against a
live `laya-serve`. Until `LAYA_URL` is set, the word rule alone decides.

A tier that is not configured, busy or broken falls to the next one down (the ladder below), and
the reply says when it came from a lower tier than the one asked for. The page colours the orb
while it waits with a copy of the word rule in `app.js` (`estimateTier`).

### The model ladder

```mermaid
flowchart TD
  T["The turn's complexity picks a tier<br/>fast · smart · ultra"] --> TRY{Answered?}
  TRY -->|yes| OK["Recorded ok<br/>reply tagged with the model and timing"]
  TRY -->|no| WHY{Why?}
  WHY -->|"400 · 401 · 403 · 404 · 410 · 422"| BROKEN["Broken: misconfigured<br/>skipped for 15 min · remembered across restarts<br/>Setup names what to change"]
  WHY -->|"429 · 503 · timeout · network"| BUSY["Busy: retried after 60 s"]
  BROKEN --> DOWN[Next tier down]
  BUSY --> DOWN
  DOWN --> TRY
  DOWN -.->|every primary tier failed| OR["OpenRouter backup<br/>(optional)"]
```

A degraded reply says so ("my smart model was busy"), and `/api/health`, the status pill
and Setup show which tier is busy and which is broken. The ultra tier's
`OPENAI_REASONING_BUDGET` only sizes the answer locally; it is deliberately never sent,
because NVIDIA's V2 runner rejects it with a 400 on every turn.

---

## Quick start

```powershell
pip install -e .                 # zero runtime dependencies
python -m laptop_agent.webui     # → http://127.0.0.1:8770
```

| Mode | Command |
|---|---|
| Browser tab | `python -m laptop_agent.webui` → http://127.0.0.1:8770 |
| Native desktop app | `python -m laptop_agent.webui --desktop` *(or `laptop-agent-deck`)* |
| Terminal (CLI) | `python -m laptop_agent.cli` *(or `laptop-agent`)* |
| Tkinter dashboard | `python -m laptop_agent.dashboard` *(or `laptop-agent-dashboard`)* |
| Tests | `python -B tests/run_tests.py` |

Running from a source checkout without installing? Set `$env:PYTHONPATH = "src"` first.

It works offline out of the box (heuristic routing). To add conversation and
natural-language routing, copy `.env.example` to `.env` and set:

```ini
LAPTOP_AGENT_LLM_PROVIDER=openai
OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
OPENAI_API_KEY=<your key>
OPENAI_MODEL=nvidia/nemotron-3-super-120b-a12b
```

Then open **System status → Setup** to see what is on and what to do next.

**Where the key goes:** the one NVIDIA key (`OPENAI_API_KEY`, from build.nvidia.com → *Generate API Key*) lives in the
`.env` file at the repo root, next to `pyproject.toml`. It is gitignored; never commit it or paste it into chat. Every
model above — including video — uses that same key, so to add video you only add one line, then restart:

```ini
OPENAI_VIDEO_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b
```

Then `describe video C:\clips\dog.mp4 :: what breed is it?`. The clip is uploaded to NVIDIA's hosted API, which
logs requests, so it asks first and is not for confidential footage or people's faces and voices.

> Running a second, throwaway instance? Give it its own `LAPTOP_AGENT_DATA_DIR` as well as
> its own `LAPTOP_AGENT_PORT` — a different port alone still writes into your real
> reminders and memory. Two instances on one port are refused at startup.

---

## Capabilities & commands

Talk naturally — almost everything below is reached by plain language; the explicit
command is shown for reference. `help` and `what can you do` list them in the app.

### ⏰ Everyday
| Capability | Say | 
|---|---|
| Timers · countdowns | "set a timer for five minutes" · "count down 10 minutes" · "how much time is left on my timer" · "pause the pasta timer" · "resume the timer" |
| Alarms | "wake me up at 7" · `alarm 6:30am` · "skip my alarm tomorrow" (a repeating alarm keeps repeating) |
| Reminders, one-off or repeating | "remind me to call mom at 6pm" · "remind me every weekday at 9am to stretch" · `reminders` · "what's my next reminder" |
| Snooze · done · stop · delete | "snooze for 5 minutes" · `reminder done` · "stop reminding me about the oven" |
| Lists | "add milk to my shopping list" · "what's on my shopping list" · "remove eggs from my shopping list" · `lists` |
| Facts about you | "my name is Jeevan" · "what's my name" · "what do you remember about me" · `forget <fact>` |
| Arithmetic (exact, never the model) | "what's 15% of 80" · "split $120 between 4 people" · `calculate 754/86982` |
| Unit conversions | "convert 5 km to miles" · "what is 30 celsius in fahrenheit" |
| Dates and holidays | "how many days until christmas" · "when is thanksgiving" · "what's today" |
| Time zones | "what time is it in tokyo" |
| Random draws (`secrets`) | "flip a coin" · "roll two dice" · "pick a random number between 1 and 100" |
| Media | "pause the music" · "skip this song" · "set the volume to 50" · "play lofi hip hop" |
| This laptop | "how much battery do i have" · `disk space` · `system status` |
| Calendar | "what's on my calendar today" — no calendar is connected, and it says so instead of inventing one |

Reminders and timers are **delivered**: a card, a chime, a browser notification, and speech
in voice mode, while the app is open. A time on the laptop's clock keeps its wall-clock
meaning across a daylight-saving change, and a daily 01:30 job runs once — not twice — on
the night the clocks go back.

### 🧠 Chat, reasoning & autonomy
| Capability | How |
|---|---|
| Conversational chat, tier-escalated by complexity | just talk |
| Follow-ups that lean on the conversation ("build an ERD for this", "make it shorter") | automatic — the whole session is chunked, ranked and budgeted into every model prompt |
| Researched decision advisor | `solve <problem>` *(auto-routes from "should I…", "help me decide…")* |
| Live-news grounding (cited, fresh) | automatic on time-sensitive questions |
| Autonomous goal loop (plan → act → observe) | `agent run <goal>` · `agent runs` · `agent last` |
| A team: a planner that hands look-ups to cheaper helpers | `agent team <goal>` |
| Turn every agent off, or back on | `agents off` · `agents on` — see the [agent limits](#proof-measured-not-claimed) |
| Unattended **safe** work only | `autopilot <goal>` |
| Parallel subtasks / sequential workflows | `multi a ;; b` · `workflow a ;; b` · `retry failed tasks` |
| Recurring jobs (commands or agent goals) | `schedule daily at 08:30 :: briefing` · `schedule agent <when> :: <goal>` · `schedule list` · `schedule remove <id>` |
| Daily briefing | `briefing` |

### 🎨 Generate
| Capability | How |
|---|---|
| A picture | "draw me a picture of a red fox in snow" · `image <description> [square\|landscape\|portrait]` — **Save** it from the reply. Your words become a detailed prompt (the fast tier, 8 s cap), and a follow-up such as "more lime" is drawn from the last picture's prompt, so the scene stays close |
| A document | "write a brief on solar power as a pdf" · `document <request> as pdf\|word\|powerpoint\|markdown` |
| A slide deck | "create a ppt for sun and planets" · "slides on X" *(needs the `docs` extra)* |
| A diagram | "draw an ER diagram for a library" — Mermaid ER, flow, sequence and pie diagrams are drawn inline; tables get **Copy** / **CSV** |
| A chart | "compare the populations of the five biggest countries" — the answer comes with a table and a bar, line or pie chart drawn inline |
| A photo | "what does an axolotl look like" — the answer shows a photo from Wikimedia Commons, credited to its photographer and licence |

### 🗂️ Files & documents
| Capability | How |
|---|---|
| Auto-detect and process any file | `process file <path>` |
| Read · summarize (offline) txt/md/PDF/DOCX/media | `read file <path>` · `summarize file <path>` |
| Q&A over one file | `ask file <path> about <question>` |
| Per-column spreadsheet stats | `analyze spreadsheet <path>` |
| Scan / search text | `scan files <dir>` · `search files <q> <dir>` |
| Tables · convert · organize (gated) | `extract tables <path>` · `convert file <path> to <fmt>` · `organize folder <dir> [apply]` |

### 👁️ Vision, voice & media
| Capability | How |
|---|---|
| Understand your screen | "what's on my screen" · `read screen [question]` — asked from the app, it looks at the window behind the app |
| Watch your screen live | "watch my screen", then ask anything; "stop watching my screen" (stops itself after 30 idle minutes) |
| Image & document OCR | `ocr image <path>` |
| Webcam vision | `look at webcam [question]` |
| Watch a video | `describe video <path> [:: question]` — needs `OPENAI_VIDEO_MODEL`; asks before uploading the clip |
| Audio/video transcription | `transcribe <path>` |
| Voice notes (up to 2 min) | "record voice upto 20 seconds" · "record a voice note" · "start recording" — see [Voice notes](#voice-notes) |
| YouTube transcript → summary (+ Q&A) | `summarize youtube <url>` |
| Play a song or video | "play lofi hip hop" · `play music <song, artist, path or url>` — opens the top YouTube hit itself |

### 🧩 Knowledge & memory
| Capability | How |
|---|---|
| Local searchable index (TF-IDF + embeddings) | `index file <path>` · `recall <q>` · `ask knowledge <q>` |
| Obsidian vault as memory | `notes search <q>` · `read note <name>` · `save note <title> : <body>` |
| Link-aware vault answer | `ask vault <question>` |
| Vault health (orphans, broken links, missing summary) | `notes audit` |
| Durable profile facts | `remember <fact>` *(mirrored into the vault)* · `forget <fact>` |
| Trim the agent's own indexed output | `knowledge prune` — your own indexed files are never pruned |
| Backfill embeddings for older documents | `knowledge reindex` |

### 🌍 Web, research, news & travel (free, no key)
| Capability | How |
|---|---|
| Web search (DuckDuckGo, or Brave / Serper / SerpApi) | `web search <q>` |
| Autonomous research + report | `research <topic>` · `research report <topic>` · `save research report <topic> to obsidian` |
| Real headlines with article text | `news` · "tech news" · `news <topic>` |
| Real weather (Open-Meteo) | `weather <place>` · "will it rain tomorrow" · "do i need an umbrella" |
| Driving distance/ETA · multi-stop trip | `distance <a> to <b>` · `trip <a> to <b> to <c>` |
| Places near you · hotels · map | "coffee near me" · `around <category>` · `hotels near <place>` · `map <place \| A to B>` · `where am i` |

### 📬 Email
| Capability | How |
|---|---|
| Draft (mailto) / SMTP send (gated) | `email to <addr> subject <s> body <b>` |
| Inbox read & digest | `email unread` · `email search <q>` · "summarize my unread inbox" |
| Gmail/Outlook OAuth read/draft/send | `email oauth …` / `email api …` *(tokens DPAPI-encrypted)* |

### 💼 Job search & résumé
| Capability | How |
|---|---|
| Application tracker | `job add <company> [stage]` · `jobs` · `job stage <id> <stage>` · `job remove <id>` |
| Daily Jobright lead pull | `jobright pull` *(browser extra)* — filters to early-career fit and imports at a `lead` stage; schedule it with `schedule daily at 09:00 :: jobright pull` |
| Live pipeline board | Pipeline page (`#/pipeline`): stages with live **ATS scores**, **Pull from Jobright**, **Clear leads**, per-job **Tailor → PDF** |
| Résumé CoPilot | ATS score, missing keywords, grounded bullets, cover letter, interview pack |
| Grounded one-page résumé → PDF | fixed template, grounded skills and real GitHub project links, rendered by Chromium (no LaTeX) |

### 🖥️ Desktop & system
| Capability | How |
|---|---|
| Arrange windows by voice | "put WhatsApp on the left and Chrome on the right" · `window <name> <position>` · `windows` *(Windows)* |
| Open apps and URLs | `open app <name>` · `open url <url>` |
| Screenshots | `screenshot` |
| Terminal commands (gated, timed) | `run command <cmd>` |
| Browser forms: inspect / preview / fill (gated) | `inspect forms <url>` · `fill form <url>` |
| Downloads (gated) | `download <url>` |

### 📈 Analytics (developer APIs)

- **Forecasting** — `laptop_agent.analytics.forecast.forecast(values, horizon=3)` supplies
  naive/seasonal baselines and guarded smoothing forecasts without extra packages. It uses
  chronological backtests and empirical uncertainty bands, with explicit reasons when data
  or calibration is insufficient. See [the contract and validation](docs/forecasting.md).
- **Drivers and anomalies** — standardized OLS associations with held-out diagnostics and
  robust median/MAD anomaly screening. See [the API contract and limits](docs/analytics.md).

### 🩺 Diagnostics
| Capability | How |
|---|---|
| What is set up, what is not | System status → **Setup** (`GET /api/setup`) |
| Health of models, vault, email, speech, OCR | `status` · `GET /api/health` |
| Per-turn latency (routing, tool, first token, total) | `latency` · "why slow" · `GET /api/traces` |
| Every caught-and-swallowed failure, with its reason | `failures` · "what broke" · `GET /api/failures` |
| The routing contract — phrasings that must reach their tool | `self check` |
| Everything above in one report, with one call to each model | `diagnose` · Setup → **Run diagnosis** |
| When something you asked for fails | the reply says what went wrong and what was done: tried again, a missing package installed (asks first), or written up · `repairs` lists what is waiting · "fix yourself" writes up the last request |
| An answer that was wrong | "that's wrong, it's …" right after it, or the pencil under the reply: kept in your words and used when you ask that again · `corrections` lists them · `forget correction <number>` drops one |
| A bug in its own code | `repair fix <number>`: it writes a fix and a test, proves them in a sealed container and shows you the change · `repair apply <number>` puts it on a git branch for you to merge. Needs Docker Desktop running; it tells you the one image to download |
| Specialists and parallel tasks | `agents` · `tasks` |
| Recent audit events | `audit` |

### 🎛️ Interfaces & UX
**Multi-page web app** (Chat · Overview, plus Job tracker and Pipeline at `#/jobs` and
`#/pipeline`) · native **`JARVIS.exe`** (pywebview) · CLI · Tkinter dashboard.
Streaming **and** typewriter replies · rendered maths and tables · Mermaid diagrams ·
real-time voice with barge-in and a live microphone meter · a calm dark workspace with
the animated particle **orb** as the single focal point · **orb focus** · a phone layout ·
a **System status** drawer with models, usage, **Setup**, **Accounts**, the vault browser,
tool activity, scheduled jobs, agent runs, **Map** and **Trip planner** · settings popover
(compact layout, orb focus, always on top, transparency, voice cut-in level) · incognito
chats that are never saved.

On Windows, GPU usage works without an administrator launch: if NVIDIA's utility cannot
answer, Windows counters supply 3D utilization and dedicated memory per adapter. Usage
refreshes in the background; the first read may show unavailable values briefly. A card
Windows cannot identify appears as **GPU 1** or **GPU 2**, with unknown memory capacity.
A one-shot system-status or briefing command waits for a fresh sample; counter-derived
usage is labelled 3D, and missing GPU or VRAM usage shows n/a rather than zero.

---

## Voice

```mermaid
flowchart LR
  MIC[Microphone] --> STT{Speech to text}
  STT -->|hosted| RIVA["NVIDIA Riva Parakeet<br/>~1 s, punctuated"]
  STT -->|offline| LOCAL["Vosk · Whisper"]
  RIVA -.->|"deadline or failure"| LOCAL
  RIVA --> ORC[Orchestrator]
  LOCAL --> ORC
  ORC -->|streamed reply| CHUNK["SpeechChunker<br/>one sentence at a time"]
  CHUNK --> TTS["Text to speech<br/>Magpie (hosted) · pyttsx3 · browser voice"]
  TTS --> SPK[Speaker]
  SPK -.->|"sound while it speaks"| BARGE{"3+ words that are<br/>not its own echo?"}
  BARGE -->|yes| STOP[Stop the reply and answer you]
  BARGE -->|no| RESUME[Resume where it paused]
```

- **Engines.** `LAPTOP_AGENT_STT=auto` prefers hosted Parakeet (gRPC, ~1 s against
  Whisper's ~10 s on the same clip), then Vosk when a model is present, else Whisper. A
  failed cloud call falls through to a local engine, so losing the network costs quality,
  not the transcription. Chrome/Edge tabs can use the browser's own recognizer; the native
  window records and transcribes on the server.
- **Its voice.** In the native window `LAPTOP_AGENT_TTS=auto` speaks with NVIDIA's hosted
  Magpie voice when the `riva` extra and a key are present, and with the offline `pyttsx3`
  voice when they are not or a call fails. `offline` keeps every reply on the laptop;
  `RIVA_TTS_VOICE` picks a voice. A browser tab still speaks with the browser's own voice.
- **It starts talking early.** The reply is carved into sentences as it streams, so the
  first sentence is spoken while the rest is still being written.
- **Barge-in listens to level, then to words.** While it speaks, sustained sound above the
  learned echo pauses playback; only three or more words that are not its own voice stop
  the reply. A cough resumes it. **Space** is the manual interrupt. The meter in the
  presence panel shows what the microphone hears against the level it must beat, and
  **Voice cut-in level** in the settings tunes it to your room.
- **Hosted speech has a deadline** (5 s plus half the clip, 10–120 s,
  `RIVA_ASR_TIMEOUT_SECONDS` overrides). On timeout the RPC is cancelled and `auto` tries
  the local engine; the timeout is recorded under `transcribe/riva-timeout`.
- Voice needs `localhost` or HTTPS: plain-HTTP LAN access cannot reach the microphone.

### Voice notes

```mermaid
flowchart LR
  ASK["record voice upto 20 seconds"] --> R["record 20<br/>(instant router)"]
  R --> UI["Recorder in the page<br/>countdown · Stop or Space keeps a shorter clip"]
  UI --> WAV["16 kHz mono WAV<br/>recordings/ in the data folder"]
  WAV --> PLAY["Player + Save WAV<br/>in the original chat"]
  WAV -.->|"only if you press Transcribe"| TXT["Transcript in the chat"]
```

Ask in the app or web page: "record my voice for 10 seconds", "record a voice note"
(20 s), "record audio up to 2 minutes" (the maximum), "can you record my voice for twenty
seconds?". A clip stays in `recordings/`; it is never swept as a temporary upload.
Transcription is optional and uses the configured speech engine, which may be hosted.
Voice notes are developer-only for now: a recording has no owner account yet.

---

## Accounts & sign-in

Optional. With no accounts the app behaves as before. Once one exists, every request
needs a sign-in — this computer's included.

```mermaid
flowchart TD
  REQ[Request] --> ANY{Any account exists?}
  ANY -->|no| LOOP{From this computer?}
  LOOP -->|yes| OK[Served]
  LOOP -->|no| PASS["LAN passcode required<br/>(LAPTOP_AGENT_LAN_PASSCODE)"] --> OK
  ANY -->|yes| SESS{"Valid session?<br/>account enabled · granted under<br/>its current credentials"}
  SESS -->|no| SIGNIN["Sign-in page<br/>password or Google"]
  SESS -->|yes| ROLE{Role}
  ROLE -->|dev| DEV["Everything<br/>risky actions ask first"]
  ROLE -->|personal| PER["Everyday commands and routes only<br/>high-risk actions refused outright"]
```

```powershell
python -m laptop_agent.accounts create jeevan --role dev
python -m laptop_agent.accounts create family --role personal
```

| Role | Can | Cannot |
|---|---|---|
| `dev` | everything; risky actions raise an approval card | — |
| `personal` | chat, web search, research, the advisor, reminders, timers, lists, weather, news, maps, pictures and documents | files, the screen, the camera, apps, windows, the shell, the browser or music on this laptop; mail, notes, indexed documents, job search; diagnostics; anything that acts on its own (agent mode, schedules, workflows) |

- **Passwords** are stdlib scrypt (N=2^17); every refusal costs one hash, so timing does not
  reveal who exists, and at most two hashes run at once.
- **Sessions** are server-side, stored as hashes of the token, last up to 30 days (7 without
  use), and are **bound to the credentials they were granted under**: a password change or
  a disable ends them, including one created by a sign-in that was mid-hash when the change
  landed, and stops any agent run or workflow still running under them at its next step.
- **Managing accounts** — **Manage accounts** in the settings popover (this computer only;
  every change asks your password again), or the same `python -m laptop_agent.accounts`
  command, which also resets passwords, so a forgotten one never locks the owner out.
- A **personal** account is meant as you in a safer everyday mode: reminders, timers, lists
  and remembered facts are shared, not kept per account.
- Damaged sign-in storage **fails closed** (503 with recovery steps) rather than switching
  sign-in off.

### Google sign-in

Link a Google identity to an existing local account in Settings (your password is asked
again), then use **Sign in with Google** on this computer. It never creates an account or
changes a role, uses `openid email profile` only, and does **not** connect Gmail. You need
a Google OAuth **Desktop app** client in `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`; the
callback is `http://127.0.0.1:<app-port>/auth/google/callback`, derived from the port.

```mermaid
sequenceDiagram
  participant W as App window
  participant A as J.A.R.V.I.S on 127.0.0.1
  participant S as System browser
  participant G as Google
  W->>A: start (to link, your password again)
  A-->>W: flow id, one-time launch ticket, proof cookie
  W->>S: open the launch link
  S->>A: launch (ticket works once)
  A-->>S: binding cookie, redirect with PKCE, nonce and state
  S->>G: choose an account and consent
  G-->>S: back to /auth/google/callback with code and state
  S->>A: callback (state and binding cookie must match)
  A->>G: exchange the code over TLS with the PKCE verifier
  G-->>A: ID token, claims checked, Google tokens discarded
  W->>A: complete (proof cookie, same session as at start)
  A-->>W: session for the linked local account
```

Unlinking asks your password and signs out the account's other sessions. Google failures
are recorded without the code, client secret or tokens, and a refused client
(`invalid_client`) names the settings to check instead of saying "start again".

### From a phone on your own network

The page carries the API token, and that token is shell, files and mail on this laptop —
so a non-loopback bind is refused unless a passcode (or an account) protects it:

```powershell
$env:LAPTOP_AGENT_HOST="0.0.0.0"; $env:LAPTOP_AGENT_LAN_PASSCODE="something-long"
python -m laptop_agent.webui        # then http://<laptop-ip>:8770 on the phone
```

Anything that is not this machine gets a plain lock screen, exchanges the passcode for an
HttpOnly `SameSite=Strict` cookie, and is rate limited. The `Host` must be an **IP literal**,
never a name, so DNS rebinding cannot reach it. On Windows, allow the port for your own
subnet only:

```powershell
New-NetFirewallRule -DisplayName "J.A.R.V.I.S (LAN)" -Direction Inbound -Action Allow `
  -Protocol TCP -LocalPort 8770 -RemoteAddress LocalSubnet -Profile Any
```

LAN mode is plain HTTP: use it only on a network you trust. Voice does not work over it.

### Hosting online (a few trusted people)

Two ways to reach it away from home. For **yourself**, the simplest is a private network such
as Tailscale: install it on the laptop and the phone, start the app as in the section above, and
open `http://<the laptop's 100.x address>:8770`. That needs no code.

To give **a few people you trust** a link, run a hosted copy: `LAPTOP_AGENT_HOSTED=1`. It is the
app with the machine taken away, and it is deliberately smaller than the laptop version:

- **Sign-in is the only way in**, over HTTPS, under one hostname (`LAPTOP_AGENT_ALLOWED_HOSTS`).
  Nothing is served until an account exists, no passcode stands in for one, and no request is ever
  treated as "this machine". The cookie is `Secure`, with HSTS.
- **Every account is the everyday assistant, the owner's included.** There is no shell, no
  files, no screen or windows, no volume keys, no mailbox, no agent mode, no uploads and no
  account management over the web. Chat, reminders and timers, lists and memory, search, research,
  news, weather, maps, translation, calculations and pictures still work. Documents come out as
  Markdown: Word, PowerPoint and PDF need extras the lean image does not install.
- **Everyone shares one memory, one chat store and your NVIDIA key.** The accounts separate who can
  sign in, not whose data is whose. Only add people you would trust with that.

#### Free, on an Oracle Cloud "Always Free" VM

The only free host that suits this app: it has to stay on (reminders and timers), keep its files
(accounts and chats) and answer on HTTPS. Free web hosts such as Render, Hugging Face Spaces and
Cloud Run sleep and lose their disk on every restart, so accounts would vanish. Oracle's free VM
does not sleep and has a real disk, but **you run the server**, it asks for a credit card to verify
you (the guides say Always Free resources are not charged; read Oracle's terms), and the larger Arm
machines are sometimes out of stock. The small 1 GB machine is enough. Free tiers change, so
check Oracle's page when you sign up.

`compose.yaml` runs the app and Caddy, which gets and renews the HTTPS certificate itself;
`Caddyfile` is its three lines. The app is never published, only Caddy is. You do these steps:

1. **Create the VM.** In the Oracle console: Compute, Instances, Create. Choose Ubuntu, a shape
   marked *Always Free-eligible* (`VM.Standard.E2.1.Micro`, or `VM.Standard.A1.Flex`), and add an
   SSH key. Note its public IP.
2. **Open the ports.** In its Virtual Cloud Network's security list, add ingress rules for TCP 80
   and 443 from `0.0.0.0/0`. Oracle's Ubuntu images also ship a host firewall: on the VM run
   `sudo iptables -I INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT` and save it with
   `sudo netfilter-persistent save`.
3. **Get a free name** that points at the IP: a subdomain on duckdns.org (stable), or, with no
   sign-up, `<the ip with dashes>.sslip.io` (for 1.2.3.4, `1-2-3-4.sslip.io`; certificate limits are
   shared with everyone who uses sslip.io, so DuckDNS is the safer choice).
4. **On the VM**, install Docker and fetch the code, then give it the name and your NVIDIA key in a
   `.env` file beside `compose.yaml` (typed in an editor, so the key never appears in a command or your shell history):

   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   git clone https://github.com/JeevanReddy0828/Personal-AI-Agent-Assistant.git && cd Personal-AI-Agent-Assistant
   # until hosted mode is on main, add: git checkout claude/hosted-oracle
   nano .env     # two lines: JARVIS_HOST=yourname.duckdns.org  and  OPENAI_API_KEY=<your NVIDIA key>
   sudo docker compose up -d --build
   ```

5. **Create the accounts**, once per person (`--role dev` for the owner, `--role personal` for the
   rest; it asks for a password):

   ```bash
   sudo docker compose exec -u jarvis jarvis python -m laptop_agent.accounts create owner --role dev
   ```

Then open `https://yourname.duckdns.org`. To update: `git pull && sudo docker compose up -d --build`.
To stop it: `sudo docker compose down`. Add `-v` only to **delete the data**.

**None of this has been run end to end.** `docker compose config` accepts `compose.yaml` and the
tests keep it consistent with the Caddyfile and the app, but no Oracle account was used, the image
was not built from it, and the Caddyfile was not run. Expect to fix a step on the first try.

#### Paid, on Fly.io

The files are in the repo (`Dockerfile`, `fly.toml`, `.dockerignore`). You run the deploy, with
your own Fly account; nothing here deploys for you, and the key never goes in a file. Fly
stops machines on a free trial after 5 minutes, so this needs a card on the account:

```powershell
# once: install flyctl and sign in (https://fly.io/docs/flyctl/install/), then in the repo folder
fly launch --no-deploy --copy-config --name yourapp    # edit fly.toml: app = "yourapp", and the
                                                        # same name in LAPTOP_AGENT_ALLOWED_HOSTS
fly volumes create jarvis_data --size 1 --region iad
fly secrets set OPENAI_API_KEY="<your NVIDIA key>"
fly deploy
fly ssh console        # an interactive shell on the server; then, inside it, once per person:
env LAPTOP_AGENT_DATA_DIR=/data setpriv --reuid=jarvis --regid=jarvis --init-groups python -m laptop_agent.accounts create owner --role dev
```

Then open `https://yourapp.fly.dev`. The command asks for the person's password. Accounts are created on the server, never from the page, and
as the app's own user (`setpriv`), or the files would belong to root and the server could not
write beside them. Use `--role personal` for everyone after the owner. The owner is stored as
`dev` only because the account store insists on one; hosted, that account is personal like the
rest. **Deployed once, on 2026-10-26:** the image built on Fly's own builder and started, the server ran as the `jarvis` user, and the signed-out page, the HTTPS redirect and the closed APIs were checked from outside. Creating accounts and signing in on the live copy were not exercised by the author.

Check Fly's current pricing before you start; this runs one small machine and a 1 GB volume.
To stop it: `fly apps destroy yourapp`.

Not covered: a custom domain (add it with `fly certs add`, then put the name in
`LAPTOP_AGENT_ALLOWED_HOSTS`), server-side speech (no engine is installed; whether the browser's own
voice works over HTTPS here is untested), and per-person data.

---

## Security & approvals

Only **external state changes** and **data egress** are confirmed:

| Risk | Examples |
|---|---|
| none / low | read, search and summarize local files, knowledge recall, vault read/write |
| medium | web search, inbox read, research (one approval covers the fetch fan-out), arranging desktop windows |
| high | send email, write/convert/move files, downloads, launch apps, browser state changes |
| critical | SMTP/OAuth send, OAuth token exchange, terminal commands |

```mermaid
sequenceDiagram
  participant T as Tool
  participant G as Approval gate
  participant B as Approval broker
  participant P as Your browser
  T->>G: action and its risk level
  alt read-only, low or medium
    G-->>T: run
  else high or critical
    G->>B: register the request (single-use id)
    B-->>P: approval card, pushed over SSE
    P->>B: approve or deny, naming that id
    B-->>G: the answer
    G-->>T: run only if approved
  end
  Note over B,P: no answer before the timeout means denied
```

- `autopilot` is restricted to a read-only allowlist; `agent run` can act, but risky steps
  still hit the gate.
- **Model trust tiers.** A step an agent run takes, or a command the LLM router picks, is
  tagged with the tier that wrote it. From an untrusted tier (by default the OpenRouter
  backup; set `LAPTOP_AGENT_UNTRUSTED_MODELS`) only reading and computing run; anything else
  is refused or answered as chat. Router-picked commands go to the audit log.
- **Links are web links.** `open url`, downloads and the browser tool accept only `http` and
  `https`, so a `file://`, `ms-msdt:` or `search-ms:` link never reaches the Windows shell.
  Downloads have a 30 s timeout and a 500 MB cap, and never write over a file.
- **Mail checks the server's certificate.** IMAP and SMTP verify the certificate and host name
  before the app password is sent.
- With no interface connected to answer, a risky action is denied at once rather than left
  hanging. A `personal` account is refused high-risk actions before anyone is asked, and
  sees only its own approval cards.
- Audit events go to `.agent_data/audit.jsonl`; swallowed failures to `failures`.
- **Local-first.** The server binds to loopback with origin checks and a per-process API
  token; pages carry a nonce Content-Security-Policy and load nothing from a CDN. Secrets
  live only in the gitignored `.env`.

---

## Configuration

Copy `.env.example` → `.env` (gitignored, auto-loaded; real environment variables win).
Everything is optional — **System status → Setup** says which of these a capability needs.

| Group | Key(s) | Notes |
|---|---|---|
| **LLM brain** | `LAPTOP_AGENT_LLM_PROVIDER=openai`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | Any OpenAI-compatible API. Leave the provider `heuristic` for offline. |
| **Model tiers** | `OPENAI_SMART_MODEL`, `OPENAI_ULTRA_MODEL`, `OPENAI_VISION_MODEL`, `OPENAI_VIDEO_MODEL`, `OPENAI_REASONING_BUDGET`, `OPENAI_MAX_OUTPUT_TOKENS` | Picked automatically by task complexity; replies run to 16,384 tokens on NVIDIA and say so if cut off. |
| **Pictures** | `OPENAI_IMAGE_MODEL`, `OPENAI_IMAGE_KEY`, `OPENAI_IMAGE_BASE_URL`, `OPENAI_IMAGE_FALLBACK_MODEL` / `_KEY` | A different host from chat — never point `OPENAI_BASE_URL` at it. |
| **Embeddings** | `OPENAI_EMBED_MODEL`, `OPENAI_EMBED_KEY` | Default to the chat host and key. |
| **Backup provider** | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENROUTER_BASE_URL` | Tried after every primary tier. |
| **Speech** | `LAPTOP_AGENT_STT=auto`, `RIVA_API_KEY`, `RIVA_SERVER`, `RIVA_ASR_FUNCTION_ID`, `RIVA_ASR_LANGUAGE`, `RIVA_ASR_TIMEOUT_SECONDS`, `VOSK_MODEL`, `LAPTOP_AGENT_TTS=auto`, `RIVA_TTS_FUNCTION_ID`, `RIVA_TTS_VOICE`, `RIVA_TTS_LANGUAGE` | Riva selects a model by **function id**, never a model name; the key falls back to `OPENAI_API_KEY`. |
| **OCR** | `LAPTOP_AGENT_OCR=auto\|parse\|tesseract` | `auto`: hosted `nemotron-3.5-parse` for a PNG or JPEG when a key is set, else Tesseract. |
| **Translation** | `RIVA_NMT_FUNCTION_ID` | NVIDIA's hosted `riva-translate-1.6b`, same key as speech; the `riva` extra. |
| **Web search** | `SEARCH_PROVIDER`, `SEARCH_API_KEY` (or `BRAVE_API_KEY` / `SERPER_API_KEY` / `SERPAPI_API_KEY`) | No key → DuckDuckGo; an API falls back to DuckDuckGo too. |
| **Email** | `SMTP_*`, `IMAP_*`, `MICROSOFT_CLIENT_*` | Drafts need nothing; SMTP/IMAP (a Gmail app password) or OAuth unlock send/read. |
| **Texts (SMS)** | `SURGE_API_KEY`, `SURGE_ACCOUNT_ID` | Surge, through the optional `surge` extra: `sms <number> :: <text>`, `sms code <number>`, `sms verify <code>`. Every send asks first; codes need only the key. |
| **Google sign-in** | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | A Desktop OAuth client. `GOOGLE_REDIRECT_URI` belongs to the older email OAuth only. |
| **Memory** | `OBSIDIAN_VAULT` | The vault root (where `.obsidian` lives). |
| **Job search** | `JOBRIGHT_EMAIL`, `JOBRIGHT_PASSWORD`, `JOBRIGHT_MAX_YEARS`, `JOBRIGHT_MIN_MATCH` | Jobright login (session-cached) and lead filtering. |
| **Server** | `LAPTOP_AGENT_HOST`, `LAPTOP_AGENT_PORT` (8770), `LAPTOP_AGENT_LAN_PASSCODE`, `LAPTOP_AGENT_DATA_DIR` | Loopback by default; a non-loopback bind needs a passcode. |
| **Tier choice** | `LAYA_URL`, `LAYA_API_KEY`, `LAYA_DEADLINE_MS`, `LAYA_TIER_CONTEXT` | Optional local difficulty scorer; loopback http(s) only. Unset keeps the built-in rule. |
| **Model trust** | `LAPTOP_AGENT_UNTRUSTED_MODELS` | Any of `fast`, `smart`, `ultra`, `fallback`. Unset: only the backup is untrusted; empty trusts every tier. |
| **Hosted copy** | `LAPTOP_AGENT_HOSTED=1`, `LAPTOP_AGENT_ALLOWED_HOSTS` | For a server, not a laptop: accounts only, HTTPS name only, every account personal. See [Hosting online](#hosting-online-a-few-trusted-people). |

---

## Optional extras

Heavy capabilities are opt-in; without an extra, the command returns a clear install hint
instead of failing.

```powershell
pip install -e ".[app,voice,riva,stt,transcribe,ocr,docs,browser,desktop,youtube,metrics,vision]"
python -m playwright install chromium    # for the browser extra
```

| Extra | Enables |
|---|---|
| `app` | native pywebview desktop window |
| `voice` | offline text-to-speech + speech recognition |
| `riva` | hosted NVIDIA Parakeet speech-to-text (gRPC) |
| `stt` / `transcribe` | lightweight offline Vosk / Whisper *(needs ffmpeg)* |
| `ocr` | Tesseract OCR *(needs the Tesseract program on PATH)* |
| `docs` | PDF/DOCX reading (pdfplumber, pypdf) and Word/PowerPoint output |
| `browser` | Playwright form inspect/fill · Jobright scraper · PDF export of documents and résumés |
| `desktop` | screenshots, app and media-key control |
| `youtube` · `metrics` · `vision` | transcripts · CPU/GPU stats · webcam |
| `surge` | real texts and one-time codes through Surge's SMS API (`surge-sdk`) |

---

## Web API

The page talks to a small JSON/SSE API on the same origin. Every mutation needs the
per-process token and a matching origin; with accounts, a session too.

| Route | Purpose |
|---|---|
| `POST /api/stream` · `/api/command` · `/api/agent` | A chat turn (SSE, with spoken-sentence events in voice mode) · one command (JSON) · an autonomous agent run (SSE trace) |
| `GET /api/health` · `/api/setup` · `/api/metrics` · `/api/traces` · `/api/failures` | Health · the Setup report · CPU/RAM/GPU · latency traces · the failure log |
| `/api/reminders` · `/api/schedule` · `/api/agent-runs` · `/api/agents` | Due reminders · scheduled jobs · agent-run history · the control room |
| `/api/approvals` · `/api/approve` · `/api/cancel` | Pending approval cards · answer one · stop a running turn |
| `/api/map` · `/api/trip` · `/api/notes` · `/api/vault` | Map · trip planner · the memory-vault browser |
| `/api/upload` · `/api/image` · `/api/document` · `/api/picture` | Attachments · generated pictures · generated documents · a Wikimedia Commons photo for a reply |
| `/api/recordings` · `/api/recording` · `/api/recordings/transcribe` | Save a voice note · play/download it · transcribe it on request |
| `/api/transcribe` · `/api/tts` · `/api/window` | Server speech-to-text · offline speech · native window effects |
| `/api/jobs` · `/api/pipeline` · `/api/copilot` · `/api/resume-pdf` | Job tracker · pipeline board · résumé CoPilot · PDF export |
| `/api/me` · `/api/accounts` · `/api/pair` | Who is signed in · account management (this computer only) · LAN passcode |
| `/auth/login` · `/auth/logout` · `/auth/password` · `/auth/bootstrap` · `/auth/google/*` | Sign-in, sign-out, password change, first account, Google sign-in |

---

## Project layout

```text
src/laptop_agent/
  agents/orchestrator.py     Core router: text → one tool or a streamed chat reply, built from
                             parts beside it: chat_tiers, routing, dispatch_core, dispatch_outside,
                             everyday, reminders, briefing_jobs, agent_mode, knowledge_actions,
                             tool_access, presentation (common.py holds AgentContext)
  agents/control_room.py     The specialist roster shown in the app
  supervisor.py              The rules every agent step passes: taint, trust, budgets, the breaker
  planner/                   heuristic.py (instant) · openai_compatible.py (LLM tiers) · core.py
  tools/                     One module per capability: files, file_processor, web, websearch,
                             research, news, weather, travel, email, obsidian, youtube,
                             transcribe (OCR + speech), webcam, desktop, windows, music, browser,
                             terminal, imagegen, document, calculator, units, dates, chance,
                             clock, textcard, jobright, resume_pdf
  accounts.py  sessions.py   Accounts (scrypt) · server-side sessions bound to their credentials
  access.py  google_oidc.py  What a personal account may do · Google sign-in (OIDC + PKCE)
  safety.py  approvals.py    The risk-classified gate · approval cards in the browser
  audit.py  failures.py      JSONL audit log · the log of every swallowed failure
  tracing.py  model_status.py  Per-turn latency · per-tier busy/broken health
  health.py  metrics.py      Health + the Setup report · CPU/RAM/GPU usage
  knowledge.py  embeddings.py  TF-IDF index fused with vectors (reciprocal rank fusion)
  memory.py  context.py  terms.py  Profile, facts and lists · session context · shared tokenizer
  advisor.py  reasoning.py   The `solve` advisor · autonomous plan/act/observe loop
  autopilot.py  workflows.py  tasks.py  Safe autopilot · workflows · parallel tasks
  scheduler.py  reminders.py  timeparse.py  Recurring jobs · reminders, timers, alarms · DST-safe times
  recordings.py  voice.py    Voice notes · sentence chunking and cleanup for speech
  copilot.py  jobs.py        Résumé CoPilot (ATS + grounded tailoring) · the job pipeline
  storage.py  retention.py   Atomic, locked JSON stores · cleanup of generated files
  token_vault.py  config.py  DPAPI-encrypted OAuth tokens · `.env` and settings
  selfcheck.py               The routing contract: phrasings that must reach their tools
  diagnosis.py               `diagnose`: Setup, storage, routing, failures and latency, then one call per model
  cli.py  gui.py  dashboard.py  webui.py  Front ends: CLI, Tkinter, web and native
  webui_page.py  webui_assets/  Page loader · the built pages it reads
  window_fx.py  cancellation.py  app.py  Native window effects · Stop · the one place everything is wired
  progress.py                What a slow tool is doing, for the page's live status line
ui/                          The page's source (app.html, app.css, app.js …) and build.py, which builds it
contract/                    api.json: the routes, events and headers the page and the server share
packaging/                   PyInstaller builds of JARVIS.exe (full, and small with Vosk)
docs/screenshots/            The images in this README
tests/                       Dependency-free unittest suite + opt-in Chromium suites
```

---

## Testing & CI

```powershell
python -B tests/run_tests.py                       # the whole unit suite, offline
python -B tests/run_tests.py test_planner.py       # one file
$env:JARVIS_BROWSER_TESTS = "1"
python -B tests/run_tests.py "test_browser_*.py"   # Chromium suites (needs playwright + pypdf)
```

- The runner ignores your personal `.env`, uses temporary data, blocks outbound Python
  sockets, and makes `os.startfile`, `webbrowser.open` and the volume keys inert, so on
  Windows a local run never opens a browser tab or touches the desktop.
- A failing run writes `test-failures.log` (every test id and traceback) and names it as
  the last line of output.
- **CI** runs the unit suite on Windows and Linux × Python 3.11 and 3.13 (2,900 tests), a lint
  job (`ruff format --check`, `ruff check`, `mypy`), and every Chromium suite in a separate job
  (167 tests): routing, chat, accounts and roles,
  Google sign-in against a fake Google, reminders, voice notes, layout at several sizes.
- `self check` in the app runs the routing contract against the real router: every
  phrasing in it must reach its tool, and every near miss must stay chat.

---

## Packaging (`JARVIS.exe`)

```powershell
pip install pyinstaller pywebview pyttsx3
./packaging/build_app.ps1          # full build → dist/JARVIS.exe
./packaging/build_app_small.ps1    # Vosk instead of Whisper/PyTorch: ~162 MB, boots in ~3 s
```

A single windowless executable that opens a native window (WebView2, built into Windows
11). See [packaging/README.md](packaging/README.md).

---

## Reliability notes

- **Single-user, local-first.** Mutations need the per-process token and a matching origin.
  In the web app a high-risk action raises an approval card; the CLI asks in the terminal
  and the Tkinter app in a dialog.
- **Keep the port stable** (default 8770): native chat history lives in a persistent webview
  profile keyed to it. A second instance on the same port is refused at startup.
- **Stop** cancels the backend request and prevents later steps; active model streams are
  interrupted where their socket allows. A tool already inside a blocking external call may
  finish or time out first, and completed actions are not undone.
- **Storage.** JSON stores are written atomically under file locks, keep a previous-version
  `.bak`, and preserve malformed JSON as `.corrupt-*`. Sign-in storage is the exception: it
  fails closed and is never restored from a backup, which could revive a deleted account or
  a revoked session. On Windows, a save that finds the file held open for a moment (an
  antivirus scan, the search indexer) is retried for up to a second instead of failing.
- **Stop after a slow tool.** A document or picture whose turn was stopped while the model
  worked is not saved afterwards.
- **Schedules run only while the app runs.** Due work is claimed durably before it runs; a
  crash leaves a `running` claim rather than risk a duplicate — after checking its effects,
  disable and re-enable the schedule.
- **Model health.** A busy tier is retried in 60 s; a broken one (bad key, retired model) is
  skipped for 15 minutes, survives a restart, and is named in Setup with what to change. A
  tier that has not started its answer within 12 s is treated as busy, and the next tier
  answers.
- **Job search.** Application counts exclude unsubmitted leads; résumé keyword scores are
  estimates, not an employer's ATS. Tailoring quotes only supported excerpts and real
  repository links; review cover-letter and interview drafts before use. PDF export needs
  Playwright and publishes only a verified single Letter page.
- **Owner checks still owed:** a real Google Desktop-client sign-in, a physical-microphone
  voice note and voice session, and packaged-installer runs; Jobright, email, model
  providers and camera hardware each need their own configured check.

See [REVIEW_REPORT.md](docs/REVIEW_REPORT.md) for the feature inventory, review findings,
remediation evidence and remaining limits.

---

## License

Released under the [MIT License](LICENSE).
