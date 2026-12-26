# `webui_assets/` — the built web pages

**Purpose.** The pages the server sends. They are **generated**: edit `ui/src/` and run
`python ui/build.py`, never these files. A test fails if they are out of date.

**Contents.** `page.html` is the app, and `signin.html` is what a visitor without a session
receives once any account exists.

**Connections.** Built by `ui/build.py`, read by `webui_page.py`, served by `webui.py`.
Packaging copies this folder whole (`--add-data` in `packaging/*.ps1`, `package-data` in
`pyproject.toml`), so an installed app needs no build step.
