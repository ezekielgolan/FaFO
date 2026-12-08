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

## Notes

- The organizer script uses the current working directory as the root it processes.
- The organizer script skips its own project directory to avoid renaming or moving itself.
- Local secrets, caches, virtual environments, and generated scratch directories are ignored by git.
