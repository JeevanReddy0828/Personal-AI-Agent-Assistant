# `tests/` — the unit and browser suites

## Purpose

Proof that the assistant does what it says: about 1,840 unit tests covering routing,
every tool, the stores, the web server, sign-in and the page, plus opt-in browser tests
that drive the real page in Chromium. The tests use only the standard library
(`unittest`), never touch the network or your data, and never act on the desktop.

## How it connects

`run_tests.py` is the entry point, and it isolates everything before any test runs:

- `.env` is not read, and every `OPENAI_*`, `SMTP_*`, `IMAP_*`, `GOOGLE_*`, `OBSIDIAN_*`,
  `LAPTOP_AGENT_*` … variable is removed, so no real key or mailbox is reachable.
- Sockets may only connect to localhost.
- `webbrowser.open`, `os.startfile` and the Windows media keys become no-ops (a test once
  played a real YouTube video and left the laptop's volume at 50%). Importing the harness
  (`test_orchestrator.py`, and so `test_everyday_requests.py`) does the same through
  `desktop_guard.py`, so a probe script outside the runner cannot reach the desktop either.
- The data directory and uploads go to a temporary folder deleted afterwards.
- Each test starts with no storage warnings: they are kept for the whole process and said in chat
  replies, so a file one test damages on purpose changed the replies of later ones.

Tests import the package from `src/` and build the app the same way it runs: most go
through `app.build_context()` with an isolated config and replace only the tools they need
to fake. Network and engine calls are tested through each tool's injectable backend.

## Usage

```powershell
python -B tests/run_tests.py                       # the whole suite, about 5 minutes
python -B tests/run_tests.py test_planner.py       # one file (only the FIRST argument is read)
python -B tests/run_tests.py "test_webui*.py"      # a glob
$env:JARVIS_BROWSER_TESTS="1"; python -B tests/run_tests.py "test_browser_*.py"   # browser suites
$env:JARVIS_DOCKER_TESTS="1"; python -B tests/run_tests.py test_self_patch.py   # the real sealed container
python -B tests/measure_nonstreamed_speech.py         # offline fake-TTS latency/completeness corpus
```

The browser suites need `pip install playwright pypdf` and
`python -m playwright install chromium`. A failing run also writes `test-failures.log` at
the repository root with every failing test and its traceback (the last line printed says
where), and a clean run deletes it.

The separate speech measurement uses a throwaway localhost page, intercepts `/api/tts`
with a length-scaled fake, and blocks external page requests. It makes no model or NVIDIA
call; `LAPTOP_AGENT_PORT` and `LAPTOP_AGENT_DATA_DIR` are set for its temporary instance.

Run the **full** suite before pushing changes to the orchestrator, a dispatcher,
`access.py` or `ui/src/`: their structural guards live in other files. When fixing a
bug, write the test first and watch it fail, then undo the fix again and confirm the test
catches it. CI (`.github/workflows/ci.yml`) runs the same commands on Ubuntu and Windows.

## Contents

About 110 files, one or more per area. The naming tells you where to look:

| Area | Files |
|---|---|
| Runner and repository guards | `run_tests.py`, `test_run_tests.py`, `desktop_guard.py` and `test_desktop_guard.py` (importing the harness switches off the browser, app launches and media keys), `test_page_integrity.py` (no control characters or mangled escapes in source), `test_folder_readmes.py` (every folder has a README naming each of its code files), `test_agents_md.py`, `test_packaging.py` |
| Routing and conversation | `test_planner.py`, `test_llm_planner.py`, `test_everyday_requests.py` (the routing contract and the never-crash sweeps), `test_selfcheck.py`, `test_conversation_flow.py`, `test_command_dispatch.py`, `test_orchestrator.py`, `test_context.py`, `test_monologue.py`, `test_learn.py` |
| Model tiers and reliability | `test_model_fallback.py`, `test_connections.py` (model calls reuse a kept-alive connection), `test_first_word.py`, `test_model_status.py`, `test_openrouter_fallback.py`, `test_model_pool.py` (the backup pool: daily counts, failover within a call, streams, settings, health), `test_ollama_offline.py` (every tier on the laptop's Ollama, Ollama as the offline backup, a reply from a stand-in local server), `test_failures*.py`, `test_storage_replace.py`, `test_tracing.py`, `test_reliability_regressions.py`, `test_decisions.py` (the tier pipeline: cues, Laya scores and thresholds, deadline, cooldown, follow-up context), `test_tier_pipeline.py` (the pipeline wired in: LAYA_* settings, the chat tier it picks, its trace fields), `test_tier_outcome_labels.py` (the outcome-label script in `docs/evals/`: majority of three fast answers, judge parsing, pacing and rate-limit retry, the committed labels) |
| Links you finish | `test_messaging.py`: WhatsApp/Telegram messages opened ready to send, the Google Flights link |
| Texts that really send | `test_surge_sms.py`: Surge SMS and one-time codes through a fake client with the SDK's own signatures; a missing key or a denied card sends nothing |
| Safety and accounts | `test_access.py`, `test_accounts.py`, `test_approval_gate.py` (the gate's own No, LOW, cancel and audit), `test_approvals.py`, `test_supervisor.py`, `test_supervisor_matrix.py`, `test_security_regressions.py`, `test_lan_access.py`, `test_token_vault.py`, `test_google_*.py`, `test_webui_auth.py` |
| Keys to other apps | `test_keys.py`: shortcuts and typing reach the app named or the one in use, never J.A.R.V.I.S |
| Web server and page | `test_api_contract.py` (`contract/api.json` against the server's routes and streams and the page's calls), `test_webui*.py` (one per panel or route group), `test_previews.py` (Quick look: the Word/PowerPoint reader, the inline PDF framed by this page only, every other response unframeable), `test_page_assets.py`, `test_webui_caching.py`, `test_window_fx.py` |
| Scripts | `test_codefix.py`: run a Python script, fix it from its own error, diff shown and backup kept |
| Code course | `test_course.py` (every lesson run in Python, SQLite, node and rustc prints what it claims), `test_course_visuals.py` (the stage shows what each line really does), `test_course_practice.py` (each challenge's hidden solution passes its own goals and never reaches the page; the practice SQL cannot touch a file) |
| Browser (opt-in) | `test_browser_*.py`: the real page in Chromium, including accounts, reminders, GPU status, upload previews and Quick look (`test_browser_previews.py`) and the regression screenshots in `docs/review/` |
| Plugins | `test_plugins.py`: loaded only when switched on, broken ones reported, each run at its declared risk |
| Tools | `test_<tool>.py` for nearly every tool: `test_calculator.py`, `test_units_and_dates.py`, `test_clock.py`, `test_weather.py`, `test_translate.py`, `test_travel.py`, `test_news.py`, `test_ics_calendar.py` (the iCal reader, repeats, moved instances, zones, several links and the cache, the calendar commands and briefing section), `test_websearch.py`, `test_research.py`, `test_web_targets.py`, `test_browser_tool.py`, `test_document.py`, `test_clipboard.py`, `test_workspace.py`, `test_write_up_document.py`, `test_deck_courtesy.py`, `test_imagegen*.py`, `test_image_prompts.py`, `test_webpicture.py`, `test_photo_reading.py`, `test_screen_watch.py` (looking behind the app, live screen watching), `test_windows.py`, `test_music*.py`, `test_terminal_tool.py`, `test_email_tool.py`, `test_email_search_phrasing.py`, `test_obsidian.py`, `test_youtube.py`, `test_transcribe.py`, `test_video.py`, `test_hosted_mode.py`, `test_deploy_files.py`, `test_webcam.py`, `test_file_*.py`, `test_forecast*.py`, `test_diagnostics_tool.py`, `test_breakdown.py` |
| Health | `test_health.py`, `test_setup_report.py`, `test_diagnosis.py` (the self-diagnosis), `test_metrics.py` |
| Laptop controls | `test_system.py`: lock, power, brightness, wallpaper, processes, Settings |
| Stores and memory | `test_knowledge*.py`, `test_embeddings.py`, `test_terms.py`, `test_reminders.py`, `test_reminder_delivery.py`, `test_alarm_skip_timer_pause.py` (one day off a repeating alarm; a paused timer is due nowhere), `test_store_unreadable.py` (a store whose file could not be read is never saved over), `test_scheduler*.py`, `test_timeparse.py`, `test_daylight_saving.py`, `test_retention.py`, `test_backup.py` (a snapshot keeps the data and never a credential; a same-size edit is refused; restore into an empty folder only), `test_personal_life.py`, `test_briefing.py` |
| Learning from corrections | `test_corrections.py`: what counts as one, that it is kept, sent with that question again and not with others, and what is refused |
| Fixing itself | `test_self_patch.py`: a patch the app writes for a bug of its own is refused, proved, shown and branched; its real-container tests need Docker and `JARVIS_DOCKER_TESTS=1`. `test_own_repair_*.py`: the tests such patches bring with them |
| Autonomy and jobs | `test_repair.py` (a failed request is diagnosed, repaired once and said; jobs and refusals never are), `test_reasoning.py`, `test_multi_agent.py`, `test_agent_limits.py`, `test_autopilot.py`, `test_workflows.py`, `test_telegram_bridge.py` (Telegram: only the allowed chat, approval taps through the gate, CRITICAL never asked from the phone, phone turns ask the phone and page turns the page, reminders pushed once, voice notes, started beside the app but never hosted, the Setup row), `test_mcp_server.py` (J.A.R.V.I.S as an MCP server: the handshake, errors, one message per line, the direct tools, approvals asked by elicitation and only an explicit Approve a yes, shell never asked, the role), `test_skills.py` (skills saved from runs: which steps are kept, replay through the gate, plain-word phrases and scheduling, personal accounts refused, the Skills panel's `/api/skills`), `test_tasks.py`, `test_advisor.py`, `test_control_room.py`, `test_jobs.py`, `test_copilot.py`, `test_jobright.py`, `test_watch.py` |
| Analytics | `test_forecast.py`, `test_analytics_diagnostics.py` |
| Voice | `test_voice.py`, `test_webui_voice*.py`, `test_recordings.py`, `test_riva_deadline.py`, `test_nvcf.py` (looking up a retired Riva function id), `test_tts_engine.py` (the hosted Magpie voice and its offline fallback), `test_spoken_*.py`, `test_wake.py`, `test_browser_wake.py`, `test_hotkey.py`, `test_browser_push_to_talk.py`, `test_spoken.py`, `test_browser_greeting.py` |
| Files on disk | `test_fileops.py`: move, copy, rename, delete to the Recycle Bin, undo |
| `data/` | Shared fixtures; see its README. |
| MCP | `test_mcp.py`: a real MCP server subprocess - start asked once, calls at the declared risk, paging, stray lines |

`test_everyday_requests.py` also defines `Everyday`, a harness that wires the whole app with
every outside effect faked; reuse it to probe how a sentence is handled end to end.

`agent_patches.py` defines `patch_agents(original, new)`, which replaces an object (the clock,
`battery_status`) in every `agents/` module that holds it. Use it instead of patching
`laptop_agent.agents.orchestrator.<name>`, which misses code that has moved to another module.

## Read next

- `docs/design/testing.md` → "The runner makes `os.startfile` … inert" and "A failing run
  writes `test-failures.log`".
- `AGENTS.md` → "Testing and verifying".
