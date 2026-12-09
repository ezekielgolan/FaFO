(() => {
  const root = $('projectRoot'), ai = $('projectAI'), review = $('reviewProjects');
  const panel = $('projectReview'), body = $('projectRows'), apply = $('applyProjects'), status = $('projectStatus');
  let choices = [];
  function reset() { panel.hidden = true; body.replaceChildren(); choices = []; status.textContent = ''; }
  root.oninput = ai.onchange = reset;
  function busy(value) { review.disabled = apply.disabled = root.disabled = ai.disabled = value; }
  function selector(cell, label, options, value) {
    const s = document.createElement('select');
    s.setAttribute('aria-label', label);
    for (const [key, text] of options) s.add(new Option(text, key));
    s.value = value; cell.replaceChildren(s); return s;
  }
  review.onclick = async () => {
    reset(); busy(true); status.textContent = 'Preparing review…';
    try {
      const data = await api('/api/projects/review', 'POST', {root: root.value, ai: ai.checked});
      if (data.error) throw Error(data.error);
      const names = Object.keys(data.projects);
      if (!names.length) { status.textContent = 'No projects found. Upload a parent folder containing your project folders and at least one example file in each.'; return; }
      if (!data.rows.length) { status.textContent = 'No loose files to review. Files already inside projects stay where they are.'; return; }
      choices = data.rows.map(original => {
        const row = {...original}, tr = body.insertRow();
        tr.insertCell().textContent = row.file;
        const p = selector(tr.insertCell(), 'Project for ' + row.file, [['', 'Leave in place'], ...names.map(n => [n,n])], row.project);
        const cell = tr.insertCell();
        function folders() {
          const f = selector(cell, 'Folder for ' + row.file, (data.projects[row.project] || ['']).map(n => [n, n || (row.project ? 'Project root' : '—')]), row.folder);
          f.disabled = !row.project;
          f.onchange = () => { row.folder = f.value; };
        }
        p.onchange = () => { row.project = p.value; row.folder = ''; folders(); }; folders();
        const reason = document.createElement('textarea');
        reason.setAttribute('aria-label', 'Why here? for ' + row.file);
        reason.setAttribute('aria-describedby', 'projectReasonHint');
        reason.rows = 2;
        reason.maxLength = 500;
        tr.insertCell().append(reason);
        return () => ({...row, reason: reason.value, corrected: row.project !== original.project || row.folder !== original.folder});
      });
      status.textContent = `${data.notice} ${choices.length} file(s) to review. Nothing has moved.`.trim(); panel.hidden = false;
    } catch (e) { status.textContent = e.message; } finally { busy(false); }
  };
  apply.onclick = async () => {
    const rows = choices.map(get => get()); busy(true); panel.hidden = true;
    try {
      const data = await api('/api/projects/apply', 'POST', {root: root.value, rows});
      if (data.error) throw Error(data.error);
      reset(); status.textContent = `Moved ${data.moved}; left ${rows.length - data.moved} in place.`;
    } catch (e) { reset(); status.textContent = e.message + ' Review files again.'; }
    finally { busy(false); refreshFiles(); }
  };
})();
