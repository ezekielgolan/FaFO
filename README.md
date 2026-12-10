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

### Classify using `projects.json`

Pass `--descriptions` to use a catalog with a list of `{"name": "Project name", "note": "What belongs in this project"}` entries. With the same inputs and model, project filing uses the same planner whether or not `--dry-run` is set. Omit `--dry-run` to enable the confirmation prompt; moves still require existing destination folders named exactly as in the catalog.

```bash
python3 "files and folders organizer.py" --projects --root ~/Desktop/FaFO-test \
  --descriptions ~/Downloads/projects.json --dry-run
```

For a JSON report with reasons and progress, use the same catalog-based planning logic through the read-only reporting command:

```bash
python3 project_sort.py --root ~/Desktop/FaFO-test --descriptions ~/Downloads/projects.json \
  --progress --pdf ~/Desktop/fafo-dry-run.pdf > ~/Desktop/fafo-dry-run.json
```

Omit `--pdf` for JSON only. To make a PDF from an existing assessment without another AI run, use `python3 assessment_pdf.py ~/Desktop/fafo-dry-run.json ~/Desktop/fafo-dry-run.pdf`. Choose a new PDF filename each time; existing files are not overwritten. The PDF groups results by suggested project, with unassigned files last, and includes the source, status, and reason.

Install the Python readers with `python3 -m pip install -r 'files and folders organizer - requirements.txt'`. For audio and video, install FFmpeg; for legacy Word `.doc` files, install Antiword (`brew install ffmpeg antiword` on macOS with Homebrew, or `sudo apt install ffmpeg antiword` on Debian/Ubuntu).

The assessment also samples STL, OBJ and 3MF mesh vertices (as three orthogonal previews), reads G-code as text, samples legacy `.xls` cells and PowerPoint `.pptx` slide text, and renders GIF frames and self-contained SVG drawing primitives. It does not execute machine instructions, macros, scripts, or linked assets. Generic `.zip` archives are still unsupported. Encrypted, corrupt, or oversized files can still be left unassigned, and a readable sample is not a guarantee of a project match.

To register key players, add an optional `key_people` array to a project entry. Each person needs a `name`; `aliases` and `role` are optional:

```json
{
  "name": "Drug Policy and Decolonizing Language",
  "note": "Work on terminology and language in drug policy.",
  "key_people": [
    {"name": "Darryl Bickler", "aliases": ["Darryl"], "role": "Collaborator on drug-policy language"}
  ]
}
```

A name or alias is a clue only when the sample connects the person to project work. An incidental mention in personal paperwork, a generic utility, or a similar-looking image is not enough on its own. Catalog-based filing leaves files unassigned unless the suggestion identifies a concrete project link. Existing project entries work without `key_people`.

With `OPENAI_API_KEY` configured, FaFO sends project names, notes, any configured key people, and bounded samples of **file contents** to OpenAI, using numbers instead of filenames. It reads text, samples multiple PDF pages (including page images when no text is found), reads Word `.docx` paragraphs and Excel `.xlsx` cells, and analyzes common image formats. It samples video frames from the first 30 seconds and sends up to 45 seconds of each supported audio file to OpenAI for transcription. Use only test files you’re comfortable sending to OpenAI.

Results suggest projects only, not subfolders. `--progress` prints live status in Terminal while keeping the JSON report separate. A `null` project means unassigned; `content_source` and `content_status` show what FaFO sampled or why it skipped a file. Each result also has a `reason`: a short AI-generated explanation of a match or an abstention, a fixed message for a skipped file, or `null` when no valid explanation was available. These explanations are not the saved **Why here?** corrections. Unsupported, empty, or unreadable files remain unassigned without a filename guess. Check `notice` for AI availability errors before comparing against your expected destinations. This command does not read filed examples or saved corrections, fetch project URLs, or move files.

## macOS background watcher

Run this from the updated repository on your Mac (not in the hosted preview):

```bash
nohup python3 ./fafo_watch.py > "$HOME/fafo-watch.log" 2>&1 </dev/null &
echo $!
```

It watches `~/Desktop/FaFO` and its subfolders while you’re logged in. If macOS requests Desktop access, allow it for the Terminal app. Add a loose file to get a **Why here?** pop-up. A newly arrived folder gets one prompt after its visible files settle, including files in nested folders. Save records the same reason for each file in that group; **Skip** skips the whole group. Empty folders do not prompt. Files added later to an existing folder prompt separately. Existing files at startup and edits to existing files aren’t prompted. Notes are appended to `~/Desktop/FaFO/.fafo-arrivals.jsonl`; this watcher does not run AI, file anything, or change the organizer’s review history.

Keep the printed process ID and replace `PID` in `kill PID` to stop the watcher. Start only one copy. To see errors, open `~/fafo-watch.log`. This command does not start the watcher automatically after login or reboot.

## Notes

- The organizer script uses the current working directory as the root it processes.
- The organizer script skips its own project directory to avoid renaming or moving itself.
- Local secrets, caches, virtual environments, and generated scratch directories are ignored by git.
