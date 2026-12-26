# `laptop_agent` — the J.A.R.V.I.S package

## Purpose

Everything the assistant is: the interfaces you talk to (terminal, web page, desktop
window), the orchestrator that decides what a sentence means, the tools that act on the
laptop or the web, and the stores that remember things between runs. It is pure Python 3.11+
with **no required dependencies**: anything heavy (browser automation, OCR, speech, Office
files) is an optional extra, and a tool whose extra is missing returns a clear failure with
the install command instead of crashing.

## How a request travels

```
 you ──> cli.py / webui.py (+ webui_page.py, webui_assets/) / dashboard.py
            │   the web server also signs you in (accounts, sessions, access)
            ▼
 agents/orchestrator.py  AgentOrchestrator.handle(text, history)
            │  1. a direct command ("remind me …", "read file …")   -> its tool
            │  2. otherwise the instant router  planner/heuristic.py
            │  3. otherwise the language-model router  planner/openai_compatible.py
            │  4. otherwise a chat answer from the model tiers (fast → smart → ultra)
            ▼
 tools/*  (each returns a ToolResult; anything risky asks first through safety.ApprovalGate)
            │
            ▼
 stores: memory, reminders, scheduler, knowledge, jobs, traces … (all written via storage.py)
```

`app.py` builds the one `AgentContext` that hands every tool and store to the orchestrator;
it is the only place they are wired together.

## Usage

```powershell
$env:PYTHONPATH="src"
python -m laptop_agent.cli               # terminal chat
python -m laptop_agent.webui             # web app on http://localhost:8770
python -m laptop_agent.webui --desktop   # the same app in its own window
```

Installed as a package, the same entry points are `laptop-agent`, `laptop-agent-deck`
(desktop window) and `laptop-agent-dashboard` (the Tkinter HUD). Settings come from
environment variables or a `.env` file read by `config.py`. A second, throwaway instance
needs **both** `LAPTOP_AGENT_PORT` and `LAPTOP_AGENT_DATA_DIR`, or it writes into your real
data.

## Contents

### Interfaces
| File | What it does |
|---|---|
| `cli.py` | Terminal REPL; also prints reminders as they fall due. |
| `webui.py` | The stdlib HTTP server behind the web and desktop app: chat streaming, approvals, sign-in, LAN mode, every `/api/...` route. |
| `webui_page.py` | Reads the built pages in `webui_assets/` that the server sends (source: `ui/src/`). |
| `dashboard.py` | Tkinter "HUD" desktop dashboard (`laptop-agent-dashboard`). |
| `gui.py` | An older, simpler Tkinter window; run directly with `python -m laptop_agent.gui`. |
| `window_fx.py` | Transparency and always-on-top for the desktop window (Windows only, no-op elsewhere). |
| `wake.py` | "Hey Jarvis": whether a clip opens with the wake word, decided by local Whisper behind `/api/wake`. |
| `spoken.py` | A spoken turn: the conversational style, the ~45-word spoken budget with "The rest is on screen.", and the greeting. |
| `voice.py` | Text-to-speech, and cleaning a reply so it can be spoken (no URLs or code read aloud). |
| `hotkey.py` | The desktop window's global push-to-talk key, Ctrl+Alt+J, through RegisterHotKey on its own thread. |
| `recordings.py` | Saving voice recordings the user asked for, separate from throwaway speech clips. |

### Wiring and settings
| File | What it does |
|---|---|
| `__init__.py` | The package version (`__version__`). |
| `app.py` | `build_context()` wires every tool and store; `build_orchestrator()` adds the model tiers. |
| `config.py` | `AppConfig` and `load_config()`: reads environment variables and `.env`. |

### Deciding and answering
| File | What it does |
|---|---|
| `agents/` | The orchestrator (routing, dispatch, chat) and the specialist roster. See its README. |
| `planner/` | The instant router and the language-model client. See its README. |
| `context.py` | Turns the chat transcript into the context block every model call sees; resolves "this" in follow-ups. |
| `course.py` | The Code page's course: Python, SQL, Rust and JavaScript lessons from basics to advanced, and the `/api/course` payload. |
| `course_practice.py` | Each lesson's teaching text and its practice challenge (task, goals, hints; the solution stays on the server). |
| `course_visuals.py` | What each lesson line does, for the page's stage (Python traced, SQL run on SQLite, JS and Rust scenes), and the sandboxed practice SQL runner. |
| `model_status.py` | Which model tier is healthy, busy or misconfigured; survives restarts for broken tiers. |
| `model_pool.py` | The backup tier as a pool of free providers tried in order, each with a daily request allowance. |
| `decisions.py` | Picks the starting chat tier in a fixed pipeline: context, explicit cues, an optional Laya difficulty score under a 250 ms deadline, then the heuristic. |
| `advisor.py` | `solve <problem>`: a researched, structured recommendation. |
| `reasoning.py` | The autonomous agent loop (plan, act, observe, re-plan) behind agent mode. |
| `autopilot.py` | A fixed plan limited to safe read-only commands. |
| `mcp_server.py` | `python -m laptop_agent.mcp_server [project folder]` (or `laptop-agent-mcp`): J.A.R.V.I.S as an MCP server over stdio for Claude Desktop or an IDE. Tools `ask_jarvis`, `reminders`, `add_reminder`, `calendar`, `search_knowledge`, each one request through `handle()`, as a `personal` account (LAPTOP_AGENT_MCP_ROLE=dev for the owner). Reads run; a HIGH step is put to the person in the client as an Approve question (MCP elicitation) when the client can ask, else refused; CRITICAL is never asked. `--config` prints the Claude Desktop entry. |
| `telegram_bridge.py` | Talk to J.A.R.V.I.S from Telegram: started by the web app when TELEGRAM_BOT_TOKEN is set (`python -m laptop_agent.telegram_bridge` runs it alone). Long-polls, so no open port; answers only TELEGRAM_ALLOWED_CHAT_ID; a HIGH action from the phone asks the phone with Approve/Deny (`routed`, while the page's turns ask the page), CRITICAL is refused from the phone; due reminders are pushed to the chat; voice notes go through ffmpeg and the app's speech-to-text. Never on a hosted copy. |
| `workflows.py`, `tasks.py` | History of multi-step workflows and parallel task batches. |
| `skills.py` | `skill save/run/forget <name>`, `skills`: the steps that worked in the newest agent run or workflow, kept by name and replayed as a workflow (each step asks again at its own risk; developer-only). `said()` reads plain words: "run my morning routine" (only a saved name), "... every day at 8am" (a scheduled `skill run`), "save that as a skill called ...", "what skills do I have". The Skills panel lists them with Run and Forget. |
| `cancellation.py` | Cooperative Stop: long work checks it and ends cleanly. |
| `connections.py` | Kept-alive connections for model calls, so each call after the first skips the TCP and TLS handshake. |
| `previews.py` | Quick look inside a generated Word or PowerPoint file: its paragraphs or slide text, read with the standard library (zip + XML, each part capped), for `/api/document/preview`. |
| `progress.py` | A slow tool's fixed status line ("Writing the document"), streamed to the page while it runs. |
| `tracing.py` | Per-turn timings (never the text) for `latency` and `/api/traces`. |
| `failures.py` | Every swallowed error is recorded here (`failures`, `/api/failures`). |
| `ollama.py` | Ollama on this laptop: whether it answers and which models are pulled (`/api/tags` on loopback), for Setup's "Offline models" row and a failed turn's "start Ollama" / "pull the model" reply. |
| `nvcf.py` | Finds the current function id of a hosted NVIDIA speech model (Parakeet, Magpie, translation) when the pinned one answers NOT_FOUND: one lookup by exact name, one retry. |
| `selfcheck.py` | `selfcheck`: does routing actually reach the right tools? |
| `diagnosis.py` | `diagnose` ("what's wrong with you", Setup's Run diagnosis): Setup, storage, routing, caught failures and response times, plus one live call to each model tier and a web search. |

### Safety, accounts and sign-in
| File | What it does |
|---|---|
| `safety.py` | `RiskLevel` and `ApprovalGate`: risky actions must be approved. |
| `approvals.py` | Lets the web page answer an approval request (the card you click). |
| `supervisor.py` | Checks every step of every agent of a run before it runs: asks, refuses or stops the run (and its delegated agents), with a trip breaker. |
| `access.py` | What a `personal` account may not do, checked per request. |
| `accounts.py`, `sessions.py` | Accounts (scrypt passwords, roles) and server-side sessions. |
| `google_oidc.py` | "Sign in with Google" identity check; keeps no mailbox tokens. |
| `token_vault.py` | Encrypted (DPAPI) storage for email OAuth tokens. |
| `audit.py` | Append-only log of every approval decision and of sign-in events. |

### Memory, knowledge and storage
| File | What it does |
|---|---|
| `memory.py` | Facts about you, notes and lists ("add milk to my shopping list"). |
| `knowledge.py` | Your indexed documents: TF-IDF search plus vectors, and question answering. |
| `embeddings.py` | Semantic vectors for `knowledge.py`; falls back to keywords when offline. |
| `backup.py` | One verified archive of memory, reminders, lists and generated files, never credentials, and only the newest five kept; `backup` in the app, and `laptop-agent-backup create|verify|restore` for a restore into an empty folder. The approval card, the app's reply and `create`'s output all say which archives are kept. |
| `terms.py` | The one word and sentence splitter all retrieval code shares. |
| `storage.py` | Atomic, locked JSON files; every store above writes through it. |
| `retention.py` | Trims generated images, documents and uploads so they do not grow forever. |

### Everyday
| File | What it does |
|---|---|
| `corrections.py` | "That's wrong, it's X": what the user corrected, kept in their words and sent along when a similar question comes; `corrections` lists them. |
| `repair.py` | What a failed request gets: one retry on the next model, a missing package installed after a card, or a write-up of the bug or missing ability; `repairs` lists them. |
| `self_patch.py` | `repair fix <n>`: a model writes a fix for a bug of this app's own, it is proved in the sealed container, and the owner reads it; `repair apply <n>` puts it on a branch. Never merged, pushed or loaded. |
| `sandbox.py` | The sealed container that generated code runs in: Docker, no network, none of the laptop's files, no keys. No container, no run. |
| `reminders.py` | Reminders and timers; the interfaces deliver them when due. |
| `briefing.py` | The daily briefing's format ("set my briefing to weather, AI news and reminders") and how its sections read. |
| `scheduler.py` | Recurring jobs ("every weekday at 8"), run by the web server's ticker. |
| `timeparse.py` | "6pm", "tomorrow at 9", "in 20 minutes" → an exact time on this laptop's clock. |

### Jobs
| File | What it does |
|---|---|
| `jobs.py` | The job-application tracker and its pipeline stages. |
| `copilot.py` | ATS scoring and grounded resume/cover-letter tailoring. |

### Health
| File | What it does |
|---|---|
| `health.py` | `/api/health` and the Setup panel: what is ready and what to install or set. |
| `metrics.py` | CPU, memory, GPU and battery readings for the status drawer. |

### Sub-folders
`agents/`, `analytics/`, `planner/`, `tools/` and `webui_assets/` each have their own
README.

## Read next

- `CLAUDE.md` at the repository root for the rules (zero required dependencies, the approval
  gate, `ToolResult`, injectable backends), and `docs/design/` for the reasoning behind each
  subsystem.
- `ERRORS.md`: start at its symptom index when something misbehaves.
- `tests/README.md`: how to run the suite and where each area is tested.
