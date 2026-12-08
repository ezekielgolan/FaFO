# Base44 Dev Environment

## What this is

A Python CLI tool ("files and folders organizer") that renames and organizes files using OpenAI classification. The repo also contains geospatial helper scripts and a Wix/Velo project (`doctor-gavrielov/`, gitignored).

## Web UI

`web_app.py` is a Flask wrapper around the CLI tool, served on port 3000. It provides:
- File upload to a Docker-volume workspace (`/data/workspace`)
- Sample file generation for quick demos
- Options panel matching the CLI flags (dry-run, recursive, organize-only, etc.)
- Terminal-style output display

The Flask app runs with `debug=True` for live reload of Python changes. Template/static file changes are picked up automatically.

The compose service has a healthcheck against `/api/files`; `docker compose ps` should show `(healthy)`.

## Uploads

`/api/upload` accepts a `paths` JSON field alongside `files`: paths are already relative to the
chosen folder (the browser strips the folder's own name) and are written into the workspace with
subfolders preserved; entries with `..` are rejected. Plain uploads without `paths` fall back to the
uploaded filename. Folders can be picked (folder input, `webkitRelativePath`) or dropped directly
(`webkitGetAsEntry` walk), so no OS "Open" button is involved for the drop path.

## How the organizer is invoked

The web UI runs `"files and folders organizer.py"` as a **subprocess** with:
- `cwd` = the workspace directory (so `Path.cwd()` in the script resolves there)
- `HOME` = the folder being organized (workspace, project, or a folder picked via the local path option), so `--organize` moves files into that same folder's `Documents`/`Pictures`/`Movies`, never the container's real home or the workspace

## Dependencies

- Python 3.12 (`python:3.12-slim`)
- `flask`, `openai`, `pymupdf` from `web_requirements.txt`
- `ffmpeg` (needed for video frame extraction)

Both are installed at image build time by `Dockerfile.base44`; the repo is bind-mounted, so no
source is baked into the image. After changing `web_requirements.txt` rebuild:
`docker compose -f docker-compose.base44.yml up -d --build`.

## Why the CLI alone would not start

`files and folders organizer.py` is a CLI: with no server, nothing listens on port 3000, and on a
bare host it exits immediately with `ModuleNotFoundError: No module named 'openai'` because
dependencies are not installed. `web_app.py` + `docker-compose.base44.yml` are what make the
project startable/previewable here.

## PyMuPDF import

The script imports `pymupdf as fitz`. Importing `fitz` directly raises a `FutureWarning` on every
run with PyMuPDF >= 1.26, which leaked into the web UI's output panel.

## Secrets

- `OPENAI_API_KEY` — required for AI renaming; not needed for `--organize-only` mode. Delivered via `/run/base44/app.env`.

## Projects index

`web_app.py` keeps a project registry in `<workspace>/.fafo/projects.json` (seeded with
Ezekiel's Base44 projects). Each project has its own category tree under
`Projects/<name>/`; `Documents/<name>`, `Pictures/<name>`, `Movies/<name>`,
`Applications/<name>` and `Music/<name>` are symlinks into it, so a file is reachable
both ways.

- Categorizing a project runs the organizer with `cwd` and `HOME` set to
  `Projects/<name>`, so its `Path.home()` destinations stay inside that project.
- Workspace-wide scans skip `Projects/` and `.fafo/` (see `iter_supported_paths` and
  `prune_empty_directories`), so a global run never reorganizes the project trees.
- `Clear Workspace` keeps the registry and re-creates each project's folders and links.

## Verifying it works

```bash
curl -sf http://localhost:3000/  # should return the HTML page
curl -sf http://localhost:3000/api/files  # should return JSON file list
```

In the preview: load sample files, check "Dry Run", click "Run Organizer" — you'll see proposed renames in the terminal output.
