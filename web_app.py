#!/usr/bin/env python3
"""Web UI wrapper for the files and folders organizer CLI tool."""

import io
import json
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Optional

from flask import Flask, request, jsonify, render_template

app = Flask(__name__)

WORKSPACE = Path(os.environ.get("WORKSPACE_DIR", "/data/workspace"))
try:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
except OSError:
    # /data only exists in the container; locally keep the workspace in the home folder.
    WORKSPACE = Path.home() / "FaFO-workspace"
    WORKSPACE.mkdir(parents=True, exist_ok=True)
SCRIPT = Path(__file__).resolve().parent / "files and folders organizer.py"

PROJECTS_DIR = WORKSPACE / "Projects"
META_DIR = WORKSPACE / ".fafo"
PROJECTS_FILE = META_DIR / "projects.json"

# Folder tree every project gets, matching the organizer's destinations.
PROJECT_CATEGORY_DIRS = [
    "Documents",
    "Documents/3D",
    "Pictures/Photos",
    "Pictures/Screenshots",
    "Pictures/Schematics",
    "Pictures/Cartoons",
    "Movies",
    "Applications",
    "Music",
]
PROJECT_TOP_DIRS = ["Documents", "Pictures", "Movies", "Applications", "Music"]

# Starter projects: Ezekiel's Base44 projects, plus suggestions for the panel.
SEED_PROJECTS = [
    ("FaFO", "This app: file & folder organizer"),
    ("apple-say-player-forAI", "Read-aloud player for macOS"),
    ("LSZ-Solid", "3D / OpenSCAD / Google Earth"),
    ("Doctor Gavrielov", "Wix site"),
]
SUGGESTED_PROJECTS = [
    "EGIPH",
    "LandShifterZ",
    "Base44 Website",
    "Geospatial Mapping",
    "Portfolio",
]


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

def _safe_project_name(raw) -> Optional[str]:
    name = str(raw or "").strip().replace("/", "-").replace("\\", "-").strip(". ")
    if not name or name in {".", ".."}:
        return None
    return name[:80]


def _save_registry(projects: list[dict]) -> None:
    META_DIR.mkdir(parents=True, exist_ok=True)
    PROJECTS_FILE.write_text(json.dumps(projects, indent=2))


def _load_registry() -> list[dict]:
    if PROJECTS_FILE.exists():
        try:
            data = json.loads(PROJECTS_FILE.read_text())
        except (OSError, ValueError):
            data = []
        if isinstance(data, list):
            return [p for p in data if isinstance(p, dict) and p.get("name")]
        return []
    projects = [{"name": name, "note": note} for name, note in SEED_PROJECTS]
    _save_registry(projects)
    for project in projects:
        _ensure_project_structure(project["name"])
        _sync_project_links(project["name"])
    return projects


def _registered_name(raw) -> Optional[str]:
    name = _safe_project_name(raw)
    if not name:
        return None
    for project in _load_registry():
        if project["name"] == name:
            return project["name"]
    return None


def _project_path(name: str) -> Path:
    return PROJECTS_DIR / name


def _ensure_project_structure(name: str) -> Path:
    root = _project_path(name)
    for folder in PROJECT_CATEGORY_DIRS:
        (root / folder).mkdir(parents=True, exist_ok=True)
    return root


def _sync_project_links(name: str) -> list[str]:
    """Point each workspace category folder at the matching project folder."""
    root = _project_path(name)
    links = []
    for top in PROJECT_TOP_DIRS:
        source = root / top
        if not source.is_dir():
            continue
        parent = WORKSPACE / top
        parent.mkdir(parents=True, exist_ok=True)
        link = parent / name
        target = os.path.relpath(source, parent)
        if link.is_symlink():
            if os.readlink(link) != target:
                link.unlink()
                os.symlink(target, link)
        elif link.exists():
            # A real file or folder already owns this name; leave it alone.
            continue
        else:
            try:
                os.symlink(target, link)
            except OSError:
                continue
        links.append(f"{top}/{name}")
    return links


def _remove_project_links(name: str) -> None:
    for top in PROJECT_TOP_DIRS:
        link = WORKSPACE / top / name
        if link.is_symlink() and os.readlink(link).startswith(".."):
            link.unlink()


WORKSPACE_SKIP = {".fafo", "Projects"}


def _iter_files(root: Path, skip=()):
    """Files under root; the workspace skips its metadata and project trees."""
    skip = set(skip)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def _default_local_path() -> Path:
    """The folder the UI starts on: the real Downloads folder when the app runs locally."""
    home = Path.home()
    for candidate in (home / "Downloads", home / "Desktop"):
        if candidate.is_dir():
            return candidate
    return WORKSPACE


def _resolve_local(raw) -> tuple[Optional[Path], Optional[str]]:
    """Turn a user-typed folder path into a directory, or an error message."""
    text = str(raw or "").strip()
    if not text:
        return None, "Enter a folder path."
    path = Path(text).expanduser()
    if not path.is_absolute():
        return None, "Enter an absolute folder path, like ~/Downloads."
    try:
        path = path.resolve()
    except OSError:
        return None, f"Cannot open folder: {text}"
    if not path.is_dir():
        return None, f"Folder not found: {text}"
    return path, None


def _project_summary(project: dict) -> dict:
    name = project["name"]
    root = _project_path(name)
    counts = {key: 0 for key, _folder, _label, _icon in CATEGORY_FOLDERS}
    total = other = 0
    files = []
    if root.is_dir():
        for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.is_symlink() or not path.is_file():
                    continue
                total += 1
                rel = path.relative_to(root)
                key = _category_key(rel.parent.as_posix())
                if key:
                    counts[key] += 1
                else:
                    other += 1
                if len(files) < 6:
                    files.append({"name": path.name, "path": str(rel)})
    return {
        "name": name,
        "note": project.get("note", ""),
        "path": f"Projects/{name}",
        "total": total,
        "other": other,
        "files": files,
        "categories": [
            {
                "key": key,
                "label": label,
                "icon": icon,
                "folder": f"{folder}/{name}",
                "count": counts[key],
            }
            for key, folder, label, icon in CATEGORY_FOLDERS
            if counts[key]
        ],
        "links": [f"{top}/{name}" for top in PROJECT_TOP_DIRS if (WORKSPACE / top / name).is_symlink()],
    }


def _projects_payload() -> dict:
    registry = _load_registry()
    projects = []
    for project in registry:
        _ensure_project_structure(project["name"])
        _sync_project_links(project["name"])
        projects.append(_project_summary(project))
    names = {p["name"] for p in registry}
    return {
        "projects": projects,
        "suggested": [name for name in SUGGESTED_PROJECTS if name not in names],
        "root": "Projects",
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ensure_unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, ext, i = dest.stem, dest.suffix, 2
    while (dest.parent / f"{stem} - {i}{ext}").exists():
        i += 1
    return dest.parent / f"{stem} - {i}{ext}"


def _dest_from_relative(rel: str) -> Optional[Path]:
    """Map an uploaded relative path into the workspace, or None if unsafe."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return WORKSPACE.joinpath(*parts)


def _make_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Generate a minimal solid-colour PNG using only the stdlib."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    idat = zlib.compress(row * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/files")
def list_files():
    root = WORKSPACE
    raw = request.args.get("path")
    if raw:
        root, error = _resolve_local(raw)
        if error:
            return jsonify({"error": error}), 400
    files = []
    for p in sorted(_iter_files(root, WORKSPACE_SKIP if root == WORKSPACE else ())):
        rel = p.relative_to(root)
        files.append(
            {
                "name": p.name,
                "path": str(rel),
                "size": p.stat().st_size,
            }
        )
    return jsonify(files)


@app.route("/api/paths")
def paths():
    """Where the organizer can run: the default local folder and the upload workspace."""
    return jsonify(
        {
            "default_path": str(_default_local_path()),
            "workspace": str(WORKSPACE),
            "home": str(Path.home()),
        }
    )


CATEGORY_FOLDERS = [
    ("document", "Documents", "Documents", "📄"),
    ("screenshot", "Pictures/Screenshots", "Screenshots", "🖼️"),
    ("photo", "Pictures/Photos", "Photos", "🌄"),
    ("schematic", "Pictures/Schematics", "Schematics", "📐"),
    ("cartoon", "Pictures/Cartoons", "Cartoons", "🎨"),
    ("3d", "Documents/3D", "3D models", "🧊"),
    ("media", "Movies", "Movies", "🎬"),
    ("application", "Applications", "Applications", "📦"),
]

FOLDER_TO_CATEGORY = {folder: key for key, folder, _label, _icon in CATEGORY_FOLDERS}


def _category_key(parent: str) -> Optional[str]:
    """Map a file's parent folder to the most specific organizer category."""
    if parent in FOLDER_TO_CATEGORY:
        return FOLDER_TO_CATEGORY[parent]
    best = None
    for folder, key in FOLDER_TO_CATEGORY.items():
        if parent.startswith(folder + "/") and (best is None or len(folder) > len(best[0])):
            best = (folder, key)
    return best[1] if best else None


@app.route("/api/categories")
def categories():
    """Group a folder (workspace by default) by the organizer's destination folders."""
    root = WORKSPACE
    raw = request.args.get("path")
    if raw:
        root, error = _resolve_local(raw)
        if error:
            return jsonify({"error": error}), 400
    groups = {
        key: {"key": key, "folder": folder, "label": label, "icon": icon, "count": 0, "files": []}
        for key, folder, label, icon in CATEGORY_FOLDERS
    }
    groups["uncategorized"] = {
        "key": "uncategorized",
        "folder": "",
        "label": "Not categorized",
        "icon": "📎",
        "count": 0,
        "files": [],
    }
    for p in sorted(_iter_files(root, WORKSPACE_SKIP if root == WORKSPACE else ())):
        rel = p.relative_to(root)
        group = groups[_category_key(rel.parent.as_posix()) or "uncategorized"]
        group["count"] += 1
        if len(group["files"]) < 25:
            group["files"].append({"name": p.name, "path": str(rel)})

    # Project files also appear here, through the folder links, so the same file
    # is findable from its project and from its category.
    for project in _load_registry() if root == WORKSPACE else []:
        name = project["name"]
        root = _project_path(name)
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.is_symlink() or not path.is_file():
                    continue
                rel = path.relative_to(root)
                key = _category_key(rel.parent.as_posix())
                if not key:
                    continue
                group = groups[key]
                group["count"] += 1
                if len(group["files"]) < 25:
                    group["files"].append(
                        {
                            "name": path.name,
                            "path": f"{rel.parts[0]}/{name}/" + "/".join(rel.parts[1:]),
                            "project": name,
                        }
                    )
    return jsonify(list(groups.values()))


@app.route("/api/projects", methods=["GET"])
def projects():
    return jsonify(_projects_payload())


@app.route("/api/projects", methods=["POST"])
def add_project():
    data = request.json or {}
    name = _safe_project_name(data.get("name"))
    if not name:
        return jsonify({"error": "Enter a project name."}), 400
    registry = _load_registry()
    if not any(p["name"] == name for p in registry):
        registry.append({"name": name, "note": str(data.get("note") or "").strip()})
        _save_registry(registry)
    _ensure_project_structure(name)
    _sync_project_links(name)
    return jsonify(_projects_payload())


@app.route("/api/projects", methods=["DELETE"])
def delete_project():
    data = request.json or {}
    name = _registered_name(data.get("name"))
    if not name:
        return jsonify({"error": "Unknown project."}), 404
    _save_registry([p for p in _load_registry() if p["name"] != name])
    _remove_project_links(name)
    return jsonify(_projects_payload())


# Files the organizer could not confidently place in a project are left in their
# category folder and listed in .fafo/pending_matches.json so the user can decide.
PENDING_FILE = META_DIR / "pending_matches.json"


def _load_pending() -> list[dict]:
    if not PENDING_FILE.exists():
        return []
    try:
        data = json.loads(PENDING_FILE.read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    items = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        path = Path(str(entry.get("path", "")))
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(WORKSPACE)
        except ValueError:
            continue
        items.append({**entry, "path": str(rel), "name": path.name})
    return items


def _save_pending(items: list[dict]) -> None:
    META_DIR.mkdir(parents=True, exist_ok=True)
    PENDING_FILE.write_text(json.dumps(items, indent=2))


@app.route("/api/pending")
def pending():
    return jsonify(
        {"items": _load_pending(), "projects": [p["name"] for p in _load_registry()]}
    )


@app.route("/api/pending/resolve", methods=["POST"])
def resolve_pending():
    data = request.json or {}
    path = _dest_from_relative(str(data.get("path") or ""))
    if path is None or not path.is_file():
        return jsonify({"error": "That file is no longer in the workspace."}), 404
    project = str(data.get("project") or "").strip()
    if project:
        name = _registered_name(project)
        if not name:
            return jsonify({"error": "Unknown project."}), 400
        _ensure_project_structure(name)
        dest = PROJECTS_DIR / name / path.relative_to(WORKSPACE)
        dest.parent.mkdir(parents=True, exist_ok=True)
        path.rename(_ensure_unique(dest))
        _sync_project_links(name)
    raw = json.loads(PENDING_FILE.read_text()) if PENDING_FILE.exists() else []
    _save_pending([e for e in raw if str(e.get("path")) != str(path)])
    return jsonify(
        {"items": _load_pending(), "projects": [p["name"] for p in _load_registry()]}
    )


@app.route("/api/upload", methods=["POST"])
def upload():
    uploaded = request.files.getlist("files")
    raw_paths = request.form.get("paths")
    rel_paths = json.loads(raw_paths) if raw_paths else []
    prefix = ""
    project = request.form.get("project")
    if project:
        name = _registered_name(project)
        if not name:
            return jsonify({"uploaded": 0, "error": "Unknown project."}), 400
        _ensure_project_structure(name)
        prefix = f"Projects/{name}/"
    count = 0
    for idx, f in enumerate(uploaded):
        if not f.filename:
            continue
        rel = rel_paths[idx] if idx < len(rel_paths) else f.filename
        dest = _dest_from_relative(prefix + rel)
        if dest is None:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        f.save(_ensure_unique(dest))
        count += 1
    return jsonify({"uploaded": count})


# Live progress of the organizer subprocess, polled by the web UI while a run
# is in flight. The CLI prints "PROGRESS phase=… done=… total=…" lines (opt-in
# via FAFO_PROGRESS=1); those are consumed here and kept out of the output.
_RUN_STATE = {"active": False, "paused": False, "phase": "", "done": 0, "total": 0}
_RUN_LOCK = threading.Lock()
_PROGRESS_RE = re.compile(r"^PROGRESS phase=(\w+) done=(\d+) total=(\d+)\s*$")
# Handle of the organizer subprocess currently running, so the UI can pause or
# stop it midway. The CLI runs in its own process group so signals reach any
# child processes (ffmpeg, etc.) it started.
_RUN_PROC: Optional[subprocess.Popen] = None


@app.route("/api/run/progress")
def run_progress():
    with _RUN_LOCK:
        return jsonify(dict(_RUN_STATE))


# Every completed run is appended to a history file so past runs can be read
# back after the output panel has been overwritten.
HISTORY_FILE = WORKSPACE / ".fafo" / "run-history.jsonl"
HISTORY_LIMIT = 100
HISTORY_OUTPUT_CHARS = 20000


def _load_history(limit: int = HISTORY_LIMIT) -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    records = []
    for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records[-limit:]


# Short outcome summary stored with each run, so the History view can show what a
# run did without opening its full output.
_OUTCOME_PREFIXES = {
    "RENAMED: ": "renamed",
    "MOVED: ": "moved",
    "DRY-RUN: ": "planned",
    "NEEDS REVIEW: ": "needs_review",
    "DELETED DUPLICATE: ": "duplicates",
}


def _run_outcome(lines: list[str]) -> dict:
    counts = {key: 0 for key in _OUTCOME_PREFIXES.values()}
    for line in lines:
        for prefix, key in _OUTCOME_PREFIXES.items():
            if line.startswith(prefix):
                counts[key] += 1
                break
    return counts


def _append_history(record: dict) -> None:
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        records = _load_history(HISTORY_LIMIT - 1)
        records.append(record)
        with HISTORY_FILE.open("w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec) + "\n")
    except OSError:
        # History is a convenience; never fail the run over it.
        pass


@app.route("/api/history")
def history():
    records = [
        {key: value for key, value in rec.items() if key != "output"}
        for rec in reversed(_load_history())
    ]
    return jsonify(records)


@app.route("/api/history/<record_id>")
def history_record(record_id):
    for rec in reversed(_load_history()):
        if rec.get("id") == record_id:
            return jsonify(rec)
    return jsonify({"error": "Unknown run"}), 404


def _signal_run(sig) -> tuple[bool, Optional[str]]:
    with _RUN_LOCK:
        proc = _RUN_PROC
    if proc is None or proc.poll() is not None:
        return False, "No run in progress"
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except OSError as exc:
        return False, str(exc)
    return True, None


@app.route("/api/run/pause", methods=["POST"])
def run_pause():
    with _RUN_LOCK:
        paused = not _RUN_STATE["paused"]
    ok, error = _signal_run(signal.SIGSTOP if paused else signal.SIGCONT)
    if not ok:
        return jsonify({"paused": False, "error": error}), 409
    with _RUN_LOCK:
        _RUN_STATE["paused"] = paused
    return jsonify({"paused": paused})


@app.route("/api/run/stop", methods=["POST"])
def run_stop():
    # A stopped process does not act on SIGTERM until it continues.
    _signal_run(signal.SIGCONT)
    ok, error = _signal_run(signal.SIGTERM)
    if not ok:
        return jsonify({"stopped": False, "error": error}), 409
    with _RUN_LOCK:
        _RUN_STATE["paused"] = False
    return jsonify({"stopped": True})


@app.route("/api/run", methods=["POST"])
def run():
    global _RUN_PROC
    opts = request.json or {}
    args = [sys.executable, str(SCRIPT)]

    if opts.get("recursive"):
        args.append("-r")
    if opts.get("dry_run"):
        args.append("--dry-run")
    if opts.get("organize_only"):
        args.append("--organize-only")
    if opts.get("organize"):
        args.append("--organize")
    if opts.get("mnemonically_boosted"):
        args.append("--mnemonically-boosted")
    if opts.get("prune_empty_dirs"):
        args.append("--prune-empty-dirs")
    if opts.get("dedupe"):
        # Dedupe applies unless this is a dry run, which only reports duplicates.
        args.append("--dedupe" if opts.get("dry_run") else "--dedupe-apply")
    if opts.get("trace"):
        args.append("--trace")

    model = opts.get("model", "gpt-4.1-mini")
    args.extend(["--model", model])

    root = WORKSPACE
    project = opts.get("project")
    local = opts.get("path")
    if project:
        name = _registered_name(project)
        if not name:
            return jsonify({"output": f"Unknown project: {project}", "exit_code": 2}), 400
        root = _ensure_project_structure(name)
    elif local:
        root, error = _resolve_local(local)
        if error:
            return jsonify({"output": error, "exit_code": 2}), 400

    env = os.environ.copy()
    # Workspace runs keep destinations inside the workspace; a real local folder
    # uses the machine's own home, so files land in its Documents/Pictures/Movies.
    if root == WORKSPACE or WORKSPACE in root.parents:
        env["HOME"] = str(root)
    env["FAFO_PROGRESS"] = "1"

    lines: list[str] = []

    def read_output(stream):
        for line in stream:
            match = _PROGRESS_RE.match(line)
            if match:
                with _RUN_LOCK:
                    _RUN_STATE.update(
                        phase=match.group(1),
                        done=int(match.group(2)),
                        total=int(match.group(3)),
                    )
                continue
            lines.append(line)

    started_at = time.time()
    exit_code: Optional[int] = None
    with _RUN_LOCK:
        _RUN_STATE.update(active=True, paused=False, phase="starting", done=0, total=0)
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        with _RUN_LOCK:
            _RUN_PROC = proc
        reader = threading.Thread(target=read_output, args=(proc.stdout,), daemon=True)
        reader.start()
        # No fixed time limit: real folders can take many minutes. The run ends
        # when the organizer finishes or the user stops it from the UI.
        proc.wait()
        reader.join(5)
        exit_code = proc.returncode
        return jsonify({"output": "".join(lines), "exit_code": proc.returncode})
    finally:
        with _RUN_LOCK:
            _RUN_PROC = None
            _RUN_STATE.update(active=False, paused=False, phase="", done=0, total=0)
        _append_history(
            {
                "id": uuid.uuid4().hex[:12],
                "started": started_at,
                "seconds": round(time.time() - started_at, 1),
                "root": str(root),
                "flags": [a for a in args[2:] if a.startswith("-") and a != "--model"],
                "model": model,
                "exit_code": exit_code,
                "outcome": _run_outcome(lines),
                "output": "".join(lines)[-HISTORY_OUTPUT_CHARS:],
            }
        )


@app.route("/api/sample", methods=["POST"])
def sample():
    samples = [
        ("IMG_0001.txt", "Photos from our family vacation to Banff National Park last summer. "
                         "Mountains, lakes, and hiking trails. Great trip overall!"),
        ("DSC_0234.txt", "Quarterly business review meeting notes. Discussed Q3 revenue targets, "
                         "marketing strategy, and product roadmap. Action items assigned to team leads."),
        ("a1b2c3d4-e5f6-7890-abcd-ef1234567890.csv",
         "date,amount,description\n2024-01-15,129.99,Internet bill\n2024-02-15,129.99,Internet bill\n"),
        ("PXL_20240315_123456789.png", _make_png(64, 64, (70, 130, 180))),
        ("screenshot 2024-03-20 at 10.30.00.png", _make_png(64, 64, (240, 240, 240))),
    ]
    for name, content in samples:
        dest = _ensure_unique(WORKSPACE / name)
        if isinstance(content, str):
            dest.write_text(content)
        else:
            dest.write_bytes(content)
    return jsonify({"created": len(samples)})


@app.route("/api/clear", methods=["POST"])
def clear():
    count = 0
    for p in WORKSPACE.rglob("*"):
        if p.is_file() and ".fafo" not in p.relative_to(WORKSPACE).parts:
            p.unlink()
            count += 1
    # Remove empty dirs (bottom-up), keeping the projects registry.
    for d in sorted(
        (p for p in WORKSPACE.rglob("*") if p.is_dir() and ".fafo" not in p.relative_to(WORKSPACE).parts),
        key=lambda p: len(p.parts),
        reverse=True,
    ):
        try:
            if not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    # Restore each project's category folders and their links.
    for project in _load_registry():
        _ensure_project_structure(project["name"])
        _sync_project_links(project["name"])
    return jsonify({"cleared": count})


@app.route("/api/key-status")
def key_status():
    return jsonify({"has_key": bool(os.getenv("OPENAI_API_KEY"))})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3000, debug=True)
