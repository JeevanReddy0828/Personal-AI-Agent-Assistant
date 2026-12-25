# The web server

Routes, caching, ports, LAN mode, the request body rule and the Setup report.

Moved unchanged from `CLAUDE.md` on 2026-10-06, when CLAUDE.md was cut to its core. Section headings below are the original ones.

---

Routing uses few-shot **message turns** for reliability. The 8B alone won't route
without them. The web app (`webui.py`) streams chat via `/api/stream` (SSE) —
which, when the request sets `voice:true`, also emits incremental `tts` sentence
events (carved by `voice.SpeechChunker`) so the browser voice loop starts speaking
the first sentence before generation finishes. A long non-streamed tool result emits
bounded `tts` events through that same chunker, after whole-message speech cleaning;
short results remain one event. A slow tool — writing a document (20-22 s in the real
timing log), drawing a picture (25 s), looking at an image (44 s), the screen, the webcam or a
video — calls `progress.report_progress()` just before its model call, and `/api/stream`
sends it as one `status` event; the page shows it beside the working dots with the seconds
since the turn began, until the first token or the result replaces it. The text is fixed by
the tool, never the user's words, the prompt or a path (`test_webui.py`
`SlowToolStatusTests`). Stop ends the turn in the page at once, but the model call cannot
see it, so `document` and `image` check for Stop when the answer arrives and save nothing,
removing a document already rendered. A chat model that reasons sends its reasoning as
`reasoning` events, apart from the `token`s (web-ui.md, "Live thinking"). The server also
streams autonomous-agent traces via `/api/agent` (with `team: true`, a team run), streams the
code playground's explanations via `/api/explain` (chat tiers only, never routed), exposes
`/api/health`, serves a
Scheduled-jobs panel via `/api/schedule` (GET lists jobs; POST add/remove/enable/
disable, routed through the same `schedule …` orchestrator commands), exposes
read-only autonomous-agent run history via `/api/agent-runs`, lists saved skills and their
steps via `/api/skills` (developer-only; the panel's Run and Forget send `skill run|forget <name>`
through the chat, so each step asks at its own risk), serves a generated PDF inline for
Quick look via `/api/document?name=…&view=1` (that response alone may be framed, by this origin
only: `X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`, reset per response) and a Word
or PowerPoint file's text via `/api/document/preview` (`previews.py`, stdlib zip + XML, each
part capped at 8 MB), serves a Map panel
via `/api/picture` (POST a ```picture block's phrase -> a Wikimedia Commons photo saved under
`images/` and its credit; Wikimedia hosts only, MEDIUM, see web-ui.md), and via `/api/map` (POST
a place or `A to B` -> OpenStreetMap embed/bbox/directions,
routed through the `map …` orchestrator command), serves a memory-vault browser
via `/api/notes` (POST `read` -> Markdown + outlinks/backlinks, or `search`;
rendered in a click-through note-viewer overlay with wiki-link chips), serves a
Trip-planner panel via `/api/trip` (POST `stops[]` -> per-leg breakdown + totals +
route geometry/bbox + multi-waypoint directions, routed through `trip …`; the panel
adds/reorders stops and draws the route as an inline SVG), serves server-side
voice for the native window (`/api/transcribe` STT, `/api/tts` Magpie or offline TTS), and runs a 60s
background `_schedule_ticker` for due scheduled jobs; it keeps the model warm to
avoid cold-start latency. Chat replies stream token-by-token; instant local command
results (which arrive whole) are revealed with a JS `typewriter()` pass so both feel
alive — skipped for >4k-char output and cancelled by Stop/Esc. Every render point goes
through `setMd(el, text)` (render + `decorate()`), so a generated picture gets a **Save**
control and a table gets **Copy**/**CSV**; both are built as DOM nodes, never markup, so
nothing model-authored is interpolated into HTML. Chats in the rail have a delete control,
and **Incognito chat** creates a session `saveSessions()` filters out of `localStorage` on
both the normal and the over-quota retry path.

**Two instances must never share a port.** `allow_reuse_address` is needed so TIME_WAIT
does not block a restart, but on Windows it also lets a second process bind a port that is
already being served. Two J.A.R.V.I.S ran at once, which one answered a request was luck,
and because they hold separate approval state and LAN passcode sessions it presented as
random flakiness (a phone unlocking, then being asked again). This happened twice in one
session. `_refuse_if_running()` probes the port at both entry points and exits with a
message naming `LAPTOP_AGENT_PORT`.

**A rejected POST must have its body read before it is answered.** Every rejecting path -
403 untrusted, 401 locked, 404 unknown path, 429 too many attempts - used to answer without
touching the body the client had already sent, and closing a socket that still holds unread
data makes the OS reset the connection: the client's pending read fails instead of seeing
the status. Measured on Windows, a 1MB POST to an unknown path raised
`ConnectionAbortedError` **[WinError 10053] 6 times in 12**, and a bad token 3 in 12; a
2-byte body never tripped it locally, so it only ever surfaced as an intermittently red CI
test. `_drain_request_body()` runs at the single `_send` choke point and counts **bytes
read, not a boolean** - `_pair` reads only the first 4096 bytes of a passcode POST, and a
flag would call the rest consumed and reset exactly the path a phone uses to be told
"Wrong passcode.". It is capped at `MAX_REQUEST_BYTES`, times out at 5s so a body that
never arrives cannot hold a thread, and records to `failures.py` rather than swallowing.

**The page is rendered once and revalidated, not resent.** It is 179KB and every
placeholder is fixed for the life of the process, yet it was re-rendered and sent in full
on every load — and `Cache-Control: no-store` (added so a cached copy could not outlive its
script nonce) made that unavoidable. `_rendered_page()` builds it once with an ETag over
the bytes; the route answers `If-None-Match` with a 304. The ETag still changes on restart,
which is exactly when the cached copy stops working.

**That saved nothing at all until #121, and the measurement is why nobody noticed.**
`end_headers` sent `Cache-Control: no-store` on **every** response, on top of whatever the
route had chosen, so the page went out with two Cache-Control headers. Folded, `no-store`
wins — and a browser forbidden to *store* the page has nothing to revalidate, so it never
sends `If-None-Match` and the 304 can never fire. "183,536 bytes -> 0" was measured with
curl passing the ETag by hand, which proves the server answers a conditional request and
says nothing about whether a browser ever makes one. Measured in Chromium on a warm
reload: no `If-None-Match`, 200, the full 196KB, every time. The same blanket also ate
`private, max-age=86400` on `/api/image`, so every generated picture was re-fetched on
every render. **Measure the thing the user's client actually does, not the thing your
tool can be told to do.** A response now picks its caching through `_cache()` and
`end_headers` fills in `no-store` only when nothing did, so the safe default still covers
every dynamic API answer.

**Everything that opts out of `no-store` says `private`.** The page embeds the
per-process API token — shell, files and mail on this laptop — and the two SSE streams
carry the conversation. None of them were storable by anything while the blanket was
winning, so `no-cache` alone cost nothing; the moment the route's own choice took effect
it became a real exposure, on plain HTTP, with a phone on the same wifi.
`test_nothing_user_specific_is_offered_to_a_shared_cache` reads the `_cache()` call sites
out of the source rather than listing routes, so an opt-out added later is already
covered.

**Reaching it from a phone (`LAN_MODE`).** The app refused any bind but loopback, and
`_trusted_request` refused any Host but loopback, so a phone got a connection refused or a
403 — measured: `Host: localhost:8770` 200, `Host: 192.168.4.68:8770` 403. Both now open
**only together with a passcode**, because the page carries the API token and that token is
shell, files and mail on this laptop:

```powershell
$env:LAPTOP_AGENT_HOST="0.0.0.0"; $env:LAPTOP_AGENT_LAN_PASSCODE="something-long"
python -m laptop_agent.webui        # then http://<laptop-ip>:8770 on the phone
```

A bind outside loopback without an 8+ character passcode raises at import rather than
starting. Any client that is not this machine gets a lock screen (deliberately plain — it
must not say what it guards), exchanges the passcode at `/api/pair` for an HttpOnly
`SameSite=Strict` session cookie held **in the process** (a restart re-asks), and is rate
limited to 10 attempts with a 1s delay each. Each guess is **counted before it is compared**,
in the same locked section as the check: counted only after a failed compare, a burst of
concurrent POSTs all read zero and each got a free guess (30 of 30 compared in
`test_a_concurrent_burst_gets_at_most_ten_guesses`). A session ends **30 days after pairing,
or after 7 days unused** (`_LAN_SESSION_LIFETIME`, `_LAN_SESSION_IDLE`; the cookie carries
`Max-Age` for the 30 days), and at most 64 are held: pairing past that drops the least
recently used one, since only a holder of the passcode can pair. Every handler socket waits
**at most 30 s for a request line and headers** (`Handler.timeout`, re-armed before each
keep-alive request), so half a request cannot hold a thread forever. `parse_request` lifts it
once the headers are in: `sendall` counts a timeout over the whole buffer, so a large
recording or document sent to a slow phone would otherwise be cut off mid-download. Body
reads set their own 15 s or 5 s.
`/api/pair` is the one endpoint that runs
before the API-token check, since a new device cannot have the token until it has the page.
In LAN mode the Host may be **an IP literal only, never a name** (`_is_address_literal`):
DNS rebinding needs a domain the attacker controls, so refusing names is what makes
widening this safe. Loopback keeps its old behaviour and is never asked for a passcode.

**A hosted copy (`LAPTOP_AGENT_HOSTED=1`) is a different threat, so it is a different mode, not
LAN mode with a longer passcode.** LAN mode trusts the network and is plain HTTP; a copy on a
platform is reached by strangers, through a TLS-terminating proxy. What changes, and why each
line is a guard with a test in `tests/test_hosted_mode.py` that fails without it:

- **No request is "this machine"** (`_client_is_local` is false). That check is what lets the
  owner skip sign-in and create the first account, and behind a proxy the peer address is the
  proxy's. It would be 127.0.0.1 the moment someone puts Caddy on the same host.
- **Nothing is served without a signed-in account** (`_authorized`), including before the first
  one exists, and the LAN passcode path (`/api/pair`) is closed: a passcode that got past that
  gate would be a principal-less request, which the app treats as the machine's owner.
- **Every account acts as `personal`** (`_effective_role`, and `access.is_personal` for any
  principal built elsewhere), the owner's included. A hosted copy has no developer: the shell, the
  files, the screen, the mailbox, the agent, uploads and account management are all closed by the
  rules that already close them for a personal account, so there is no second list to keep in step.
  Refusals say "isn't available on a hosted copy" (`access.developer_only`), because telling the
  owner to get a developer account sends them after something that cannot exist.
- **One hostname, over HTTPS** (`LAPTOP_AGENT_ALLOWED_HOSTS`, exact names only, no wildcard or port;
  `_allowed_hosts`). The IP-literal rule that makes LAN mode safe is the opposite of what a proxy
  sends, so hosted replaces it rather than adding to it: neither loopback names nor IPs are
  accepted, and the Origin must be `https://<that host>`. Cookie `Secure`, HSTS sent.
- **The sign-in limit counts the client the proxy saw** (the header named by
  `LAPTOP_AGENT_CLIENT_IP_HEADER`: `Fly-Client-IP` on Fly, `X-Real-IP` set by Caddy's `header_up`;
  only believed when hosted, only if it parses as one IP). Otherwise every user shares the proxy's address and five
  wrong passwords from one person lock everyone out.
- **The first account is made on the server**, with the CLI, as the app's own user. The process
  starts without one (it refuses everything until there is one) so the machine can be reached to
  make it. Startup refuses a loopback bind or a missing hostname (`_exposure_problem`).

Not done, on purpose: separate data per account (the stores are shared, as for any two accounts),
server speech engines, Word/PowerPoint/PDF output (extras the image omits). `Dockerfile`,
`fly.toml` and `.dockerignore` are checked against each other and the app by
`tests/test_deploy_files.py`, and so are `compose.yaml` and the `Caddyfile` (the free VM setup: only
Caddy is published, the header Caddy sets is the one the app trusts, replies are not buffered).
The image was built and run once, on Fly (since deleted); the compose setup has not been run.

**Setup says what is on and what to do next** (`health.setup_report`, `GET /api/setup`, the
Setup panel in the System status drawer). One row per capability: `ready`, `off` (optional,
not set up), `missing` (a package or engine it needs is absent), `busy` (a tier loaded or
unreachable) or `broken` (a tier misconfigured, with its reason), and for anything not
ready the next step as an environment variable *name* or an install command, never a value,
a path or a model id (a test puts secrets in every config field and asserts none reach the
report). Offline and cheap: packages are checked with `find_spec` and programs with `which`,
both injected, so nothing heavy is imported and nothing goes over the network; Tesseract's
package without its program counts as `missing`, since the engine probe only checks the
package. Two rules from Codex's review: Playwright is ready only when the Chromium revision
its own `browsers.json` names is in its browsers directory, finished (its `INSTALLATION_COMPLETE`
marker and a browser executable inside: an interrupted install leaves the folders empty) — the
package alone said ready with no browser, and an upgrade leaves the old revision behind — and a
broken tier's advice is
rebuilt from the HTTP status, never passed through, because the stored reason names the
model id. Developer-only by the route allow-list and `.devonly`.

**Run diagnosis is Setup plus everything else, asked live** (`diagnosis.py`, `POST /api/diagnose`,
the button at the top of the Setup panel, and `diagnose` or "what's wrong with you" in chat).
`diagnose` used to run only the routing contract, so it said every check passed while a tier
could be broken. It now ranks findings as problems (broken) or warnings (busy, slow, missing)
from the Setup rows, storage warnings, the routing contract, and the last hour's caught failures
and traces (both outlive a restart, so an older window reported days-old turns as current), then
makes one 1-token call to each configured tier and one web search.
Decisions that hold it together: the tiers are called **at once** on daemon threads with a 30s
deadline, since ultra's own timeout is 420s and one hung call must not hold the report; the search
runs on the request's thread, because the approval gate reads its principal and cancellation from
context, and the CLI asks before a search, so it has no deadline of its own and the page promises
none; a refused call is **tried once more** (not a retired model's), and each tier's outcome is then
**recorded with its reason** into `model_status`, as the keep-warm ping does, so a success clears a
tier marked broken and one refused request does not have chat skip a working tier for a minute;
the chat model's answer also replaces the keep-warm ping's cached reachability, which the Setup
panel reloaded after the report would otherwise contradict; a report listing problems is still a
successful turn, or the next diagnosis would report it as a failed one; and a Setup row a probe
answers more precisely (chat, deeper, vision, backup, search) is left out rather than said twice.
Wording is rebuilt from the HTTP status, never the stored reason, which names the model id
(`health.misconfigured_advice`, shared with the Setup rows). A failed search API is recorded before
the free fallback answers (`websearch/primary`), so a rejected key shows as a caught failure rather
than not at all. A POST, because it spends a call per tier;
developer-only by the route allow-list, and its chat forms are in `access._DEV_EXACT`. `selfcheck`
is still the routing contract alone. Tests: `tests/test_diagnosis.py`, and the button in
`tests/test_browser_accounts.py`.

**The self-check is the part of that which runs by itself** (`watch self`, 2026-12-25; Jeevan: "it
should always check if there's any delay in its own response time, or if it's anything broken in its
own system"). `webui._start_self_watch` adds one scheduled job, `watch check self` every 15 minutes,
the first time the app runs; "stop checking yourself" or removing the job on the Jobs page keeps it
off, because the `self` record left in `watches.json` stops the next start from adding it again. Not
on a hosted copy, whose guests share the reminders. `diagnosis.watch_findings` decides what is worth
an interruption: a misconfigured tier, the chat model silent, storage, routing, one failure five
times in an hour, a wait far past its usual, or a check that could not run. It **never calls a model
or searches**: tier state comes from real turns and the keep-warm ping, and only the chat model's
*busy* is told, since a deeper tier that was busy once says so until it is next used. Setup rows that
are off or missing are not breakage and never alert. `tools/watch.py` tells each trouble **once**, by
a key that stays the same while its counts change: a problem at once, a warning when the next check
still finds it, all that opened together in one reminder, and again only if it closed (three checks
without it) and a day has passed. It is marked told after the reminder is saved, so a locked store is
tried again. The alert names no model id, path or failure text: a reminder also goes to Telegram.
An agent run may stop any other watch, never this one (`supervisor.group_of`).

**Slower than usual means bad turns, not a slower median** (`TraceStore.slowdowns`). Replayed over
two months of real turns, "median twice the usual" fired falsely 4 to 14 times per 200 turns, and a
stricter median missed the outage of 2026-11-11 altogether: two replies took 23-29 s and the next two
fell back, so neither time nor fallbacks alone showed it. A turn is bad when it fell back, failed, or
took over twice the usual, a second more, and longer than nine in ten; four of the last five open a
slowdown and one or none closes it. That finds both outages in the history, with about one false
alarm in 2,400 resampled calm turns; within 20 turns it catches a threefold slowdown 76% of the time
and a fivefold one always, typically at the fifth turn. The usual is that tier's own last 60 turns
from *before* the slowdown began. Limits: it needs turns, so an idle assistant learns nothing; a
doubling is caught only a third of the time; and tool time is left out, because it includes the wait
for an approval card. Tests: `SlowdownTests`, `WatchFindingTests`, `SelfWatchTests`.
