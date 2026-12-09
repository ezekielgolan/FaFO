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

## Project-first filing

Upload the contents of a parent folder: loose files to sort, plus one folder per project. Existing files in project folders are examples and stay put. In **Project filing**, choose the workspace (`.`) or an existing relative subfolder and click **Review Files**. Correct the project and folder in the table, then apply. Unassigned files stay untouched; filenames are preserved and conflicting destinations are rejected. Corrections are stored per root in `.fafo-lessons.json`. The web app moves workspace copies, not files on your computer.

AI suggestions send batches of names, text excerpts, folder lists and examples to OpenAI. Turn suggestions off for manual review. Locally, `python3 "files and folders organizer.py" --projects --root ~/Desktop --dry-run` prints the plan; omit `--dry-run` to confirm moves interactively.

### Description-only test

Run against a folder of loose test files using a separate JSON file containing a list of `{"name": "Project name", "note": "What belongs in this project"}` entries:

```bash
python3 project_sort.py --root ~/Desktop/FaFO-test --descriptions ~/Downloads/projects.json \
  --progress > ~/Desktop/fafo-dry-run.json
```

With `OPENAI_API_KEY` configured, this sends project names and notes along with test filenames and available text excerpts to OpenAI. Results suggest projects only, not subfolders. For a 100-file test, put exactly 100 loose test files directly in `FaFO-test`. `--progress` prints each batch’s status in Terminal while keeping the JSON report separate. Images, audio and video are assessed by filename only. A `null` project means unassigned; check `notice` for AI availability errors before scoring against your own expected destinations. This command does not read filed examples or saved corrections, fetch project URLs, or move files.

## macOS background watcher

Run this from the updated repository on your Mac (not in the hosted preview):

```bash
nohup python3 ./fafo_watch.py > "$HOME/fafo-watch.log" 2>&1 </dev/null &
echo $!
```

It watches `~/Desktop/FaFO` and its subfolders while you’re logged in. If macOS requests Desktop access, allow it for the Terminal app. Add a new file to get a **Why here?** pop-up; **Skip** leaves no note. Existing files at startup and edits to existing files aren’t prompted. Notes are appended to `~/Desktop/FaFO/.fafo-arrivals.jsonl`; this watcher does not run AI, file anything, or change the organizer’s review history.

Keep the printed process ID and replace `PID` in `kill PID` to stop the watcher. Start only one copy. To see errors, open `~/fafo-watch.log`. This command does not start the watcher automatically after login or reboot.

## Notes

- The organizer script uses the current working directory as the root it processes.
- The organizer script skips its own project directory to avoid renaming or moving itself.
- Local secrets, caches, virtual environments, and generated scratch directories are ignored by git.
