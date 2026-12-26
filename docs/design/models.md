# Model tiers and the chat prompts

Tiers, reply length, failure classification, persistence of broken tiers, and what the chat tier is told.

Moved unchanged from `CLAUDE.md` on 2026-10-06, when CLAUDE.md was cut to its core. Section headings below are the original ones.

---

## LLM brain — tiered models

Configured via env / `.env` (auto-loaded by `config.py`). Pick by task complexity:
- `OPENAI_MODEL` — fast/simple (e.g. `meta/llama-3.1-8b-instruct`)
- `OPENAI_SMART_MODEL` — complex (`nvidia/llama-3.3-nemotron-super-49b-v1`)
- `OPENAI_ULTRA_MODEL` — very complex (`nvidia/nemotron-3-ultra-550b-a55b`)
- `OPENAI_VISION_MODEL` — screen/images (`nvidia/nemotron-3.5-super-vl-120b-a12b`, the video
  model; `meta/llama-3.2-11b-vision-instruct` was retired on 2026-11-05 and answers HTTP 410.
  Measured: 38 s for one 1024px picture, inside the call's 66 s socket timeout on NVIDIA's host, which
  `_deadline` derives from its 2,048-token cap)
- `OPENAI_IMAGE_MODEL` — text-to-image (`black-forest-labs/flux.2-klein-4b`), plus
  `OPENAI_IMAGE_KEY`, `OPENAI_IMAGE_BASE_URL` (default
  `https://ai.api.nvidia.com/v1/genai`) and an optional second model tried when the
  first is queued: `OPENAI_IMAGE_FALLBACK_MODEL` / `OPENAI_IMAGE_FALLBACK_KEY`. The
  model id is part of the **path**, not the body, and this is a **different host from
  chat** — never point `OPENAI_BASE_URL` at it, or every chat turn breaks. The fallback
  gets half the primary's timeout so a double failure doesn't double the wait.
  Measured on the free tier: klein answers in ~2s, `flux.1-schnell` times out at 90s on
  its own key, and `nemotron-3.5-lightning-30b-a3b` takes 6-14s per chat turn against
  0.5-1.5s for `nemotron-3-super-120b-a12b` — so super stays on the fast tier.
- `OPENAI_BASE_URL` (NVIDIA: `https://integrate.api.nvidia.com/v1`), `OPENAI_API_KEY`

The ultra tier is treated as an NVIDIA **reasoning** model: its provider is built with
`reasoning=True` so `answer()`/`stream_answer()` send `chat_template_kwargs.enable_thinking`
and read the separate streamed `reasoning_content`. It is never part of the answer; the page
asks for it (`stream_answer(thoughts=True)`) and shows it in a Thinking block (web-ui.md,
"Live thinking"), and every other caller never sees it. Routing and narration stay thinking-OFF for speed/clean JSON. `answer()` takes a
`max_tokens` param so long outputs (a full resume, 8000) aren't truncated at the chat default.

**How long a reply may run** (`OPENAI_MAX_OUTPUT_TOKENS`, `max_output_tokens` on the provider).
Streamed chat was capped at 2,048 tokens: a long answer stopped after 701 words, mid-table, and
the stream never read `finish_reason`, so nothing said it had been cut. Every NVIDIA model here
accepts `max_tokens` up to 65,536 (measured on super, ultra and vision), so on NVIDIA's host the
cap is 16,384 for streamed chat and 4,096 for `answer()` and agent turns. A **streamed** reply
that still ends on `length` says so, once, after a real answer only (a reply that was all hidden
reasoning stays empty, so the tier ladder still falls back), with an open code block closed
first; `answer()`, documents and agent turns still end silently on `length`, and no note ever
goes into a generated file. Elsewhere, including the OpenRouter fallback, the old caps stay unless
the variable is set: a cap the endpoint rejects is a 400, which marks the tier broken. A
non-streamed call waits `max(timeout, 15 + max_tokens/40)` s, capped at 300: at 66 tokens a
second a 4,096-token reply outlasts the fast tier's 45 s, and a timeout reads as busy. That is
the socket timeout of each attempt, not a total wall-clock deadline, and ultra keeps its 420 s
(Codex's review of #177).

**Never send `reasoning_budget`.** NVIDIA's endpoint moved to the V2 model runner and
rejects it — `HTTP 400 ValueError: thinking_token_budget is not yet supported by the V2
model runner` — on *every* ultra turn. Since an empty answer counts as congestion, the tier
degraded down on every request and health reported `ultra: degraded`, so an invalid
parameter was indistinguishable from a busy model. `OPENAI_REASONING_BUDGET` (default 16384)
now only sizes `max_tokens` locally, which is all it was ever needed for. Measured: with the
parameter every call 400s; without it the same question answers correctly and still returns
`reasoning_content`. `kimi-k3` rejects it too, with a different message, so this holds for
any future ultra model.

**`/v1/models` is a catalog, not an entitlement list.** It advertises 80 models on this
account and most are not callable: `llama3-chatqa-1.5-70b`, `codestral-22b`, `gemma-3-12b`,
`nemotron-4-340b`, `llama-3.1-nemotron-ultra-253b`, `nemotron-nano-3-30b`, `gemma-3-4b`,
`mistral-nemo-12b`, `minitron-8b`, `nemotron-51b`, `zamba2-7b`, `cosmos-reason2` and
`phi-3-vision` return **404**; `llama-3.2-90b-vision`, `llama-guard-4-12b` and
`mistral-nemotron` time out. Reachable and measured: `nemotron-3-super-120b` 1.7s,
`nemotron-3-ultra-550b` 20s, `nemotron-parse` 2.6s, `nemotron-3.5-content-safety` 0.2s,
`kimi-k3` 2.9s short / 61s hard, `deepseek-v4-pro` 10–21s. Call a model before wiring it in.
There are **no rerankers** on this account, and `riva-translate-4b-instruct-v2` answers in
0.5s but ignores its target language through this endpoint (four conventions produced
Japanese, Russian, an echoed tag and Dutch for a Telugu request) — it needs Riva gRPC like
Parakeet does. Pace live measurements ~12s apart: twelve turns back to back trip the 60s
degradation cooldown on all four tiers, after which `_route` stops consulting the LLM and
the measurement describes the throttle instead of the change.

Chat escalates fast→smart→ultra by `_complexity`, and **degrades gracefully**: if a
higher tier is congested/unreachable (its `answer`/`stream_answer` yields nothing)
the orchestrator falls back to the next tier down, tags the reply
(`degraded=True` in data, plus `planner.requested_model` vs `planner.model`) with a
short "_my smart model was busy_" note, and records the outcome in
`orchestrator.model_status` (`model_status.py`, thread-safe per-tier ok/degraded).
`health.system_health` surfaces this as `llm.tiers` + `llm.degraded_tier`, and the
web pill shows "smart/ultra model busy" while the fast tier stays healthy.

### Choosing the tier: a fixed pipeline

`decisions.TierDecider` picks the starting tier in four steps, always in this order:
`context`, `explicit_cue`, `laya`, `heuristic`. `context` finds the previous user request and
marks a short reply (six words or fewer) as a follow-up. `explicit_cue` sends a message that
asks for depth ("think hard", "step by step", "in depth") straight to ultra. `laya` asks a
Laya server how hard the request is. `heuristic` is `_complexity`, today's rule, and the
answer whenever Laya is absent, slow or wrong. With `LAYA_URL` unset there is no pipeline:
`_complexity` alone decides, exactly as before.

- **Laya's answer is a score, not a tier.** The server scores a preset difficulty question
  from 0 to 3, and the thresholds (1.55, 2.05) turn it into fast, smart or ultra. The
  confirmation run chose them on 120 fresh requests: 62.5% of tiers right against 50.8% for
  the heuristic (`docs/evals/tier_choice_confirm.md`; the proposal is
  `docs/laya-decision-model.md`).
- **The deadline is 250 ms.** A call that fails, answers without a score or runs past the
  deadline is recorded in `failures` and starts a 60 s cooldown, during which the `laya` step
  is skipped and the heuristic answers. One success clears it. A `LAYA_DEADLINE_MS` of zero
  or less is recorded and replaced by 250.
- **A request over 2,000 characters never reaches Laya.** Laya was measured on requests of
  about 250 characters or fewer. A pasted document could miss the deadline and cool Laya down
  for every turn after it, so the heuristic decides it instead, with no cooldown. For the same
  reason, a previous request is prepended only while the two together stay within the cap.
- **`LAYA_URL` must be a loopback http(s) address, and redirects are refused.** urllib would
  copy the `Authorization` header onto a redirect, carrying `LAYA_API_KEY` past the loopback
  check, so a 3xx counts as a failed call.
- **The context step is computed but not used for the decision** unless `LAYA_TIER_CONTEXT`
  is on, which prepends the previous request to a follow-up before it is scored. That effect
  is not measured yet, so it stays off.
- **Why plain Python in LangGraph's shape.** Each step takes the state and returns updates,
  and an edge table names the next step, so the graph is data and `TierDecider.mermaid()`
  draws it. LangGraph itself would add 39 packages against the zero-dependency rule and
  leave two pipelines to keep in step. UTCP and MCP choose tools, not a model tier at run
  time, and an MCP call asks for approval every time. LangGraph is worth reconsidering only
  for agent mode.
- **The trace records which step decided** (`tier_source`: cue, laya or heuristic, plus the
  time spent) and `/api/health` shows `tier_decider`.

Running the server (in its own virtual environment, `pip install "laya[serve]"`):

```powershell
$env:LAYA_HOST="127.0.0.1"; $env:LAYA_MODELS="english"; $env:LAYA_DEVICE="cuda"; laya-serve
```

Then put `LAYA_URL=http://127.0.0.1:8000` in the app's `.env`. `laya-serve` binds `0.0.0.0` by
default, so `LAYA_HOST=127.0.0.1` is required to keep it off the network. With the GPU off
(Armoury Crate Eco mode) the model runs at CPU speeds, the 250 ms deadline is missed on most
turns and the heuristic decides them.

| Setting | Default | Meaning |
|---|---|---|
| `LAYA_URL` | unset | Base URL of the Laya server; must be a loopback http(s) address, anything else is refused and recorded. Unset keeps today's heuristic. |
| `LAYA_API_KEY` | unset | Sent as a Bearer token on every call when set. |
| `LAYA_DEADLINE_MS` | 250 | How long the `laya` step may take before the heuristic answers. |
| `LAYA_TIER_CONTEXT` | off | Score a follow-up together with the request before it. |

### Offline on Ollama

`LAPTOP_AGENT_LLM_PROVIDER=ollama` points every chat tier at Ollama's OpenAI-compatible API
on the laptop, so the hosted provider's code path is reused unchanged. `config._offline`
builds it:

- **Where Ollama is:** `OLLAMA_BASE_URL`, else Ollama's own `OLLAMA_HOST`, else
  `http://localhost:11434/v1` (`config.ollama_base_url`). The first live run missed a laptop whose
  Ollama had been moved to port 11435 with `OLLAMA_HOST`, and called it "not running".
- **Hosted model names are not carried over.** `OPENAI_MODEL=nvidia/...` would not exist on
  Ollama, so the tiers read `OLLAMA_MODEL` (default `llama3.2`) and `OLLAMA_SMART_MODEL`; there
  is no ultra or video tier offline, and vision needs `OLLAMA_VISION_MODEL`.
- **The hosted key never goes to the laptop's server.** Ollama ignores the key, so a
  placeholder is sent. Semantic search shares the chat host, so it runs only with
  `OLLAMA_EMBED_MODEL`; without one it falls back to keywords.
- **Ollama can also be the backup that still answers offline:** `ollama` is a known pool
  member with no key and no daily cap, so `LAPTOP_AGENT_BACKUP_POOL=openrouter,ollama` keeps
  chat alive when the internet is down.
- **When no tier answers and the chat model is Ollama, the reply names the fix** (`ollama.py`,
  reading Ollama's `/api/tags` on loopback): "Ollama isn't running … start the Ollama app", or
  "the model … isn't pulled yet. Run `ollama pull …`", instead of "couldn't reach any model".
  A hosted provider keeps the general wording and Ollama is never asked.
- **Setup has an "Offline models" row only when Ollama is configured** (the chat model or a
  backup member): ready, not running, or the model not pulled. Like every Setup hint it names
  the variable (`OLLAMA_MODEL`), never the model id.

Tried live on this laptop (2026-12-09) with `llama3.2` pulled: as the chat model it answered in
about nine seconds on the CPU path, and as the backup it answered while the hosted endpoint was
dead. A 3B model is weak at the chat prompt's formatting (it added a picture block and an
invented licence line to a one-line answer); pick a larger `OLLAMA_MODEL` if that matters.

### The backup as a pool of free providers

`LAPTOP_AGENT_BACKUP_POOL=openrouter,groq,cloudflare` turns the backup tier into a
`model_pool.ModelPool`. Unset, the backup is the single OpenRouter provider as before.

- **Each call goes to the first member that is healthy and has requests left today**, and a
  member that fails hands the **same call** to the next. The tier itself records a failure only
  when every member failed, so the ladder, health, Setup and `diagnose` still see one backup
  tier labelled `openrouter`. A member's health lives in the pool's own `ModelStatus`, with the
  same busy (60 s) and broken (900 s) cooldowns as a tier.
- **The pool is broken only when every member it tried is broken.** Reporting the last
  member's reason made a busy OpenRouter plus a mistyped Groq key cool the whole backup for 15
  minutes. When every member is broken and cooling down, the pool still says broken, naming one,
  and `diagnose` names that member's own settings (`GROQ_API_KEY`), not OpenRouter's.
- **A member that raises is a failed member.** A dropped connection (`RemoteDisconnected`) is
  not a URLError and escapes the provider; it is recorded and the next member is asked.
- **Members do not retry a 429** (`POOL_RETRY_STATUSES`): the provider counts each retry against
  the free allowance, and the next member is the better retry. The main tiers keep theirs.
- **A daily allowance is not busy-for-a-minute.** OpenRouter's free models allow 50 requests
  a day (1,000 after $10 of credit), Groq's 1,000 requests and 200K tokens. Retried every 60 s,
  a used-up member would add a failing round trip to every backup turn until midnight, so
  `QuotaLedger` counts **every attempt** per member per UTC day (OpenRouter counts failed ones
  too), keeps the count in `model_pool.json` under the data folder so a restart does not forget
  it, and skips a member at its allowance until the day turns. "Nothing usable" is reported as
  busy, never broken: it recovers on its own.
- **A stream stays with the member that started it, and is not handed on after 12 s**
  (`HAND_ON_SECONDS`, equal to `FIRST_WORD_SECONDS`): by then the chat has left the tier, and the
  stream is only read to its end in the background, so the next member's request would buy an
  answer nobody sees. Within that time a member that never yields hands the
  stream on; one that yielded and then dropped is re-raised, because what the user saw cannot be
  continued by another model. A member that only thought aloud ends the pool's turn and the
  ladder moves on, as it would for a tier.
- **A model override is not passed to a member**: a model id belongs to one provider.
- **Every member is the backup tier for trust**: untrusted by default, it may read and compute,
  never act (`test_a_step_from_a_backup_pool_member_may_not_act`).
- **Health shows names and states only** (`llm.backup_pool`: name, state `ok`/`degraded`/
  `broken`/`exhausted`/`unknown`). It is served without a token, also on the LAN, so no counts,
  keys or model ids. The count is checked and spent in one step (`try_spend`), so two turns at
  once cannot both take a member's last request.
- **Known limits.** The count is the pool's own: requests made with the same key elsewhere,
  and retries of a 5xx, are not counted, so a provider can refuse before the count says so;
  that member then cools down as busy. Cloudflare meters compute, not
  requests; its 70 is an estimate at about 3,000 tokens in and 500 out. Tokens are not counted
  yet, so Groq's 200K-token cap shows up only as its 429. The 12 s first-word deadline covers the
  whole pool, so a member that hangs leaves the next one less time, and after it none.

**A tier that is loaded and a tier that is misconfigured are different facts.** The whole
fallback ladder used to decide from `bool(reply)`, and a retired model id (HTTP 410), a
rejected key (401), a model the account cannot call (404), a refused parameter (400) and a
genuinely overloaded endpoint (503) all arrive as the same empty reply. So a permanent
misconfiguration was retried every 60s forever and reported as *busy* - advice to wait, for
something that never recovers. ERRORS.md records that costing real time twice.
A **slow** tier counts as busy too: a streamed reply that has not started within `FIRST_WORD_SECONDS` (12s,
`agents/chat_tiers.py`) is left for the next tier and recorded `DEGRADED`, so the next turns skip it for the
cooldown. On 2026-11-11 the fast and smart tiers took 23-30s to start, and nothing moved on because a slow tier
never failed. The stream is read on its own thread; once the first word is in there is no deadline. On the page a
reasoning delta counts as that first word (2026-12-03): the user is watching the model think, not a blank reply.
`classify_failure` splits them: `DEGRADED` (429/503/timeout/network, 60s cooldown) from
`BROKEN` (400/401/403/404/410/422, 900s, and wording that names the model to change).
`ModelStatus.record(tier, ok, reason=, detail=)` keeps the reason, `broken_tiers()` and
`reason()` read it back, and `/api/health` exposes `broken_tiers` + `tier_reasons` beside
the existing `degraded_tier`. Three rules this must keep: an **unexplained** failure stays
`DEGRADED`, because guessing "broken" would stop trying a tier that was only having a bad
minute; `BROKEN_COOLDOWN` is long but **not** forever, since a key can be fixed while the
app runs and a tier never retried can never be seen to recover; and the state string stays
`"degraded"` - health, the web pill and the tests all read it, and `broken` is new
information rather than a rename. The provider reports why through an optional
`on_failure` **callback argument**, never a field on the provider: one provider serves
every request thread. A caller that passes no sink behaves exactly as before, which is why
the advisor, the document tool and the copilot needed no change. A caller that **records**
the outcome must pass one: the keep-warm `ping` did not, so every failed ping was recorded
as busy and demoted a tier a chat turn had found broken. `plan()` reports why on the
decision it returns (`PlanDecision.failure`; a decision belongs to one call, so this is
safe where a provider field is not), and the non-streaming fallback records it: that
branch runs only when the route failed, and it marked a retired model id busy.

**Model calls reuse their connection** (`connections.py`). `urllib.request.urlopen` sends
`Connection: close`, so the routing call and the chat stream after it each paid a new TCP and TLS
handshake to the same host: about 120 ms each, against 30 ms for a request on a kept connection
(measured 2026-11-22). `connections.urlopen` takes the same `Request`, raises the same `URLError`
and `HTTPError`, and gives a connection back to a per-host pool only when its body was read to the
end; the stream drains the few bytes after `[DONE]` for that. A connection idle past 50 s, one the
server has closed, or one with a body still coming is never reused, and a request that fails on a
reused connection goes once more on a new one. Behind a proxy it is urllib's own. Tests stub
`connections.urlopen`, not `urllib.request.urlopen`.

**Broken tiers survive a restart; busy ones do not.** `ModelStatus(path)` writes
`data_dir/model_status.json`, so a retired model id or a rejected key is still known at
startup instead of being rediscovered by failing a real chat turn while the user waits.
Four decisions hold it together. Only `BROKEN` is written - reachability is ephemeral, and
persisting "busy" would skip, at tomorrow's startup, a tier that was merely loaded for a
minute yesterday. The file stores **wall clock, never `time.monotonic()`**, which counts
from a point that restarts with the process: a persisted monotonic stamp compared against a
fresh clock puts the cooldown anywhere between instantly-expired and centuries, so `_load`
reconstructs the *remaining* wait from elapsed real time. The knowledge persists but the
blocking does not outlive its cooldown, so a key fixed while the app was closed is proved
on the next turn and the record clears on the first success. And the write happens only
when the broken set changes, so an ordinary chat turn costs no IO.

**The orchestrator has one `data_dir`, and everything it persists goes through it** -
traces, tier health, generated images, generated documents. It is a constructor parameter,
not `load_config()` at each use: that reads the process-wide config, so under the test
runner every orchestrator shared one directory. A tier one test recorded as broken was
still broken for the next, and generated files landed wherever the running app keeps its
own - which is how 300 traces from a test run ended up in the live `.agent_data`. Persisted
state that ignores its caller's own config is shared state. One handle means the next store
added needs no parameter of its own, and
`test_everything_persisted_lands_in_the_given_data_dir` sweeps the process-wide directory
for anything that escaped, so the guard covers stores that do not exist yet rather than
today's four.

After all primary (e.g. NVIDIA) tiers, an optional **cross-provider fallback** is
tried: `OPENROUTER_API_KEY` (+ `OPENROUTER_MODEL`, default a free model;
`OPENROUTER_BASE_URL`) builds an OpenRouter planner (`app._build_openrouter_planner`,
passed as `AgentOrchestrator(..., fallback_planner=…)`). Since OpenRouter is a
different backend, it can answer when NVIDIA is throttled; its reply is tagged
`model="openrouter"` / degraded with a "_backup model_" note and tracked as the
`openrouter` tier in `model_status`/health. Absent the key it's simply skipped.

**What the user corrects is sent with that question again** (`corrections.py`, 2026-12-25; Jeevan: "the output
it gets should be resent to its own model"). The hosted models cannot be trained from here, so what changes
is what the app sends them.

- **In:** a whole message such as "that's wrong, it's 7 days" after a chat answer, or `correction add <question>
  :: <answer>`. The user's words are kept as typed; no model decides what was wrong or right. The page's
  "Correct this answer" button only starts the sentence. The reply says what was kept and how to undo it.
- **Not kept, with the reason said:** an answer that came from a tool, a question looked up on the web each time,
  a follow-up that says nothing alone ("and in Austria?"), a secret, anything too long. A question some tool has answered
  since the app started counts as a tool's (`_answered_by_tool`), whichever router picked it. A job never keeps one.
- **Routing:** a correction of a chat answer is never given to the model router, which live made `forget correction 1`
  of one; and a question a correction answers goes to chat, not to a tool the router would pick.
- **Out:** `_facts(command)` adds at most one under `FACT`, only for a chat answer. A web-grounded answer never gets
  one, so an old correction cannot beat a live result. A reply the router wrote is not used when one applies,
  because the router was not told.
- **Finding it** takes two steps. A distinctive word in common proposes up to two; an everyday one ("time", "best")
  is not enough. Then the smart model says in one word whether the correction answers what is asked now
  (`provider.yes`, about half a second; after 4 s without an answer it is not used). It judges what a correction is about, never
  whether it is true. The very same question skips it. Without the second step a correction that was not about
  the question made answers worse (`docs/evals/corrections.md`). A rewording with no word in common is missed.
- Kept in `memory.json` (so in the backup), 200 at most, the oldest dropped first; correcting a question again
  replaces it. `correction add` and `forget` are asked about once an agent run has read outside text.

"From now on, keep answers short" is a `remember` note, sent with chat answers while it is among the last 15 notes;
it used to get a promise and keep nothing. One that names a time ("every morning") is left to be scheduled.

**Why the chat tier is told what it CAN do.** `_NO_TOOL_CLAIMS` said only what the model
must not claim, so it filled the gap by guessing and guessed low: "can you download
something for me" was answered "I can't directly download files from the internet or
access external resources", and "is it safe to run risky commands" with "I do not have
direct access to your system's shell or file system". Both false. `_CAPABILITIES` now
states what the tools actually do, that risky ones ask first, and that the app is
`python -m laptop_agent.webui` on port **8770** — the persona previously asserted it was
always a desktop window, which is how "how do I start the app in a browser tab" became
"try http://localhost:3000". Two rules that wording has already broken once each: it must
say what to ask for **only** for pictures and documents, because applied to a diagram it
produced a loop ("I'll provide the Mermaid syntax for you to request the actual drawing.
To draw this flowchart, please ask me to: draw a flowchart…" — handing the request back);
a diagram is now explicitly the exception, drawn in that reply.

**Why the chat tier is told it cannot make files.** A tool result reaches the next turn as
part of the transcript — the web client appends a bounded digest of `result.data` to the
assistant turn it sends back — so the model learned the tool's own output shape and
reproduced it. After one generated picture it answered the next question with "Here is a
diagram..." plus a Markdown image link to the *previous* turn's file and a fabricated JSON
block: the page then showed a broken image and a Save control with nothing behind it, and
the traces proved no image command ever ran (`kind=chat`). `_NO_TOOL_CLAIMS` in the chat
system prompt (both `answer` and `stream_answer`) forbids claiming a file was made, writing
an image link, or emitting tool JSON, and says a diagram belongs in a fenced code block.
The digest is labelled in `dataDigest` for the same reason. The **routing** prompt is
deliberately left alone — it must keep emitting JSON. Two things that wording must keep
getting right, both learned by breaking them: it must **not** say the assistant cannot make
images (the first version did, and the model started telling users so — it is false, the
image tool exists), and it must say there is **no follow-up turn** (without that the model
answered "Let me create that for you now" and then never did). `_referent_topic` also skips
an assistant turn that only talks about itself, which is how a back-reference once resolved
to `I read "this" as I can't generate or attach images directly...`.

**Why a written reply is told to show data.** The page drew tables, diagrams and (from tool
results) charts, but the chat model answered nearly everything in prose because nothing told
it otherwise. `WRITTEN_STYLE` in `spoken.py` (the written branch of `reply_style()`) now asks
for a Markdown table when an answer compares several things on the same attributes, and a
```chart block when it gives four or more numbers that rank, change over time or split a
whole, with one whole fenced example in the exact shape `chartSpec` accepts (a test parses it).
Measured on the fast and smart tiers (2026-12-06): worded as "also draw them", 0 of 6 data
answers had a chart; told the page draws charts and that such an answer **must end** with the
block, 4 of 6 did, every block drawable; the misses were short prose replies. It may
chart only figures the answer itself states: a chart lends invented numbers an authority the
prose would not. The guidance sits in the written style rather than `_NO_TOOL_CLAIMS` because
the voice style forbids Markdown; a spoken turn never sees it. The terminal clients print the
block as JSON, as they already print Mermaid.

**Why a written reply may show a photo.** `WRITTEN_STYLE` also asks for a ```picture block
right after the first paragraph when an answer is about a real, well-known place, landmark,
building, animal, plant, food, artwork or object worth seeing, at most two, and never for a
person (a search by name can return the wrong one), an abstract idea, or a picture the user
asked to have drawn (that is the image tool). Measured on the fast and smart tiers
(2026-12-06), 10 of 10 right: both put a photo in for the Eiffel Tower and the axolotl, neither
for recursion or a question about a person, and both still charted a data question.
