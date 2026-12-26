# `ui/tests/` - the page's functions, tested in Node

**Purpose.** Quick tests of what needs no page: Markdown, maths, link safety, speech cleaning,
the tier guess and saved charts. Clicks, streams and layout stay in `tests/test_browser_*.py`,
which use the real server.

**Usage.** `npm test --prefix ui`

**Contents.** `load.js` takes the function declarations out of `ui/src/app.js` and evaluates
them without running the page; name any constant a function needs. `page.test.js` holds the tests.

**Connections.** The speech cases are `tests/data/speech_cases.json`, shared with the server's
`tests/test_voice.py`.
