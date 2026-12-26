# ERRORS.md — failure log

Mistakes and their root cause + fix, so they don't recur. **Start at the symptom index:
search it for what you are seeing** — an error text, a wrong behaviour, a test that lies —
before debugging. Each line gives the cause and the guard that now holds it; the dated
sessions below carry the detail, newest first.

**After any real bug or near-miss:** add one index line under its area (symptom → cause →
guard, with the date), and a session entry only when the line cannot carry the lesson.

## Symptom index

### Tests and verification
- **"That's wrong, it's X" was kept in every test and lost in the running app** -> the model router made a
  command of it (`forget correction 1`), and the fake router in the tests always said "chat" -> a
  correction of a chat answer skips the router (`test_corrections.py`, whose fake router now returns
  commands). A fake that always agrees hides the step it stands for. (12-25)
- **The code playground's "no network" test stayed green with the frame's own CSP removed** →
  it checked a plain `fetch`, which from the sandbox's opaque origin fails on CORS whatever the
  policy says, so it proved nothing about `default-src 'none'` → the test fetches with
  `mode: "no-cors"`, which only the frame's policy stops (`test_browser_regressions.py`
  `test_the_code_playground_runs_javascript_sealed_off_from_the_app`, reverted and caught). (12-03)
- **A test that saves a file failed once in a full run on Windows and passed when run again** (11-20:
  a reminder schedule, then a research report) -> most likely (not reproduced in 2,400 runs and a
  clock sweep) `os.replace` raising PermissionError while another
  program (an antivirus scan, the search indexer) has the file open for a moment, and the save failed
  the turn -> `storage._replace` retries a busy replace on Windows four times within a second
  (`test_storage_replace.py`); the reminder test now prints the reply if its hint is missing.
- **Despacito kept opening in the browser and the volume kept changing (again)** → only
  `run_tests.py` made `os.startfile` / `webbrowser.open` / `keybd_event` inert, and probe and
  review scripts (both agents) imported the `Everyday` harness directly, whose fake YouTube
  lookup answered with Despacito's id → importing the harness switches them off
  (`desktop_guard.py`, held by `test_desktop_guard.py` in a fresh interpreter), and the fake id
  is `testvideo01`. Never run `handle()` with a live desktop. (10-09, 09-27)
- **The desktop guard left the Edge/Chrome app window live** (review, 12-03) → `make_desktop_inert`
  covered the browser, `os.startfile`, keys and system controls but not `webui._launch_app_window`
  (`subprocess.Popen` of `msedge --app=`), and two test files `importlib.reload(webui)`, which would
  undo a plain patch → the guard stubs it, and a `sys.meta_path` hook re-applies the stub after every
  import or reload (`test_desktop_guard.AppWindowTests`).
- **The Magpie-tab browser test failed on CI at "817 not less than 800"** with every sentence
  in order → a speed bound standing in for a cause → the next sentence's synthesis is held
  open, so the first can only play if playback does not wait for it; a page that waits
  deadlocks into the 4 s hang bound (Codex's design, #256). A threshold a shared runner can
  miss is a flake. (10-08)
- **The wake test failed on CI with "no clip was sent to /api/wake" after 20 s** → Chromium's
  fake microphone beeps for less than one 4096-sample frame every 512 ms, so a clip opened only
  when a beep straddled a frame boundary and never met 600 ms of quiet (each ran to the 6 s cap);
  under CPU throttling dropped frames lost the straddle → the test hands the wake listener frames
  of a known level, and separately waits for microphone frames carrying sound (`DRIVEN_WAKE`,
  `test_browser_wake.py`). (10-21)
- **Web-server tests fail with 403, `403 != 400` or WinError 10054 only while another
  worktree's suite runs** → eight `test_webui_*` files bound fixed ports (8793-8800), and the
  stdlib server's SO_REUSEADDR lets a second Windows process bind a served port, so requests
  hit the other run's server and its different API token → bind port 0 and read
  `server_address[1]` (`test_no_test_server_binds_a_fixed_port`). (10-14)
- **The fixed-port guard passed a test server bound to `port = 8798`** → it scanned the source
  for a literal port in `Server((host, N))`, so a variable hid it (Codex, on #290) → the runner
  refuses any non-zero bind at runtime, and the guard plants a probe that binds a free port. (10-18)
- **A test passes against the bug** → the guard could not fail (`delete crypto.randomUUID`
  hits nothing on the prototype; a second cache layer masked the first) → revert the fix and
  watch the test fail before believing it. (09-12, 09-17)
- **A frozen-clock test passes on most days and fails on some after a method moved out of
  `orchestrator.py`** → `patch("laptop_agent.agents.orchestrator.datetime", …)` freezes that one
  module only, so the moved code reads the real clock (caught while planning the split, before
  any move) → `patch_agents(datetime, …)` (`tests/agent_patches.py`) patches every `agents/`
  module holding the object, and raises when none does. (11-10)
- **A revert "proves" the code is dead** → the revert was wrong: a later CSS declaration won,
  or a scripted edit hit the wrong line → anchor edits on the line that names the thing. (09-19, 09-20)
- **"Visible" in the test, not on screen** → `hidden` is false inside a `display:none`
  parent → assert `getBoundingClientRect().height > 0`; compare pixels for clipping. (09-19, 09-17)
- **A layering bug in a screenshot** → a 250ms fade-in → check computed opacity and
  `elementFromPoint` before touching z-index. (09-26)
- **Every test file passed alone, and nine tests failed in CI with "While answering I noticed something
  wrong with me" on their replies** → storage warnings live for the whole process, and CI runs every
  file in one → `run_tests.py` clears them before each test (`test_run_tests.py`); a change that reads
  process-wide state needs one run of the suite in a single process. (12-25)
- **A test passed all day and failed in CI just after midnight UTC** ("since today at" became
  "since Friday") → its sample was an hour before now, which is yesterday in a day's first hour → build
  the expected day from the sample; `TZ` set to an offset that puts the local time at 00:05 reproduces
  it on Windows too (`test_diagnosis.py`). (12-25)
- **Two equal-looking paths differ only on Windows CI** (`RUNNER~1` against `runneradmin`) → the runner's
  temp folder has a short name and the app resolves paths → `.resolve()` the expected path; a `TEMP`
  set to a short-named folder reproduces it (`test_fileops.py`). (12-25)
- **`FAILED (errors=1)` with no test name** → `| tail` cut it → read `test-failures.log`. (09-22)
- **"fix my script hello.py" reached the chat model, which guesses at an error it never saw** → no tool
  ran the script → `code run` / `code fix` (`tools/codefix.py`): the script runs (asked) in its own
  folder with a time limit and list arguments; a failure goes to the model with the file, the whole
  corrected file comes back, the diff is on the card, and the old version is backed up before it is
  written (`test_codefix.py`). Developer-only. (10-14)
- **Two code fixes in one second lost the first backup; a file edited while the write card was
  open was overwritten** → timestamp-only names collided, and approval resumed with stale
  source → create backups atomically with unique names, preserve the original bytes, and
  refuse if the script changes before or during backup (`test_codefix.py`). (10-18)
- **A test file prints OK, then the process hangs or fails with WinError 32 deleting
  `jarvis_tests_*`** (Windows) → a test left background work running at exit: `run_desktop()` with
  `_warm_wake` live was still loading Whisper's torch DLLs (2 of 3 concurrent runs hung), and an
  unforced `system_metrics()` left a probe process whose working directory was the scratch folder →
  patch the warm-up, sample with `force=True`; both tests assert no such thread is left
  (`test_hotkey.py`, `test_obsidian.py`). (12-25)
- **A targeted run said OK, CI went red** → `run_tests.py` reads only its FIRST argument, and
  structural guards live elsewhere (`_handle` < 220 lines, `OTHER_BRANCHES`, page scans) →
  one file per invocation; full suite for orchestrator, dispatch, `access.py` or page changes. (10-01)
- **CI red for one obvious reason** → fail-fast marks the other jobs `cancelled`, not
  failed → read every job; read a branch's CI after its first push. (09-17, 09-26)
- **A browser test failed on one CI run and passed on the other, same commit** → it asserted
  the order a threaded server received two requests the page sends at once (Magpie prefetch)
  → assert what was asked; order is the client's to prove. (10-07)
- **Browser test passes here, fails on CI** → the page re-derives state from its own polls
  (`/api/health` every 12s), or the test counts frames tuned to this laptop → hold state
  against the polls; assert shape, never a frame count or duration. (09-26, 09-17)
- **A test fails at certain hours** → a time with no date, or a day word counted from now
  near midnight → give every time a day; stop the clock (`StoppedClock`); reproduce with
  `TZ=XXX-04:39:10`. (09-26, 09-27) **On certain days of the week** too: "the date on friday" is
  "— tomorrow" every Thursday, which broke CI on a docs-only PR → the same stopped clock; sweep a
  date test file over all seven weekdays by patching `orchestrator.datetime`. (10-08)
- **Unit tests green, the page does nothing** → the fixture used a remembered shape
  (`content`) where the client sends `{"role", "text"}` → copy fixtures from the client's
  code; use the feature through the page. (09-26)
- **A test that cannot tell the fix from the bug** → the fixture put the distractor next to
  the answer, unlike the live failure → build fixtures in the live failure's shape. (10-01)
- **A docs edit fails `test_planner`** → the repo-prose corpus test routed a doc
  sentence to a tool ("split at full stops": `full` is a window position) → reword the doc. (10-01)
- **A corpus or harness gives a confident number** → wrong register (docs, not conversation),
  ids that moved, a wrong check → read raw output; resolve documents by source substring. (09-20, 09-12, 09-26)
- **An offline eval disagrees with the live app** → a different document pool changes IDF →
  reproduce on the live store's contents (`data_dir/knowledge.json`). (10-01)
- **Running the suite opened YouTube / changed the volume** → OS handoffs escape the socket
  guard → the runner stubs `os.startfile`, `webbrowser.open`, `keybd_event`. (09-27)
- **Windows CI: same file, different path** (`RUNNER~1`) → compare with `samefile`. (09-28)

### Routing and the chat model
- **"Create a file called notes.txt" got a cheerful answer and no file, with nothing in `failures`** →
  only folders (`workspace`) and documents had a tool, so it was answered as chat, which counts as a
  success → `file create` / `file draft` (`tools/fileops.py`), and a chat answer to a laptop action no
  tool took now says nothing was done and writes it up (`repair.py`; `test_repair.py`,
  `test_fileops.py`). (12-25)
- **"turn off my alarm for tomorrow" stopped nothing and "cancel tomorrow's alarm" looked for a
  reminder about "tomorrow's"; "pause the timer" reached the chat model** (2026-12-18) → no command
  could leave one day out of an alarm or hold a timer, so the cancel pattern took the day as the
  reminder's words → `alarm skip <day>` and `timer pause|resume`, routed whole-sentence by `_ALARM_SKIP`
  and `_TIMER_HOLD`; a paused timer is left out of `ReminderStore.list()` so nothing delivers it
  (`tests/test_alarm_skip_timer_pause.py`).
- **A list was read off a word inside it** - "add machine learning papers to my briefing" saved
  the laptop line, "bottom 2 regions by revenue" called the lowest the leader, and "calculate total
  revenue by region in x.csv" went to the chat model (review of #296) → section words matched with
  `.search`, the insight read the ranking's first as its highest, and the calculate prose rule did
  not know breakdowns → sections fullmatch the whole part, the insight takes max/min by value, and
  the prose rule asks `breakdown_request` first. (10-17)
- **Stop during a briefing waited for an unrelated slow feed** (Codex's review of #296) → the
  feeds' `with ThreadPoolExecutor` block waited for every thread on exit, and results were read in
  section order → `wait(FIRST_EXCEPTION)` re-raises a section's OperationCancelled at once and the
  pool shuts down without waiting; tests join the `briefing` threads before cleanup (`test_briefing.py`). (10-18)
- **A personal account could change the developer-only briefing by approving a learned
  `briefing_format` fact** (found integrating #296 with #288) → `learn from chat` is everyday and
  saved any proposed key, a second door beside "remember" → `LearnTool(allowed=...)` drops a key the
  orchestrator refuses before the card (`_briefing_by_remember`), so it is neither shown nor saved
  (`test_learn.py`). (10-18)
- **"set my briefing to weather and news" saved a briefing of weather alone, then read the
  news out** → the multi-request splitter cuts at "and" wherever every part routes on its own,
  and "set my briefing to weather" and "news" both do; the typed form split the same way,
  because the catch-all `briefing` route reads it as a plain briefing → a sentence that is, or
  routes to, `briefing set/add/remove` stays whole (`_split_requests`); "give me my briefing
  and set a timer" still splits. A list joined by "and" inside one argument needs this for
  every new verb that takes one. (10-16)
- **"create a workspace folder and fill files with python basics" made one Markdown document** → no tool could make a folder or write several files, so the model router substituted the document tool → `workspace <request>` (`tools/workspace.py`): the name and place come from the words, the model only plans the files as JSON, one unsafe path refuses the whole plan, and one HIGH card lists every file before anything is written; developer-only; the router leaves "how do I create a folder in python" to the chat; a path that is both a file and a folder ("src" and "src/app.py", any case) is refused before the card (Codex's review) (`test_workspace.py`). (10-13)
- **A failed workspace write said "nothing was left half-written" while the folder was still there** → `rmtree(ignore_errors=True)` can silently leave files Windows holds open → the folder is checked after the cleanup and, if it survived, the reply names it (Codex's review of #282, `test_workspace.py`). (10-18)
- **"make my downloads folder less cluttered" made a folder; a plan with a README fence was "not usable"; a folder that appeared while the card was open was written into; "in C:\My Projects" created C:\My** → the router matched a prefix, the fence regex stopped at the inner ```, the free name was checked before the card and not claimed, and an unquoted path stopped at the space → the whole sentence must ask for a folder (`_WORKSPACE_ASK`), the plan is read with `raw_decode`, the folder is claimed by an exclusive mkdir after the card and removed again if a write fails, a place that does not exist is refused, the name and place come only from before the contents, .url/.lnk/.scf/script files are never written, the card shows the start of each file, and the writer's tokens are clamped to the endpoint's cap (`ReviewOf282Tests`). (10-17)
- **"and in feet?" after "convert 5 miles to km", "and in london?" after the time in Tokyo,
  "and halloween?" after the days until Christmas all went to the chat model** → a follow-up
  was only ever an answer to a question we had asked, and the refusal check reads "what about
  meters" as a new question → `_asked_again` rebuilds the request from the previous answer's
  shape, needs a connecting word, and keeps it only if it parses as its own request. Three
  traps: the page and the CLI send each turn back with its tool data after a line break, so a
  whole-turn match passed every test that sent plain text and matched nothing in the app (only
  the first line is read, and the tests send the page's own shape); the answer writes "1,500
  metres", which the parser read as 1.5; and on Windows the laptop's own zone is "Eastern
  Daylight Time", which a one-word label pattern missed. (10-10)
- **"and thanksgiving?" after "how many weeks until christmas" answered in days, and
  `test_a_count_of_days_is_asked_again` failed on main from 19 to 25 December** → `_asked_again` read
  the unit from the answer's words, and under a week away the answer is "6 days" (hours are lost the
  same way in the last day) → the answer's data carries `counted_in`, read before the words; the test
  ran on the real clock, and on 25 December its "in hours" check met "Christmas was … ago" → its clock
  is stopped (`test_everyday_requests.AskedAgainTests`, each half reverted and caught). (2026-12-25)
- **"what about 10?" after a conversion and "and in london?" after "convert 9am pst to ist"
  still reached the chat model** → `_asked_again` knew only a new unit, a plain clock and a day
  count → `units.convert_again` rebuilds a new amount from the answer's own units ("and 12 km?"
  turns it round; another kind of unit, or an answer in two units, is left alone), and a time
  between zones or a gap takes a new place or time. Trap: "1,500,000 metres" counted as three
  numbers before its commas were stripped, so it was refused as a two-unit amount. (10-11)
- **"and in london?" after the weather, "and 20%?" after a percentage, "what about 91?" after a
  prime check, "and easter?" after "when is thanksgiving", and "again" after a coin or a die all
  went to the chat model**, which cannot see a forecast and invents a roll → each is rebuilt from
  the previous answer's shape (a forecast's place only when the zone table knows it as a whole),
  and "again" re-runs the user's own draw request, since "You rolled a **14**." does not say d20.
  Two traps: a percentage answer "(15/100 × 200) = **30**" has a conversion's "X = **Y**" shape,
  and the conversion branch returned None instead of letting it fall through; and a weekday
  pattern written in lower case never matched "Thursday". "random number between 5 and 10" had
  no route at all without a verb. (10-11)
- **"what's 5 feet 10 inches in cm" reached the chat model; a 15% tip said "12.6 (exactly
  63/5)"** → a conversion read one number and one unit, and an exact decimal was shown beside
  its own fraction → `units._compound` makes a two-unit amount (5'10", "6 foot 2", 2 lb 4 oz,
  2 h 30 min) one, keeps it as said, and answers "to feet and inches" in both; "convert how
  tall is…" from the router parses too; a negative is split by its size and signed once
  (divmod floored -90 min to "-2 hours 30 minutes", Codex, #254). A fraction is shown only when
  the decimal is not exact. (10-08)
- **"turn the volume all the way up", "max volume" and "go back to the last song" went to the
  chat model** → the volume route read only numbers, the previous-track key only "previous
  song" / "go back a song" → the two ends of the range in words, and "back to the last/previous
  song", as whole sentences ("the last song was great" stays chat). (10-08)
- **"average of 1,000 and 2,000" said 0.75; "15% of 1,500" and "split 1,200 between 4" failed;
  a 5,000-digit "is N prime" raised** (Codex's review of #246) → thousands separators came out
  after the phrases had read the numbers, and `int()` refuses a numeral over 4,300 digits → the
  separators go first; a numeral longer than the prime limit is refused by its length. (10-08)
- **"add milk and bread to groceries" went to the chat model** → the list routes needed "my X
  list" → a bare list name is accepted when memory.py knows it (`KNOWN_LISTS`, read from its
  aliases, not copied), never "task" or "shop" alone ("add a comment to the task"), and "add
  salt to the soup" stays chat. (10-08)
- **"say this again in French", "say that one more time in English" were translated, and the
  second answered "I do not know the time zone 'english'"** → the repeat exclusion named only
  "that/it again" (#245), and the clock's loose fallback took any time word before "in X" →
  this/that/it with again/one more time/once more; the fallback needs a zone that exists. (10-08)
- **"is 97 a prime number", "the average of 4, 8 and 15", "round 3.14 to 1 decimal", "5
  factorial" went to the chat model** → the calculator knew only operators → phrase rewrites
  and a prime check, as whole sentences ("round trip to boston" stays chat). `round` is half
  up on the written digits now: Python's gave 6 for 6.5 and 2.67 for 2.675. (10-08)
- **"how many tablespoons in a quarter cup" went to the chat model** → the units tool read
  only digits as an amount → a fraction said just before a unit ("half a cup", "three quarters
  of a cup", "one and a half cups", "a cup and a half", "3/4 cup") is rewritten to a decimal;
  a "half" anywhere else is left alone. (10-08)
- **"Say never again in French" went to chat; "French word for a man who sings" translated
  the whole description** → an `again` check rejected literal phrases, while a four-word
  limit admitted a relative-clause definition → reject only repeat requests (`that/it
  again`) and leave `who/that/which` descriptions to the model. (10-08)
- **"How hot will it be in my oven" gave an outdoor forecast** → the future-weather
  location tail accepted household objects as places → leave possessive locations, any
  "a/an" ("in a sauna", "in a desert" - no list needed) and "the" + a household object to the
  router; keep Austin and the UK fast. (10-07)
- **"translate this into French: …", "say good night in Hindi", "how to say X in Korean" went
  to the chat model** → the translation routes knew only a closing language and "how do you
  say" → a colon form in `parse_translation` (read first, since the text may end in a
  language), "how to say", "say X in Y", the language first; "say something / say that
  again" stay chat. A probe of 50 phrasings through `handle()` found them. (10-07)
- **"how hot will it be in Austin on Saturday" and "a bit louder" went to the chat model** →
  only "how hot is it" and a bare "louder" were known → the future tense as a whole sentence
  (a short place and day words only: "how hot will it be if i add more chili" stays chat), and
  a volume step with its size before or after it. Found by an offline probe. (10-07)
- **A question defining a tiling feature tried to arrange a window** → the loose
  layout-phrase fallback bypassed the question guard used by explicit placements →
  keep that fallback for spoken imperatives but reject questions and decisions. (10-06)
- **"what's the best way to cook rice" took 20-80 s** → `_advise` and `_DECIDING` treated
  every "best way to" as a decision, so a how-to went to the advisor's research run → only an
  explicit decision ("help me decide", "should I X or Y") goes there; a how-to is a plain
  question answered directly (Jeevan's call). (10-06)
- **"Play my voicemail/messages" opened YouTube** → the broad `play <target>` rule
  treated a personal inbox as a song, and the music tool would do the same with a
  model-routed command → share one personal-message guard between router and tool;
  keep a song titled "Voicemail" playable. (10-05)
- **"Write up a one pager" put `up` in the document topic** → the document heuristic
  stripped `write` but not its phrasal particle → consume `write up` together, and assert
  the generated file's request and visible reply. (10-05)
- **"Throw together slides" answered as chat or saved a PDF** → the heuristic and
  document format parser recognized only narrower creation verbs → keep both front-deck
  expressions aligned and assert the saved PPTX format through `handle()`. (10-05)
- **"Set the volume to fifty" answered as chat** → the level route accepted only digits,
  though voice transcription spells numbers out → use the calculator's existing number
  grammar for level words and assert the visible percent reply through `handle()`. (10-05)
- **"Could you make a slide deck" returned a PDF** → the router understood the request, but
  `document.split_format` recognized only `can you`/`please` before a front-named deck → keep
  the router and format parser's courtesy forms aligned; assert the saved format and reply,
  not just the routed command. (10-05)
- **A request answered by a model that cannot see the data** → a hand-written word list
  missed plurals (`_TOOL_SIGNALS`) → enumerate lists against real inputs; add a noun as users
  say it. (09-20)
- **"Find the email from Alex about the budget" read an inbox digest** → a broad
  "find ... email" rule won before targeted search, and IMAP treated a natural sender/topic
  phrase as one TEXT literal → route named senders first and search FROM plus TEXT. A
  `@gmail.com` sender is not an instruction to switch to Gmail OAuth; only an explicit
  provider suffix chooses that account. Assert the visible matching reply. (10-05)
- **"Search my email for the budget" got a chat answer** → search recognized "search email"
  but not the spoken possessive before "email" → accept "my/the" and assert the mailbox
  query and reply through `handle()`. The dictated "and then tell me what you find" must
  not be sent as literal search text. (10-05)
- **"Emails from yesterday" searched for a sender named yesterday** → the sender search
  ran before a period-based inbox read → reject a time span as a sender while preserving
  "from my landlord". A mention such as "new email standard" is not an inbox-read
  request; require a whole-sentence unread ask. (10-05)
- **One phrasing routes, fourteen do not** → an exact-string route → match the shape, polite
  prefix included; reproduce a backlog item's scope first. (09-20)
- **Every phrase with an apostrophe missed its tool from a phone** (8/8 contract phrases) →
  keyboards type "what’s" and every route is written with `'` → `_fold_apostrophes` folds
  them up to the first verb that takes a path. Exempting only sentences that START with one
  folded "please read file Jeevan’s notes.txt" (Codex's review). Test input copied from a
  desktop keyboard hides the whole class. (10-05)
- **`read file "C:\…\notes.txt"` → "File does not exist"**, and with "please" in front the chat
  model answered → Windows' "Copy as path" quotes the path, and a `?` after it was read as
  part of the name → `_clean_paths` unquotes a quoted span that looks like a path and drops a
  `?` after one. A quote counts only at a word's edge, or the apostrophes in
  `C:\Jeevan's docs\the kids' photos.txt` pair up. (10-05)
- **Routed to the right tool, which then refused it** ("what's 70 fahrenheit in celsius" →
  "I don't know how to do that yet") → the router prefixes `convert` and the parser stripped
  it only before "how many" → strip it before every lead-in the parser reads. A contract that
  checks the routed command cannot see this: assert the reply. (10-05)
- **A trailing "please" hid the request** (24/73 contract phrases) → every route ends in
  `[?.!]*$` → `strip_address` drops a trailing please/thanks unless it is the content ("say
  please"). A test of a router guard must reach the router: a bare "remind me …" is a direct
  command, and the first test passed with the guard removed. (10-05)
- **Ordinary talk triggers a tool** ("good news, i got the job" → headlines) → a keyword
  anywhere in the sentence → whole-sentence grammar; refuse words only talk uses. (10-01)
- **"what's happening in the world today" got a web search, not headlines** → the news
  grammar needs the word "news" → `_WORLD_NEWS`, whole sentence, a pronoun is no topic. (10-05)
- **"I don't know how to do that yet" for an answerable question** → the router echoed the
  input as a command nothing runs → answer it as conversation (`_DECLINED`). (10-01)
- **A reminder refused for "no time", though the time was said** → it was said first
  ("every monday at 9 remind me…") and only the words after "remind me" were kept → carry a
  leading run of time words (`_TIME_FIRST`); "tell me at 3pm to…" starts like a question, so
  it needs its own route (`_TELL_ME_AT`). Found by an indirect-phrasing corpus, not the
  contract: a prefix check cannot see a dropped time. (10-05)
- **"What reminders do I have tomorrow" read every reminder** → the list route dropped
  the named day → preserve it as `reminders on <day>`, resolve it on the laptop clock,
  filter one-off due instants by their local date and include repeating jobs scheduled
  for the day; omitting those falsely said "no reminders". Sweep all seven weekdays. (10-08)
- **The model asks "May I…?" and never acts** → the prompt quoted the forbidden replies
  (17/25 → 1/25 reworded) → state the rule, never the bad example. (10-01)
- **The model says it cannot do something it can** → the prompt said only what it cannot →
  `_CAPABILITIES`; a new tool goes there and into the routing contract, in the model's own
  phrasings. (09-28)
- **The model reports a file, image or action that never happened** → `_NO_TOOL_CLAIMS`;
  widen the guard to the class, not the instance. (09-12)
- **A list in a pattern drifted from its owner** (`_POSITION_WORD`) → derive it from the
  owning module, or test that the two lists match. (09-20)
- **"my screen is cracked, what should i do" took a screenshot** and sent it to the vision
  model (MEDIUM, so no approval card) → `"my screen" in lowered` and a look-verb-anywhere
  regex → `_SCREEN_ASK`, the whole sentence asking to look. A route that captures private
  data must never match on a noun alone. (10-05)
- **"what's on my screen" described only the app ("that dark window is me")**, whatever was
  behind it → asked from the app, the app is the front window, so the full-screen capture was
  mostly the app, and the prompt told the model it ran "on this very screen" and to call itself
  out → with our window in front, the first visible window beneath it is captured with
  PrintWindow (`pick_window_behind`); the prompt names the window and carries the question
  ("…and tell me X" was dropped); one capture file is overwritten (4,456 were left in temp).
  "watch my screen" answers later chat questions from a fresh look, never for a `personal`
  account (`test_screen_watch.py`, guards reverted and caught). (12-06)
- **One developer's "watch my screen" answered another account's questions (and a scheduled
  job's) from the screen**; a capture file held open by a viewer failed the turn; a window that
  would not render became a silent capture of every screen → the watch was one process-wide
  timer, the stale capture's delete was not caught, and the fallback recorded nothing
  (`ctypes.ArgumentError` escaped it too) → the watch belongs to the account that started it,
  the delete records and carries on, the fallback records the window it could not take
  (`test_screen_watch.py`, each guard reverted and caught). (12-08)
- **"what do you see in this code" turned the webcam on** - the capture has no approval gate
  and the frame goes to the vision model → "what do you see" / "look at me" matched anywhere →
  `_WEBCAM_ASK`, whole sentences or a request that opens by naming the camera. Same class as
  the screen: sweep every route that captures for substring matching. (10-05)
- **"increase 80 by 15%", "what percent of 200 is 50", "0.75 as a fraction", "sum of 1 to 100"
  and "cube root of 27" reached the chat model** → the calculator's phrase table lacked them →
  each is rewritten to an exact expression (`cbrt` added; a range either way round; a decimal
  as a fraction answered like a prime check). (10-10)
- **A refused 5,000-digit sum or fraction took 13 seconds** → unanchored number phrases retried
  at each digit before the parser's length check → skip phrase scans and arithmetic routing
  when the original request exceeds the accepted expression length. (10-10)
- **"convert <400 nines> miles to km" answered "inf miles = **inf kilometres**", and "<5,000
  nines> feet 2 inches" raised ValueError in the tool and the router** → `float()` of a numeral
  past its range is infinity, not an error, and `int()` refuses past 4,300 digits → the converter
  refuses an amount or answer that is not finite, and a whole part over 300 digits is not made a
  compound. (10-10)
- **"what's the tip on 64 dollars at 20 percent", "7% sales tax on 49.99" and "how long is 90
  minutes in hours" reached the chat model** → the tip phrase read only "N% tip on X", and a
  conversion could lead with "how tall/heavy is" only → the amount may come first ("tip/tax on X
  at N%"), "tax" reads like "tip", and "how long/far/big/hot/cold/warm/fast is" leads a
  conversion; the word list is shared with the line that strips the router's "convert". (10-11)
- **"did anyone email me today" and "what did i download today" ran a web search; "what files are
  in my downloads folder", "is my laptop plugged in" and "what's bitcoin at" reached the chat model**
  → "today" made both questions about the user's own things read as news, and no route knew the
  rest → they go to the inbox, to `scan files ~/Downloads by date` (newest first, a new scan
  order), to a folder scan, to system status, and bitcoin/markets count as live. "what/where/when
  did i …" is never searched for, except "what did i miss". Trap: the target guard refused
  `~/Downloads` because "download" is not "downloads"; a longer word's singular now names it,
  never a short one ("news" is not named by "what's new"), and only as a whole word: as a
  substring "a documentary" named ~/Documents (Codex's review). The day said is kept: "what did i
  download today" listed a file from three days before; now only that day's, or "Nothing … changed
  today" with the newest named. (10-11)
- **"can you tell me what time it will be in 3 hours", "would you mind telling me when daylight
  saving ends", "can you check if my laptop is plugged in" and "can you tell me the tip on 64
  dollars at 20 percent" reached the chat model**, though the question inside each routes → the
  routes matched the question only at the start of the sentence, and the indirect word order
  ("what time it will be", "when daylight saving ends", "my laptop is plugged in") was never
  written → `_inner_question` strips the "tell me / check if" lead for the clock, the calculator
  and system status, and those forms exist; "my laptop is plugged in" said on its own is a
  statement and stays chat. After "tell me" the "if"/"whether" stays on the question, so the
  plugged-in predicate takes it (Codex's review of #277) - that predicate only, so "tell me if you
  agree" stays chat. The calculator reads the verb last too: "tell me what 15% of 80 is", "tell
  me if 97 is prime" ("97 is prime" alone is a statement and is not checked). (10-13)
- **"how much ram am i using" was answered by the chat model**, which cannot see this machine →
  `_SYSTEM_ASK` knew "ram usage" but not "how much ram/memory/cpu am i using / is free / do i
  have" → those forms route to `system status` as the whole sentence, so "how much memory is
  free on my phone" and "how much ram do i need for gaming" stay chat (Codex, #259). (10-09)
- **"minimize distractions while studying" answered "no window matches"** (22 of 24 ordinary
  sentences) → `_ARRANGE_ASK` took a verb with a position word anywhere after it, or
  "minimize" plus any word, and the `split`/`snap`/`arrange` prefixes only looked for a
  position → a whole sentence with a short name that no function word is part of, shared by
  the router and the prefixes (`asks_to_arrange`). (10-05)
- **"give me a template for a follow up email" read the inbox** (14 of 18 sentences that
  only mentioned email; MEDIUM, so no card) → `"new email" in lowered` and verb-anywhere /
  "latest … email" regexes → `_MAIL_ASK` / `_MAIL_DIGEST_ASK`, the whole sentence asking for
  your mail. The same sweep, applied to a route that reads private data. (10-05)
- **"the police will investigate the crash" started a web research run** (14 of 16 ordinary
  sentences) → `research|look into|investigate|read up on` matched anywhere →
  `_RESEARCH_ASK`: the request opens the sentence (polite prefix or "I want you to"), and
  "do some research on X" no longer keeps "on" in the topic. (10-06)
- **"stop the alarm" deleted a schedule** → an ambiguous verb wired to the destructive
  action → the safe reading wins and says how to ask for the other. (09-26)
- **"remind me how to center a div" → "I could not find a time in that"** → "remind me" was
  always a reminder, on the direct prefix, the instant router and the model's route →
  `asks_to_be_told`: "remind me what/how/who/where/why…" with no time in it is answered,
  on all three. "remind me what to buy at 5pm" is still a reminder. (10-06)
- **"my name is on the list" stored the user's name as "on the list"**, which every chat
  prompt then carried → `_MY_FACT` took any value → `_plausible_fact`: a phone needs
  digits, an email an `@`, a date may start with "on"/"in" but not "next"/"coming", and
  any other value may not start with a preposition or "when/that/not". (10-06)
- **"do not open youtube" opened YouTube** ("do not remind me…" set the reminder) → routes
  match anywhere, so a leading negation was skipped → `is_negated` holds EVERY route, since
  the model may still answer with the positive; "don't forget to…" asks for the thing and is
  not a negation - it may become a reminder and nothing else, since the model once routed it
  to `open url …mom.com`. Guarding only the instant router, and calling one good live sample proof,
  was #191's mistake (Codex's review): a safety property needs a guard, not a sample. (10-05)
- **A shell command for a sentence that never asked for one** ("change my desktop background"
  → `reg add HKCU\…`) → the LLM router fills the gap with the shell, despite the prompt
  saying not to → `_repair_shell_command`; the rest of tool substitution is an OPEN limit in
  CLAUDE.md, measured and not fixed. (10-05)
- **"it's" saved as a name; `1e309` read as 309** → filler accepted; no left boundary on a
  number → `_meaningful`; `(?<![\w.])`. (09-26)
- **A validator rejects the common phrasing** → it rejected a shape → look for the wanted
  thing. (09-11)
- **"convert 5k to miles" said kelvin and miles do not convert** → a bare "k" was always
  kelvin → against a length it is kilometres. Found with four routes missing a common form
  ("get me up at 6", "split 90 dollars three ways", "how far is it to boston", "do i need
  anything from the store") by an everyday-phrasing corpus. (10-05)
- **"how long does it take to drive to chicago" got a chat answer** → only "how long to
  drive" was a route, and nothing could start from where the user is → `_DRIVE` (start
  before, after or absent) and `distance here to …` via the IP lookup "around me" uses. (10-05)
- **"what alarms do i have" and "how many items are on my shopping list" were answered by the
  chat model, which cannot see either** → only the next alarm was routed, and a list was shown
  only when asked what is on it → an `alarms` listing (one-off and repeating, labelled exactly
  "Alarm", so "fix the fire alarm" is not one) by
  whole sentence, and "how many items/things are on/in <list>" shows the list. (10-08)
- **Follow-ups lose the conversation** → a model-facing path without `history` → every one
  takes `history` and `context_block`; rank on the user's words (`context_query=`). (09-10)
- **"what timers are running", "is my timer still going", "how many reminders do i have" and
  "show my facts" were answered by the chat model, which cannot see any of them** → each
  listing knew only a few phrasings → whole-sentence routes to `timers`, `reminders` and
  `memory`; "how many" is not a prefix, so "how many reminders can an iphone hold" stays a
  question. `timers <name>` answers about the one asked for, and only a saved timer label
  ("Egg timer (5 minutes)") is a timer, not a reminder to "fix the egg timer" (Codex, #257). (10-09)
- **Confident wrong counts from the agent** → it got a sample → hand it quantities
  (`total_files`, `by_extension`) and say when text was clipped. (09-11)
- **A count instead of an answer** ("1 scheduled job(s).") → the content was only in `data`
  → name what is counted. (10-01, 09-11)
- **The agent answered with its own deliberation, or a file that does not exist** → a reply
  with no ACTION/FINAL was taken whole, and the model writes ACTION, an invented OBSERVATION
  and a FINAL built on it in one reply → trust a reply up to its first upper-case ACTION, cut
  an OBSERVATION it wrote, ask once more (#172). Log the raw replies before trusting an eval. (10-02)
- **A command the agent was cut off in the middle of** → `finish_reason: length` stopped at
  the transport → `CutOff` reaches the loop; never run, one retry, never the partial (#178). (10-02)
- **What the user said ("one page", "largest") was gone from the routed command** → the LLM
  router rewrote the sentence → the instant route keeps it, and a `_repair_*` hook puts back
  what the router drops (#173, #176). (10-02)
- **"how hot will it be in austin on saturday" found no place** → `clean_place` stripped
  "tomorrow" and "this weekend" but no weekday, so the geocoder was asked for "austin on
  saturday" (a fake geocoder in the probe hid it), and "chicago saturday night" the same way →
  a weekday said as a day (on/this/next/coming, or with a part of the day) is stripped at the
  end, and at the start only before in/at/for/near: Friday Harbor and Mount Sunday are places
  (Codex, #251), and a bare "tokyo friday" is left to the geocoder's own fallback. The
  future-tense route shares the pattern and adds "on/over the weekend". (10-08)

- **"send a WhatsApp to mom saying I'm late" had no tool, and "flights from Austin to Tokyo" found
  pages about fares but no fares** → nothing could prepare a message (the router once made "text
  john" an email) and there is no free fare API → `message whatsapp|telegram [to <who>] :: <text>`
  opens the app's share link after a HIGH card showing the text, and the user presses send
  (`tools/messaging.py`); a flights search leads with a Google Flights link for the same words
  (`test_messaging.py`). Developer-only. (10-14)

### Models and providers
- **Offline mode said "Ollama isn't running" while `ollama list` worked** (12-09, the first live
  run) → Ollama had been moved to port 11435 with its own `OLLAMA_HOST`, and the app only knew
  `OLLAMA_BASE_URL` or the default 11434 → `config.ollama_base_url` reads `OLLAMA_HOST` when
  `OLLAMA_BASE_URL` is unset, for the chat tiers, the backup member and Setup alike
  (`test_ollamas_own_host_setting_moves_both_the_chat_model_and_the_backup`).
- **Following the README's quick start left the model off, with the NVIDIA key aimed at OpenAI**;
  email read as set up and failed against example.com → `.env.example` already says
  `LAPTOP_AGENT_LLM_PROVIDER=heuristic` and an OpenAI base URL, the README's four lines went below
  them, and the first line for a key won; its mail settings were working-looking placeholders →
  within one `.env` the last line wins (real environment variables still win over the file) and
  the example's mail settings are blank (`test_setup_report.py` `QuickStartTests`, reverted and
  caught). (12-08)
- **(Guarded before it happened) A free backup provider used up for the day would be retried
  every 60 s until midnight** → a daily cap's 429 reads as busy, whose cooldown is a minute →
  `model_pool.QuotaLedger` counts every attempt per member per UTC day, on disk, and skips a
  member at its allowance (`test_a_member_at_its_daily_allowance_is_not_sent_a_request`,
  reverted and caught). Pointing the keep-warm ping (every 200 s) at a metered provider would
  spend most of its allowance: only the fast tier is pinged, and the pool is the backup. (12-04)
- **(Review of #353) One mistyped key in the backup pool would have switched the backup off for
  15 minutes, and `diagnose` would have blamed OPENROUTER_API_KEY** → the pool reported its last
  member's reason, and the probe row's variables are OpenRouter's → broken only when every member
  tried is broken; the advice takes the member's name from the failure
  (`test_one_broken_member_does_not_make_the_pool_broken`,
  `test_diagnose_names_the_failing_members_settings`). Same review: an abandoned stream was handed
  to the next member in the background (`HAND_ON_SECONDS`), a raising member ended the failover,
  and members retried 429s that each cost a free request. All reverted and caught. (12-04)
- **`ocr <image>` answered only "Tesseract OCR binary not found"** with a key set (12-04) → NVIDIA
  retired `nvidia/nemotron-parse` on 11-16 (HTTP 410), the chooser recorded that and fell back,
  and the reply carried only the fallback's error → OCR reads with `nvidia/nemotron-3.5-parse`
  (its own multipart `/parse` endpoint, PNG/JPEG only), and when both engines fail the error
  names both (`test_when_both_engines_fail_the_reply_names_both_reasons`).
- **Everyday questions waited for the smart or reasoning model** ("explain how DNS works", "compare
  X and Y", "prove that...") → `_complexity` treated topic words as difficulty, so 81 of 257 requests
  the fast model answered well went up (outcome labels, 2026-11-21) → those cues are gone from
  `_SMART_CUES`/`_ULTRA_CUES` and the page's copy; "why" and the puzzle cues stay
  (`test_complexity_keeps_topic_words_on_fast`). Re-measure with `docs/evals/` before adding a cue. (11-22)
- **A photo answered "Read 239 character(s) of text" and showed none; the next said "no vision
  model is configured"** while one was configured → NVIDIA retired `llama-3.2-11b-vision-instruct`
  on 11-05 (HTTP 410), `describe_image` swallowed the reason, and the OCR fallback in
  `_describe_image`, `_read_screen` and `_webcam_look` counted the text instead of showing it →
  `describe_image` reports why through `on_failure`, `_read_text_instead` shows the text with
  that reason (in `ocr_text`, since a routed reply rebuilds `text`); `.env` now points the
  vision slot at the video model (`test_photo_reading.py`). (11-11)
- **A rejected search API key showed nowhere: every search answered, through DuckDuckGo** →
  `build_search_backend`'s fallback swallowed the API's `WebSearchError` without recording it,
  so `failures` and the self-diagnosis saw a healthy search → recorded as `websearch/primary`
  before the fallback runs (`test_websearch.py`). Found by the review of #310. (11-11)
- **A retired Riva model id stalls Stop or outlives the speech deadline** → function-list
  discovery made a separate 15-second blocking HTTP call between two bounded gRPC waits →
  poll discovery against the same deadline and cancellation signal, leaving a slow lookup
  on a daemon thread rather than delaying the request or launching local speech after Stop.
  (10-06)
- **A translation or transcription failure shows `<_MultiThreadedRendezvous of RPC ...>`** →
  the tools printed the gRPC error's own text, a multi-line dump whose NOT_FOUND details
  carry the NVIDIA account id → `nvcf.describe()` states the status and what to do; the
  whole error goes to `failures`. Fake an error whose text holds what the real one does,
  or a test that echoes it passes. (10-06)
- **Voice input fails with `Transcription failed: <_MultiThreadedRendezvous ...>`** → in
  `auto`, the hosted-speech fallback caught RuntimeError/OSError, but the SDK raises
  `grpc.RpcError` (a 502, a retired function id, a rejected key), and the test faked a
  RuntimeError → `_hosted_failures()` adds RpcError and records `transcribe/riva`; fake the
  error type the real library raises. (10-06)
- **A long unpunctuated translation fails despite being under 5,000 characters** →
  sentence-only splitting sent one oversized request to the hosted model → bound every
  piece at 400 characters, split at word spaces when possible, and remember whether a
  hard split needs a space on reassembly. (10-06)
- **A tier "busy" for hours** → a 400/401/404/410 misconfiguration read as congestion →
  `classify_failure`; send one request by hand and read the HTTP body. (09-11, 09-09)
- **`HTTP 400 thinking_token_budget is not yet supported`** → never send `reasoning_budget`. (09-11)
- **A listed model returns 404** → `/v1/models` is a catalog → call a model before wiring it. (09-11)
- **Benchmark numbers make no sense** → unpaced turns tripped the 60s cooldown → pace ~12s. (09-11)
- **A broken tier keeps being marked busy** → a caller recorded without the reason →
  pass `on_failure`; every swallowing `except` records (`failures.py`). (09-30, 09-17)
- **"Could not reach my language model" on a slow router** → routing shared the answer's
  45s → `route_timeout` 2.5s, timeout falls through to chat. (09-17)
- **Fast tier always "busy"; replies cut mid-sentence** → a slow reasoning model on the fast
  tier; 900-token caps. (09-09)
- **Invented captions from `nemotron-parse`; dead env names** → drop `Caption` regions; every
  env name gets a `config.py` field. (09-11)
- **A long reply stops mid-sentence, with no notice** → a 2,048-token stream cap that never
  read `finish_reason` → 16,384 on NVIDIA (measured to accept 65,536) and a cut-off note; a
  note alone is not an answer, or the fallback never runs (#177). (10-02)
- **The model will not shorten its own draft** (335 → 319 words, asked for 142) → draft the
  request again to a smaller budget instead (#176). (10-02)
- **"Chatgpt in mojito image" drew a plain mojito, and "more lime" an unrelated glass** → FLUX
  got the user's three words, knows no brand names, and every follow-up started from a random
  seed → `_generate_image` has the fast tier write a detailed prompt (8 s cap, the user's words
  if it fails), and a request right after a picture is written from that picture's prompt and
  drawn from its seed, which keeps the scene; the same request or "another" gets a new seed
  (`test_image_prompts.py`). The hosted Klein cannot edit an uploaded picture. (11-11)
- **Every picture failed: "flux.2-klein-4b refused the request (HTTP 422)"** (12-05) -> NVIDIA's
  FLUX endpoints began refusing a `seed` ("extra_forbidden"); flux.1-schnell too, and it and
  flux.1-dev queue past 60-120 s; the SD/SDXL ids are 404 for this key -> the body is `prompt`,
  `width`, `height`, `steps` (at most 4) and nothing else; a follow-up keeps its scene through
  the last prompt only (`test_no_request_sends_a_seed`, `test_the_body_holds_only_what_the_endpoint_accepts`).

### Retrieval: knowledge, files, context
- **"I could not reach the news feeds" with nothing in the failure log**, and headlines without
  their article text for no stated reason → a dead feed, a page served in place of a feed (a
  consent or outage page) and an article that would not read were each swallowed silently →
  each records why (`news/feed`, `news/feed-parse`, `news/article`) and still degrades as before
  (`test_news.py` `test_each_failure_records_why`, each record undone and caught). (12-08)
- **`read file` of an SSH key, a token store or `credentials.json` would be read unasked, in an agent
  run too, and sent to the hosted model** (security review, 11-29) → READS never ask and `FileTool`
  read any text-suffixed path → `files.looks_like_credential` (`.env*` but not `.env.example`, `.ssh/`
  and other key folders, `*.pem`/`*.key`, `id_rsa*`, `.netrc`, `credentials*.json`, browser profiles,
  the data dir's accounts/sessions/token stores and `webview/`) refuses every read path, for the user's
  own request too, and `search files` skips them (`CredentialFileTests`, `test_file_intelligence.py`).
- **"summarize what I copied" and "copy that" had nowhere to go** → no tool could read or write the
  clipboard, so the model answered from nothing → `clipboard`, `clipboard copy <text|that>`,
  `clipboard ask <request>` (`tools/clipboard.py`, no extra package), developer-only, and
  "translate what I copied" refuses a personal account although translation is everyday; the
  harness swaps in a clipboard of its own, so no test touches the real one (`test_clipboard.py`). A copy
  opens the clipboard with a hidden owner window: opened with none, EmptyClipboard cleared it and
  SetClipboardData then failed (Codex's review, from Microsoft's docs). (10-14)
- **"find the readme in this folder" answered "Path does not exist: …\readme ."** →
  `search files <query> <root>` split at the first space, so any query of two words broke →
  the root is the longest tail that exists, else the first path-shaped one
  (`_query_and_root`). "what's in my downloads folder" also reached the model → a home
  folder by name, as the whole sentence. (10-07)
- **A summary or answer that is a wall of Markdown** → a splitter flattened lines → one
  splitter, `terms.sentences` (`structure=True` keeps rows and code for Q&A). (10-01)
- **"do"/"in" outrank the subject with one document indexed** → equal IDF → function words
  weigh `FUNCTION_WEIGHT` 0.2; zero broke follow-ups. (10-01)
- **"J.A.R.V.I.S" never matches "jarvis"** → a step read raw text where the tokenizer
  collapses acronyms → every pre-check reads what the tokenizer reads. (10-01, `terms.py`)
- **`TypeError: 'int'/'list' object is not callable` after an import** → a parameter or local
  of the same name shadows it → import a common word under an alias. (10-01)
- **Answers from an unrelated scrape** → passage score re-decided the document → the referent
  picks the document, the question the passage; generated kinds are discounted. (CLAUDE.md)

- **"move report.pdf to my desktop" and "delete old-notes.txt" had no tool** → only reading, searching
  and organising a folder were built, so the model reached for the shell → `tools/fileops.py`: each
  change asks (HIGH), never overwrites, keeps out of Windows' folders, the home folder and drive
  roots, and is journaled so "undo that" reverses it; deletion goes to the Recycle Bin. "undo that" is
  the file only when our last reply was a file change, so the instant router now gets the history
  too (`test_fileops.py`). Developer-only. (10-14)

### Time and dates
- **A moved meeting would have shown twice, and an Outlook event in its own zone at the wrong
  time** (12-09, taking the calendar past its proof of concept) → the reader ignored
  `RECURRENCE-ID`/`STATUS:CANCELLED`, read `TZID=Pacific Standard Time` as local, and split
  `TZID="(UTC+05:30) …"` at the colon inside the quotes → overrides take their slot in the
  series, Windows zone names map to IANA, offset-style names are read at their offset, the line
  splits outside quotes (`test_ics_calendar.py`, each undone and caught).
- **Found by the 2026-12-06 audit, each now held by a test that failed before its fix:** a new
  "daily at 7" job rang at once (`due_jobs` had no baseline: it now starts from `created_at`);
  "every night at 9" became 09:00 (the repeat word was cut before the parse: it now sets the
  half); "december 15 at 8am" said on the 15th moved a week (the +7 is for weekdays only);
  "in 3 days at 5pm" and "2026-12-25 at 5pm" dropped the clock; "3 amazing books" set a 3 AM
  alarm (am/pm needs a word end); "1,000 meters" was 1 metre; "days between december 1 and
  march 1" was 275; `max(5,100)` and `10 - 3 % 2` failed and `(-4)**0.5` was complex; GST got a
  false "+04" note and an unknown place's gap answered with this clock (`test_timeparse.py`
  `AuditRegressionTests`, `test_scheduler.py`, `test_reminder_delivery.py`,
  `test_units_and_dates.py`, `test_calculator.py`, `test_clock.py`). (12-06)
- **"when is new year's" and "new years day" reached the chat model while "new years" and "new
  year's day" were answered; Good Friday and Black Friday were unknown** → the holiday table held
  one hand-written spelling of each name → every name also gets its apostrophe-free key, and the
  words are matched a second time without apostrophes (straight or a phone's ’) and with "st." /
  "saint" as "st"; Good Friday, Black Friday and Cyber Monday are computed from the holidays they
  follow. (10-11)
- **"wake me up tomorrow" set an alarm for 9:00 AM; "set an alarm" and "wake me up" went to the
  chat model** → a day with no time of day took the parser's default hour, and a bare alarm
  request had no route → a bare request asks "When should the alarm go off?", a day without a
  time asks "...go off tomorrow / on friday?", and the answer ("7", "at 6:30") keeps that day
  unless it names its own ("Friday at 7"); "early", "at dawn", "next week" ask too (Codex,
  #261); "in 20 minutes" is still set at once. (10-10)
- **"what time will it be in 3 hours" and "when do the clocks change" reached the chat model**,
  which does not know the time and guesses dates that move every year → `clock.time_ahead` adds
  real elapsed time on the laptop's clock (3 hours from 11:30 PM on the night the clocks go back
  is 1:30, not 2:30), and `next_clock_change` finds the next change of the laptop's own offset
  from its zone rules (Lord Howe's is 30 minutes; Kolkata has none). The direction asked for
  counts: "when does daylight saving start" in October answered November's change *back*
  (Codex's review of #271), so start/forward and end/back skip changes the other way. (10-11)
- **"how long until midnight" said "1 day", four hours before it** → a clock time resolved to
  the date of its next occurrence and was counted in days, and "how many minutes/hours
  until…" reached the model → `dates.until_moment`: a time of day is counted to that moment
  (a bare "9:30" is the sooner of its two readings, and in the hour the clocks go back the
  next of its two real readings - "until 1:30am", "1:30am today" and "sunday at 1:30am" at the
  first 1:45 are all 45 minutes, Codex, #253; a weekday looks a week back, "today" stays put),
  a day asked for in hours to its start, in real elapsed time across a clock change. A reading
  is checked through UTC: a zone converted to itself comes back unchanged. (10-08)
- **"remind me on the 15th to pay rent" answered "I could not find a time in that"; "set a
  reminder for 6pm to call mom" was saved as "to call mom"; "start a pomodoro" reached the chat
  model** → `_find_day` knew weekdays and month names but not a day of the month, the message
  lost only one of "for … to", and no route knew the word → "on the 15th" / "the 3rd of next
  month" is the next time that day comes round (a month named outright is never moved: "the
  31st of next month" in October is refused), but only when what follows goes on like a date:
  "on the 2nd floor" and "the 2nd pill" stay in the sentence; the whole chain of leading
  to/for/that is stripped; a pomodoro is a 25-minute timer unless a length is said. "this month"
  is named too: "the 1st of this month" on the 17th was set for 1 October, and is now refused
  (Codex's review of #272). (10-11)
- **"is 2028 a leap year" ran a web search; "what week of the year is it", "how many days in
  february", "is today a holiday", "how old am i if i was born in 1995" reached the chat
  model** → no route for calendar facts → `dates.calendar_fact`, reached as `date_question`'s
  "fact" kind (no new orchestrator branch): week, day of year, leap years, days in a month,
  quarter, N days from today, days to the weekend, holidays (Columbus Day and Juneteenth added,
  US-leaning and said so), ages. (10-10)
- **"move my dentist reminder to 4pm" reached the chat model**, which cannot change a reminder →
  `reminder move <which> to <when>` (also reschedule/push/change … for/until): a clock time with
  no day is read from the start of the reminder's own day, so Friday's dentist moves to Friday at
  4 rather than today; a bare "11" is a clock time; a length ("in an hour") counts from now. A
  move is not a snooze and is not counted as one. (10-11)
- **"set a timer for 20 minutes called laundry" was set unnamed, so "the laundry timer" found
  nothing; "add 5 minutes to the timer" and "change my alarm to 6:30" reached the chat model** →
  a timer's name was read only as "a laundry timer" / "for the laundry", and nothing gave a timer
  more time or moved an alarm → "called/named X" names it; `timer add <length> [name]` moves a
  running timer on (from now, if it is already going off; "which one?" when two run unnamed);
  "add five more minutes" needs the number word read, since `spoken_to_digits` converts one only
  beside its unit; "change my alarm to 6:30" moves a one-off alarm, and a repeating one says it
  repeats rather than "no reminder about 'alarm'". (10-13)
- **"how many days since friday" on a Saturday said 6 days** (Codex's review of #244) → the
  "last time it came round" retry is by year, which cannot move a weekday, and `abs` hid the
  direction → a weekday still ahead steps back by weeks. Also "1 days" is now "1 day". (10-08)
- **"convert 2:30am new york to utc" on 8 March answered 7:30 UTC; 1:30 AM on 1 November
  silently took the first of two** (Codex's review of #243) → a wall time was attached to a zone
  without checking it → try both readings (fold 0 and 1) and keep those that round-trip through
  UTC: none is a time the clocks skip, said so; two different ones are both given. (10-08)
- **"how many days between march 1 and today" said 145 (next March); "since christmas" counted
  to this December** → a bare date was always its next occurrence → a span up to today starts
  from the last time the date came round (this year's, else last year's); "between today and
  march 1" still looks ahead, and a stated year is kept. Also "since", "2 weeks ago", "in 3
  months" (calendar months, clamped), "days left in the year", "was"/"will be", years from 1000.
  Found by an offline probe. (10-08)
- **"convert 9am pst to ist" and "how many hours ahead is tokyo" went to the chat model** →
  the clock knew only "the time in X" → `clock.zone_question` reads a conversion or a gap as
  the whole sentence, both zones known, and computes it from the zone database for the day
  asked (January's EST is not September's EDT). "9 pst" is refused, since it may be morning
  or night. Found by an offline probe. (10-08)
- **"what day is july 4th this year" answered 2027; "christmas next year" answered this
  December** → holidays and calendar dates always took the next occurrence, ignoring a stated
  year → `dates._pinned_year` reads "this/next year", "this year's" and 19xx/20xx for those two
  readings only ("end of this year" keeps its own), and a past date is said as "was … ago",
  never "-95 days until". Found by an offline probe through `handle()`. (10-07)
- **"next friday" said on a Thursday meant tomorrow** → `next <weekday>` was only "the coming
  one" → it is that weekday in the next Monday-Sunday week (Jeevan's reading); one parser
  serves reminders and the dates tool, and a sweep tests all seven days. (10-06)
- **A reminder an hour off across DST** → `astimezone()` is a fixed offset → `local=True`;
  count calendar days. (09-28)
- **A job fired twice in the repeated hour** → target rebuilt from each tick's offset → the
  zone's first occurrence; keep `fold`. (09-28)
- **A repeat or timer an hour off in the week before the clocks change** ("every monday at 7am"
  stored as 08:00, a 3-hour timer listed at 3:30 for 2:30) → two spots still read an instant
  through today's fixed offset (`astimezone(now.tzinfo)`) → `on_laptop_clock`; any new
  "show this instant as a clock" goes through it. Six reminder tests failed only on 31 Oct,
  the eve of the change. (11-06)
- **"Reminder date/time must look like YYYY-MM-DD"** → no natural-time parser → `timeparse.py`;
  one-right-answer values are parsed, never inferred. (09-17)
- **`ValueError: Invalid format string` on Windows** → `%-I` → strip zeros by hand. (09-17)
- **"remind me to pay the bill due friday" saved "pay the bill due"** → the day was cut and its
  "due" kept → a "due" (or "that's due") after an action ("pay rent", "submit the report") goes
  with it; without a listed verb ("homework due", "the electric bill due") or after a copula
  ("the rent is due") it stays. A length rule lost "pay rent due", and a word as often a noun
  ("book report due") is the action only before an object or particle: "book the hotel",
  "hand in" (Codex, #252). (10-08)

### Web server, sessions, security
- **Every Wikimedia Commons picture was refused although the search found them** → the API
  now hands out thumbnails on `thumb.wikimedia.org`, not `upload.wikimedia.org`, and the host
  allowlist named only the latter → `MEDIA_HOSTS` holds exactly both, https and no port
  (`test_webpicture.py` `test_only_wikimedia_media_hosts_are_ever_fetched`). Found by a live
  call before wiring it in. (12-06)
- **A scheduled batch could start an agent run every minute** (`schedule every minute :: multi agent run …`,
  12-25) → `_schedule_add` judged only the job's own first words, so `multi`, `workflow`, `skill run` and
  the retries carried a run past the hourly floor, the cap of 5 and the unattended rule (the daily caps,
  one run at a time, the supervisor and the approval cards still held; autopilot, which runs only its
  read-only list, has none of the run caps) → `_starts_agent` looks inside batches and skills when a job
  is added, and `_SCHEDULED_COMMAND` refuses the run itself while a scheduled command is running, which
  also covers prose, retries, a skill saved later and jobs already on disk (`test_agent_limits.py`).
- **2026-12-06 audit, each held by a test that failed before its fix:** the approval card
  focused Approve, so an Enter meant for the chat approved it (focuses Deny,
  `test_browser_reminders.py`); `schedule every minute :: agent run …` escaped the agent
  schedule's limits (refused, `test_agent_limits.py`); a read inside `multi` did not taint a run
  (`supervisor.is_read` looks inside, `test_supervisor.py`); research fetched 127.0.0.1 and
  followed redirects to 169.254.169.254 (public web only on every hop, `test_web_targets.py`);
  the failure log kept signed URLs and keys (redacted, `test_failures.py`). (12-06)
- **Hosted, a personal account could `describe image`, `ocr` or `transcribe` any path on the server**
  (12-03, review) -> the everyday card asked about the file but not whose it was -> on a hosted copy
  those forms take only a file under the uploads folder, resolved first (`access.refused_path`,
  `test_hosted_a_personal_account_sends_only_a_file_it_attached`).
  Then any upload's path would do (12-04): each upload folder now records its account in `.owner`.
- **The audit log held a password typed into the sign-in username box, and keys in approval
  previews and agent commands** (11-29) -> `AuditLogger.record` wrote every value as given ->
  `audit.redact` replaces key prefixes, `Bearer`, `password=`/`passcode=` values and long random
  tokens with `[redacted]`, and a `signin_failed` `username` keeps two characters and its length
  (`AuditRedactionTests` in `test_retention.py`).
- **The mail password crossed the network on TLS that verified nothing** (audit, 11-12) →
  `imaplib.IMAP4_SSL` and `smtplib.SMTP.starttls`, given no context, use
  `ssl._create_stdlib_context` (CERT_NONE, no hostname check; measured on 3.14), unlike urllib →
  both get `ssl.create_default_context()` and a 30 s timeout (`email._verified_tls`,
  `test_the_mail_password_only_goes_over_verified_tls`). A stdlib client's TLS default is not
  urllib's: check it before trusting it with a credential.
- **`transcribe <file>` and `ocr <file>` sent the file to NVIDIA with no card** (audit, 11-29) →
  `TranscribeTool` had no gate and the hosted engines (Riva, nemotron-parse) were picked silently
  → a named file asks at HIGH just before upload (`ask=True` from the dispatchers); a denial
  raises outside the fallback `try`, since `ApprovalDenied` is a RuntimeError the hosted-failure
  path would swallow; the voice input passes no `ask` (`HostedUploadAsksFirstTests`,
  `test_talking_to_jarvis_never_raises_an_upload_card`). The card is everyday (the owner's call,
  12-03): a personal account may `ocr`/`transcribe` its own file, and is asked whichever engine
  reads it, once. Then its own attachment carded a local read too (12-04): a file under its own
  `.owner` asks only before an upload (`access.is_own_upload`,
  `test_a_personal_accounts_own_attachment_asks_only_before_an_upload`).
- **A personal account's question about its attached picture was refused** (live run, 12-04) ->
  a typed message with an attachment went through the router, which picked `extract text` (a
  developer's) for "what is the total" -> one picture or clip with text now runs
  `describe image|video <path> :: <text>`, and `describe image` reads the `::` question
  (`test_a_personal_accounts_question_goes_to_the_model_that_looks`,
  `test_a_question_after_the_path_is_what_the_vision_model_is_asked`).
- **`open url file://server/share/x.exe` reached the Windows shell with no card** (audit, 11-11) →
  a link was anything with a host-like netloc, `open url` is MEDIUM (no card in the web app) and
  `os.startfile` starts whatever handles the scheme (`file:`, `ms-msdt:`, `search-ms:`) → only
  `http`/`https` is an address (`web.WEB_SCHEMES`), in `open url`, `download`, the browser tool
  and `fetch_page_text`; a download's redirect stays on the web, is capped, never overwrites, and
  its filename is a bare name (`test_web_targets.py`).
- **`describe image` / `describe video` sent a local file to the hosted model with no card**
  (11-29) → the video upload asked at MEDIUM (which the web app runs without a card) under a comment
  saying it was asked about first, and `describe image` asked nothing → both ask at HIGH before
  any byte leaves, a refusal skips the OCR fallback too (`DescribeImageAsksFirstTests`,
  `test_video.py`). The screen and webcam keep their own capture-time level. Review (12-03): with
  no vision model the OCR fallback still sent the picture to NVIDIA's reader with no card, and
  `describe image ~/.ssh/id_ed25519` uploaded the key after one card → the fallback asks unless
  the vision card was shown (one card a request), and a non-image is refused before any card.
  The cards are everyday: a personal account may describe its own picture or clip, and upload
  only a picture or a clip (`_handle_upload`).
- **A passcode guess with an accent, or a `[]` body, got no answer and was not counted** (audit,
  11-11) → `secrets.compare_digest` raises TypeError on a non-ASCII `str`, and `[].get` raises
  AttributeError, both outside `_pair`'s `except` → secrets are compared as bytes
  (`webui._same_secret`, and the Google ticket and state), and a non-object body is a wrong guess.
- **A burst of concurrent passcode guesses got past the 10-attempt limit** (11-29) → `_pair` checked
  the count under the lock but raised it only after a failed compare, so every request in flight
  read zero → the guess is counted before the compare, in the same critical section
  (`test_a_concurrent_burst_gets_at_most_ten_guesses`).
- **"Command timed out after 1s" arrived after 30 s** (audit, 11-11) → `subprocess.run`'s timeout
  kills the shell alone; its child keeps the pipes open → the whole tree is ended
  (`TerminalTool._end_tree`, `test_a_timeout_ends_what_the_shell_started`).
- **An agent step could reach the shell as `terminal ...` or `shell ...`** (supervisor tests, 11-20) →
  the orchestrator runs the shell for `run command`, `terminal` and `shell`, but only `run command`
  was `DIRECT`; the others were unknown, so allowed in a run that had read nothing → both are
  `DIRECT`, and a test walks every orchestrator branch into a tool no run may use and requires its
  prefix to be `DIRECT` (`test_supervisor_matrix.py`).
- **An agent run could turn agents off, or remove the user's scheduled jobs, with no card** (review of
  `claude/self-watch`, 12-25) → `multi`, `workflow`, `skill run`, the retries and `schedule` were in no
  supervisor group, so a run that had read nothing was allowed them, and `multi agents off ;; help` was
  judged as one unknown command → they are `DIRECT`, whole: a part of a batch goes through the router,
  so judging the parts would miss prose that becomes a command. `search web` (another name for
  `web search`) was unknown too and did not taint the run → an unlisted step now taints it
  (`test_a_batch_is_never_a_step`, `test_a_run_may_not_change_the_schedule`,
  `test_an_unlisted_command_taints_the_run`; the branch walk in `test_supervisor_matrix.py` reads
  `lowered in {…}` too).
- **An agent run could shed its own taint by starting another run** (design review, 11-20) →
  `agent run`, `schedule agent` and `autopilot` were in no supervisor group, so a step could run
  them, and `agent run` built a fresh `Supervisor()` with no taint, refusals or repeats → they are
  `DIRECT`, and the one way an agent starts another is `delegate`, which shares the run's
  `RunTree` (`test_a_run_cannot_start_another_run`, `test_a_child_cannot_act_on_what_its_planner_read`).
- **A run that had read a page could plant text the briefing and lists later show as the user's own**
  (security review, 11-29) → `reminder add`, `timer` (it keeps the name it is given) and `list … add`
  were SAFE, so a tainted run stored them unasked → they are `GUARDED`; `list <name> add` is found by
  `_list_command`'s own regex in `group_of`, `alarm` stays SAFE (always labelled "Alarm")
  (`test_a_tainted_run_asks_before_storing_text_the_briefing_reads_back`, `test_supervisor_matrix.py`).
- **A team run's helpers wrote three documents and tried to save a note instead of answering**
  (live test of #319, 11-20) → a child was offered every command, and its prompt asked it to choose
  one; `document` is SAFE, so nothing stopped it → a helper is offered and allowed only reads,
  `HELPER_COMPUTES` and `delegate` (rule `helper`, not counted toward the stop: a helper's
  "ACTION: (no command needed)" twice ended the run), and every agent is told FINAL may come first
  (`test_a_helper_only_looks_up_and_computes`, `test_a_helper_is_offered_lookups_only_and_told_to_answer`).
  `ACTION: (no command needed)` and `ACTION: FINAL: <answer>` both ran as commands → neither is a
  step now (`parse_agent_decision`, `test_reasoning.py`).
- **A team run stopped by the supervisor answered only "Stopped by the supervisor"** (scenario tests
  of the team mode, 11-20): a read kept 320 characters, so a long path left a notes file cut short and
  the agent read it three times (repeat stop); the planner gave writes to helpers that cannot act and
  started a fifth helper; a helper ran `weather <location>`; a bare `agent team` said "No agent named
  'team'" → reads keep 1,500 characters (`LONG_OBSERVATION`), a stopped run is asked once what it
  found, the `delegate` line names what helpers can do and the cap, a command still holding a
  placeholder from the list is not run, and `agent team` alone gives its usage (`test_reasoning.py`,
  `test_multi_agent.py`).
- **The team said "teal has been saved in long-term memory" and nothing was saved** (11-20) → the
  planner delegated `remember` to a helper that cannot write; it searched, saw "Found 5 documents" and
  called that a confirmation → a helper is told to answer "Not done - the planner must do this itself"
  for any change, and a helper repeating a step is refused and told to answer instead of stopping the
  team (`test_a_helper_going_in_circles_does_not_end_the_team`). Review of #320: helpers may not use
  the webcam or read the screen, and in a tainted tree a helper's refused command counts toward the stop.
- **A run at its step limit answered "weather London -> ok; weather Oslo -> ok ..." with no
  temperatures** (11-20) → the summary call hit a dropped connection, and the fallback named each
  step and its status only → the fallback lists what each step found
  (`test_a_step_limit_with_no_summary_still_gives_what_each_step_found`).
- **Agent mode could read a copied password and send it out in a URL; "Copy that!" overwrote the
  clipboard** (review of #284) → the clipboard was in the agent's command list, never went through
  the gate, and the routes matched pronouns and verbs about the clipboard itself → not in
  `_AGENT_COMMANDS`; reads LOW and writes MEDIUM through the gate (audited); a personal account is
  refused inside `ClipboardTool`; a pronoun copies only with "to my clipboard"; "explain/fix/check"
  need "what I copied"; a reference ("the summary") copies our reply, never its own words. (10-17)
- **An MCP server received the NVIDIA key and the mail password** (review of #293) → servers were
  started with `{**os.environ, **env}`, and `.env` is loaded into os.environ → a server inherits
  only `tools/mcp._INHERITED` plus its own mcp.json `env`. In the same review: a server's
  `readOnlyHint` no longer lowers a call to MEDIUM (no card in the web app), a half-started server is
  ended, a dead one restarts, the deadline covers the whole wait, and `mcp` arguments skip the
  sentence clean-up that unquoted their paths. (10-17)
- **Blender, a database or any program speaking MCP could not be reached** → no MCP client →
  `tools/mcp.py`: servers from `<data dir>/mcp.json` (`mcpServers` or `servers`), started on first
  use after a HIGH card, newline-delimited JSON-RPC over stdio; a call asks MEDIUM when the tool
  says it only reads, CRITICAL when it says it destroys, HIGH otherwise; stray stdout lines and
  notifications are skipped, every page of tools/list is read (`test_mcp.py`). Developer-only. (10-14)
- **A plugin chose its own card: "low" skipped the gate, "medium" ran with no card in the web app,
  and agent mode could call it with model-chosen arguments** (review of #292) → RISK was trusted →
  every run is HIGH or CRITICAL, loading the folder asks first, the agent loop cannot call a plugin,
  and `sys.exit` in a plugin is a failure, not the app ending. (10-17)
- **A plugin in a second data folder imported the first folder's `_helper.py`** (second review of
  #292) → a new `jarvis_plugins` package replaced the old one but its submodules stayed in
  `sys.modules` → each load drops every cached `jarvis_plugins.*` module and starts a fresh
  package (`test_plugins.py`, two folders). (10-18)
- **Client sees a connection reset, not the 4xx** → the body was not read →
  `_drain_request_body` (bytes, not a flag). (09-17)
- **Flaky phone pairing; two apps answering** → a second process bound the port →
  `_refuse_if_running`. (09-12)
- **Closing the app within seconds of opening it left the process running** (Windows; 12 of 16
  exits during torch's DLL load hung, one still there after 110 s; 0 of 9 without the warm-up) → Python shut down while the
  `_warm_wake` or `warm_stt` daemon thread was importing Whisper → `_WHISPER_IMPORT` is held for that
  import and taken at exit, so an import under way finishes first (about 9 s with the window already
  gone, up to 13 s under load) and none starts later (`test_transcribe.py` `WhisperImportAtExitTests`). (12-25)
- **ETag/304 never used; a token cacheable** → duplicate `no-store`; a directive that starts
  working is new behaviour → measure the real client; everything opted out says `private`. (09-19)
- **A session outlives a reset or disable** → no credential epoch → sessions bind to it. (09-30)
- **A clean merge dropped a rule** → a second copy of a check → find copies by what they read. (10-01)
- **Secrets in failure records** → recorded what was caught → record what you constructed. (10-01)
- **A fallback states a wrong cause** ("Wrong passcode." on a 429) → never assert a cause you
  have not established. (09-12)
- **OAuth: popup `closed`, redirects, Riva hangs** → bound completion + Cancel + expiry;
  re-navigate after the first redirect; future + deadline + cancel. (09-28)

### Page and UI
- **A risky step in agent or team mode was denied after two minutes with no card on screen** → the
  server sent `approval` down `/api/agent`, but the page's agent reader handled only `step` and
  `done` → `runAgent` passes it to `showApproval` (`test_browser_agent_approval.py`, failed before
  the fix). (12-25)
- **Replies stayed prose even when they held a ranking or a series, and a sequence diagram
  arrived as raw Mermaid** → the page could draw charts only from tool data, the prompt never
  asked for a table or chart, and `mermaidSvg` had no `sequenceDiagram` or `pie` → ```chart
  blocks (`chartBlock`), `mmSeqSvg`, `mmPie`, and `WRITTEN_STYLE` asking for tables and charts
  (`test_browser_regressions.py` chart/sequence/pie tests and `test_spoken.py`, each guard
  reverted and caught). (12-06)
- **Live thinking: a model that thought but never answered held the turn for good, and its thoughts
  stayed above the next tier's reply** → a thought satisfied the 12 s first-word deadline and nothing
  timed the answer after it, and a tier ending with thoughts only never reset the page → the answer
  must start within `ANSWER_AFTER_THOUGHT_SECONDS` (90 s, `_NoAnswer`), and a tier that ends or is
  left with thoughts but no answer resets the stream (`test_first_word.py`). (12-03)
- **CI's browser job: the page was 391px wide on a 390px phone** (chat view, and a personal account's
  composer) → the new Code nav button left the phone header no spare room, and Linux's fonts are a
  pixel wider than Windows', so it passed locally → the Code button is hidden at ≤520px (the
  playground still opens with /code), freeing 54px. Run `test_browser_*.py`, not one file, before
  pushing page changes. (12-03)
- **Typing `/new` and Enter filled the composer with "latest news on "** → the slash menu kept
  `SLASH` order, and `/news` comes before `/new` while both start with "new", so the first item
  was News → an exact key match sorts first (`test_slash_menu_fills_the_composer_and_runs_actions`). (12-03)
- **Read aloud in voice mode cut the spoken reply off; Regenerate resent an older question or ran a
  chat reply as an agent goal** → readAloud cancelled speech before checking voice mode, a wake-word
  turn is shown but never saved, and send() follows the agent switch → voice mode is checked first and
  stopReading cancels only its own speech; regenerate refuses when the question on screen is not the
  saved one and redoes the turn in the mode it was answered in (`test_read_aloud_leaves_voice_mode_speech_alone`,
  `test_regenerate_refuses_a_turn_that_was_never_saved`, `test_regenerate_answers_a_chat_reply_as_chat_in_agent_mode`). (12-03)
- **`test_brackets_balance` failed with one `{` too many after adding the code playground** →
  `app.js` built the sandbox frame's `srcdoc` with a literal `</script>` (and a comment quoting
  `</script` and `<!--`); the page is one inline `<script>`, so the HTML parser ended it there
  and the rest of the file became page text → write `<\/script>` and `<!-{2}` in `app.js`, never
  the literal forms; `test_page_integrity.py` counts one script block and balanced brackets. (12-03)
- **Pressing Stop while a document or picture was being made still saved the file** → the
  page ended the turn at once, but the model or image request never sees Stop, so the tool
  wrote its file when the answer came back → `document` and `image` check for Stop after the
  request and before (and, for a document, after) saving, removing a file it already wrote
  (`test_webui.py` `SlowToolStatusTests`, `test_document.py`, `test_imagegen.py`). (11-20)
- **Ctrl+Alt+J worked in pywebview but did nothing in the supported Chrome/Edge app-window
  fallback** → only the pywebview path registered `GlobalHotkey` → the fallback now registers
  it too and sends each press to that window through a private, authenticated long-poll
  channel (`test_hotkey.py`, `test_browser_push_to_talk.py`). (10-18)
- **The desktop hotkey channel could be exposed without a failing test** → UI checks only
  exercised the valid token → a loopback server test rejects absent and wrong channels and
  non-desktop mode, and succeeds only for the desktop channel (`test_hotkey.py`). (10-19)
- **Voice could only be started by clicking the mic, and only with the window focused** → no key
  started it, and nothing outside the page could → Ctrl+Space toggles voice in the page (captured
  first, so the Space interrupt and recording handlers never see it), and the desktop window
  registers Ctrl+Alt+J with RegisterHotKey (`hotkey.py`), which calls `jarvisHotkey()`; a key another
  app holds is recorded, not raised (`test_hotkey.py`, `test_browser_push_to_talk.py`). (10-14)
- **A long tool reply waits to speak, or the browser reads only its first 800 characters** →
  no streamed tokens meant `voiceTurnDone` sent the entire result as one TTS request. The
  server now emits bounded `tts` events for the cleaned final result through the same
  `SpeechChunker`; short results remain one event. (10-07)
- **The voice says "rightward arrow" (offline) or skips it (Magpie) for `→`** → neither
  speech cleaner touched arrows, and `->` lost its `>` to the markdown strip → both read an
  arrow as "to" (`voice._ARROW`, `speakable()`), cases in `tests/data/speech_cases.json`.
  To hear what a voice says without ears, send its audio back through Parakeet. (10-06)
- **Space stopped the reply, then one more sentence played** (app window, and now a Magpie
  tab) → `playTTS` checked only `voiceGeneration` when its fetch returned, and a stop moves
  `ttsEpoch` → capture the epoch with the request and check it on return; a prefetch carries
  its own (`test_a_stop_drops_hosted_audio_already_on_its_way`). (10-06)
- **A feature shipped but never on screen** → it lived in a `display:none` panel → assert
  boxes; deleting the code that shows a thing leaves its styles looking healthy. (09-19)
- **A popover under another layer despite a higher z-index** → an ancestor makes a stacking
  context (`position` + `z-index`, `backdrop-filter`) → compare at the root;
  `body:has(...)` to swap. (10-01)
- **Notifications cover the screen** → an unbounded stack → cap + "+N more"; Dismiss all. (10-01)
- **"solve this riddle" went to the reasoning model while the orb waited in the fast colour** → the
  page's `estimateTier` is a hand copy of `_complexity`, and the server's newer puzzle and logic
  cues and "plan " never reached it → both sides keep `ULTRA_CUES`/`SMART_CUES` lists, compared
  cue for cue along with the word limits (`TierGuessTests` in `test_page_integrity.py`). (11-09)
- **Talking to it felt like a chatbot reading out a document** → a voice turn got the chat prompt
  ("in Markdown") and every sentence of a long reply was spoken → `spoken.py`: a spoken turn gets a
  conversational style, speech stops after ~45 words with "The rest is on screen.", the app
  window greets by name and listens, and a wake-opened talk ends on 12 s of quiet (`test_spoken.py`,
  `test_browser_greeting.py`). (10-15)
- **The greeting showed up under the user's first message** → it is fetched ~600 ms after load and
  was shown whenever it came back → show it only while the chat is still empty
  (`test_a_greeting_that_arrives_after_the_user_spoke_is_dropped`; CI's `test_browser_accounts`
  caught it on #298). (10-21)
- **A long failed result was spoken as progress and "The rest is on screen", never the reason** →
  the spoken budget kept the start of every result, and a reset kept the spent budget → a failure
  says its closing sentences (`SpokenBudget.take_last`), a reset starts a fresh budget
  (`test_a_long_failure_still_says_why_it_failed`, `test_a_reset_gives_the_replacement_answer_a_fresh_budget`;
  Codex, #298). (10-22)
- **"Hey Jarvis" on browser speech never ended on 12 s of quiet** → the quiet end was checked only on
  entering `listen()`, and a recognizer can sit open in silence → a timer in the browser path ends
  it unless speech came in (`test_a_wake_opened_talk_on_browser_speech_ends_when_quiet`; Codex, #298). (10-22)
  That timer first watched only results, so speech begun just before the deadline was aborted
  as quiet; then 12 s from the speech *start* cut off a long utterance → the quiet counts from
  `onspeechend`, and speech with no end and no result is given up on after 30 s
  (`test_a_long_utterance_with_a_delayed_first_result_is_not_cut_off`,
  `test_the_quiet_is_counted_from_when_speech_ends`, `test_a_recognizer_stuck_in_speech_still_ends`;
  Codex's three reviews, #298). (10-22)
- **The greeting vanished when the user answered it** → the first message starts a session and
  `newSession()` clears the chat → `keepGreeting()` puts it back (`test_answering_the_greeting_keeps_it_on_screen`;
  `test_browser_accounts` timed out on it). (10-22)
- **Several reminders at once: one loud, harsh chime and a pile of OS notifications** → each
  card chimed at the same instant (5 due = 10 tones summed to 0.9 of full scale) → announce
  the batch once (`announceReminders`); the cap above fixed the cards, not the sound. (10-05)
- **A CSS rule silently gone** → a stray `*/`. **A grid collapsed** → a 0-width track. (09-17, 09-09)
- **Advice in the UI that does nothing** → check the control can deliver it. (09-17)
- **Voice started only from a click or a key** → nothing listened for a name → "Hey Jarvis" (on by
  default, Jeevan's choice): the page cuts speech into clips by level and `/api/wake` decides with
  local Whisper only, an opening "Jarvis" only, `no_speech_prob > 0.6` ignored; it closes while voice
  mode has the microphone and never opens while switched off (`test_wake.py`, `test_browser_wake.py`). (10-15)
- **"Hey Jarvis" entered voice during a pending chat but lost the spoken request** → the wake
  reply called `send()` while its busy guard rejected another request → discard clips during
  chat and stale wake replies that span a chat (`test_browser_wake.py`). (10-19)
- **A hidden surface hid wrong messages** → check each message before surfacing it. (09-27)
- **Browser-pane screenshots time out** → use headless Playwright at real viewports. (10-01)
- **The voice-recording card showed "Save WAV" in default link blue and a light-grey "Transcribe
  recording" button on the dark page, and a failed transcription read "Failed to fetch The
  recording is still saved."** → `.recording-card a/button` set only padding, so the browser's own
  colours applied; the catch printed `e.message` raw, with no separator and no reason (an
  unreachable server and a server reply both ran into the next sentence) → the card styles use the
  page's tokens, an unreachable server is "The server could not be reached.", a reply shows its own
  message, a non-JSON reply shows its status (`RecordingCardAssetTests`, `RecordingBrowserTests`). (11-07)

### Data and state
- **Scheduled jobs, the job pipeline, the knowledge base or a run log could be erased by one
  locked read** → seven stores caught `OSError` on load and carried on empty, and the next change
  saved that empty store over the file (only reminders refused) → a failed read records
  `<store>.load` and `_save` raises `StoreUnreadable` until a read works; a scheduled job that
  will not parse is recorded and written back, not dropped (`test_store_unreadable.py`). A move
  whose undo note failed reported an error after moving: it now succeeds and says undo will not
  reverse it (`test_fileops.py`). Metrics froze their last numbers when a probe kept failing:
  dropped after 30 s (`test_metrics.py`). (12-06)
- **Reminders vanished after the file was briefly locked or permission-denied** (11-29) ->
  `ReminderStore._load` read an `OSError` as an empty list, recorded nothing, and the next add
  saved that list over the real one -> it records `reminders.load` and raises
  `RemindersUnreadable`, so nothing is shown as "none" or saved (`test_reminders.py`). Its
  callers answer it: `/api/reminders` returns 503 with the reason and the page shows it in the
  reminder tray (it dropped the connection, and the poll's silence stopped due reminders), and
  the briefing skips only its reminders section (`test_reminder_delivery.py`, `test_briefing.py`,
  `test_browser_reminders.py`).
- **"total revenue by region in sales.csv" said Revenue "is not a column of numbers"** because
  one cell read "N/A" → the column test demanded every cell be a number, so one odd cell made
  the whole column text and the reply blamed the column → a column is numbers when most of its
  filled cells are, and the odd cell is refused by its row (`tools/breakdown._is_numeric`). (10-16)
- **A "Recycle Bin" delete could be permanent, and "delete the alarm at 6.30" became a file delete**
  (review of #287) → FOF_NOCONFIRMATION answered Windows' "delete permanently?" for drives with no
  bin, and any "name.<1-6 chars>" was a file name → a removable or network drive is refused before
  anything (FOF_WANTNUKEWARNING as a backstop); a bare name's extension starts with a letter and is
  not a web domain. Same review: a missing destination folder is not a new file name, C:\\Users and
  the profile folders are protected, a delete no longer blocks undo, and a model-routed `undo file`
  stands only straight after a file change. (10-17)
- **#287's protected-folder test passed here and failed on CI's Windows runners only** → the
  target was `resolve()`d but home was not, and the runner's temp dir is an 8.3 name
  (`RUNNER~1`) that `resolve()` expands, so the two never matched → `_protected` resolves home
  too; a home spelled with `..` reproduces it on any machine (`test_fileops.py`). Same round:
  "undo" moved back or recycled a different file put where the moved or copied one had been →
  the journal records the object's identity (device, inode, and a file's modified time) and
  undo refuses when what is there now is not it. A folder's identity is its whole tree (each
  entry's path, size and modified time): undoing a copy recycled work added inside the copied
  folder (Codex's re-review); and a copy's identity includes its contents, since a same-size edit
  with its modified time restored still recycled the edited copy (third review). (10-18)
- **"learn from chat" kept an SSN and an AWS key, dropped a dated appointment, and said "nothing new"
  when the model failed** (review of #288) → a single "12+ digits" rule missed 123-45-6789 and hit
  ISO dates and phone numbers, and an empty or unreadable reply became [] → secrets by shape (SSN,
  grouped card numbers, provider keys, long letter-digit tokens) and by key name (`door_code`,
  `wifi_key`, `api_key`); `proposed` returns None for an unreadable reply, which fails; a
  replacement shows what it replaces; approved facts are one write. (10-17)
- **"learn from chat" still proposed `recovery_code=4821` and `verification_code=3192`** (second
  review of #288) → short digit values match no secret shape, and the key-name list knew only door
  and alarm codes → recovery, verification, one-time, OTP/2FA, backup, auth and security codes are
  secret names; `zip_code`, `area_code` and `postal_code` stay facts. (10-18)
- **"tell me when there's news about Nvidia" and "warn me if my battery runs low" could not be
  kept** → headlines and the machine's readings were answered only when asked → `watch news <topic>`
  and `watch health` are scheduled jobs (`tools/watch.py`) whose finding is a reminder due now; a
  topic's headlines are recorded when the watch starts so only new ones are told, the CPU must be
  high on two checks running, and the same warning waits two hours. Developer-only (`test_watch.py`). (10-14)
- **"is milk on my shopping list", "make a packing list with …", "delete my packing list" and
  "cross off eggs" were answered by the chat model**, which can neither see nor change a list →
  `list <name> has <item>` answers from the list by item, never substring ("almond milk" is not
  "milk"), and says so when there is no such list; "make a <name> list with …" adds only items
  said outright ("with suggestions for a trip" and "a reading list of novels" ask for ideas -
  Codex, #262); delete clears, and "cross/check off X" is a no-list-named remove. (10-10)
- **"add eggs milk and bread" saved "eggs milk" as one item** → items split only on commas and
  "and", and "eggs milk" cannot be told from "almond milk" → with no comma and a multi-word item
  before the last "and", ask "as 3 items?" and act on yes / no / the items said again
  (`UnclearListItemsTests`; the question is matched on the turn's first line, since the page
  appends tool data). Then "yes, please" was added as the items "yes" and "please", and "no,
  thanks" lost the request → yes/no are read without punctuation, with a "please"/"thanks"
  allowed (Codex, #300). The same words said again were taken as a "no", and an 11-word answer
  never reached the handler (the follow-up eight-word limit) → a restatement must add separators
  or is asked about again, and the answer is read ahead of the limit (Codex, #300). "yes, three
  items" was added as two items and "no, as I said it" was lost → an answer may be several of its
  own phrases, and a mix of yes and no adds nothing; phrases may be joined by a pause, "and" or
  "or" ("yes and no" was added as two items) (Codex, #300). (10-22)
- **"add dune to my books to read list" and "create a list called books to read" reached the chat
  model** → a list name could be two words at most, and a list could only be made with items →
  a name is up to four words, none of them "my"/"the"/"our" (or "add go to the store to my todo
  list" became a list called "store to my todo"); "create/make a list called X" asks "What
  should I add to your X list?" and the reply fills it. Only "called"/"named": "make me a
  reading list" may want suggestions. (10-11)
- **"screenshot my screen and tell me what's on it" saved "my screen and tell me what's on
  it.png"** → the direct `screenshot ` prefix took any remainder as the save path → a place to
  save is said as one (a drive or ./ ~/ / start, a single image file name, or one word after
  "to"; "error/bug" and "read the report.png" inside a sentence are not - Codex, #258); "and tell me/describe/read"
  reads the screen; anything else saves to `screenshots/` as usual. (10-09)
- **"who is my doctor" ran a web search after "my doctor is dr. patel" was saved; "forget where i
  parked" found nothing; "delete my last note" reached the chat model** → "who is" read as news and
  `_FACT_ASK` knew only "what's my", a note had to contain "where", and no route dropped a note →
  "who is my X" is a fact question (and never searched for, told or not), the opening word of an
  indirect question ("where i parked") is let go only when no note has every word - ignored always,
  "forget how to file my taxes" dropped "file my taxes on friday" instead (Codex's review) - and
  only "where/when/who" may go, never "how/why": a repeated "forget how i file my taxes" dropped
  "i file my taxes on friday" in place of the note already gone (Codex, bdf75e3) - and
  "delete/forget my last note" drops the newest. Where a note answers a question ("where did i
  park") the chat model already reads the notes. (10-13)
- **Test data in the user's real store** → a throwaway instance changed only the port →
  set `LAPTOP_AGENT_DATA_DIR` too; stop it when done. (09-17, 09-12, 09-28)
- **State leaks between tests or runs** → persistence read the process-wide config → take the
  location from the caller (`data_dir`). (09-17)
- **A TTL cache blocks every caller on a miss** → collection under the lock → background
  refresh. (10-01)
- **Vault links "broken"** → audited the subfolder → the root holds `.obsidian`. (09-09, 09-12)
- **A whole conversation about a new job or a dentist left nothing in memory** → a fact was kept only
  when said as "remember …" → `learn from chat` ("remember what we talked about"): the model reads
  the user's own messages only (never replies, which carry pages and tool output), secrets are
  dropped, and one card lists the facts before any is saved (`tools/learn.py`, `test_learn.py`). (10-14)

### Shell, git and editing
- **A CSS `content:'\25B8'` arrived in `app.css` as a control character and the letters `B8`** →
  edited through `python -c "…"` inside a bash double-quoted string, where `\\\\25` passed
  two escaping layers and became byte 0x15 → make such edits with the Edit tool or a script
  file, and grep the asset for control bytes afterwards. (12-03)
- **"lock my computer", "turn the brightness down" and "set my wallpaper to a beach photo" had no
  tool** → the router reached for the nearest one, and the wallpaper became a generated picture →
  `tools/system.py`: lock (MEDIUM), sleep and wallpaper (HIGH), shutdown, restart and ending a
  process (CRITICAL), brightness and Settings pages; a wallpaper needs an image file's full path,
  Windows' own processes and this one are never ended, and the harness switches the backend off
  so no test reaches the laptop (`test_system.py`). Developer-only. (10-14)
- **Agent mode could lock the laptop or end a model-chosen process without a card; "stop the
  backup task" became `end process backup`** (review of #285) → laptop controls were offered
  in the agent command menu and "task" meant process in the heuristic → keep system controls
  out of agent mode and require the word "process" (or explicit "force quit") for process
  termination (`test_system.py`). (10-19)
- **A file mangled by escapes** → a heredoc collapsed `\\` → exact-match edits or the Write
  tool; `bytes([0x89])` over `b"\x89"`. (09-17, 09-20, 10-01)
- **A scripted edit broke another line or file** → anchored on part of a line → anchor on the
  whole line, newline included. (09-12)
- **`sed -i` rewrote CRLF as LF** → harmless under autocrlf → check `git diff --stat` for
  whole-file churn. (10-01)
- **`pkill -f` killed its own shell** → write the pattern as `m laptop_agent[.]webui`. (09-26)
- **"new tab", "scroll down" and "type hello in notepad" had no tool, and a key pressed blindly lands
  in J.A.R.V.I.S, which has the focus while the user speaks** → `tools/keys.py`: only named
  shortcuts, each sent after bringing the app named, else the first other window in z-order, to
  the front (nothing is pressed if it will not come); closing a window, Enter and typing ask, and
  typing is one line (a newline would run a terminal's command). Harness switches it off (`test_keys.py`). (10-14)
- **Keys went to a different app after Windows reported a successful focus change; Save and Paste
  ran without a HIGH card** → `SetForegroundWindow` can lose focus during the 150 ms settle,
  while Ctrl+S writes and Ctrl+V inserts content → verify `GetForegroundWindow` after settling
  and require HIGH approval for both shortcuts (`test_keys.py`, fake Win32 backend). (10-18)
- **`type "hello" in notepad` typed quote marks, while "type out a poem" became keystrokes;
  agent mode could press keys in another app** (review of #289) → the typing route treated
  quoted text with an app as unquoted text, treated bare "type out" as an instruction to type,
  and exposed `keys` in the agent menu → parse quoted text and optional app together, require
  an app for unquoted text, and omit keys from agent mode (`test_keys.py`). (10-19)
- **Import error on Python 3.11 only** → a backslash inside an f-string expression. (09-26)
- **Committed to `main`; committed `docs/review/*.png`** → check the branch before the first
  commit; discard noisy paths before `git add`. (09-11, 09-22)
- **Nearly rebuilt an existing feature** → `git grep` before building. (09-09)
- **`gh pr merge` refused as "merge without review"** → the auto-mode classifier does not
  count PR-comment verdicts → never route around it; hand Jeevan the commands. His terminal
  is Windows PowerShell 5.1: `foreach (...) { ...; if ($LASTEXITCODE -ne 0) { break } }`,
  never a bash loop or `||`. (10-02)
- **A stacked PR would merge into its parent branch, not main** → `gh pr edit N --base main`
  before it is merged, with its parent merged first in the same batch. (10-02)
- **A new worktree cost ~27k tokens of context** → the Read tool loads that worktree's
  CLAUDE.md → read files in other worktrees through the shell. (10-02)

## Session 2026-10-01/02 — driving the app found nine user-visible bugs

Exploratory testing through the live page (throwaway instance, own port and data dir) and
real-viewport screenshots. Fixes: #164 (chat), #165 (files), #166 (news), #167 (routing),
#168 (schedules), #169 (knowledge), and the reminder-stack PR.

- **A keyword anywhere in the sentence is not a request.** The news route fired on "news"
  anywhere: "good news, i got the job" fetched the day's top stories, "fake news is a
  problem" searched for "is a problem", and "latest tech news" lost "tech" because a topic
  counted only with nothing before it. **Rule: a route that keys on a noun reads the whole
  sentence around it; when the words beside the noun are ones only talk uses, refuse and
  let the router decide.**
- **The router can hand the sentence back.** It echoed "convert 100 usd to eur" as a
  command the dispatch had already declined, so the turn ended in "I don't know how to do
  that yet" - while "how much is 100 dollars in euros" got a live rate with sources.
  **Rule: a command equal to the input that nothing dispatched is conversation.**
- **A prompt that quotes the failure teaches it.** The chat prompt illustrated its
  no-permission rule with the forbidden replies, and the model copied them: 17/25 replies
  asked leave to act, 1/25 once the rule was stated without quotes and told to end with
  the instruction. **Rule: state the rule, never the bad example.**
- **A second copy of a fixed function kept the bug.** The knowledge base had its own
  sentence splitter - the one just fixed in the file tool - and answered "how do I start the
  app" with 16,170 characters of badges, image links and a table of contents. The
  `terms.py` rule again: **one splitter, shared, or the fix reaches one caller.**
- **Zero was the wrong weight, and a guard test said so.** Making two-letter words
  stopwords fixed passage choice with one document indexed, and broke
  `test_the_referent_picks_the_document`: a follow-up's own document had no matching
  passage left. A sweep found 0.2 (README alone 4/12 -> 9/12, no follow-up broken). **Rule:
  when a tuning change breaks a guard test, the change is too big - sweep, do not delete
  the guard.**
- **A pre-check must read what the tokenizer reads.** The substring check before tokenizing
  read raw text, where "jarvis" is not in "J.A.R.V.I.S"; asked for the name alone, the
  window that says it was skipped.
- **An import shadowed by a parameter of the same name.** `from terms import sentences` met
  `summarize_text(..., sentences: int)`, and a local `sentences = [...]` in `answer()`:
  `TypeError: 'int' object is not callable`. **Rule: import a common word under an alias.**
- **`run_tests.py a.py b.py` runs `a.py` alone and prints OK** - it reads its first argument
  as a discover pattern. Four "targeted" files once ran 124 tests in 1.3s.
- **The first fixture modelled the wrong failure.** It put the distractor next to the
  answer, so one window held both and the test could not tell a good weight from a bad
  one; live, the distractor was elsewhere in the README. **Rule: build the fixture in the
  live failure's shape, and assert the property that failed live.**
- **Docs are test input.** `test_no_sentence_in_this_repos_own_prose_routes_to_the_window_tool`
  reads CLAUDE.md, README and ERRORS.md, and a new line beginning "split at full stops"
  routed to the window tool (`full` is a position). The doc was reworded; that narrow
  router class is accepted, as for window placements.
- **An offline eval disagreed with the live app.** Offline indexed three documents, live
  had one, and IDF changes with the pool: the browser-tab row led offline and was absent
  live. **Rule: reproduce on the live store's exact contents (`data_dir/knowledge.json`)
  before believing an offline number.**
- **A z-index inside a stacking context counts only there.** The settings popover (70) sat
  under the reminder tray because it lives inside the header, `position:relative;
  z-index:60; backdrop-filter`. And five fired reminders covered a phone's whole screen:
  **a notification stack needs a cap and a summary.**
- **A count is not an answer, again.** `schedule list` said "1 scheduled job(s)." and named
  none - the same lesson as the file listing in `_humanize`.

## Session 2026-10-01 — GPU metrics depended on elevation; cache misses blocked requests

- **A vendor utility is not the only source of GPU telemetry.** On this Optimus laptop,
  `nvidia-smi` exits 4 without elevation, while Windows GPU performance counters return
  both adapter LUIDs. GPU-01 keeps the vendor path first and falls back to those counters.
  WMI names only the active AMD adapter, so matching names by list position would mislabel
  cards; use DXGI's exact LUID and leave unmatched names/capacity generic/unknown.
- **A TTL cache can still block every caller on a miss.** The former metrics cache ran
  collection under its lock. Adding a roughly two-second GPU probe there would stall
  `/api/metrics`, including concurrent readers. Windows now uses one background refresh
  with independent snapshots and a two-second TTL measured after collection completes.
  Failed refreshes are throttled too. Failure records contain fixed causes, not raw
  process output, and each cause is recorded once per process.

## Session 2026-10-01 — a clean merge that was still wrong (#145 after #148)

- **A merge without a conflict can still drop a rule.** #148 taught `_principal` that a
  session is good only for the epoch it was granted under. #145, written before it, read
  the session cookie itself for its Google routes and checked only `disabled`. The two
  merged with no conflict, and a session `/api/me` refused was still signed in to the
  Google routes: it read the linked email and blocked Google sign-in in its browser. In the
  pair log I had told Codex #145 needed no change, having checked where sessions are
  *created* (`SESSIONS.create`) and not where they are *read* (`SESSIONS.resolve`). **Rule:
  when a check gains a rule, find every copy of the check by what it reads, not only by what
  it writes, and leave one definition.**
- **Google sign-in recorded no failure at all.** A wrong client secret (HTTP 401
  `invalid_client`) said "Start again", forever, with nothing in `failures`. The records are
  now strings this code builds — status, OAuth error code, the claim check's name, an
  exception's type — because the token request holds the code and the client secret.
  **Rule: where a path handles secrets, record what you constructed, not what you caught.**

## Session 2026-10-01 — forecasting validation traps caught before integration

- **Winning a selection backtest is not independent evidence.** A core that picks a
  model only when it beats a baseline will pass that comparison by construction. Check
  untouched future values too; tune and discover season on the prefix, never on the
  full series before pretending to backtest it.
- **Intervals need their own horizon errors.** One-step residuals pooled across horizons
  can understate longer forecasts' uncertainty. Calibrate separately from selection,
  return null when calibration is too sparse, and never invent an infinite MASE for a
  constant/zero-scale series. Tests use deterministic synthetic data only.

## Session 2026-09-30 — a broken model reported as busy by the keep-warm ping

- **A caller that drops the reason undoes the split the reason exists for.**
  `classify_failure` tells a misconfigured tier (broken: retried after 900s, kept across a
  restart) from a loaded one (busy: 60s), but `ping()` swallowed its exception and the
  keep-warm loop called `record("fast", False)` with no reason, which reads as busy. So
  every 200s the ping demoted a fast tier a chat turn had found broken: retried after 60s
  instead of 900, and dropped from `model_status.json`, so a restart forgot it. Found in
  the review of #144; `ping` now takes the same optional `on_failure` sink as `answer`.
  **Rule: whoever records a failure passes the reason it was given, or it overwrites one
  it was not.**

## Session 2026-09-30 — a sign-in that outlived the reset it raced

- **Revoking sessions cannot end one created after the revoke.** A sign-in checks the
  password (0.6s of scrypt) and then creates its session. A developer's reset in between
  wrote the new hash and revoked every session, and the sign-in, already verified against
  the old hash, created a live one; after disable-then-enable the same happened. The review
  reproduced it at the real hash cost, and the test replays it without timing by answering
  the check from the account as it was. **Rule: a session carries the version of the
  credentials it was granted under; a revoke cannot see what is created after it.**
- **A test of a sign-in must use the session it gets.** Leaving the epoch out of
  `_start_session` passed every test, since they asserted the sign-in's 200 and never used
  the cookie - and after any password change that bug would have locked everyone out.

## Session 2026-09-28 — a recording request answered with "May I?" after every "yes"

- **A request nothing routes reaches a model that thinks it can do it.** Asked "record voice
  upto 20 seconds" in an app older than REC-01, the fast chat model answered "May I record
  your voice for up to 20 seconds?" and asked again after each "yes". The prompt already
  forbade asking permission, but its list of tool actions named windows, apps, reminders,
  mail and downloads and not recording, and the capability line never mentioned it, so the
  model took recording for its own to do once allowed. REC-01 routes that exact sentence,
  but not the model's own wording ("for up to 20 seconds"), "can you ...", "twenty seconds"
  (how Vosk writes it) or "start recording". **Rule: a new tool goes into the chat prompt's
  capabilities, and its routing contract includes the phrasings the model itself uses.**
- The app in the report was a scratch instance on port 8791 (data in `E:/Temp/jarvis-test`)
  that an agent had started the day before; it ran whatever was checked out then. **Stop a
  throwaway instance when the check is done.**

## Session 2026-09-28 — a scheduled job that fired twice in the repeated hour

- **A target rebuilt from each tick's own offset moves with the clock.** `Schedule.is_due`
  built today's target as `now.replace(hour, minute)`, so on the night the clocks go back
  a 01:30 job fired at 01:30 EDT, and at 01:30 EST the target was an hour later than that
  run and it fired again. The ticker now asks for today's target by the zone's rules, the
  first occurrence of a repeated time. "Fire once per local date" looked simpler and was
  wrong: `mark_ran` records the finish time, so a job running past midnight would have
  skipped the next day.
- **A stopped clock must keep which of two identical readings it is.** The test helper
  returned a naive local time, and a naive 01:30 in the repeated hour means the first
  occurrence, so a clock stopped at the second 01:30 read as the first and the test of
  that hour passed against the bug. Breaking the fix on purpose is what showed it.
  **Rule: a naive local time cannot carry the repeated hour; keep `fold`, or stay aware.**

## Session 2026-09-28 — reminders an hour off across a daylight-saving change

- **`datetime.now().astimezone()` is a fixed offset, not a zone.** `timeparse` stamped it
  onto every day it placed a time, so on this Eastern-time laptop "Monday at 7am", said on
  Friday 30 October 2026, was stored as 07:00-04:00 and would ring at 6:00 once the clocks
  went back; the confirmation read it back in the same offset and said 7:00. **Rule: an
  offset read today says nothing about another day. Place each time with the zone's rules
  for that day, and count days on the calendar, not in hours.**
- **A fix applied by hand to a list of call sites misses one.** The first version changed
  eight `parse_when`/`describe` calls and missed the repeating path's one-off fallback.
  **Rule: when a fix has to reach every caller, make a test find the callers.**

## Session 2026-09-27 — a reminder test that failed one minute a day

- **A time given relative to now still has a day, and it is not always today.**
  `test_due_and_upcoming_with_the_time_to_the_next` set a reminder "a minute ago" and
  asserted the card said "today at". For the first minute after midnight a minute ago is
  yesterday and the card gives the full date: CI run 36280996201 failed exactly so, on a
  UTC runner at 00:00. Moving the reminder cannot fix it, because the day word is counted
  from the clock `_reminders_snapshot` reads, so the test now stops that clock
  (`StoppedClock`) and asserts the exact string. To reproduce a clock-dependent test, set
  `TZ` to a fixed offset that puts local midnight inside the run (`TZ=XXX-04:39:10` works to
  the second, on Windows too): the old test failed on the first try, and running every test
  file from 00:00:05 found no other that fails in that minute. **Rule: a test that asserts a
  day word stops the clock that decides it. "Give every time a day" is not enough when the
  day is counted from now.**

## Session 2026-09-27 — voice notices on screen

- **A hidden surface hides the bugs in what is written to it, not only the text.** Voice
  notices went to `#vtrans`, `display:none` since June, and one of them was wrong as well
  as invisible: the listening turn showed `/api/transcribe`'s message whenever `ok` was
  false, and `ok` is false for silence too, so moving the notices somewhere visible as
  they were would have put a "nothing found" card up after every quiet moment. **Rule:
  before surfacing messages that were never seen, check each one was ever right - nobody
  has read them, so nobody has checked them.**

## Session 2026-09-27 — the suite played Despacito

- **Every run of the unit suite opened a real YouTube video on this laptop.** The
  everyday-requests routing contract (added in `7842ed2`) fakes the music tool's YouTube
  lookup, which always answers `kJQP7kiw5Fk`, but left the real `WebTool` behind it, and
  its approver lets MEDIUM through, so "play …" reached `os.startfile` and Windows opened
  the video in Chrome. The runner's socket guard never saw it: the test process makes no
  connection, the browser does. It was reported as "an automation that keeps opening
  YouTube", because another session's sweep was rerunning that module 48 times.
  The same tests pressed the real volume keys through `keybd_event` (`MusicTool.set_volume`),
  which is what kept setting the laptop to 50%. `run_tests.main()` now replaces
  `os.startfile`, `webbrowser.open` and `keybd_event` with a stub that succeeds and does
  nothing. **Rule: a guard on the network is not a guard on side effects.
  Anything handed to another process (the shell, a browser, an app) escapes a socket check,
  so fake the handoff, not the connection.**

## Session 2026-09-26 — everyday-requests hardening

- **Four new browser tests passed here and failed on CI, because the page re-derived what
  they had set.** They forced the server speech path, but the page re-reads its engine from
  `/api/health` on load and every 12s: CI has no engine, so an answer landing mid-test
  switched voice to the browser recognizer, while this laptop's own engine kept it in
  place. **Rule: a test that sets page state must hold it against the page's own polls -
  and when a browser test passes locally, ask what this machine has that CI does not.**

- **A test that names a time of day without a date passes or fails by the hour it runs.**
  `test_which_one_then_the_pick` set "call mom at 6pm" beside "buy milk tomorrow at 9" and
  cancelled "the second one". After 6pm, "6pm" means tomorrow evening, so milk sorted first
  and the wrong reminder went - on CI's UTC runners, every run from 14:00 to 20:00 EDT. It
  passed the morning it was written. **Rule: in a reminder or timer test, give every time
  a day, or the suite depends on the clock.**

- **Pausing on a loud moment made the trigger provisional, and the counter behind it kept
  treating it as final.** Barge-in's three-in-25s switch counted every loud moment, so once
  the reply paused instead of stopping, three coughs in one reply switched voice
  interruption off for the session - silently, since the notice lands in the hidden voice
  panel. Moving the count to where an interruption commits was not enough on its own: it
  had also been the only limit on false pauses, and every sentence re-arms barge-in. The
  same change said server-STT listening waits for "a quarter second of sound", but its
  counter never reset, so clicks seconds apart added up to speech - the reset barge-in
  already had, missing from its twin. **Rule: when an action becomes provisional, move
  whatever counted it to where it becomes final - after asking what else that count was
  quietly limiting.**

- **Eight commits were red on Windows and nobody looked.** CI ran on every push to the
  branch; I ran the suite only locally, on Linux, and first read a CI result once the PR
  existed - two Windows-only failures (an 8.3 short temp path, and a path Windows reports
  missing where Linux raises) had been red since the third commit. **Rule: after the
  first push to a branch, read its CI run - every job, not the summary - before building
  further on it. A local pass on one OS says nothing about the others the matrix runs.**

- **The voice loop answered itself, again, through three separate holes.** The echo guard
  compared a transcript with one spoken sentence at a time, so a transcript straddling two
  of our sentences matched neither; server barge-in learned our echo level before playback
  had started (so it learned silence) and then transcribed 12s of its own reply; and the
  server-STT listening turn had neither the echo check nor the 400ms tail guard the
  browser path had. **Rule: two implementations of one guard drift - when a check exists
  on one path of the voice loop, grep for the other path before calling the loop fixed.**

- **Tests that build their own input shape passed against code that did nothing in the
  real client.** Follow-up answers ("set a timer" → "How long?" → "10 minutes") read
  `history[i]["content"]`. Every unit test passed - I had written the fixture with
  "content" too. In the real page every follow-up fell through to chat, because
  `app.js sessionHistory` and the CLI send `{"role", "text"}`. Found only by typing the
  conversation into the page in Chromium. **Rule: a fixture for client input is copied
  from the client's own code, never written from memory of a common API shape; and a
  conversational feature is not done until it has been used through the page.**
  `normalize_history` already read both keys - use the shared reader, not a new one.

- **An ambiguous verb was wired to the destructive action.** "stop the alarm" routed to
  `reminder delete alarm`, which matched the repeating job first: with nothing ringing it
  deleted a weekday alarm schedule (an overslept morning), and while one was ringing it
  deleted the schedule and left the ring. No test covered it; reading the replies of a
  corpus did. **Rule: where a phrase has a safe and a destructive reading, the safe one
  wins and the reply says how to ask for the other.** Now `reminder stop` touches only
  what is going off (or a running timer); `reminder delete` prefers the ringing one.

- **A digit inside a token was read as a number.** "timer 1e309 minutes" set a 309-minute
  timer: `\d+` had no left boundary. **Numbers in natural-language parsing need
  `(?<![\w.])`**, and a fuzz corpus should include `1e309`, `0x10`, `9` * 50.

- **Filler was stored as an answer.** Replying "it's" to "You haven't told me your name"
  saved the name "it's"; "to" became a reminder reading "to". A slot-filling reply must
  carry something beyond filler words (`_meaningful`).

- **A screenshot taken mid-animation looked like a layering bug.** The approval card
  appeared translucent over the composer on a phone. It was its 250ms fade-in: computed
  opacity 1 and `elementFromPoint` at its centre said "card on top" once settled. Check
  those two before touching z-index or backgrounds. (The same look did expose a real
  defect: the preview ran items together - fixed with `white-space: pre-line`.)

- **The harness's own check was wrong.** It reported "0 of 24" reminders listed; it looked
  for `"number N "` with a trailing space, and every line ends in a newline. Printing the
  raw listing settled it - and exposed the real gap, "You have 35 reminders" over twenty
  lines with no word about the rest. **When a harness number looks wrong, read the raw
  output before believing either the number or the code.**

- **Python 3.11 rejects a backslash inside an f-string expression** (3.12 allows it).
  `f"{re.sub(r'^to\s+', ...)}"` failed at import. 3.11 is the floor and CI runs it:
  compute outside the f-string.

- **`pkill -f "python3 -m laptop_agent.webui"` killed its own shell** (exit 144): the
  pattern matched the `bash -c` line running it. Use `pkill -f "m laptop_agent[.]webui"`.

## Session 2026-09-22

- **A ghost that was probably truncation, not flakiness.** The backlog carried "one
  unreproduced test error": `FAILED (errors=1)` with no name captured. `TextTestRunner`
  prints the name and the traceback - immediately above the summary line, so `| tail -3`
  throws away the only part worth having and keeps the part that says nothing. Every
  command in this session that ran the suite piped it through `tail`, including the ones
  that found real failures; those were caught only because I widened the grep afterwards.
  **Rule: the console is not a durable record. When a diagnostic has to survive being
  read later, by someone who no longer has the shell, write it to a file and print the
  path last - after the summary, where a tail still shows it.**

- **Committed two binaries I had been told to discard.** `git add -A` swept up
  `docs/review/*.png`, which the Chromium suite rewrites on every run and which CLAUDE.md
  explicitly says to `git checkout --` unless a review PR wants new evidence. I had
  discarded them correctly four times earlier in the session and then stopped checking.
  **Rule: a known-noisy path deserves a discard immediately before `git add`, not a habit
  of remembering - the habit is what fails on the fifth repetition.**

## Session 2026-09-20 (later)

- **A corpus that measured the wrong register, and said so confidently.** Matching bare
  name-then-position for window arrangement risks grabbing ordinary sentences, so I swept
  2148 real sentences from this repo's own CLAUDE.md, README.md and ERRORS.md, got zero
  matches, and wrote that number into the PR as proof. Review then found
  "the value is in the middle and the key is on the left" routing to the window tool. The
  corpus is technical documentation - long sentences with subordinate clauses that leave
  words over, which is precisely what the whole-sentence rule rejects. The exposure was in
  *short conversational statements*, which that corpus barely contains. **Rule: a corpus
  proves nothing about a register it does not contain. Before quoting a zero, ask which
  inputs would break the rule and check the corpus actually holds that shape - a large N
  in the wrong register is more convincing than no evidence, and worse.**

- **The same list-duplication bug twice in two days.** `_TOOL_SIGNALS` failed by omission
  (no plurals); `_POSITION_WORD` failed by omission (no corners, thirds or halves,
  hand-copied from `windows.LAYOUTS` and drifted). Both were guards whose correctness
  rested on a hand-maintained copy of a list that exists elsewhere in the repo. **Rule:
  when a pattern enumerates a vocabulary another module owns, derive it from that module.
  If the import is not possible, the duplication is a scheduled failure - write the test
  that compares the two lists.**

- **Walked into the heredoc-escaping trap again**, mangling `test_planner.py` with regex
  escapes inside a non-raw string and having to revert the file. ERRORS.md already carried
  three entries about this exact thing - and writing *this* entry through a heredoc turned
  its own escape into a real newline, so the paragraph warning about the trap arrived
  broken by the trap. **Rule: a heredoc containing regex escapes is not a caution, it is a
  prohibition - use exact-match editing for those lines, including when the line is prose
  about escaping.**

## Session 2026-09-20

- **A short-circuit that could not regress tool routing, regressed tool routing.**
  `is_plain_question` is documented as conservative: anything naming a tool or the user's
  own data falls through to the router. But the word list ends each alternative with
  ``, so `reminder` never matched "reminders", and only `files`, `notes` and `jobs`
  were ever written in the plural. "do i have any reminders / drafts / documents / tasks
  / downloads / screenshots / workflows" were classified as plain knowledge and answered
  by the chat model, which can see none of them. **Rule: when a guard's correctness rests
  on a hand-written list, the bug will be an omission from the list, not a flaw in the
  logic - enumerate the list against real inputs rather than reading the code.** A
  one-character `s?` covered all of it.

- **The recorded symptom was a third of the defect.** The backlog said one phrasing of
  "what are my reminders" went to the LLM. Measuring found fourteen phrasings missing and
  two reaching no router at all. **Rule: reproduce a backlog item before believing its
  scope. A bug report describes where someone happened to stand, not the size of the
  hole.**

- **Nearly verified a fix by breaking an unrelated feature.** Reverting the polite-prefix
  regex to watch its test fail, the script matched on line *content* and hit
  `_ARRANGE_ASK` - whose constant name sits on the line above the pattern. The test output
  came back empty rather than with the expected failure, which is the only reason it was
  caught. **Rule: anchor a scripted edit to the line that names the thing (`startswith
  "_NAME = "`), never to a substring of the body, and treat an unexpected *shape* of
  output as a failed step rather than a passed one.**

## Session 2026-09-19

- **A feature shipped, tested and documented, that had never once been on screen.** The
  barge-in meter (#109) was added inside `#voice`. But `f6a145d` had removed
  `voice.classList.add('on')` back in June - deliberately, to drop the written overlay -
  and left `.voice.on{display:flex}` behind, so `#voice` has been `display:none` ever
  since. Three months of "tune the 0.045 floor against the meter" advice, against an
  element that rendered nothing. Its test passed the whole time because it asserted
  `#vmeter.hidden` is false, and `hidden` is false on an element inside a `display:none`
  parent. **Rule: an element's own visibility attribute is not evidence it is on screen.
  Assert a box - `getBoundingClientRect().height > 0` - and remember that deleting the
  code that SHOWS a thing leaves every rule that styles it looking perfectly healthy.**

- **A measurement that proved the wrong client.** CLAUDE.md recorded the page ETag as
  "183,536 bytes -> 0". True - for curl passing `If-None-Match` by hand. A browser was
  never going to send one, because a duplicate `Cache-Control: no-store` from
  `end_headers` forbade storing the page it would revalidate, so the 304 path was
  unreachable in the only client that matters. Warm reload in Chromium: no
  `If-None-Match`, 200, the full 196KB, every time. **Rule: measure what the user's client
  actually does, not what your tool can be instructed to do. A hand-set request header
  tests the server's half of a negotiation and says nothing about the other half.**

- **Fixed a header bug and opened a token leak with the same line.** Making the route's
  `no-cache` take effect meant the page - which embeds the API token for shell, files and
  mail - became genuinely storable for the first time, and bare `no-cache` lets shared
  caches hold it, over plain HTTP, with a phone on the same wifi. Found in review of my
  own change; the first fix then missed the two SSE streams carrying the conversation.
  **Rule: when a directive that was being overridden starts taking effect, every consumer
  of it is new behaviour and needs re-reviewing as if freshly written - and sweep the call
  sites from the source rather than listing the ones you remember.**

- **A revert that changed nothing because the revert was wrong.** Verifying a CSS guard, I
  inserted `display:none` into a rule that later declares `display:flex`; the later one
  won, the test passed, and for a moment that read as "the guard is dead". **Rule: when
  reverting proves nothing, suspect the revert before concluding the code or the test is
  dead - and in CSS, check for a later declaration in the same block.**

## Session 2026-09-17

- **Two places listed the same 24 fields.** `AgentContext` was wired once in
  `app.build_orchestrator` and again in the test builder, so adding a field meant editing
  two files and forgetting the second turned every orchestrator test into the same
  TypeError - what CLAUDE.md called "the usual source of a wave of failures after a merge".
  The wiring is now `app.build_context`, and the tests start from it and
  `dataclasses.replace` only the nine tools they fake. **Rule: when a list must be repeated
  in two places, the second copy is not documentation of the first, it is a future merge
  conflict. Measure whether the real wiring can simply be reused - here it cost 21ms,
  touched no network, and made the duplicate unnecessary.**
- **Mangled the same line twice with shell-and-Python escaping.** Writing
  `b"PNG
"` through a heredoc put a real newline in the file, and the repair
  attempt broke it again. ERRORS.md already carries two entries about exactly this
  (a stray backslash in a regex, prefix-anchored import surgery). **Rule: for a line
  containing escapes, edit by exact match or by line index - never rebuild it through a
  heredoc. Better still, write `bytes([0x89])` and have no escape to mangle.**

- **A guard that looked like a no-op, caught by reverting it.** Clearing a tier's stored
  break time when it recovers appeared to do nothing - the file is written from the state
  either way, and the suite passed with the line removed. It is load-bearing: without it a
  tier that breaks, recovers and breaks again inherits the FIRST break's timestamp, so its
  cooldown is already long expired and it is retried on every turn, which is the failing
  round-trip the mechanism exists to avoid. The test was missing, not the code. **Rule: the
  revert step does not only check the fix - when reverting changes nothing, either the line
  is dead or the test is, and both are worth knowing.**
- **Persisted state read the process-wide config.** `ModelStatus` was given
  `load_config().data_dir`, but the test runner points that at one directory for the whole
  suite while each test builds its own config, so a tier one test recorded as broken was
  still broken for the next and three unrelated tests failed with `'broken' != 'degraded'`.
  The path is now a constructor parameter. **Rule: anything persistent takes its location
  from its caller. State that ignores the caller's own config is shared state, and it will
  leak between runs as readily as between tests.** The same line in `TraceStore` is why 300
  traces from a test run ended up in the live `.agent_data`; the orchestrator now takes one
  `data_dir` that traces, tier health, images and documents all share. The guard is a
  **sweep** of the process-wide directory rather than a list of the known stores, because
  this failure recurs by addition - the next person writes `load_config().data_dir` copying
  the line above them, and nothing notices.

- **The fallback ladder decided everything from `bool(reply)`.** A retired model id (410),
  a rejected key (401), a model the account cannot call (404), a refused parameter (400)
  and a genuinely overloaded endpoint (503) all reached it as the same empty reply and were
  recorded identically as "degraded" - so a permanent misconfiguration was retried every
  60s forever and reported to the user as *busy*, which is advice to wait for something
  that will never recover. This is the boundary underneath **both** of the outages already
  in this file: the ultra tier 400ing on every request while health called it congested,
  and chat pointed at models NVIDIA had retired where "a new key can't revive a retired
  model". Fix: `classify_failure` splits DEGRADED from BROKEN, the reason travels to
  `ModelStatus`, broken tiers get a 900s cooldown instead of 60s, and health names the tier
  and what to change. **Rule: when a boundary collapses several causes into one value, the
  code above it cannot make a correct decision no matter how well it is written - and every
  bug that follows looks like a bug in the caller.**
- **`stream_answer` swallowed its failure entirely** - no record, on the path that serves
  every chat turn, so a stream that never started was indistinguishable from a model with
  nothing to say. Same rule as the reliability pass, still being rediscovered: an `except`
  that only returns a fallback must record the reason.

- **The call that only picks a path could take as long as the answer.** Routing shared one
  `timeout = 45` with everything else, and it is spent *before* the reply starts, so the
  user watches an empty screen for the whole of it. Measured over 300 recorded turns: the
  LLM router ran on 8% of them at a median of 951ms, a p90 of 2492ms and a worst case of
  7954ms, and those turns took 4505ms end to end. Worse, a routing **timeout** returned the
  canned "I could not reach my language model" - so a model that was merely slow to
  classify produced an error in place of an answer the chat call would have given, and the
  `except` recorded nothing. Fix: `route_timeout` of 2.5s, a timeout falls through to the
  chat ladder with no response text, a real connection failure still says so, and both are
  recorded. **Rule: a step that only decides how to answer gets a deadline shorter than the
  answer's, and a fallback must never assert a cause it has not established - "slow" and
  "unreachable" are different facts.**
- **Most of the latency pass was measuring things and leaving them alone.** `build_context`
  costs 0.06ms memoized and 4.16ms cold at 80 turns; a whole local turn is 16.4ms whether
  the transcript holds 0, 20 or 80 turns; heuristic routing is 2ms median, 17ms worst.
  Against a 1723ms median time-to-first-token none of it is worth touching, and the rest of
  TTFT is the model answering over the network. **Rule: the output of a performance pass is
  as often a measurement that forbids a change as one that justifies it. Write the numbers
  down either way, or the next session pays to learn them again.**

- **Natural time never reached a parser at all.** `remind me to call mom at 6pm` answered
  "Reminder date/time must look like YYYY-MM-DD": the only accepted form was an ISO stamp,
  which is not how anyone speaks and certainly not how anyone dictates. Two separate gaps -
  `_parse_due_at` handed "6pm" straight to `datetime.fromisoformat`, and the heuristic
  router only recognised a reminder when it carried an ISO date, so every other phrasing
  fell through to the LLM. Fix: `timeparse.py`, deterministic and offline, shared with
  `scheduler` so the two cannot drift. **Rule: a value with exactly one right answer - a
  date, a sum, a file size - is parsed, never inferred. A model asked for a date returns a
  plausible one, and a reminder on the wrong day is worse than one that refuses.**
- **Wrote into the user's real data while testing, again.** A throwaway server started with
  `LAPTOP_AGENT_PORT=8791` still used the real `.agent_data`, so three test reminders
  landed in the user's own list. ERRORS.md already recorded this exact failure once - 20
  `loadtest_N` keys in "what do you remember about me?" - and the lesson had been written
  down without being made hard to repeat. **Rule: `LAPTOP_AGENT_PORT` isolates the port and
  nothing else. A throwaway instance sets `LAPTOP_AGENT_DATA_DIR` too, and CLAUDE.md now
  carries the command so the next session does not rediscover it.**

- **A rejection that never reached the client.** Every rejecting POST path - 403 untrusted,
  401 locked, 404 unknown path, 429 too many attempts - answered without reading the body
  the client had already sent. Closing a socket that still holds unread data makes the OS
  reset the connection, so the client's pending read failed instead of seeing the status.
  Measured on Windows: a 1MB POST to an unknown path raised `ConnectionAbortedError`
  **[WinError 10053] 6 times in 12**, a bad token 3 in 12; a 2-byte body never tripped it
  locally, which is why it only ever showed up as an intermittently red CI test. Fix:
  `_drain_request_body()` at the single `_send` choke point, tracking **bytes read rather
  than a boolean** - `_pair` reads only the first 4096 bytes of a passcode POST, and a flag
  would have called the rest consumed and reset exactly the path a phone uses. **Rule: read
  the body before you answer. A status code the peer never receives is not an answer, and
  the paths that reject are the ones where being told why matters most.**
- **One red CI job was hiding three others.** The matrix runs fail-fast, so the Windows
  jobs reported `cancelled`, not `failed`, and were never read. An audit bug had kept
  `main` red since #104; fixing it revealed a Windows crash in `clock.py`, a browser test
  of mine tuned to local hardware, and an intermittent socket reset. **Rule: `cancelled` is
  unknown, never passing. Check every job's conclusion before believing you understand why
  CI is red, and expect to repeat the cycle until a run is green end to end.**
- **`tail` read one generation and said nothing.** `AuditLogger.tail` opened only the
  current file, so straight after a rotation it returned however few lines had landed
  since. The real call is `tail(50)` from the `audit` command, so the audit view went
  nearly empty every time the log rotated. The test asserted `tail(5) == 5`, which was
  decided by byte arithmetic alone - six records fit a generation on Windows so it passed
  locally, four fit on the runner so it failed there. **Rule: a count that depends on how
  long a timestamp happens to be is not an assertion. Assert against what is on disk.**
- **The message explaining a missing dependency could not be printed.** Without `tzdata`
  the zone lookup raises, and `clock.py`'s failure is meant to say so and still give the
  local time - formatted with `%-I`, a glibc extension that raises
  `ValueError: Invalid format string` on Windows. So the advice for a missing time zone
  database crashed on the one platform where it is usually missing, a packaged JARVIS.exe
  included. The same file already carried a comment saying `%-d` is not portable and to
  strip the zero by hand, and the line already had the `.lstrip('0')`. **Rule: an error
  path runs on the machine that is already broken - it gets the same portability care as
  the success path, and more testing, not less.**
- **A test tuned to this laptop.** A browser test counted rendered frames between two
  animation end states and demanded six. A 60fps desktop puts ~13 there; the CI runner
  draws ~34fps and put 5, so it failed a feature that worked. **Rule: never assert a frame
  count, a duration or a throughput calibrated on the machine you wrote it on. Assert the
  shape - it eased rather than cut - and leave the margin to the hardware.**
- **A stray `*/` silently deleted a CSS rule.** Adding a second comment block left the
  first one closed and the new text running as bare CSS, which swallowed the
  `position:fixed` rule that followed. The probe still looked right, because it measured
  the chat fade and the glow - neither of which needs that rule. The suite caught it on
  `'relative' != 'fixed'`. **Rule: a CSS rule that vanishes does not raise. When a probe
  and a test disagree, the probe is measuring the wrong thing.**
- **One class carried both the intent and the mechanism.** `orbfocus` made the stage a
  fixed overlay *and* faded the chat, and only came off once the orb had landed - so
  leaving cost 1100ms against 500ms to enter, with the chat invisible for the first 520ms.
  The ambient glow, sized as a percentage of a `.stage` whose box changes when the overlay
  drops, snapped 760px to 248px in a single frame. Fix: `orbstage` is the mechanism and
  waits; `orbfocus` is the intent and flips on the click. **Rule: when a class means two
  things with different lifetimes, it is two classes. And never size something against a
  box that is about to change underneath it.**
- **A marker drawn outside a clipped box.** The barge-in meter's threshold tick was drawn
  2px proud of its track, inside `overflow:hidden`, so the one reference line the meter
  exists to show was clipped flush. `getBoundingClientRect` reports the layout box and
  said 10px tall - clipping is a paint effect. Screenshotting with and without the clip
  gave different bytes. **Rule: geometry APIs do not see paint. To check whether something
  is visible, compare pixels.**
- **A hint that recommended a no-op.** "Lower it if talking over me does nothing" - but
  the threshold is `max(slider, leak*2.2)`, so whenever the room echo dominates, which is
  the case where barge-in actually fails, the slider does nothing through its whole range.
  **Rule: before writing advice into the UI, check the control can actually deliver it.**

## Reliability pass (2026-09-11)

- **Graceful degradation hid two outages.** The provider caught `URLError` (which
  `HTTPError` subclasses) and returned None. The orchestrator read None as congestion, so
  a tier returning HTTP 400 on *every* request reported itself as merely busy; and the
  document tool turned the same None into "The model returned an empty document" when the
  API 503'd. Neither was visible anywhere. Fix: retry 5xx/429/timeouts three times, never
  retry 4xx, and `failures.py` records every caught failure (`failures` command,
  `/api/failures`). **Rule: an `except` that swallows must also record. A boundary that
  loses its reason converts a loud failure into a silent wrong answer.**
- **The approval bridge was wired into one handler.** Risky actions became approvable in
  the web app, but only `/api/stream` registered a listener, so `agent run` denied every
  risky step immediately while the user watched it. Both streaming handlers now share one
  `_approval_bridge` context manager. Rule: when a capability depends on registration,
  register it in a shared helper, not per call site.
- **The agent gave three different confident wrong numbers.** "Count the python files in
  src" answered 27, then 6, then 42, against a true 65 that `scan files src` had all
  along. Three separate omissions: `scan` capped its listing at 200 and reported the cap
  as the total; nothing tallied by file type, so the question was unanswerable; and the
  agent's observation named its data's keys (`[data: files, root]`) and clipped the
  message without saying so. Fix: `scan` returns `total_files`/`listed`/`complete` and a
  `by_extension` tally over the whole walk, and `_observe` reports a list's length, a
  small mapping's **contents**, and states when a message was clipped. Rule: if a model
  is expected to reason about a quantity, hand it the quantity - never a sample and a
  hope. And a truncation the model cannot see is a lie by omission.
- **Committed to `main` again.** Second time this session. Moved to a branch and reset.
  Check `git branch --show-current` before the first commit of any change.

## NVIDIA model survey (2026-09-11)

- **The ultra tier failed every request and reported itself as busy.** NVIDIA moved the
  endpoint to the V2 model runner, which rejects `reasoning_budget`:
  `HTTP 400 ValueError: thinking_token_budget is not yet supported by the V2 model runner`.
  Because an empty answer is treated as congestion, the tier degraded down on every turn and
  health showed `ultra: degraded` - so a bad parameter looked exactly like a busy model for
  as long as it took to benchmark something else. Fix: stop sending it; the configured budget
  now only sizes `max_tokens` locally. Rule: when a tier is permanently "degraded", send it
  one request by hand and read the HTTP body before believing the congestion story.
- **`/v1/models` is a catalog, not an entitlement list.** It advertises 80 models on this
  account; `llama3-chatqa-1.5-70b`, `codestral-22b`, `gemma-3-12b`, `nemotron-4-340b`,
  `llama-3.1-nemotron-ultra-253b`, `nemotron-nano-3-30b`, `gemma-3-4b`, `mistral-nemo-12b`,
  `minitron-8b`, `nemotron-51b`, `zamba2-7b`, `cosmos-reason2` and `phi-3-vision` all return
  **404** on first call, and `llama-3.2-90b-vision`, `llama-guard-4-12b` and
  `mistral-nemotron` time out. Rule: never wire a model in off the listing - call it first.
- **An unpaced benchmark measures the throttle, not the model.** Twelve routing turns back to
  back tripped the 60s degradation cooldown on all four tiers, after which `_route` stops
  consulting the LLM entirely and unrouteable requests return the canned "I do not know the
  right tool route yet". The first diagram measurement was therefore meaningless. Rule: pace
  live-model measurements ~12s apart and assert tier health at the end of the run.
- **`nemotron-parse` invents captions.** A screenshot of this app's own home view came back
  with 37 `Caption` regions for 2 pictures, one reading "Figure 1: The S-color image of the
  alpha-ray diffraction pattern..." - fabricated from training data. Captions are dropped;
  extraction went from 2121 characters to 901, all real.
- **A guard that refused every phrase broke the commoner phrasing.** #64 made `download`
  reject any argument containing a space, which fixed `download it for me` and broke
  `download it for me - https://gdoc.io/...`, link included. Fix: extract the first address
  and refuse only when there is none. Rule: a validator should look for the thing it wants,
  not reject the shape it dislikes.
- **Dead config looks like configured config.** `OPENAI_SPEECH_MODEL` and
  `OPENAI_REASONING_MODEL` were added to `.env` and read by nothing, and
  `OPENAI_VISION_MODEL` appeared three times with different values (first wins, so the
  working one survived by luck). Speech selects a model by Riva **function id**, never a
  model name. Rule: a new env name needs a `config.py` field in the same change.

## Session context (2026-09-10)

- **Follow-ups lost the conversation.** After the advisor produced a schema, "build a flow
  chart for this schema" and "build erd for this" (agent mode) went hunting for `schema.json`
  on disk. Four causes: `/api/agent` sent no history at all; the provider clipped every turn
  to 300 chars and kept 8 turns, so the schema was gone even in chat; the advisor never saw
  the conversation; the client sent only the last 12 messages. Fix: `context.py` chunks the
  whole session and budgets a block for every prompt, with a note naming what "this" refers
  to; history is threaded through agent, advisor, CLI and `/api/agent`. Rule: any new
  model-facing path must take `history` and build its context with `context_block`.
- **A chat decision with no text fell into the no-LLM fallback.** `PlanDecision.is_chat`
  requires a response, so a router reply of `action=chat, response=null` returned the canned
  "I do not have an LLM provider connected" message even with a model configured (and the
  non-streaming path also recorded the fast tier as down). Fix: `is_chat` now means
  `action == "chat"`, `_route`'s heuristic shortcut checks for text, and the fast tier is
  asked for the reply.
- **Grounded-news prompts looked like follow-ups.** The synthesized "use the web results
  below… prefer this live information" prompt contains "this", so every fresh-news answer got
  a note telling the model the question referred to the previous reply. Fix: rank the session
  context on the user's own words (`context_query=`), and `refers_back` ignores long messages.
- **Long fenced code was sawn in half; a `DONE:` YAML key posed as the FINAL header.** The
  hard-split loop cut a 2.8k-char code block into two unbalanced pieces, and header detection
  matched inside fenced blocks. Fix: long fences split at line boundaries with every piece
  re-fenced; header candidates outside fenced spans only. Also: a hard-cut fallback marked a
  whole chunk as shown when only its prefix was, hiding the rest from retrieval.
- **A one-line FINAL dropped the diagram written before it.** The agent wrote the Mermaid
  chart, then `FINAL: the chart is above`, and only the FINAL text reached the user. Fix: keep a
  pre-FINAL body when it has deliverable structure (fence, heading, table, list, diagram) and
  prefer an upper-case FINAL header over a prose `Answer:` line; the prompt asks for the whole
  result after FINAL.

## Live-testing pass (2026-09-09)

- **Chat brain pointed at retired models.** Every chat failed: `meta/llama-3.1-8b-instruct`
  and `nvidia/llama-3.3-nemotron-super-49b-v1` returned HTTP **410 Gone** (NVIDIA EOL'd them
  2026-08-26). A new key can't revive a retired model. Fix: probe `/models` + a ping per
  candidate to find models the account can actually call (404 = "not for this account"), then
  point `.env` tiers at provisioned ones (`nvidia/nemotron-3-super-120b-a12b`). Model IDs live
  in `.env` (per-user), never in code. Rule: when "the model is down", check for 410/404 first.
- **Chronic "fast model busy" note.** The fast tier (`nemotron-3-nano-omni-30b …reasoning`) was
  a slow reasoning model, so nearly every reply timed out and degraded to smart → the honest
  "busy" note showed on *every* answer. Fix: a fast tier must be reliably fast; pointed it at
  `super-120b` (0.4–5 s), which is faster than the "fast" model was.
- **Image attachment dead-ended on OCR.** A bare image upload was composed as `process file`,
  which the file processor maps to OCR (Tesseract) → "Tesseract not found" even though a vision
  model was configured. Fix: route bare image uploads to `describe image <path>` (vision-first,
  OCR fallback) in `webui._bare_attachment_command`.
- **Multi-query message misrouted to IMAP + raw bytes error.** A message containing "summarize"
  and "email" in *unrelated* sentences matched the digest trigger (both words anywhere) and hit
  IMAP, whose `imaplib.IMAP4.error` propagated as a raw `b'[AUTHENTICATIONFAILED] …'`. Fix:
  require the summarise verb *near* the inbox noun on one line; catch `IMAP4.error`/`OSError` in
  `search_inbox` and return a friendly `ToolResult.failure` with an app-password hint.
- **Replies cut off mid-sentence.** The advisor brain and streaming chat both capped at 900
  tokens, truncating long comparisons/designs. Fix: advisor `_build_agent_brain(answer_max_tokens=4000)`,
  `stream_answer` default 900 → 2048.
- **"Connection error: Reload J.A.R.V.I.S".** The per-process API token rotates on restart, so an
  open tab's token goes stale → same-origin 403. Fix: the page reloads once on a same-origin 403
  to pick up a fresh token (5 s guard against loops).
- **Logic/puzzles rambled.** Jug puzzles, "show your reasoning", "find the flaw" scored as simple
  chat and answered on the non-reasoning tier, talking in circles. Fix: `_complexity` escalates
  those cues to the reasoning (ultra) tier so the model thinks first. Tradeoff: slower — the new
  model+latency line makes that visible.
- **Voice failures were silent.** A blocked/absent mic or offline speech service only logged to a
  hidden debug HUD, so voice "just didn't listen". Fix: `rec.onerror` surfaces an actionable
  message (allow mic / no mic / offline) and exits voice mode cleanly.
- **C++/C# ATS scored 0.** `\bc\+\+\b`/`\bc#\b` never match (a `\b` can't sit after `+`/`#`), and
  the `len<3` filter dropped `c#`. Fix: a token-boundary matcher over `[A-Za-z0-9+#]` (not `.`, so
  "AWS." still matches), and keep short symbol skills. Also: malformed model JSON crashed the
  resume renderer (non-dict list entries) — render now skips non-dict/non-list shapes and
  `tailor_resume` rejects experiences with no usable objects.
- **Review batch left the branch red.** Codex's uncommitted batch over-corrected multi-task `ok`
  to `all(...)` (broke partial-success tests) and missed a token header on one webui test. Fix:
  `ok = any-succeeded` (all-failed → False, per user), and add the missing `X-Jarvis-Token`.

- **Nearly rebuilt an existing feature.** Started building an "inbox digest" that already
  existed on `main` (`_email_digest`). Root cause: trusted a stale backlog note over the
  code. Fix/rule: `git grep` the repo for a feature before building it.
- **window_fx targeted any window by title.** `FindWindow("J.A.R.V.I.S")` matched and
  modified an unrelated third-party app with the same title. Fix: enumerate only top-level
  windows owned by *our* process AND matching the title.
- **Compact layout collapsed the UI.** Hid two grid columns with `display:none` while
  keeping a `0 0 1fr` track list, so CSS grid auto-placed the chat column into a 0-width
  track. Fix: collapse to a single `minmax(0,1fr)` track and span the chat column.
- **Ported keyword extractor kept trailing dots.** `"aws."`/`"kubernetes."` tokens broke
  whole-word ATS matching. Fix: strip stray leading/trailing dots, keep `c++`/`c#`/`node.js`.

- **Review regressions (2026-09-08).** Unit-only coverage missed executable Markdown
  attributes, cross-origin mutations, duplicate due jobs, chat ownership and mobile
  overflow. Keep security/concurrency/browser tests in CI. Browser conditions use CDP
  evaluation because string-based Playwright wait predicates can conflict with nonce CSP.
- **False resume confidence.** Lexical overlap approved invented employers and metrics.
  Export now requires exact source excerpts and grounded factual fields; generated
  application drafts explicitly require user review.

- **Reported four broken vault links that were never broken.** Audited the vault by
  pointing `ObsidianVault` at `…\Claude Mem\Personal AI Agent`, the *project subfolder*.
  Obsidian resolves wiki-links across the whole vault, so `[[Memory log]]`,
  `[[Concepts MOC]]`, `[[Obsidian Memory]]` and `[[Knowledge Base]]` — which live in
  sibling folders — looked missing. All four exist, `.obsidian` sits at `Claude Mem`, and
  `OBSIDIAN_VAULT` was already set correctly. Root cause: trusted a path written in
  CLAUDE.md instead of reading the configured one. Fix/rule: resolve a vault through
  `load_config().obsidian_vault`, and confirm a root by finding `.obsidian` before
  concluding anything is missing. CLAUDE.md now records the root, not the subfolder.
- **The audit's own link extractor produced both false positives it then found.**
  Scanning the real vault turned up two genuine-looking failures, both wrong:
  `` `[[wikilinks]]` `` inside inline code in a note that *documents* the convention was
  read as a link to a missing note, and `[[Logs/2026-07-02]]` failed to resolve because
  the folder prefix was kept — which also left its target counted as an orphan, so one
  bug produced a contradiction (a note both linked and orphaned). Fix: `_wikilinks`
  strips fenced/inline code first and takes the last path segment.

## Session 2026-09-12 → 16

- **A guard that could not fail, twice.** (1) A browser test deleted `crypto.randomUUID`
  to simulate an insecure context — but it lives on `Crypto.prototype`, so the delete did
  nothing and the test **passed against the unfixed code**. Shadow it on the instance with
  `Object.defineProperty`. (2) A knowledge staleness test passed with the `_save`
  invalidation removed, because the mtime cache key already covered it. Rule: revert the
  fix and watch the test fail before believing it.
- **An eval harness that reported the right answer as a miss.** Ranking cases hardcoded
  document ids; the README had been re-indexed and moved from 47 to 52. Everything scored
  8/15 and the conclusion "kind weighting does nothing" was wrong — the truth was 12/15
  rising to 13/15. Resolve expected documents by source substring, never by id.
- **An error message that lied for half an hour.** The LAN unlock page fell back to
  "Wrong passcode." for *any* failed response, including a 429 and a non-JSON body, so a
  working passcode looked wrong. Never let a fallback assert a cause it does not know.
- **Two servers on one port, twice in one session.** `allow_reuse_address` lets a second
  process bind a port already being served on Windows. They hold separate approval and
  LAN passcode state, so it presented as random flakiness (a phone unlocking, then being
  asked again). `_refuse_if_running()` probes the port at both entry points now.
- **Prefix-anchored import surgery broke two files.** Scripted edits anchored on
  `from laptop_agent.tools.base import ToolResult` and
  `from laptop_agent.planner import HeuristicPlannerProvider`, both of which continued
  with `, reserve_new_path` / `, PlanDecision, Planner`. Anchor on the whole line
  including its newline.
- **Diagnosed from a path I had invented.** Reported four broken wiki-links in the vault
  by pointing `ObsidianVault` at the project *subfolder*; Obsidian resolves links
  vault-wide, and all four targets existed one folder over. `.obsidian` and
  `OBSIDIAN_VAULT` both said the root was `Claude Mem`. Read the configured path, do not
  trust a path written in prose.
- **A load test wrote into the user's real memory.** 20 `loadtest_N` keys appeared in
  "what do you remember about me?" because the concurrency test ran against the live app
  on 8770. Point load tests at an isolated data dir. It also exposed that there was no
  `forget` at all — anything the store was told was permanent.
- **Guards keep being the wrong shape rather than absent.** `_NO_TOOL_CLAIMS` forbade
  claiming a *file* was made, so the model invented an approval flow for a window request
  and reported "[Window arrangement initiated]" having done nothing. The failure class
  recurs in new forms; widen the guard to the class, not the instance.
- **A tie-break that was exactly backwards for the case that mattered.** "shortest title
  wins" was meant to prefer a real Chrome window over a page mentioning Chrome — instead
  it picked **Live Caption**, a Chrome-hosted widget also running as `chrome.exe` with a
  shorter title. Rank title+process matches above either alone.

## 2026-09-28 — a recording request was treated as a made-up media file

`record voice upto 20 seconds` could reach `transcribe record 20s` and report a missing
file. There was no microphone-recording route, and target repair accepted any stem token
shared with the conversation. The verb `record` therefore counted as a named file.
REC-01 adds deterministic recording intent and requires the complete transcription
filename in the conversation (or history), rather than one shared stem token. Regression
cases cover the reported sentence, invented `record.wav`, real filenames and near misses.

The first browser persistence assertion expected a reload to reopen a chat automatically;
the existing app starts a new chat. Correct verification reopens the saved original chat
and asserts its actual audio box and transcript. Cancelling while permission is pending
also checks that a late MediaStream is stopped and no file is created.

REC-01's first Windows CI run exposed a test-only path alias: the temporary directory
used `RUNNER~1`, while safe artifact resolution returned `runneradmin`. Comparing Path
spellings failed although they named the same saved WAV. Assert one backend call and
`samefile` identity, which checks the intended file boundary across Windows short names.
The Linux units and Chromium job passed on that revision; the corrected test is rerun.

## 2026-09-28 — Riva could wait forever before reaching local speech

VOICE-02 fixed ordinary SDK failures, but a server accepting the socket and never
answering produced no exception to catch. Riva's synchronous offline_recognize helper
passes no timeout to gRPC. VOICE-03 obtains its future, waits with a monotonic budget,
and cancels the RPC/ closes the channel on timeout, error, Stop and successful completion.
A timeout is logged before auto mode tries local ASR. A Stop that races a connection
error also propagates cancellation instead of accidentally launching fallback.

Eight isolated future tests cover deadlines, cleanup, success, Stop/races, auto/explicit
mode and configuration. A real nvidia-riva-client/grpc call using synthetic silence and
a dummy key to a silent localhost TCP listener saw a TLS ClientHello, returned a timeout
in 0.680 seconds for a 0.5-second budget (including SDK import), and closed the socket.
This tests a stalled transport, not hosted model quality or hardware microphone capture.

## 2026-09-28 — OAuth popup isolation and redirect tests

A popup's `closed` property can become true when a provider isolates its opener, even
though its sign-in flow continues. Cancelling the server flow on that signal stranded
Google sign-in. The original window now waits on its proof-bound completion, with an
explicit Cancel button and ten-minute expiry. The Chromium fake provider deliberately
sets Cross-Origin-Opener-Policy: same-origin to preserve this regression check.

Playwright route handlers only intercept the first request in a redirect chain. The
fake-Google browser fixture reads the local launch 303 without following it, preserves
its Set-Cookie, and performs a new navigation so the provider can be intercepted fully.
HTTP tests independently assert the production 303; browser tests exercise real cross-site
cookie handling. Plain HTTP tests alone did not expose this lifecycle issue.

An old flow's cancellation must not clear a newer flow's proof cookie in another tab.
Cancel now clears that cookie only after a matching flow/proof was actually cancelled.


## Season peak review correction — 2026-10-02

Wrong 11-month cycle for a 12-month signal -> the search stopped on a rising autocorrelation shoulder -> require both neighbours below the candidate; a boundary-check lag is never itself a candidate.

### GPU-01 review follow-up (2026-10-01)

GPU-01 review caught a cache-consumer regression: one-shot status reported old values as
current or omitted a cold CPU sample. Both callers now refresh synchronously. JavaScript
null arithmetic also converted unknown VRAM into zero; test the rendered n/a state.


## GPU adapter labels — 2026-10-02

Indistinguishable GPU rows -> Overview discarded each adapter name -> share escaped adapter-name labels with the drawer, adding distinct indexed fallbacks and the 3D qualifier.

## Diagnostics reference correction — 2026-10-02

Unclear R2 beside baseline MAE -> two different reference predictors -> both now use the fixed training mean. R2 remains a squared-error comparison, MAE an absolute-error comparison. Near-constant training data is refused at normalized sd <= 1e-12; tails under ten rows warn. See docs/analytics.md for the superseding contract and tests.


## ANALYTICS-04 update — 2026-10-01

ANALYTICS-04 validation: negating a symmetric tail around its unchanged mean did not change its variance, so a target-standardization leakage mutation survived. Varying tail scale as well made the test fail when training preprocessing accidentally includes held-out targets. A passing test must distinguish the intended failure.
