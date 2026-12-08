/* ============================================================
   Coding Studio - "Import records": add an abstract list

   One dialog, opened from the Screening tab and after a new project is
   created: choose a file, check the preview (and, for a table, which column
   is which), decide about duplicates, import.  The server does the reading
   (POST /api/records/preview and /import).
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, toast } = window.CS;

  const LABELS = {
    title: "Title", abstract: "Abstract", authors: "Authors", year: "Year",
    doi: "DOI", journal: "Journal", keywords: "Keywords",
  };
  const ACCEPT = ".csv,.tsv,.txt,.xlsx,.xlsm,.xls,.ris,.bib,.nbib,.xml,.ciw";
  const state = { preview: null, busy: false, seq: 0 };
  const n = (v) => Number(v || 0).toLocaleString();
  const records = (v) => `${n(v)} record${v === 1 ? "" : "s"}`;

  function dialog() {
    let dlg = $("#records-dialog");
    if (dlg) return dlg;
    dlg = document.createElement("dialog");
    dlg.id = "records-dialog";
    dlg.className = "records-dialog";
    dlg.setAttribute("aria-labelledby", "records-title");
    dlg.innerHTML =
      `<h2 id="records-title">Import records</h2>` +
      `<p class="records-muted">A search export or a reference list: CSV, TSV, Excel, RIS (EndNote, Zotero, Mendeley), ` +
      `BibTeX, PubMed (.nbib), Web of Science, Scopus or EndNote XML.</p>` +
      `<label class="records-file"><span>File</span><input type="file" id="records-file" accept="${ACCEPT}"></label>` +
      `<div id="records-body" aria-live="polite"></div>` +
      `<div class="records-actions">` +
      `<button type="button" class="btn ghost" id="records-cancel">Close</button>` +
      `<button type="button" class="btn primary" id="records-go" disabled>Import</button></div>`;
    document.body.appendChild(dlg);
    $("#records-file").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) preview({ file });
    });
    $("#records-cancel").addEventListener("click", () => dlg.close());
    $("#records-go").addEventListener("click", runImport);
    $("#records-body").addEventListener("change", (e) => {
      if (e.target.matches("[data-map]")) preview({ token: state.preview.token, mapping: mapping() });
      if (e.target.name === "records-dup") updateButton();
    });
    // an import cannot be stopped half way: the dialog waits for it
    dlg.addEventListener("cancel", (e) => { if (state.busy) e.preventDefault(); });
    return dlg;
  }

  function open() {
    const dlg = dialog();
    state.preview = null;
    $("#records-file").value = "";
    $("#records-body").innerHTML = "";
    setBusy(false);
    if (!dlg.open) dlg.showModal();
  }

  function setBusy(on) {
    state.busy = on;
    $("#records-file").disabled = on;
    $("#records-cancel").disabled = on;
    $$("#records-body select, #records-body input").forEach((x) => { x.disabled = on; });
    updateButton();
  }

  function mapping() {
    const out = {};
    $$("#records-body [data-map]").forEach((s) => {
      out[s.dataset.map] = s.value === "" ? null : Number(s.value);
    });
    return out;
  }

  const keepDuplicates = () => !!$('#records-body input[name="records-dup"][value="keep"]:checked');

  function toImport() {
    const p = state.preview;
    if (!p) return 0;
    return p.total - (keepDuplicates() ? 0 : p.duplicates.project + p.duplicates.file);
  }

  function updateButton() {
    const go = $("#records-go");
    const count = toImport();
    const p = state.preview;
    go.disabled = state.busy || !count || (p && p.target === "locked");
    go.textContent = p && count ? `Import ${records(count)}` : "Import";
  }

  async function send(url, options) {
    const r = await fetch(url, options);
    const d = await r.json().catch(() => ({}));
    if (!r.ok || d.ok === false) throw new Error(d.error || d.message || `HTTP ${r.status}`);
    return d;
  }

  const asJson = (body) => ({
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });

  async function preview({ file, token, mapping: map }) {
    const seq = ++state.seq;
    let options;
    if (file) {
      const form = new FormData();
      form.append("file", file);
      options = { method: "POST", body: form };
      state.preview = null;
      $("#records-body").innerHTML = `<p class="records-muted"><span class="spinner"></span> Reading ${esc(file.name)}…</p>`;
    } else {
      options = asJson({ token, mapping: map });
    }
    updateButton();
    try {
      const data = await send("api/records/preview", options);
      if (seq !== state.seq) return;
      state.preview = data;
      render();
    } catch (err) {
      if (seq !== state.seq) return;
      state.preview = null;
      $("#records-body").innerHTML = `<p class="records-error">${esc(err.message)}</p>`;
      updateButton();
    }
  }

  function render() {
    const p = state.preview;
    const dup = p.duplicates.project + p.duplicates.file;
    const keep = keepDuplicates();
    const maps = p.columns.length
      ? `<fieldset class="records-map"><legend>Which column is which</legend>` +
        p.fields.map((f) =>
          `<label><span>${esc(LABELS[f] || f)}</span><select class="select" data-map="${f}">` +
          `<option value="">— none —</option>` +
          p.columns.map((c, i) => `<option value="${i}"${p.mapping[f] === i ? " selected" : ""}>${esc(c || `Column ${i + 1}`)}</option>`).join("") +
          `</select></label>`).join("") + `</fieldset>`
      : "";
    const rows = p.sample.map((r) =>
      `<tr${r.duplicate ? ' class="dup"' : ""}><td><b>${esc(r.title)}</b>` +
      `<small>${esc(r.abstract || "no abstract")}</small></td>` +
      `<td>${esc(r.authors)}</td><td>${esc(r.year)}</td>` +
      `<td>${esc(r.journal)}${r.doi ? `<small>${esc(r.doi)}</small>` : ""}</td>` +
      `<td>${r.duplicate ? "duplicate" : ""}</td></tr>`).join("");
    $("#records-body").innerHTML =
      `<p class="records-sum"><b>${records(p.total)}</b> in ${esc(p.name)} (${esc(p.label)}). ` +
      `The project has ${records(p.existing)} now.</p>` +
      p.warnings.map((w) => `<p class="records-warn">${esc(w)}</p>`).join("") +
      maps +
      (p.sample.length
        ? `<div class="records-table"><table><thead><tr><th>Title and abstract</th><th>Authors</th><th>Year</th><th>Journal, DOI</th><th></th></tr></thead>` +
          `<tbody>${rows}</tbody></table></div>` +
          (p.total > p.sample.length ? `<p class="records-muted">The first ${p.sample.length} are shown.</p>` : "")
        : "") +
      (dup
        ? `<fieldset class="records-dups"><legend>${records(dup)} look${dup === 1 ? "s" : ""} like a duplicate ` +
          `(${n(p.duplicates.project)} already in the project, ${n(p.duplicates.file)} twice in the file; ` +
          `same DOI, or same title and year)</legend>` +
          `<label><input type="radio" name="records-dup" value="skip"${keep ? "" : " checked"}> Leave duplicates out</label>` +
          `<label><input type="radio" name="records-dup" value="keep"${keep ? " checked" : ""}> Import them anyway</label></fieldset>`
        : "") +
      `<p class="records-muted">${esc(p.target_text)}</p>`;
    updateButton();
  }

  async function runImport() {
    const p = state.preview;
    if (!p || state.busy) return;
    const body = { token: p.token, mapping: p.columns.length ? mapping() : null,
      duplicates: keepDuplicates() ? "keep" : "skip" };
    setBusy(true);
    $("#records-go").textContent = "Importing…";
    $("#records-body").insertAdjacentHTML("beforeend",
      `<p class="records-muted" role="status"><span class="spinner"></span> Adding the records. ` +
      `A list with tens of thousands of records takes a few minutes; keep the app open.</p>`);
    $("#records-body").lastElementChild.scrollIntoView({ block: "nearest" });
    try {
      await send("api/records/import", asJson(body));
      let status;
      do {
        await new Promise((resolve) => setTimeout(resolve, 700));
        status = await (await fetch("api/records/import/status")).json();
      } while (status.running);
      if (!status.ok) throw new Error(status.error || "The import failed.");
      setBusy(false);
      $("#records-dialog").close();
      toast(`${records(status.added)} imported`, "ok",
        status.skipped ? `${records(status.skipped)} left out as duplicates` : "They are ready for screening.");
      window.dispatchEvent(new CustomEvent("cs:records-imported"));
    } catch (err) {
      setBusy(false);
      toast("Could not import the records", "err", String(err.message || err));
    }
  }

  function init() {
    $("#screen-import")?.addEventListener("click", open);
    // a new project asked for an import: it was reloaded, so continue here
    let wanted = false;
    try {
      wanted = sessionStorage.getItem("cs.importRecords") === "1";
      sessionStorage.removeItem("cs.importRecords");
    } catch { /* private mode */ }
    if (wanted) {
      document.querySelector('.viewtab[data-view="screening"]')?.click();
      open();
    }
  }

  window.CSRecords = { open };

  // after the other scripts have wired their tabs
  if (document.readyState === "complete") init();
  else window.addEventListener("load", init);
})();
