# `ui/` — the web page's project

## Purpose

The source of the J.A.R.V.I.S web app and its build. The backend is the Python package in
`src/laptop_agent/`; what the two share is written down in `contract/api.json`.

## Usage

Edit `ui/src/`, then rebuild and restart the server:

```powershell
python ui/build.py            # writes src/laptop_agent/webui_assets/
python ui/build.py --check    # changes nothing, exits 1 if the built pages are out of date
```

To see an edit on refresh, without a restart, run these in two terminals:

```powershell
python ui/build.py --watch
$env:PYTHONPATH="src"; $env:LAPTOP_AGENT_UI_DEV="1"; python -m laptop_agent.webui
```

`LAPTOP_AGENT_UI_DEV` works only when the server is on this laptop alone: it is ignored in LAN
mode and when hosted. The page still comes from the app's own server, so its origin, token and
script rules are the real ones.

The page's checks need Node 22.13 or newer, for development only:

```powershell
npm ci --prefix ui --ignore-scripts    # once
npm run check --prefix ui              # ESLint, then the Node tests
```

Commit the built pages with the source. A test fails if they are out of date. If two branches
both changed the page, git marks the built page as a conflict: resolve `ui/src/`, rebuild, and
add the result.

## Contents

| Path | What it is |
|---|---|
| `src/` | The page's HTML, CSS and JavaScript. |
| `tests/` | Tests of the page's own functions in Node, with no browser. |
| `package.json`, `package-lock.json`, `eslint.config.js` | The development tools and the lint rules. The page itself uses no packages. |
| `build.py` | Assembles them into the built pages. Standard-library Python only. |

## Connections

`src/laptop_agent/webui_page.py` reads the built pages and `webui.py` serves them. They are
committed so that the wheel, the Docker image, `JARVIS.exe` and a plain checkout need no build.
