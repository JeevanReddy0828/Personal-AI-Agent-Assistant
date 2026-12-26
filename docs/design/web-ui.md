# The page

Rendering, design tokens, the orb, the desktop window, secure-context rules and the routed pages.

Moved unchanged from `CLAUDE.md` on 2026-10-06, when CLAUDE.md was cut to its core. Section headings below are the original ones.

---

**Maths is rendered, not printed raw.** `\( … \)`, `\[ … \]` and `$$ … $$` go through
`mathToHtml`: `\frac` becomes a stacked fraction, `^`/`_` become scripts (Unicode where it
exists, `<sup>`/`<sub>` otherwise), and a symbol table covers the operators and Greek that
chat arithmetic uses. No KaTeX or MathJax, for the same CSP reason as the diagrams. A
division once showed as literal `\[ \frac{754}{86982} \approx 0.008668 \]`.
Conversion is **confined to the delimiters on purpose**: applying it to bare prose would
eat a Windows path like `C:\new\table`, so the chat prompt asks the model to delimit
instead, and undelimited LaTeX is shown as typed.

**Diagrams are drawn, not described.** A fenced ```mermaid block is rendered to inline SVG
by `mermaidSvg` in `ui/src/app.js` — not the Mermaid library: the CSP is
`script-src 'nonce-…'` with **no `'self'`**, so no extra script can load, and vendoring
3MB would fight the same "no chart CDN, offline-friendly" rule the Overview charts follow.
It covers the shapes that actually come up — `erDiagram` (entity boxes, columns,
labelled relationships), `flowchart`/`graph`/`stateDiagram` (nodes and labelled edges),
`sequenceDiagram` (participants across the top, one row per message or note; loop/alt
blocks and activations are skipped, so the messages still read in order) and `pie` (the
same donut a chart block draws) — and anything else falls back to a readable code block rather than vanishing. Flow layering
is breadth-first **from the entry point, ignoring back-edges**: longest-path layering put
TCP's Slow Start at the bottom once the timeout edge closed the cycle. Markdown images are
restricted to same-origin paths — a model sent a fabricated `data:image/png;base64` blob.

**Charts in a reply are drawn from a ```chart block** (2026-12-06). The chat model writes one
JSON object — `{"type": "bar"|"line"|"pie", "title", "labels", "values"}`, or for a line
`"series": [{"name", "values"}]` — and `chartBlock` draws it as DOM-built SVG inside the
same `.dgm` card as a diagram, so a label is text, never markup. Bar reuses the tool's
`barChart`; line and pie are new. One series keeps `--accent`; several take the dark
categorical slots in fixed order (`SERIES_COLORS`, checked against `--surface` for
colour-blind separation and 3:1 contrast), with a legend. Points and slices carry a `<title>`
for the exact value on hover. A pie sorts largest first and folds past eight slices into
"Other". **A block that does not add up stays a code block**: unparseable JSON, an unknown
type, a count of values that differs from the labels, or a value that is null, blank or a
word (missing data is never drawn as zero), or more than 30 bars / 120 points / 24 slices / 8
lines. Speech already skips every fence, so a chart is never read out.

**Pictures from the web come from a ```picture block** (2026-12-06). The block holds a common
name ("Eiffel Tower"); `fillPicture` POSTs it to `/api/picture`, and the server
(`tools/webpicture.py`) searches Wikimedia Commons, saves a bitmap under `data_dir/images` as
`web-<hash>.jpg` with a `.json` credit beside it, and the page shows it from `/api/image` -
so the CSP stays `img-src 'self'` and Save works as for a generated picture. A credit line
names the file, the photographer and the licence, and links the Commons page. **Only
Wikimedia is ever contacted**: the API at a fixed address and the two media hosts
`thumb.wikimedia.org` and `upload.wikimedia.org`, over https, port unset; any other URL in an
API reply is refused, and the body must be the image type it claims (magic bytes) and under
4 MB. The lookup is a network read through the approval gate at MEDIUM, like weather.
**Asked once per phrase**: a streaming reply re-renders on every chunk, so the page keeps one
promise per phrase, and the server answers a repeated phrase from disk without the network
(a reopened chat costs nothing). A phrase with no picture, or a picture that fails to load,
removes its slot - no broken frame.

**Uploads preview themselves, and every output has a Quick look** (2026-12-09). An attached
picture shows as a thumbnail in its composer chip and in the sent message; any other file shows
its kind and size. A click (or Enter) opens **Quick look**, a modal `<dialog id="quickLook">`
over the chat: a picture or clip as itself, a PDF in the browser's own viewer, CSV/TSV as a
table (first 200 rows), Markdown rendered, text and code as text (first 200 KB). An upload is
previewed from the browser's own copy (`URL.createObjectURL`, hence `blob:` in the policy's
`img-src` and `frame-src`); nothing more is sent to the server. A chat keeps only a 160-pixel
JPEG thumbnail (a `data:` URL, ~5-10 KB), never the `blob:` URL, which dies with the page;
storage over quota drops thumbnails first. A generated document gets a **Quick look** button
beside its download link: a PDF through `/api/document?name=…&view=1` (inline, and the only
response this origin may frame), Word and PowerPoint as their text from
`/api/document/preview`, Markdown rendered. A generated picture opens in Quick look on click.
Every name and every line of a file is set with `textContent`: an uploaded `.html` or a CSV
cell holding `<b>` stays text. Playwright's bundled headless Chromium has no PDF viewer and
shows the frame blank; Chrome and Edge (the desktop window's WebView2) render it.

**Nothing in the page may assume a secure context.** `http://<ip>` is not one, so the
browser removes `crypto.randomUUID`, `navigator.clipboard` and `navigator.mediaDevices`
outright. `send()` called `crypto.randomUUID()` on its first line, threw
`TypeError: crypto.randomUUID is not a function`, and the send button did nothing at all —
no request, no error, no clue — which is exactly how it was reported. `uuid()` falls back
to `crypto.getRandomValues` (which *is* available on http) and `copyText()` to the
`execCommand('copy')` selection trick; use those, never the originals. Note the test trap:
`randomUUID` lives on `Crypto.prototype`, so `delete crypto.randomUUID` does nothing and a
guard written that way passes against the bug — shadow it on the instance with
`Object.defineProperty`.

Voice still will not work: `getUserMedia` has no fallback, only HTTPS or `localhost`
qualify, and a self-signed certificate is not enough for the microphone. The failure now
says so instead of blaming permissions, which sent people to a settings screen that cannot
fix it. And both HTML pages are
sent `Cache-Control: no-store`, because they carry a per-process script nonce: a cached
copy outlives the process, and after a restart every script on the page is silently
blocked by the CSP — the unlock form simply stopped responding to Enter, with nothing in
the console but the request that never happened.

The desktop window prefers a true native **pywebview** window (`app` extra; no
Edge browser, its own taskbar entry) and falls back to a frameless Chrome/Edge
`--app` window when pywebview is absent. Because Edge WebView2 (pywebview's
Windows backend) ships no Web Speech API, the native window does voice
**server-side**: it sets `?app=1`, records the mic, transcribes via `/api/transcribe`
(local `TranscribeTool`/Whisper), and plays sentences from `/api/tts` (offline
pyttsx3). The Chrome/Edge fallback still uses the in-browser Web Speech API.
`packaging/` bundles all this into a standalone `JARVIS.exe` via PyInstaller.

**The page's source is `ui/src/`: `app.html`, `app.css`, `app.js`, `google_auth.js` and
`signin.html`.** `python ui/build.py` stitches them into `page.html` and `signin.html` in
`src/laptop_agent/webui_assets/`, and `webui_page.py` reads those into `PAGE` and `SIGNIN_PAGE`
at import. The built pages are **committed**, so the wheel, Docker, `JARVIS.exe` and a plain
checkout need no build step; `test_page_assets.py` fails if they are out of date, and git marks
them as a conflict rather than merging them (rebuild to resolve). The page was once a raw string
in a 2529-line module, where a stray backslash in a regex was indistinguishable from a
deliberate escape. While editing, `ui/build.py --watch` with `LAPTOP_AGENT_UI_DEV=1` shows a change
on refresh (this laptop only; ignored in LAN mode and when hosted), and `npm run check --prefix ui`
runs the page's lint and Node tests, as CI does. Both moves, out of that string and into `ui/` (12-25), were verified
**byte-identical**, which is the whole safety argument for them.

It is still served as **one inlined document** — that is deliberate, not unfinished work.
The CSP is `script-src 'nonce-…'` with no `'self'`, so a `<script src>` would be blocked
outright, and a linked stylesheet would need `style-src 'self'`; a test fails if someone
"completes" the split by linking them. So this is a source-level split only: the bytes on
the wire are unchanged.

Two things it added, both already trodden on once in this repo: a packaged build needs
`--add-data` for `webui_assets` (both `packaging/*.ps1` carry it, and `_asset_dir()` checks
`sys._MEIPASS` as well as beside the module — the same trap that hid the bundled Vosk
model), and a wheel needs `[tool.setuptools.package-data]`. The source-integrity guard now
scans `*.js`/`*.css`/`*.html` under `src/` and `ui/` too, since that is where the regex-heavy code
lives now.

The web UI (`PAGE`; `webui.py` keeps the server and routes
and imports it, and the server reads it at import, so CSS/JS
edits need a rebuild and a restart) is an **orb-centred deck** (2026-11-29; it replaced a three-column
layout with a separate presence panel): a full-height left rail (brand, New chat,
recent conversations, a status row; `#railToggle` collapses it to icons, persisted as
`hudRailMin`), and one main column holding the header, the **orb's stage** and the
conversation. The stage is a grid row above the chat whose height tells the story: tall
over an empty chat (the greeting sits under the sphere), a 104px band once a message
exists (`body:has(#chat .empty)` decides, no JS), with `.corestate` moved beside the
small sphere. A `ResizeObserver` on `#core` refits the canvas as that height eases, since
a window resize never sees it. The orb is the only glowing element; `setCore` stamps
`body[data-core]` so the ambient glow behind it brightens while
listening/thinking/speaking. **The docked rules carry `:not(.orbstage)` /
`:not(.orbfocus)`**: `:has(#chat .empty)` counts an id, so without them the 104px band
outranked orb focus's full-window overlay and the orb shrank when it should grow (a
browser test catches it). The glow is clipped sideways only (`overflow-x:clip`): a full
clip cut it into a visible rectangle, and none at all widened a phone by 5px. The mic
meter docks above the composer at every width, the one spot always readable. The
composer is a floating glass bar (attach · agent mode · text · dictate · **Voice** pill ·
send), and messages fade out under the orb band and above the composer through a mask
on `.chat`.

**The backdrop is alive, and it is cheap on purpose** (2026-12-03). `.backdrop` in
`app.html` holds an aurora (`.aura`: three colour fields as backgrounds of ONE element,
drifting together over 40s), a dot grid masked to fade out from the orb, and a vignette,
with a faint horizon glow behind the composer. It follows the orb by `transform` only,
from two variables (`--orb-y`, `--rail-now`) that the empty chat, the docked band, a
collapsed rail and orb focus each set; it brightens with `body[data-core]`, tints violet
under `body.voicing` and dims while you read. Drift pauses in a hidden tab
(`html.bg-paused`, on `<html>` because three orb-focus tests read `body.className` whole).
Measured without a GPU, three things each cost orb focus enough frames to fail its
smoothness test, and all three are gone: four separately composited aurora layers, a
`backdrop-filter` on the rail re-blurring the moving backdrop every frame, and the film
grain's `mix-blend-mode:overlay`, which re-read the whole window under it. Do not put any
of them back without rerunning the orb-focus browser tests. Models, GPU/CPU/memory, the memory-vault browser and the tool
panels (tool activity, scheduled jobs, agent runs, map, trip planner) live in a
right-hand **System status** drawer (`#sysDrawer`, opened from the header status pill or
the rail footer; Esc closes). Design tokens are the CSS variables at the top of the
`<style>` block: one cyan accent for interactive/active states, green only for healthy or
positive status (health dots, high ATS scores), sans-serif body type (Segoe UI Variable → system stack; the CSP is
`font-src 'self'`, so no web fonts), monospace reserved for model names, timings and
diagnostics, 150–250 ms motion that honours `prefers-reduced-motion`. Third-party CSS
(e.g. uiverse.io elements, MIT) is **adapted, never pasted**: re-express its colours as
the tokens, drop any glow so the orb stays the only glowing element, size it for the
surface it lands on, and credit the author in a comment above the rule. Tailwind
variants are unusable here — no Tailwind, and the CSP blocks CDNs. Browser
regression tests depend on these ids/classes: `#nav [data-view]`, `#ta`, `#newChat`,
`#mobileChats`, `.scard`, `.msg`, `#rsContact`/`#rsCerts`/`#rsProfileSave`, `#pipeMsg`,
`#orbBtn`/`#orbFocusSw`/`#orbVoiceBtn`, `#vmeter`, `#core`.

The header gear popover holds the **adaptive-HUD** settings: a compact-layout toggle
(chat only — hides the rail and the presence panel), its mirror image **Focus the orb**
(orb only — hides the chat and the rail; also a button in the header, and Esc comes back),
an always-on-top switch and a transparency slider — all persisted in `localStorage`.

**Orb focus animates the sphere, not the layout.** The obvious implementation — transition
`grid-template-columns` — does not work: measured in a real page, the stage jumped 374px to
1440px in a single frame with a 500ms transition sitting on it, and every sampled frame read
the end value. So the layout snaps and the **canvas** does the animation. `focus` eases 0..1
over `--focus-ms` (CSS owns that number; `app.js` reads it, so the two cannot drift), and
`drawSphere` interpolates the sphere's **centre and radius** from the docked rect to the
window's. `dockRect()` measures the docked position by taking the class off and putting it
back inside one synchronous block, so nothing is painted in between and it stays correct
after a resize.

**Orb focus needs its own voice control.** It hides the whole chat column
(`body.orbfocus main.chatcol{opacity:0;pointer-events:none}`) and the Voice pill lives in
the composer, so voice could not be **started** while the orb was focused — a click at the
pill's own coordinates landed on `#core`. `#orbVoiceBtn` sits in `.stagedock`, the one
surface orb focus leaves standing, and toggles both ways rather than handing off to the
`.voice` panel's End voice / Interrupt, which are not on screen to hand off to (see the
voice section). It shares one click handler and one `paintVoiceButtons` with the composer
pill — the availability check (`!SR && !NATIVE`) is the part that must not be duplicated,
and both surfaces must show the same state, since switching view or leaving focus swaps
which one is visible mid-session.

**Two classes, and the split is what makes leaving smooth.** `orbstage` is the mechanism —
the stage as a fixed overlay — and must stay until the sphere has finished shrinking.
`orbfocus` is the **intent**, and flips on the click in both directions, so the chat and
the ambient glow move *with* the orb. Carrying both on one class meant leaving cost 1100ms
against 500ms to enter, with the chat still invisible for the first 520ms; and the glow,
sized as a percentage of a `.stage` whose box changes when the overlay drops, snapped
760px to 248px in a single frame. `.stage::before` is therefore sized off `--presence-w`
and `vw`, **never a percentage of `.stage`**. Measured after: 500ms each way, and the glow
reaches its docked 307px before the overlay is released. Three things learned by breaking them: **a focused orb is calm, not dense**
(2026-12-06: the focused orb once drew 2280 points, three times the docked count, each
twinkling and jittering on its own clock; at full-window size Jeevan found it "completely
noisy to look at". It now draws the same even 760-point spiral docked and focused, grows each
dot by 70% of the real ratio `R/(dockSpan*ORB_R)`, and `calm` (1 docked, 0.25 focused) damps
the per-point twinkle, the jitter and the scan band as it grows, so the focused glow comes
from the core and the bloom); landing the layout must **not**
depend on a frame being drawn, because `requestAnimationFrame` is throttled to nothing when
the window is occluded (measured in an embedded pane: 0 frames in 300ms with
`visibilityState` still `'visible'`), so a `setTimeout` finishes it or the class sticks on
with the chat at `opacity:0` and no way back; and switching to a view that hides the stage
has to land it **immediately** for the same reason — the loop stops, so the easing never
would. `reduced_motion` takes the instant path by design, which is why the orb-focus tests
build their own Playwright context: the shared one is `reduced_motion="reduce"`. Real window effects
(alpha + topmost) run via `window_fx.apply_window_effects` (Windows `ctypes`,
targeting only a top-level window owned by *our own* process AND titled J.A.R.V.I.S
— so a same-named third-party app is never touched; graceful no-op elsewhere)
behind a desktop-gated `/api/window`
POST (`_DESKTOP_MODE`, set only by `run_desktop`, so a normal browser is never
touched). In a browser the slider still fades the app visually via CSS.

The web app is now **multi-page**: a header nav + hash router (`#/chat`, `#/overview`,
`#/jobs`, `#/pipeline`, `#/code`) toggles `body[data-view]` to swap full-width routed pages (Chat
stays default). **The nav shows Chat, Overview and Code** — Jobs and Pipeline keep their
pages, routes and APIs and stay reachable by hash, but have no buttons (the nav version is
preserved on `feature/jobs-pipeline-nav`), so browser tests drive those two views through
`location.hash` rather than a click. The **Overview** and **Job Tracker** pages render stat cards + **inline-SVG
charts** (funnel, apps/week — no chart CDN, offline-friendly) from `/api/jobs`/`/api/health`/
`/api/metrics`; the Job Tracker page adds/edits applications and changes stage inline.

**Live thinking** (2026-12-03). While the chat model answers, its reasoning streams into a
**Thinking** block (`details.thinkblk`) above the reply: open while it thinks, folded to
"Thought for Ns" as the first answer token arrives (or at `done`, or on Stop). The page only
draws one when a `reasoning` SSE event arrives, so a model that sends no reasoning shows
nothing; a `reset` (a tier that broke mid-stream) removes it with the half reply. The
reasoning is never spoken, copied with the reply or saved in the chat. The server side:
`/api/stream` sets `on_token.thoughts`, `ChatTiers._tier_reply` asks a provider for thoughts
only when that sink exists (`stream_answer(thoughts=True)`), and `stream_answer` yields each
`reasoning_content` delta (OpenRouter's `reasoning`) as a `planner.core.Thought`, a `str`
subclass the tier loop sends to the sink instead of the reply. **A thought counts as the
stream having started** for `FIRST_WORD_SECONDS`: a reasoning tier the user can watch think is
not left for the next tier at 12 s (models.md), which is what made the ultra tier's thinking
worth showing at all.

**Team runs from the page.** `/team` (developer-only, like `/agent`) turns on agent mode with
`teamMode`; the composer's goal then goes to `/api/agent` with `team: true` (only a JSON
`true` counts), which calls `run_agent(team=True)`, so the supervisor's per-run and daily
limits, one run at a time and `agents off` hold exactly as for `agent team` typed in chat, and
`/api/agent` stays off a `personal` account's route list. Each step in the live trace carries
`agent`, `depth` and `tier`, and the page labels it **Planner · ultra** or **Helper a1 · fast**,
with a helper's steps indented (`.tstep.sub`). A helper's steps arrive before the planner's
`delegate` step that started it, because that step only finishes when the helper does.

**The code playground** (`#/code`, `/code`, the nav's Code). A JavaScript editor (a textarea
with a line-number gutter; Tab and Shift+Tab indent, Enter keeps the indent, Ctrl+Enter runs,
**Escape then Tab leaves the editor** so Tab is not a keyboard trap), Run/Stop, an output pane
and **Explain**. The code runs in an `<iframe sandbox="allow-scripts">` made from `srcdoc`, so
it has an opaque origin: it cannot read the page, its API token or its storage. A `srcdoc`
frame inherits the page's CSP, which has no `'unsafe-eval'`, so the code is not `eval`'d: it
is written into a `<script>` carrying the page's nonce, after a one-line bridge script that
forwards `console.*`, errors (with the line counted from the user's first line) and unhandled
rejections by `postMessage`. The frame's own `<meta>` CSP adds `default-src 'none'`, so the
code can fetch nothing. It can still navigate itself to a site the page's `frame-src` allows
(`www.openstreetmap.org`, for the map), so the page promises no access to the app, not no network;
the nonce it can see is the process's script nonce, worth nothing without an HTML injection in the
page. A `</script` or `<!--` in the code is escaped first, the latter as `<\x21--`, which every
JavaScript context (unicode-mode regular expressions included) reads as `<!--`. Measured in Playwright's Chromium, a busy
loop in the frame does not stall the page (a sandboxed frame runs in its own process), so Stop,
which removes the frame, ends a runaway loop; that was not measured in the desktop window's
WebView2. **Explain** posts the code and the last error to `/api/explain`, which streams
`ChatTiers.explain_code` (smart → fast → backup) and **never goes through routing**: code
is full of words the router reads as commands. The route is on the `personal` list, since it
is a chat answer and runs nothing. The editor's text is kept in `localStorage`
(`jarvisIdeCode`). Python is not offered: running it would need a server-side HIGH-risk
operation behind an approval card. A JavaScript (or unlabelled) code block in a reply gets
an **Open in IDE** action (`.codeacts`); `mdToHtml` keeps the fence's language as
`data-lang` to decide.

The **Pipeline** page (`#/pipeline`, `/api/pipeline`) is the live job-search board: a
base-resume panel (paste text or load a PDF/DOCX/TXT path), a **Pull from Jobright** button,
a **Clear leads** button, a stage board (lead → applied → … → offer) whose cards show a
live **ATS score** (local, no LLM) and per-job **Tailor** → grounded one-page resume, then
**PDF** (download via `/api/resume-pdf?id=`) + **Preview** (inline iframe). Tailoring runs
on-demand through the resume CoPilot; PDFs render via Chromium under `data_dir/resumes/`.
