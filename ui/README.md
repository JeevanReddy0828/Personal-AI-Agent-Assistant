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

Commit the built pages with the source. A test fails if they are out of date. If two branches
both changed the page, git marks the built page as a conflict: resolve `ui/src/`, rebuild, and
add the result.

## Contents

| Path | What it is |
|---|---|
| `src/` | The page's HTML, CSS and JavaScript. |
| `build.py` | Assembles them into the built pages. Standard-library Python only. |

## Connections

`src/laptop_agent/webui_page.py` reads the built pages and `webui.py` serves them. They are
committed so that the wheel, the Docker image, `JARVIS.exe` and a plain checkout need no build.
