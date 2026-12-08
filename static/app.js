// --- DOM refs ---
const $ = (id) => document.getElementById(id);
const dropZone = $("dropZone");
const fileInput = $("fileInput");
const fileList = $("fileList");
const fileCount = $("fileCount");
const terminal = $("terminal");
const runBtn = $("runBtn");
const runBtnTop = $("runBtnTop");
const runBtns = [runBtnTop, runBtn];
const keyBadge = $("keyBadge");
const categoryGrid = $("categoryGrid");
const categorySummary = $("categorySummary");
const categorizeBtn = $("categorizeBtn");
const previewCategorizeBtn = $("previewCategorizeBtn");
const projectGrid = $("projectGrid");
const projectSummary = $("projectSummary");
const projectName = $("projectName");
const suggestRow = $("suggestRow");
const uploadTarget = $("uploadTarget");
const localPath = $("localPath");
const useWorkspaceBtn = $("useWorkspaceBtn");
const fileRoot = $("fileRoot");

// --- Helpers ---
function fmtSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / 1048576).toFixed(1) + " MB";
}

function fileIcon(name) {
  const ext = name.split(".").pop().toLowerCase();
  const map = {
    png: "🖼️", jpg: "🖼️", jpeg: "🖼️", gif: "🖼️", webp: "🖼️", avif: "🖼️", svg: "🖼️",
    pdf: "📄", txt: "📄", csv: "📄", docx: "📄", xlsx: "📄", rtf: "📄", pptx: "📄", html: "📄", eml: "📄",
    mp4: "🎬", mov: "🎬", mp3: "🎵", wav: "🎵", m4a: "🎵",
    stl: "🧊", scad: "🧊", gcode: "🧊",
    app: "📦", dmg: "📦", zip: "📦", exe: "📦", iso: "📦",
  };
  return map[ext] || "📎";
}

function esc(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// --- API ---
async function api(path, method = "GET", body = null) {
  const opts = { method };
  if (body) {
    if (body instanceof FormData) {
      opts.body = body;
    } else {
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(body);
    }
  }
  const res = await fetch(path, opts);
  return res.json();
}

// --- Folder target ---
function pathQuery() {
  const value = localPath.value.trim();
  return value ? "?path=" + encodeURIComponent(value) : "";
}

function showPathError(container, error) {
  container.innerHTML = `<div class="empty-state">${esc(error || "Could not read that folder.")}</div>`;
}

// --- File list ---
async function refreshFiles() {
  const files = await api("/api/files" + pathQuery());
  fileRoot.textContent = localPath.value.trim();
  if (!Array.isArray(files)) {
    fileCount.textContent = "";
    showPathError(fileList, files.error);
    return;
  }
  fileCount.textContent = `(${files.length})`;
  if (files.length === 0) {
    fileList.innerHTML = '<div class="empty-state">No files in this folder. Upload some or load samples.</div>';
    return;
  }
  fileList.innerHTML = files
    .map(
      (f) => `
      <div class="file-item">
        <span class="file-icon">${fileIcon(f.name)}</span>
        <span class="file-name" title="${f.path}">${f.path}</span>
        <span class="file-size">${fmtSize(f.size)}</span>
      </div>`
    )
    .join("");
}

// --- Categories ---
async function refreshCategories() {
  const groups = await api("/api/categories" + pathQuery());
  if (!Array.isArray(groups)) {
    categorySummary.textContent = "";
    showPathError(categoryGrid, groups.error);
    return;
  }
  const total = groups.reduce((sum, g) => sum + g.count, 0);
  const shown = groups.filter((g) => g.count > 0).sort((a, b) => b.count - a.count);
  categorySummary.textContent = total ? `${total} file${total === 1 ? "" : "s"}` : "";
  if (!shown.length) {
    categoryGrid.innerHTML = '<div class="empty-state">No files yet. Upload some or load samples.</div>';
    return;
  }
  categoryGrid.innerHTML = shown
    .map((g) => {
      const files = g.files
        .slice(0, 3)
        .map(
          (f) =>
            `<li>${esc(f.name)}${f.project ? ` <span class="file-project">${esc(f.project)}</span>` : ""}</li>`
        )
        .join("");
      const more = g.count > 3 ? `<li class="category-more">+${g.count - 3} more</li>` : "";
      return `
        <div class="category-tile">
          <div class="category-head">
            <span class="category-icon">${g.icon}</span>
            <span class="category-label">${esc(g.label)}</span>
            <span class="category-count">${g.count}</span>
          </div>
          <div class="category-folder">${esc(g.folder || "workspace root")}/</div>
          <ul class="category-files">${files}${more}</ul>
        </div>`;
    })
    .join("");
}

// --- Projects ---
let projectList = [];

function projectTile(p) {
  const cats = p.categories.length
    ? p.categories
        .map((c) => `<span class="cat-chip">${c.icon} ${esc(c.label)} <b>${c.count}</b></span>`)
        .join("")
    : '<span class="cat-chip muted">No files yet</span>';
  const links = p.links.length
    ? `<div class="project-links">Also found at ${p.links.map((l) => `<code>${esc(l)}</code>`).join(" · ")}</div>`
    : "";
  return `
    <div class="project-tile">
      <div class="project-head">
        <span class="project-icon">📦</span>
        <span class="project-name" title="${esc(p.path)}">${esc(p.name)}</span>
        <span class="project-count">${p.total}</span>
        <button class="project-remove" data-remove="${esc(p.name)}" title="Remove project (files stay on disk)">×</button>
      </div>
      ${p.note ? `<div class="project-note">${esc(p.note)}</div>` : ""}
      <div class="project-cats">${cats}</div>
      ${links}
      <div class="project-actions">
        <button class="btn btn-small btn-primary" data-categorize="${esc(p.name)}">Categorize</button>
        <button class="btn btn-small btn-secondary" data-upload="${esc(p.name)}">Add files</button>
      </div>
    </div>`;
}

function syncUploadTarget() {
  const current = uploadTarget.value;
  uploadTarget.innerHTML =
    '<option value="">Workspace root</option>' +
    projectList.map((p) => `<option value="${esc(p.name)}">📦 ${esc(p.name)}</option>`).join("");
  if (projectList.some((p) => p.name === current)) uploadTarget.value = current;
}

function renderSuggestions(suggested) {
  suggestRow.innerHTML = suggested.length
    ? '<span class="suggest-label">Suggestions:</span>' +
      suggested
        .map((n) => `<button class="suggest-chip" data-suggest="${esc(n)}">+ ${esc(n)}</button>`)
        .join("")
    : "";
}

async function refreshProjects() {
  const data = await api("/api/projects");
  projectList = data.projects || [];
  const totalFiles = projectList.reduce((sum, p) => sum + p.total, 0);
  projectSummary.textContent = projectList.length
    ? `${projectList.length} project${projectList.length === 1 ? "" : "s"} · ${totalFiles} file${totalFiles === 1 ? "" : "s"}`
    : "";
  projectGrid.innerHTML = projectList.length
    ? projectList.map(projectTile).join("")
    : '<div class="empty-state">No projects yet.</div>';
  syncUploadTarget();
  renderSuggestions(data.suggested || []);
}

async function addProject(name) {
  const trimmed = (name || "").trim();
  if (!trimmed) return;
  await api("/api/projects", "POST", { name: trimmed });
  projectName.value = "";
  refreshProjects();
}

$("addProjectBtn").addEventListener("click", () => addProject(projectName.value));
projectName.addEventListener("keydown", (e) => {
  if (e.key === "Enter") addProject(projectName.value);
});

suggestRow.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-suggest]");
  if (chip) addProject(chip.dataset.suggest);
});

projectGrid.addEventListener("click", async (e) => {
  const categorize = e.target.closest("[data-categorize]");
  if (categorize) {
    return runOrganizer({ project: categorize.dataset.categorize, organize: true, dry_run: false });
  }
  const add = e.target.closest("[data-upload]");
  if (add) {
    uploadTarget.value = add.dataset.upload;
    fileInput.click();
    return;
  }
  const remove = e.target.closest("[data-remove]");
  if (remove) {
    if (!confirm(`Remove project "${remove.dataset.remove}"? Files stay on disk.`)) return;
    await api("/api/projects", "DELETE", { name: remove.dataset.remove });
    refreshProjects();
  }
});

// --- Needs review ---
// Files whose project match was not clear enough are listed here for a decision.
const reviewCard = $("reviewCard");
const reviewList = $("reviewList");
const reviewCount = $("reviewCount");

function reviewRow(item, projects) {
  const options = projects
    .map((name) => `<option value="${esc(name)}"${name === item.project ? " selected" : ""}>📦 ${esc(name)}</option>`)
    .join("");
  return `<div class="review-item">
    <div class="review-file" title="${esc(item.path)}">${esc(item.name)}</div>
    <div class="review-meta">${item.project ? `Looks like <b>${esc(item.project)}</b>` : "No clear project"}</div>
    <div class="review-actions">
      <select aria-label="Project for ${esc(item.name)}">
        <option value="">Keep in category folder</option>
        ${options}
      </select>
      <button class="btn btn-small btn-primary" data-review-apply="${esc(item.path)}">Apply</button>
    </div>
  </div>`;
}

async function refreshPending() {
  try {
    const data = await api("/api/pending");
    const items = data.items || [];
    reviewCard.hidden = !items.length;
    reviewCount.textContent = items.length ? `(${items.length})` : "";
    reviewList.innerHTML = items.length
      ? items.map((item) => reviewRow(item, data.projects || [])).join("")
      : "";
  } catch (err) {
    reviewCard.hidden = true;
  }
}

reviewList.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-review-apply]");
  if (!btn) return;
  const select = btn.closest(".review-item").querySelector("select");
  btn.disabled = true;
  try {
    await api("/api/pending/resolve", "POST", {
      path: btn.dataset.reviewApply,
      project: select ? select.value : "",
    });
  } finally {
    refreshPending();
    refreshFiles();
    refreshProjects();
    refreshCategories();
  }
});

// --- Upload ---
// Uploads [{ file, path }] pairs, where path is relative to the chosen folder.
async function uploadEntries(entries) {
  if (!entries.length) return;
  const fd = new FormData();
  for (const e of entries) fd.append("files", e.file);
  fd.append("paths", JSON.stringify(entries.map((e) => e.path)));
  fd.append("project", uploadTarget.value);
  await api("/api/upload", "POST", fd);
  refreshFiles();
  refreshCategories();
  refreshProjects();
}

function uploadFiles(files) {
  uploadEntries([...files].map((f) => ({ file: f, path: f.name })));
}

// A picked folder's own name is dropped so its contents become the workspace.
function stripRoot(rel) {
  const parts = rel.split("/").filter(Boolean);
  return parts.length > 1 ? parts.slice(1).join("/") : parts[0] || rel;
}

function readEntries(reader) {
  return new Promise((resolve, reject) => {
    const all = [];
    const next = () =>
      reader.readEntries((batch) => {
        if (!batch.length) return resolve(all);
        all.push(...batch);
        next();
      }, reject);
    next();
  });
}

async function walkDir(dirEntry, prefix, out) {
  for (const child of await readEntries(dirEntry.createReader())) {
    if (child.isFile) {
      const file = await new Promise((res, rej) => child.file(res, rej));
      out.push({ file, path: prefix + file.name });
    } else {
      await walkDir(child, prefix + child.name + "/", out);
    }
  }
}

async function readHandle(handle, prefix, out) {
  for await (const [name, child] of handle.entries()) {
    if (child.kind === "file") {
      out.push({ file: await child.getFile(), path: prefix + name });
    } else {
      await readHandle(child, prefix + name + "/", out);
    }
  }
}

// Folder entries from a drop, or null when only loose files were dropped.
async function droppedFolder(dt) {
  const out = [];
  let sawFolder = false;
  for (const item of dt.items || []) {
    const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
    if (entry && entry.isDirectory) {
      sawFolder = true;
      await walkDir(entry, "", out);
    }
  }
  return sawFolder ? out : null;
}

const folderInput = $("folderInput");

dropZone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => uploadFiles(e.target.files));
$("browseFiles").addEventListener("click", (e) => {
  e.stopPropagation();
  fileInput.click();
});
// Force the input into directory mode as properties (attributes alone are not enough for
// every browser) so its picker treats folders as selectable.
function openFolderInput() {
  folderInput.webkitdirectory = true;
  folderInput.multiple = true;
  folderInput.click();
}

// Chrome/Edge folder panel, where Open applies to a highlighted folder. Browsers without it
// (or blocking it) fall back to the folder file input.
async function chooseFolder() {
  if (!window.showDirectoryPicker) return openFolderInput();
  let dir;
  try {
    dir = await window.showDirectoryPicker({ id: "workspace", mode: "read" });
  } catch (err) {
    if (err.name !== "AbortError") openFolderInput();
    return;
  }
  const out = [];
  await readHandle(dir, "", out);
  if (!out.length) return alert("That folder has no files in it.");
  uploadEntries(out);
}

$("browseFolder").addEventListener("click", (e) => {
  e.stopPropagation();
  chooseFolder();
});
folderInput.addEventListener("change", (e) => {
  uploadEntries(
    [...e.target.files].map((f) => ({ file: f, path: stripRoot(f.webkitRelativePath || f.name) }))
  );
  e.target.value = "";
});

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
dropZone.addEventListener("drop", async (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  const folder = await droppedFolder(e.dataTransfer);
  if (folder) return uploadEntries(folder);
  uploadFiles(e.dataTransfer.files);
});

// --- Sample / Clear ---
$("sampleBtn").addEventListener("click", async () => {
  await api("/api/sample", "POST");
  refreshFiles();
  refreshCategories();
  refreshProjects();
});
$("clearBtn").addEventListener("click", async () => {
  await api("/api/clear", "POST");
  refreshFiles();
  refreshCategories();
  refreshProjects();
});

// --- Output ---
function setOutput(text) {
  if (!text || !text.trim()) {
    terminal.innerHTML = '<div class="terminal-placeholder">No output.</div>';
    return;
  }
  terminal.innerHTML = text
    .split("\n")
    .map((line) => {
      let cls = "";
      if (line.startsWith("RENAMED:")) cls = "line-renamed";
      else if (line.startsWith("MOVED:")) cls = "line-moved";
      else if (line.startsWith("SKIP")) cls = "line-skip";
      else if (line.startsWith("DRY-RUN")) cls = "line-dry";
      else if (line.startsWith("STATUS:")) cls = "line-status";
      else if (/error|Error|ERROR|Traceback|SystemExit/i.test(line)) cls = "line-error";
      const esc = line.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
      return `<div class="${cls}">${esc || "&nbsp;"}</div>`;
    })
    .join("");
  terminal.scrollTop = terminal.scrollHeight;
}

$("clearOutput").addEventListener("click", () => {
  terminal.innerHTML = '<div class="terminal-placeholder">Run the organizer to see output here.</div>';
});

// --- Run status ---
const runStatuses = document.querySelectorAll(".run-status");
const runStatusTexts = document.querySelectorAll(".run-status-text");
const progressBars = document.querySelectorAll(".progress");
const progressCounts = document.querySelectorAll(".progress-count");
let progressReset;

// The bar fills with the files the organizer has handled so far; until the
// first count arrives it sweeps to show that work is under way, then fills on
// completion (green) or failure (red) and hides again.
function setProgress(state) {
  clearTimeout(progressReset);
  for (const el of progressBars) el.dataset.state = state;
  if (state !== "running") {
    for (const el of progressBars) el.dataset.determinate = "false";
    for (const el of progressCounts) el.textContent = "";
  }
  if (state === "done" || state === "error") {
    progressReset = setTimeout(() => {
      for (const el of progressBars) el.dataset.state = "idle";
    }, 1600);
  }
}

function applyRunProgress(progress) {
  const done = progress.done || 0;
  const total = progress.total || 0;
  const pct = total > 0 ? Math.min(100, (done / total) * 100) : 0;
  for (const el of progressBars) {
    el.dataset.determinate = total > 0 ? "true" : "false";
    el.style.setProperty("--progress", pct + "%");
  }
  const label = total > 0 ? `${done} / ${total} files` : "Preparing…";
  for (const el of progressCounts) el.textContent = label;
}

function setRunStatus(state, text) {
  for (const el of runStatuses) el.dataset.state = state;
  for (const el of runStatusTexts) el.textContent = text;
  setProgress(state);
}

// --- Pause / stop controls ---
// Pause freezes the running organizer process; stop ends it. Both stay
// disabled unless a run is in flight.
const pauseBtns = [...document.querySelectorAll('[data-control="pause"]')];
const stopBtns = [...document.querySelectorAll('[data-control="stop"]')];
let paused = false;
let stoppedByUser = false;

function setControls(active) {
  paused = false;
  stoppedByUser = false;
  for (const btn of pauseBtns) {
    btn.disabled = !active;
    btn.textContent = "⏸ Pause";
  }
  for (const btn of stopBtns) btn.disabled = !active;
}

async function togglePause() {
  try {
    const res = await api("/api/run/pause", "POST");
    paused = !!res.paused;
    for (const btn of pauseBtns) btn.textContent = paused ? "▶ Resume" : "⏸ Pause";
    setRunStatus(paused ? "paused" : "running", paused ? "Paused" : "Running…");
  } catch (err) {
    setOutput("Error: " + err.message);
  }
}

async function stopRun() {
  for (const btn of stopBtns) btn.disabled = true;
  stoppedByUser = true;
  try {
    await api("/api/run/stop", "POST");
  } catch (err) {
    /* the run request itself reports what happened */
  }
}

for (const btn of pauseBtns) btn.addEventListener("click", togglePause);
for (const btn of stopBtns) btn.addEventListener("click", stopRun);

// --- Options mirror ---
// The quick controls under the top Run button are a live copy of the Options
// card: both stay in step, and the real controls (with ids) are the source.
// Choices are remembered across page reloads so a refresh cannot silently
// put a run back on its defaults (Dry Run starts checked).
const OPTION_STORE = "fafo.options";

function buildOptionsMirror() {
  const source = document.querySelector(".options-grid:not(.options-mirror)");
  const mirror = $("optionsMirror");
  if (!source || !mirror) return;

  const controls = (root) => [...root.querySelectorAll("input, select")];
  const copy = (from, to) => {
    if (from.type === "checkbox") to.checked = from.checked;
    else to.value = from.value;
  };
  const save = () => {
    const data = {};
    for (const el of controls(source)) {
      if (!el.id) continue;
      data[el.id] = el.type === "checkbox" ? el.checked : el.value;
    }
    try {
      localStorage.setItem(OPTION_STORE, JSON.stringify(data));
    } catch (err) {
      /* storage unavailable: keep the in-page choices */
    }
  };

  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(OPTION_STORE) || "{}");
  } catch (err) {
    saved = {};
  }
  for (const el of controls(source)) {
    if (!el.id || !(el.id in saved)) continue;
    if (el.type === "checkbox") el.checked = !!saved[el.id];
    else el.value = saved[el.id];
  }

  for (const label of source.querySelectorAll(".option")) {
    const clone = label.cloneNode(true);
    for (const el of clone.querySelectorAll("[id]")) el.removeAttribute("id");
    mirror.appendChild(clone);
  }

  const mirrored = controls(mirror);
  controls(source).forEach((real, i) => {
    const twin = mirrored[i];
    copy(real, twin);
    real.addEventListener("change", () => {
      copy(real, twin);
      save();
    });
    twin.addEventListener("change", () => {
      copy(twin, real);
      copy(real, twin);
      save();
    });
  });
}
buildOptionsMirror();

// --- Run ---
function setBusy(busy) {
  for (const btn of [...runBtns, categorizeBtn, previewCategorizeBtn]) btn.disabled = busy;
  for (const btn of document.querySelectorAll(".project-actions button, .project-remove")) {
    btn.disabled = busy;
  }
  for (const btn of runBtns) btn.textContent = busy ? "⏳ Running…" : "▶ Run Organizer";
  categorizeBtn.textContent = busy ? "⏳ Categorizing…" : "Categorize files";
}

async function runOrganizer(overrides = {}) {
  const opts = {
    path: localPath.value.trim(),
    dry_run: $("dryRun").checked,
    recursive: $("recursive").checked,
    organize_only: $("organizeOnly").checked,
    organize: $("organize").checked,
    mnemonically_boosted: $("mnemonicallyBoosted").checked,
    prune_empty_dirs: $("pruneEmptyDirs").checked,
    dedupe: $("dedupe").checked,
    trace: $("trace").checked,
    model: $("model").value,
    ...overrides,
  };
  setBusy(true);
  setControls(true);
  terminal.innerHTML = '<div class="terminal-placeholder">Running organizer…</div>';
  const started = Date.now();
  const elapsed = () => ((Date.now() - started) / 1000).toFixed(1) + "s";
  setRunStatus("running", "Running… " + elapsed());
  const timer = setInterval(() => {
    if (!paused) setRunStatus("running", "Running… " + elapsed());
  }, 1000);
  const poller = setInterval(async () => {
    try {
      const progress = await api("/api/run/progress");
      if (progress.active) applyRunProgress(progress);
    } catch (err) {
      /* the run itself reports any real failure */
    }
  }, 400);
  try {
    const res = await api("/api/run", "POST", opts);
    setOutput(stoppedByUser ? res.output + "\n--- Stopped by user ---" : res.output);
    refreshFiles();
    refreshCategories();
    refreshProjects();
    refreshPending();
    refreshHistory();
    if (stoppedByUser) setRunStatus("stopped", "Stopped after " + elapsed());
    else if (res.exit_code) setRunStatus("error", "Stopped with errors after " + elapsed());
    else setRunStatus("done", "Finished in " + elapsed());
  } catch (err) {
    setOutput("Error: " + err.message);
    setRunStatus("error", "Failed after " + elapsed());
  } finally {
    clearInterval(timer);
    clearInterval(poller);
    setBusy(false);
    setControls(false);
  }
}

// --- Run history ---
// Past runs are kept on the server; each entry expands to its full output.
const historyList = $("historyList");
let historyCount = -1;

function historyFlags(rec) {
  const flags = rec.flags || [];
  const names = { "-r": "recursive", "--dry-run": "dry run", "--organize": "organize" };
  const parts = flags.map((f) => names[f] || f.replace(/^--?/, ""));
  return parts.length ? parts.join(" · ") : "default options";
}

function historyOutcome(rec) {
  const o = rec.outcome || {};
  const parts = [];
  if (o.renamed) parts.push(`${o.renamed} renamed`);
  if (o.moved) parts.push(`${o.moved} moved`);
  if (o.planned) parts.push(`${o.planned} planned`);
  if (o.needs_review) parts.push(`${o.needs_review} needs review`);
  if (o.duplicates) parts.push(`${o.duplicates} duplicates deleted`);
  return parts.join(" · ");
}

function historyRow(rec) {
  const when = new Date(rec.started * 1000).toLocaleString();
  const result = rec.exit_code ? `exit ${rec.exit_code}` : "ok";
  const outcome = historyOutcome(rec);
  return `<details class="history-item" data-id="${esc(rec.id)}">
    <summary>
      <span class="history-when">${esc(when)}</span>
      <span class="history-meta">${esc(rec.root)} — ${esc(historyFlags(rec))}</span>
      ${outcome ? `<span class="history-outcome">${esc(outcome)}</span>` : ""}
      <span class="history-exit ${rec.exit_code ? "bad" : "ok"}">${esc(result)} · ${esc(String(rec.seconds))}s</span>
    </summary>
    <pre class="history-output">Loading…</pre>
  </details>`;
}

async function refreshHistory() {
  try {
    const records = await api("/api/history");
    if (records.length === historyCount) return;
    historyCount = records.length;
    historyList.innerHTML = records.length
      ? records.map(historyRow).join("")
      : '<div class="empty-state">No runs yet.</div>';
    for (const item of historyList.querySelectorAll(".history-item")) {
      item.addEventListener("toggle", async () => {
        if (!item.open || item.dataset.loaded) return;
        item.dataset.loaded = "1";
        try {
          const rec = await api("/api/history/" + item.dataset.id);
          item.querySelector(".history-output").textContent = rec.output || "(no output)";
        } catch (err) {
          item.querySelector(".history-output").textContent = "Could not load this run: " + err.message;
        }
      });
    }
  } catch (err) {
    historyList.innerHTML = '<div class="empty-state">Could not load run history.</div>';
  }
}

for (const btn of runBtns) btn.addEventListener("click", () => runOrganizer());
categorizeBtn.addEventListener("click", () => runOrganizer({ organize: true, dry_run: false }));
previewCategorizeBtn.addEventListener("click", () => runOrganizer({ organize: true, dry_run: true }));

// --- Key status ---
async function checkKey() {
  const res = await api("/api/key-status");
  if (res.has_key) {
    keyBadge.textContent = "✓ API Key Set";
    keyBadge.className = "key-badge ok";
  } else {
    keyBadge.textContent = "⚠ No API Key (organize-only works)";
    keyBadge.className = "key-badge missing";
  }
}

// --- Local folder ---
let workspacePath = "";

localPath.addEventListener("change", () => {
  refreshFiles();
  refreshCategories();
});
useWorkspaceBtn.addEventListener("click", () => {
  localPath.value = workspacePath;
  refreshFiles();
  refreshCategories();
});

async function loadPaths() {
  const data = await api("/api/paths");
  workspacePath = data.workspace || "";
  localPath.value = data.default_path || "";
}

// --- Init ---
(async () => {
  await loadPaths();
  checkKey();
  refreshFiles();
  refreshCategories();
  refreshProjects();
  refreshPending();
  refreshHistory();
})();
