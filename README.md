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

Results suggest projects only, not subfolders. `--progress` prints live status in Terminal while keeping the JSON report separate. A `null` project means unassigned; `content_source` and `content_status` show what FaFO sampled or why it skipped a file. Each result also has a `reason`: a short AI-generated explanation of a match or an abstention, a fixed message for a skipped file, or `null` when no valid explanation was available. These explanations are not the saved **Why here?** corrections. Unsupported, empty, or unreadable files remain unassigned without a filename guess. Check `notice` for AI availability errors before comparing against your expected destinations. This command does not read filed examples or saved corrections, follow arbitrary catalog URLs, or move files.

### Office Art: compare against the published EGIPH gallery

Edit the existing entry in the external JSON file passed to `--catalog` (worker) or `--descriptions` (CLI). FaFO has no built-in project description catalog. EGIPH commissioned Anna Angelis, not the client.

```json
{
  "name": "Anna Angelis - Office Art",
  "note": "The works and their derivative works can be found in the carousel at https://egiph.com/about/gallery",
  "urls": ["https://egiph.com/about/gallery"]
}
```

The exact URL in the `urls` array opts this entry into AI vision. A link in the note alone does not. No signature, sticker, font model, `office_art_references` or `office_art_vision_enabled` setting is used in gallery mode. Keep private reference crops outside the assessed folder.

Each assessment with supported standalone images discovers the current **ANNA ANGELIS - ORIGINAL AND DERIVATIVE WORKS** carousel. Only the public website assets are requested from EGIPH. The existing OpenAI classifier receives one sampled candidate image per request (first frame for animations) alongside labelled public reference images. PDF page images and video frames remain withheld. Only a specific work or recognizable derivative qualifies; the report cites the slide and shared visual details. Gallery suggestions are review-only, including in the project CLI. If discovery fails, other projects remain eligible but Office Art cannot be suggested. Catalogs without this selection keep the previous local-only Office Art protections.

### Legacy only: compare accepted Office Art references on your Mac

Use clear PNG or JPEG crops of Anna Angelis’s **handwritten signature** from **other**, independently verified EGIPH-accepted pieces; avoid borders and unrelated artwork. Include a few clear examples of genuine variations if available. Put the crops next to `projects.json` in a subfolder such as `office-art-references/`, **outside** the folder being assessed.

The printed label is not compared with a photograph of another label. Apple Vision only locates and reads the exact words **“Anna Angelis”**; a separate offline glyph model decides whether the lettering was set in Brother Sofia. A sticker photo, a previous photo mask, a downloaded look-alike font or Google Sofia never stands in for that model.

In the existing **Anna Angelis - Office Art** entry, keep the `name` and `note` and add this field (use your actual filenames; the signature list takes one to five crops):

```json
"office_art_references": {
  "signature": ["office-art-references/signature-01.png"]
}
```

An existing `sticker` list may stay in the catalog, but it is legacy: its files are still checked for safe paths and never read for an acceptance decision.

Install the optional local readers in the same Python environment used to launch the Mac worker:

```bash
# macOS 13+ with Apple's Command Line Tools (xcode-select --install if needed)
swift --version
python3 -m pip install opencv-python-headless Pillow
```

The direct font check runs Apple Vision again on the same rectified line it will score, and rejects anything other than a confident, exact `Anna Angelis` reading. If you use a prebuilt `OFFICE_ART_VISION_OCR` helper, rebuild it from the updated `vision_ocr_words.swift`; older binaries do not report full lines and fail closed.

**Set up the Brother Sofia glyph model (local only).** The typeface check reads a model directory named by `OFFICE_ART_FONT_MODEL`. Keep it outside the repository and outside any synced folder. It contains `model.json` plus one clear ink-on-background PNG per required glyph, for example:

```
model.json
brother-sofia/A.png  n.png  a.png  g.png  e.png  l.png  i.png  s.png
competing-sans/A.png n.png  a.png  g.png  e.png  l.png  i.png  s.png
```

```json
{
  "target": {
    "name": "Brother Sofia",
    "source": "brother-p-touch-design-and-print-2",
    "verified": true,
    "glyphs": {"A": "brother-sofia/A.png", "n": "brother-sofia/n.png",
               "a": "brother-sofia/a.png", "g": "brother-sofia/g.png",
               "e": "brother-sofia/e.png", "l": "brother-sofia/l.png",
               "i": "brother-sofia/i.png", "s": "brother-sofia/s.png"}
  },
  "competitors": [
    {"name": "A visually similar sans",
     "glyphs": {"A": "competing-sans/A.png", "n": "competing-sans/n.png",
                "a": "competing-sans/a.png", "g": "competing-sans/g.png",
                "e": "competing-sans/e.png", "l": "competing-sans/l.png",
                "i": "competing-sans/i.png", "s": "competing-sans/s.png"}}
  ],
  "min_target_score": 0.60,
  "margin": 0.06
}
```

- Target glyphs must be verified digital renders: a legitimately licensed Brother Sofia font installed on your Mac, or exports from the Brother P-touch Design&Print 2 Sofia renderer. Set `"source"` to `licensed-brother-sofia-font` or `brother-p-touch-design-and-print-2` and `"verified": true` only when that provenance is true. Never bundle a font file in this repository, download a font, or use sticker photographs, previous photo masks, a look-alike font or Google Sofia as the positive class.
- Add at least one competing font, especially visually similar ones. Competing glyphs are ordinary renders of those fonts.
- Glyphs are compared after individual normalization, so the prototype scale need not match the photo. `margin` and `min_target_score` are optional; raise the margin for a stricter verdict.
- Missing folder, manifest, provenance attestation, required glyph or competitor: the sticker check reports **“Brother Sofia model not configured”** and fails closed.

**Independent offline check.** After installing the tools, disconnect from the network if desired. From the updated worker checkout run (replace the example paths):

```bash
export OFFICE_ART_FONT_MODEL="$HOME/fafo-font-model"
python3 fafo_local_worker.py test-office-art \
  --catalog "$HOME/Downloads/projects.json" \
  --positive "$HOME/Pictures/held-out/two-marks.jpg" \
  --signature-only "$HOME/Pictures/held-out/signature-only.jpg" \
  --negative "$HOME/Pictures/held-out/unrelated.jpg" \
  --independent-references
```

Use different accepted pieces for the signature crops. Do not use the test photos, crops of them (including rotated, resized or recompressed copies), or tune `margin`/`min_target_score` on these held-out cases. The flag attests to that provenance: the command rejects duplicate case files and exact pixel crops, but cannot establish provenance from pixels. It reads the photos and prints local JSON; it does not start polling, upload a report, change the catalog, or move files. Exit **0** requires both marks in separate regions on the positive (including the Brother Sofia font verdict), a passing handwriting check but no passing sticker on the signature-only photo, and neither mark passing on the negative. Exit **1** means an expectation was missed; **2** means invalid inputs or setup. A failed positive is useful diagnostic evidence: if a genuine Sofia label is rejected, add verified glyph renders at other print sizes or rotations and more competing fonts, rather than loosening the margin.

**Blind tests on Carpy.** Copy the model and three held-out photos to the Mac, disconnect from the network, and run the command above once. Inspect the JSON before looking at the photos' labels; do not rerun with different thresholds until the verdicts match. A typeface verdict must come from the model, not from OCR confidence or from having read the words correctly.

**Inspect localization before interpreting stroke scores.** For numbered overlays add `--inspect-dir "$HOME/fafo-mark-inspection"` (a **new** folder, outside your scan root and any synced folder). Orange boxes are automatic candidates, not confirmed signatures; magenta marks the closest scored region and green marks a passing stroke region. Compare the boxes to the actual signature on both genuine photos. If the region is wrong, its score is not evidence about the real signature. To isolate the stroke check, add `--signature-crop positive "/local/crops/positive-signature.png"` and/or `--signature-crop signature-only "/local/crops/control-signature.png"`. Supply tight crops from those test photos, **not** reference images. `supplied_crop_only` never changes the full-photo result, the exit code, or any filing decision.

**Reading the results.** Each case reports six `stages`: OCR, font, lettering, signature localization, stroke match and region separation. Look under `checks` for scores and candidate regions. `font` is the independent typeface verdict (`brother_sofia`, `other_font`, `unknown` or `not_configured`); `lettering` mirrors it, so OCR text and confidence never count as typeface evidence. Candidate localization does not establish identity. Apple Vision must locate the exact ordered name, and the rectified glyph shapes must separately match the configured model with a clear margin over every competing font. The handwriting check compares strokes, not the surrounding artwork, and handles both light and dark ink. Scores are visual similarities, not probabilities or authentication. Strong perspective, tiny marks, crowded backgrounds, or unfamiliar handwriting can produce an abstention. The bounding regions are in the orientation-corrected, reduced image, not original-camera coordinates.

**Enable only after the three real photos pass and you have inspected the regions.** The offline command does not change any settings. To opt in, add `"office_art_vision_enabled": true` alongside `office_art_references` in your local Office Art catalog entry, then restart the worker or run the read-only planner. Without this opt-in, configured photos remain unassigned and are not sent for cloud classification. In Office Art mode standalone photos are checked only on the Mac, not submitted to the workspace or OpenAI. Use the worker directly, not the web upload control. Without reference crops the planner leaves photos unassigned rather than trying a cloud fallback. Other projects can still use their usual non-artwork samples; image-only PDF pages and video frame samples are withheld in Office Art mode. A raster image is suggested for Office Art only if both marks match in separate regions of that image; unsupported formats, a missing font model, or unclear or nonmatching marks leave it unassigned. The font verdict is a glyph-shape comparison against the model you configured, not authentication or a licensing proof. Review the suggestions before moving anything.

## Run approved assessments on your Mac from the workspace

The Mac worker is opt-in. Its fixed tasks are `assessment` (read-only classification) and `assessment-pdf` (render and upload a saved report). The workspace cannot supply commands or file paths. Your Mac chooses the input folder, catalog, and report directory and runs its own checkout. With only `assessment` approved, the full report and logs stay on the Mac. Assessment sends bounded file samples and catalog context to OpenAI using your Mac's `OPENAI_API_KEY`; PDF rendering does not contact OpenAI.

1. On your Mac, generate a worker token with `openssl rand -hex 32`. Keep it private and set the same value in the workspace's Secrets dashboard as `FAFO_MAC_WORKER_TOKEN`. Do not paste it in chat or put it in a URL. Rotate it in the dashboard to revoke access. Without a valid token, the worker endpoints deny all requests.
2. From a trusted, up-to-date local checkout with assessment dependencies installed, start the worker once per session. Use the HTTPS origin that serves the workspace app, not the editor URL. The worker prompts for the token without echoing it and polls every 15 seconds while running. Allow Desktop access if macOS asks. Stop it with `Ctrl+C`.

   ```bash
   python3 fafo_local_worker.py --workspace 'https://YOUR-WORKSPACE-ORIGIN' \
     --approve assessment --root "$HOME/Desktop/FaFO-test" \
     --catalog "$HOME/Downloads/projects.json" --reports "$HOME/fafo-reports"
   ```

3. From a shell in the running workspace web container, queue or monitor work:

   ```bash
   python local_jobs.py enqueue assessment
   python local_jobs.py status
   ```

To opt in, add `--share-summary` when starting the updated Mac worker. For future successful runs, the workspace receives counts grouped by allowlisted file type (unrecognized extensions are grouped as `other`) and suggested catalog project name (`null` means unassigned). This shares the catalog labels in use, but never filenames, paths, reasons, samples, catalog descriptions, or logs. Existing reports are not sent retroactively. Read a shared summary from the workspace container with `python local_jobs.py summary <job-id>`; there is no web route to retrieve summaries.

To enable full PDF downloads, update and restart the Mac worker with `--approve assessment-pdf` added to its existing command. This separately authorizes uploading the **full PDF**, including filenames and reasons; aggregate-only sharing does not enable it. From the workspace web container:

```bash
python local_jobs.py enqueue assessment-pdf <completed-assessment-id>
python local_jobs.py status
python local_jobs.py download-link <completed-pdf-job-id>
```

Prefix the returned path with the same HTTPS workspace origin used by the worker. The PDF is stored outside the upload workspace for up to one hour while it awaits link issuance. The link works for up to 15 minutes and is consumed when you click **Download PDF**. Treat the link as a secret: whoever has it can be the one to redeem it. The workspace drops its PDF copy on redemption or on cleanup after expiry; request a new PDF if needed. Rendering uses the saved assessment without rerunning classification or uploading its JSON or logs.

For automatic links, restart the updated Mac worker with both `--approve assessment` and `--approve assessment-pdf`, plus `--auto-pdf-link`. Each successful assessment queues its PDF automatically, and the worker prints the single-use link in the Mac Terminal after upload. Open it within 15 minutes. This opts in to uploading full reports, including filenames and reasons, for future assessments. For an existing report, queue just its PDF as shown above; a worker in automatic mode will print that link too, without rescanning.

Repeat queue requests reuse the pending job. A job expires after one day if unclaimed, or after one hour if claimed but not completed. Interrupted jobs are not retried automatically. The queue lives outside the upload workspace and survives app reloads, but is reset when the web container is replaced. Find the local report at `~/fafo-reports/<job-id>/assessment.json`. Share it only if you want the workspace to see file names and classifications.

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
