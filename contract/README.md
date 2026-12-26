# `contract/` - what the page and the server agree on

**Purpose.** `api.json` lists everything the web page and the Python server share, so either side
can change without silently breaking the other. It was written after agent mode's approval
requests were sent by the server and never shown by the page.

**Usage.** Change a route, a stream event, a header or a page input, and change `api.json` in the
same commit. `tests/test_api_contract.py` reads both sides and fails until all three agree:

```powershell
python -B tests/run_tests.py test_api_contract.py
```

**Contents of `api.json`.**

| Key | Meaning |
|---|---|
| `routes` | Each route the server answers. `who`: `anyone` (answers before the sign-in check and does its own checks, so not always open: Google unlink still wants the signed-in owner), `personal` (every account), `dev` (developer accounts only; the owner's machine without accounts counts as one). `page`: whether the page asks for it. |
| `events` | Each server-sent event type and its fields. |
| `streams` | The events each streaming route can send, and whether the page has it `handled` or `ignored` on purpose. |
| `headers` | The `X-Jarvis-*` headers, and which side sends each. |
| `page_inputs` | The `{{NAME}}` placeholders the server fills in when it serves the page. |

**Not covered yet.** The JSON bodies of ordinary requests and replies, the fields inside an
event's `step`, `request` or `data`, and the `?app=1` flag the desktop window adds.

**Connections.** Server: `src/laptop_agent/webui.py`. Page: `src/laptop_agent/webui_assets/`.
