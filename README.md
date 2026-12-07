# New project

This repository is currently a small workspace rather than a single tightly scoped app.

## Contents

- `files and folders organizer.py`: Python CLI for renaming and organizing files with OpenAI-assisted classification.
- `doctor-gavrielov/`: Wix/Velo project synced from a Wix site.
- Geospatial and 3D assets: helper scripts, KML/KMZ outputs, CSV tables, and `.dae` model files used for mapping and visualization work.

## Files and folders organizer

Setup:

```bash
./"files and folders organizer - setup.sh"
```

Run from the directory you want to process:

```bash
cd ~/Pictures
python3 "/absolute/path/to/files and folders organizer.py" -r --organize --mnemonically-boosted
```

If you only want moving and not AI renaming:

```bash
python3 "/absolute/path/to/files and folders organizer.py" -r --organize-only
```

## Web UI

`web_app.py` is a small Flask wrapper around the organizer: upload files, load samples, set the CLI options, and watch the output in the browser.

```bash
pip install -r web_requirements.txt
python3 web_app.py   # http://localhost:3000
```

Files are handled in the workspace directory (`WORKSPACE_DIR`, default `/data/workspace` inside
the container; when that path isn't writable the app uses `~/FaFO-workspace`).

### Double-click launcher (macOS)

`FaFO.app` is a small macOS app bundle with the FaFO icon: double-click it from Finder, or drag it
to the Dock and click it there. It starts `FaFO Web.command` in a Terminal window and exits at once
(that hand-off is what keeps macOS from showing "the application is not responding"). It looks for
the repo where the bundle lives, then `~/FaFO`. Ctrl-C in the Terminal window stops the server.

`FaFO Web.command` is that Terminal launcher; you can also run it directly:

```bash
ln -sf "$PWD/FaFO Web.command" ~/fafo.command
```

The first launch creates `.venv` and installs the requirements; later launches start right away.

### Projects

The Projects panel lists projects (seeded with Ezekiel's Base44 projects). Each project
gets its own category tree under `Projects/<name>/` (`Documents`, `Pictures/Photos`,
`Movies`, …). The workspace-level `Documents/`, `Pictures/`, `Movies/`, `Applications/`
and `Music/` folders hold one symlink per project pointing at the matching project
folder, so the same file can be opened from its project or from its category.

Uploads can target a project with the "Add files to" selector, and each project tile can
categorize its own files.

## Notes

- The organizer script uses the current working directory as the root it processes.
- The organizer script skips its own project directory to avoid renaming or moving itself.
- Local secrets, caches, virtual environments, and generated scratch directories are ignored by git.
