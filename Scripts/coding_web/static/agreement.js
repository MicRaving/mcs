/* ============================================================
   Coding Studio — Agreement tab
   Two views over the same coder selection: "Resolve" (the open
   disagreements, settled one by one) and "Reliability" (Gwet's
   AC1/AC2).  Raters = every Codings/<Key> - <coder>.json; the
   consensus Extraction/<Key>.json is what a settlement writes into
   and is not a rater (unless the project has no second coder).
   Raters need not overlap.

   Nothing is written unless a value is chosen: no preselected
   answer, number keys and Enter only in *Fast resolve*, and every
   settlement offers Undo.

   Fast resolve (like the coding tab's coder mode): the next
   conflict is selected automatically, the PDF follows the
   field/value, a coder's number settles with their value and the
   resolver advances.

   Endpoints: /api/agreement/raters, /progress, /reliability,
   /conflicts, /resolve, /settle-bulk, /study-status,
   /settlements(.csv) (+ /abstract/* and /abstract/llm-excluded).
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, api, toast } = window.CS;
  const icon = window.CS.svg;

  const S = { started: false, master: "", scope: "fulltext", tab: "conflicts",
              group: "study", conf: null, field: "", status: "open", busy: false, shown: 0,
              studies: [], study: "", viewer: "pdf",
              raters: [], masters: [], project: "", exclude: new Set(),
              defaultOff: [],
              fast: false, viewerStudy: null,
              pages: null, pageSize: null, page: 1, fit: true, zoom: 1, spans: {},
              expanded: new Set(), seq: 0, relSeq: 0,
              /* online edit lock of the study under settlement (see holdStudyLock) */
              lockKey: "", locked: null };

  const acClass = (v) => v === null || v === undefined ? "ac-na"
    : v >= 0.8 ? "ac-good" : v >= 0.6 ? "ac-mid" : "ac-low";
  /* A coefficient below 1 is never shown as "1.000". */
  const fmt = (v) => {
    if (v === null || v === undefined) return "–";
    const text = Number(v).toFixed(3);
    return text === "1.000" && v < 1 ? ">0.999" : text;
  };
  const pct = (v) => (v === null || v === undefined) ? "–" : `${Math.round(100 * Number(v))}%`;
  const num = (v) => Number(v || 0).toLocaleString("en-US");
  const labelOf = (row, v) => String(v ?? "").split(" + ")
    .map((p) => (row.labels && row.labels[p]) || p).join(" + ");
  const apiBase = (what) => S.scope === "abstract" ? `api/agreement/abstract/${what}`
                                                   : `api/agreement/${what}`;

  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
                                 body: JSON.stringify(body) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }

  // ---------------------------------------------------------------- explanations
  const INFO = {
    about: "Compares what the coders recorded for the same paper. Resolve lists the places where they differ; " +
      "Reliability summarises how often they agree (Gwet's AC1 and AC2). The coders' own files are never changed.",
    coders: "Switch a coder on or off. The conflicts, their counts, the majority and the coefficients all use only " +
      "the coders that are on. The number is how many papers each one rated. Your choice is remembered on this computer. " +
      "A decision you already recorded stays listed even when its coders are off.",
    resolve: "Click the value that is right, or choose another one and press Settle. The decision is recorded and " +
      "written into the consensus coding. Undo is offered right afterwards and stays available on the settled card. " +
      "In Fast resolve, keys 1-9 pick a value, Enter settles a value chosen from the list and Tab moves on. " +
      "“Not in consensus” rows exist only in a coder's file, so there is nothing to settle them into.",
    ac1: "Gwet's AC1: agreement corrected for chance, for unordered categories. Pooled over the fields, weighted by " +
      "the number of compared items. 1 means every compared item agreed. Above 0.8 is good, 0.6 to 0.8 moderate.",
    ac2: "Gwet's AC2: like AC1 but a near miss counts as partial agreement. Only for fields with ordered levels.",
    differ: "Compared items are those that at least two of the selected coders rated. A blank or unscreened entry is " +
      "missing data, not a rating. “Differ” counts the compared items on which the coders did not all agree.",
    dvalign: "Coders list outcome measures in their own order and with their own names, so rows are matched first " +
      "(domain, stimulus truth, time point, contrast and arm, then name similarity). Outcome fields are scored only " +
      "in papers with at least 5 matched outcomes and 60% coverage. Unmatched rows are left out, never guessed.",
  };

  /* The abstract stage compares records, and its decisions go into no coding file. */
  const INFO_ABSTRACT = {
    about: INFO.about.replace("the same paper", "the same record"),
    coders: INFO.coders.replace("how many papers", "how many records"),
    resolve: "Click the value that is right, or choose another one and press Settle. The decision is recorded as " +
      "the screening consensus; the coders' own decisions stay as they are. Undo is offered right afterwards and " +
      "stays available on the settled card. In Fast resolve, keys 1\u20139 pick a value, Enter settles a value " +
      "chosen from the list and Tab moves on.",
  };

  let pop = null;
  function closeInfo() { if (pop) { pop.remove(); pop = null; } }
  function showInfo(btn) {
    const again = pop && pop.dataset.for === btn.dataset.info;
    closeInfo();
    if (again) return;
    pop = document.createElement("div");
    pop.className = "ag-pop";
    pop.dataset.for = btn.dataset.info;
    const id = btn.dataset.info;
    pop.textContent = btn.dataset.text || (S.scope === "abstract" && INFO_ABSTRACT[id]) || INFO[id] || "";
    if (btn.dataset.info === "coders" && S.defaultOff.length) {
      pop.textContent += " Off by default here: " +
        S.defaultOff.map((d) => d.rater + (d.why ? ` (${d.why})` : "")).join(", ") + ".";
    }
    document.body.appendChild(pop);
    const r = btn.getBoundingClientRect();
    pop.style.left = Math.max(8, Math.min(r.left, window.innerWidth - pop.offsetWidth - 8)) + "px";
    const below = r.bottom + 6;
    pop.style.top = (below + pop.offsetHeight > window.innerHeight - 8
      ? Math.max(8, r.top - pop.offsetHeight - 6) : below) + "px";
  }
  const infoBtn = (id, text = "") =>
    `<button type="button" class="ag-i" data-info="${id}"${text ? ` data-text="${esc(text)}"` : ""} aria-label="Explain">i</button>`;

  // ---------------------------------------------------------------- progress
  let pending = 0, progressTimer = null;
  /* Run a slow request behind a progress bar that appears after half a second. */
  async function withProgress(run) {
    pending += 1;
    if (!progressTimer) progressTimer = setTimeout(pollProgress, 500);
    try { return await run(); }
    finally {
      pending -= 1;
      if (!pending) {
        clearTimeout(progressTimer);
        progressTimer = null;
        const box = $("#ag-progress");
        if (box) box.hidden = true;
      }
    }
  }

  async function pollProgress() {
    const box = $("#ag-progress");
    if (!pending || !box) return;
    let p = {};
    try { p = await api("api/agreement/progress"); } catch { /* keep the plain bar */ }
    if (!pending) return;
    box.hidden = false;
    const bar = $(".ag-progressbar", box);
    bar.classList.toggle("unknown", !p.total);
    $("i", bar).style.width = p.total ? `${Math.round(100 * p.done / p.total)}%` : "";
    $("span", box).textContent = p.stage
      ? `${p.stage}…${p.total ? ` ${num(p.done)} of ${num(p.total)} papers` : ""}`
      : "Working… the first load of a large project takes a while.";
    progressTimer = setTimeout(pollProgress, 700);
  }

  // ---------------------------------------------------------------- coders
  const offKey = () => `cs.ag.off.${S.project}.${S.scope}`;
  const excludeParam = () => [...S.exclude].join(",");
  const activeRaters = () => S.raters.filter((r) => !S.exclude.has(r.rater)).map((r) => r.rater);
  const tooFew = () => S.raters.length > 1 && activeRaters().length < 2;

  async function loadRaters() {
    const scope = S.scope;
    const d = await withProgress(() => api(`api/agreement/raters?scope=${scope}`));
    if (scope !== S.scope) return;
    S.raters = d.raters || [];
    S.masters = d.masters || [];
    S.project = d.project || "";
    S.defaultOff = d.default_off || [];
    // the user's own remembered choice wins over the project's default
    let off = null;
    try { off = JSON.parse(localStorage.getItem(offKey())); } catch { /* ignore */ }
    if (!Array.isArray(off)) off = S.defaultOff.map((x) => x.rater);
    const known = new Set(S.raters.map((r) => r.rater));
    S.exclude = new Set(off.filter((r) => known.has(r)));
    renderRaters();
    renderMaster();
  }

  function renderRaters() {
    const host = $("#ag-raters");
    if (!host) return;
    const unit = S.scope === "abstract" ? "records" : "papers";
    host.innerHTML = S.raters.map((r) => {
      const off = S.exclude.has(r.rater);
      const name = r.rater === "LLM/base" ? "AI screen" : r.rater;
      const preset = S.defaultOff.find((d) => d.rater === r.rater);
      const note = preset ? ` Off by default${preset.why ? `: ${preset.why}` : ""}.` : "";
      return `<button type="button" class="ag-rater${off ? " off" : ""}" data-rater="${esc(r.rater)}" aria-pressed="${!off}"` +
        ` title="${esc(name)} rated ${num(r.papers)} ${unit}. Click to switch ${off ? "on" : "off"}.${esc(note)}">` +
        `<span class="tick">${off ? "" : "✓"}</span><b>${esc(name)}</b><span class="n">${num(r.papers)}</span></button>`;
    }).join("") +
      (S.exclude.size ? `<button type="button" class="ag-allon" data-allon="1">Switch all on</button>` : "") +
      (atDefault() ? "" : `<button type="button" class="ag-allon" data-reset="1">Reset to default</button>`) ||
      `<span class="ag-muted">No coder files yet.</span>`;
  }

  function atDefault() {
    return !S.defaultOff.length ||     // without a project default, "all on" says it
      (S.exclude.size === S.defaultOff.length && S.defaultOff.every((d) => S.exclude.has(d.rater)));
  }

  function toggleRater(name) {
    if (!name) S.exclude.clear();
    else if (S.exclude.has(name)) S.exclude.delete(name);
    else S.exclude.add(name);
    try { localStorage.setItem(offKey(), JSON.stringify([...S.exclude])); } catch { /* ignore */ }
    ratersChanged();
  }

  /* Forget the remembered choice: the project's default applies again. */
  function resetRaters() {
    try { localStorage.removeItem(offKey()); } catch { /* ignore */ }
    S.exclude = new Set(S.defaultOff.map((d) => d.rater));
    ratersChanged();
  }

  function ratersChanged() {
    renderRaters();
    S.field = S.group === "field" ? S.field : "";
    refresh();
    loadLlmExcluded();
  }

  // ---------------------------------------------------------------- master name
  function setMaster(name) {
    S.master = String(name || "").trim() || "Master";
    try { localStorage.setItem("cs.master", S.master); } catch { /* ignore */ }
    renderMaster();
  }

  /* A list of known names plus "New name…", instead of free typing. */
  function renderMaster() {
    const input = $("#ag-master");
    if (!input) return;
    let sel = $("#ag-master-sel");
    if (!sel) {
      sel = document.createElement("select");
      sel.id = "ag-master-sel";
      sel.className = "select";
      sel.title = "Your decisions are recorded under this name";
      sel.setAttribute("aria-label", "Settle as");
      input.parentNode.insertBefore(sel, input);
      sel.addEventListener("change", () => {
        if (sel.value !== "\u0000new") { setMaster(sel.value); return; }
        sel.hidden = true;
        input.hidden = false;
        input.value = "";
        input.placeholder = "Your initials";
        input.focus();
      });
      const done = () => {
        if (input.hidden) return;
        input.hidden = true;
        sel.hidden = false;
        setMaster(input.value || S.master);
      };
      input.addEventListener("blur", done);
      input.addEventListener("keydown", (e) => {
        if (e.key === "Escape") input.value = "";
        if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); done(); }
      });
      input.hidden = true;
    }
    const names = [...new Set([S.master, "Master", ...S.masters,
      ...S.raters.map((r) => r.rater)])].filter((n) => n && n !== "LLM/base");
    sel.innerHTML = names.map((n) =>
      `<option value="${esc(n)}"${n === S.master ? " selected" : ""}>Settle as ${esc(n)}</option>`).join("") +
      `<option value="&#0;new">New name…</option>`;
    sel.options[sel.options.length - 1].value = "\u0000new";
  }

  // ---------------------------------------------------------------- reliability
  async function loadReliability() {
    const seq = ++S.relSeq;
    const table = $("#ag-rel-table");
    const clear = () => { ["#ag-kpis", "#ag-rel-warn", "#ag-dv-align"].forEach((q) => { $(q).innerHTML = ""; }); };
    if (tooFew()) {
      clear();
      table.innerHTML = `<div class="ag-empty">Switch on at least two coders to compare them.</div>`;
      $("#ag-hint").textContent = "";
      return;
    }
    if (!table.querySelector("table")) table.innerHTML = `<div class="ag-empty">Computing agreement…</div>`;
    table.classList.add("ag-stale");
    let d;
    try {
      d = await withProgress(() => api(apiBase("reliability") + "?" + new URLSearchParams({ exclude: excludeParam() })));
    } catch (e) {
      if (seq !== S.relSeq) return;
      clear();
      table.classList.remove("ag-stale");
      table.innerHTML = `<div class="ag-empty">Could not compute agreement: ${esc(e.message)}</div>`;
      return;
    }
    if (seq !== S.relSeq) return;
    table.classList.remove("ag-stale");
    const o = d.overall || {};
    const fields = (d.fields || []).slice().sort((a, b) => {
      const x = a.ac1 === null ? -1 : a.ac1, y = b.ac1 === null ? -1 : b.ac1;
      return y - x || a.label.localeCompare(b.label);
    });
    const differ = fields.reduce((n, f) => n + (f.n_disagree || 0), 0);
    const kpis = [
      ["Overall AC1", fmt(o.ac1), `${o.n_fields || 0} fields`, "ac1"],
      ["Overall AC2", fmt(o.ac2), o.ac2 === null ? "no ordered field" : "ordered fields", "ac2"],
      ["Disagreements", num(differ), `in ${num(o.n_items_total)} compared items`, "differ"],
    ];
    const da = d.dv_alignment;
    if (da) {
      const all = ` Here ${num(da.studies_passing)} of ${num(da.studies)} papers qualify; in those, ` +
        `${num(da.scored_aligned_items)} of ${num(da.scored_total_items)} outcome rows are matched. ` +
        `Over all papers, including the ones not scored, it is ${pct(da.coverage)}.`;
      kpis.push(["Outcome rows matched", pct(da.scored_coverage),
        `${num(da.studies_passing)} of ${num(da.studies)} papers scored`, "dvalign", INFO.dvalign + all]);
    }
    kpis.push(["Coders", `${activeRaters().length}`, `of ${S.raters.length} switched on`, "coders"]);
    $("#ag-kpis").innerHTML = kpis.map(([k, v, s, id, text]) =>
      `<div class="kpi"><div class="k">${esc(k)} ${infoBtn(id, text)}</div><div class="v">${esc(v)}</div><div class="s">${esc(s)}</div></div>`).join("");

    const warns = (d.identical_raters || []).map((p) =>
      `<b>${esc(p.a === "LLM/base" ? "AI screen" : p.a)}</b> and <b>${esc(p.b === "LLM/base" ? "AI screen" : p.b)}</b> ` +
      `gave the same verdict on all ${num(p.n)} ratings they share. One is probably a copy of the other, ` +
      `which pushes the coefficients towards 1. Switch one off to see the agreement without it.`);
    const missing = (d.not_available_offline || []).length;
    if (missing) warns.push(`${num(missing)} coder files are not available offline and are not included.`);
    if (d.extraction_role === "rater") warns.push("With fewer than two coders, the consensus coding is compared as a coder.");
    $("#ag-rel-warn").innerHTML = warns.map((w) => `<div class="ag-warn">${w}</div>`).join("");

    const full = S.scope === "fulltext";
    const rows = fields.map((f) => {
      const ac1 = f.insufficient
        ? `<span class="ag-insuff" title="${esc(f.note || "")}">${esc(f.note || "not scored")}</span>`
        : fmt(f.ac1);
      return `<tr>
      <td>${esc(f.label)}<br><span class="grp">${esc(f.group)}</span></td>
      <td>${f.kind === "dv" ? "Outcome" : full ? "Experiment" : "Record"}</td>
      <td class="num">${num(f.n_levels)}${f.multi ? "*" : ""}</td>
      <td class="num">${num(f.n_multi)}</td>
      <td class="num">${num(f.n_disagree)}</td>
      <td class="num">${f.n_raters}</td>
      <td class="num ${acClass(f.ac1)}">${ac1}</td>
      <td class="num ${acClass(f.ac2)}">${fmt(f.ac2)}</td>
    </tr>`;
    }).join("");
    table.innerHTML =
      `<table class="ag-table"><thead><tr><th>Field</th><th>Per</th>` +
      `<th class="num" title="Number of categories; * = several can be chosen">Levels</th>` +
      `<th class="num">Compared</th><th class="num">Differ</th><th class="num">Coders</th>` +
      `<th class="num">AC1</th><th class="num">AC2</th></tr></thead><tbody>${rows}</tbody></table>`;
    $("#ag-hint").textContent = `${fields.length} fields`;
    renderDvAlignment(d);
  }

  // Per-paper outcome-row matching: closed by default, filled when opened.
  function renderDvAlignment(d) {
    const host = $("#ag-dv-align");
    if (!host) return;
    const da = d && d.dv_alignment;
    const studies = (da && da.by_study) || [];
    if (!studies.length) { host.innerHTML = ""; return; }
    host.innerHTML =
      `<details class="ag-dvalign"><summary>Outcome-row matching by paper — ` +
      `${num(da.studies_passing)} of ${num(da.studies)} papers scored</summary><div class="an-tablewrap"></div></details>`;
    const det = $("details", host);
    det.addEventListener("toggle", () => {
      const wrap = $(".an-tablewrap", det);
      if (!det.open || wrap.firstChild) return;
      const rows = studies.map((s) => {
        const raters = (s.raters || []).map((r) =>
          `<span class="ag-alignrater">${esc(r.rater)}: ${r.n_dv} rows · ${r.matched} matched</span>`).join("");
        return `<tr><td>${esc(s.key)}</td>
          <td class="num">${pct(s.coverage)}</td>
          <td class="num">${s.matched_pairs}</td>
          <td class="num">${s.unmatched}</td>
          <td><span class="ag-gate ${s.gate ? "ok" : "off"}">${s.gate ? "scored" : "not scored"}</span></td>
          <td class="ag-alignraters">${raters}</td></tr>`;
      }).join("");
      wrap.innerHTML = `<table class="ag-table"><thead><tr><th>Paper</th><th class="num">Coverage</th>` +
        `<th class="num">Matched</th><th class="num">Unmatched</th><th>Status</th><th>Per coder</th></tr></thead>` +
        `<tbody>${rows}</tbody></table>`;
    });
  }

  // ---------------------------------------------------------------- conflicts
  /* Settling writes the shared canonical Extraction/<Key>.json, so the study
     under settlement is held with an online edit lock while its conflict panel
     is open (INTERFACES §4, §7 of the plan).  A local folder project has no lock
     layer: every call below returns at once and nothing is disabled. */
  const LOCK_OFF = "#ag-bulk-majority, #ag-study-done";

  function lockHost() {
    const list = $("#ag-conflist");
    return list ? list.parentElement : null;
  }

  async function holdStudyLock() {
    const C = window.CSOnline;
    const host = lockHost();
    if (!C || !C.active()) {
      if (C && host) C.locks.clearNotice(host, LOCK_OFF);
      S.lockKey = "";
      S.locked = null;
      return;
    }
    if (S.lockKey && S.lockKey !== S.study) {
      C.locks.end(S.lockKey, { host, disable: LOCK_OFF });
      S.lockKey = "";
      S.locked = null;
    }
    if (!S.study) return;
    if (S.lockKey === S.study) return;          // already held (renew runs on a timer)
    S.lockKey = S.study;
    const r = await C.locks.begin(S.study, { task: "settle", host, disable: LOCK_OFF });
    S.locked = r.ok ? null : r;
  }

  function releaseStudyLock() {
    const C = window.CSOnline;
    if (C && S.lockKey) C.locks.end(S.lockKey, { host: lockHost(), disable: LOCK_OFF });
    S.lockKey = "";
    S.locked = null;
  }

  /* True when somebody else holds the study: says so and refuses the write. */
  function lockedNow() {
    if (!S.locked) return false;
    toast("This study is locked", "err",
      `Locked by ${S.locked.who || "another coder"} — settling is disabled until the lock is released.`);
    return true;
  }

  function emptyConflicts(message) {
    $("#ag-conflist").innerHTML = `<div class="ag-empty">${esc(message)}</div>`;
    $("#ag-conftail").innerHTML = "";
  }

  async function loadConflicts({ append = false } = {}) {
    const seq = ++S.seq;
    if (!append) S.shown = 0;
    if (tooFew()) {
      S.conf = null; S.studies = []; S.study = "";
      renderStudyList();
      $("#ag-fields").innerHTML = "";
      syncConflictToolbar(null);
      emptyConflicts("Switch on at least two coders to compare them.");
      loadViewer();
      return;
    }
    const byField = S.group === "field";
    const q = new URLSearchParams({ status: S.status, limit: "200", offset: String(S.shown),
                                    exclude: excludeParam() });
    if (S.field) q.set("field", S.field);
    if (!byField && S.study) q.set("study", S.study);
    if (!append) $("#ag-conflist").classList.add("ag-stale");
    let d;
    try {
      d = await withProgress(() => api(apiBase("conflicts") + "?" + q.toString()));
    } catch (e) {
      if (seq !== S.seq) return;
      $("#ag-conflist").classList.remove("ag-stale");
      if (!append) emptyConflicts(`Could not load conflicts: ${e.message}`);
      return;
    }
    if (seq !== S.seq) return;
    S.conf = append && S.conf ? { ...d, rows: [...S.conf.rows, ...d.rows] } : d;
    S.studies = d.studies || [];
    if (byField) {
      // default to the field with the most work
      const wanted = (d.fields || []).filter(inStatus);
      if (!wanted.some((f) => f.name === S.field)) {
        wanted.sort((a, b) => b.open - a.open || b.settled - a.settled);
        const next = wanted.length ? wanted[0].name : "";
        if (next !== S.field) { S.field = next; return loadConflicts(); }
      }
    } else {
      // keep the selection valid and default to the study with the most open conflicts
      if (S.study && !S.studies.some((s) => s.key === S.study)) S.study = "";
      if (!S.study && S.studies.length) { S.study = S.studies[0].key; S.field = ""; return loadConflicts(); }
      if (!append) await holdStudyLock();
      if (seq !== S.seq) return;
    }
    if (!append) { renderStudyList(); renderFieldList(d); }
    syncConflictToolbar(d);
    const html = conflictCardsHtml(append ? d.rows || [] : S.conf.rows || []);
    const host = $("#ag-conflist");
    host.classList.remove("ag-stale");
    if (append && html) host.insertAdjacentHTML("beforeend", html);
    else host.innerHTML = html || `<div class="ag-empty">${esc(
      S.status === "open" ? "Nothing open here for the selected coders."
      : S.status === "settled" ? "Nothing settled here yet." : "No disagreements here.")}</div>`;
    S.shown += (d.rows || []).length;
    renderConflictTail(d);
    $("#ag-hint").textContent = "";
    if (!append) {
      if (byField) {
        const first = agCards()[0];
        if (first) await activateCase(first, { scroll: false });
        else { S.study = ""; await loadViewer(); }
      } else {
        // Only (re)load the paper when the study actually changed, so advancing
        // through conflicts never resets the PDF's scroll position.
        if (S.viewerStudy !== S.study) await loadViewer();
        if (S.fast) await activateCase(openCards()[0]);
      }
    }
  }

  const inStatus = (f) => S.status === "open" ? f.open > 0 : S.status === "settled" ? f.settled > 0
    : f.open + f.settled + (f.rater_only || 0) > 0;

  function syncConflictToolbar(d) {
    const byStudy = S.group === "study";
    const full = S.scope === "fulltext" && byStudy && !!S.study && !!d;
    const maj = $("#ag-bulk-majority");
    const why = $("#ag-bulk-why");
    const done = $("#ag-study-done");
    const n = (d && d.majority_available) || 0;
    if (maj) {
      maj.hidden = !full;
      maj.disabled = !n || !!S.locked;
      maj.textContent = n ? `Settle majority (${n})` : "Settle majority";
      maj.title = n ? "Give each open conflict of this paper the value most selected coders chose"
        : "No open conflict here has a majority that may be applied automatically";
    }
    if (why) {
      why.hidden = !full || !!n;
      why.textContent = "no majority to apply";
    }
    if (done) {
      done.hidden = !full;
      const st = d && d.study_status && d.study_status.status === "complete";
      done.textContent = st ? "Reopen paper" : "Mark complete";
      done.dataset.complete = st ? "1" : "0";
    }
    const sel = $("#ag-status");
    if (sel && sel.value !== S.status) sel.value = S.status;
    const count = $("#ag-confcount");
    if (count) {
      const what = S.status === "all" ? "conflicts" : S.status;
      count.textContent = d ? `${num(d.total)} ${what} ${byStudy ? "in this " + (S.scope === "abstract" ? "record" : "paper") : "in this field"}` : "";
      count.className = "ag-badge" + (d && d.total && S.status === "open" ? " warn" : "");
      count.hidden = !d;
    }
    const t = (d && d.totals) || null;
    const cnt = $("#ag-totcounts");
    if (cnt) {
      cnt.innerHTML = !t ? "" : `<span class="lead">All ${S.scope === "abstract" ? "records" : "papers"}:</span>` +
        `<span class="ag-badge${t.open ? " warn" : ""}" title="The coders disagree and nothing has been decided">${num(t.open)} open</span>` +
        `<span class="ag-badge ok" title="Decided here, or the consensus coding already holds a value">${num(t.settled)} settled</span>` +
        (S.scope === "fulltext"
          ? `<span class="ag-badge" title="The row exists only in a coder's file, so there is nothing to settle it into">${num(t.rater_only)} not in consensus</span>`
          : "");
    }
    const unit = S.scope === "abstract" ? "Records" : "Papers";
    const head = $("#ag-studyhead");
    if (head) {
      head.firstChild.textContent = unit + " ";
      head.hidden = !byStudy;
      $("#ag-studies").hidden = !byStudy;
    }
    $('#ag-group [data-aggroup="study"]').textContent = S.scope === "abstract" ? "By record" : "By paper";
    const list = $("#ag-toggle-list");
    if (list) list.textContent = (byStudy ? (labelForStudy(S.study) || `${unit} & fields`) : "Fields") + " ▾";
  }

  const labelForStudy = (key) => {
    const s = S.studies.find((x) => x.key === key);
    return s ? s.label || s.key : key;
  };

  function renderConflictTail(d) {
    const tail = $("#ag-conftail");
    if (!tail) return;
    if (S.shown < d.total) {
      tail.innerHTML = `<button class="btn" id="ag-more">Load more (${S.shown} of ${num(d.total)})</button>`;
      $("#ag-more").addEventListener("click", () => loadConflicts({ append: true }));
    } else {
      tail.innerHTML = "";
    }
  }

  function renderFieldList(d) {
    const byField = S.group === "field";
    const fields = (d.fields || []).filter(inStatus);
    fields.sort((a, b) => (b.open - a.open) || a.label.localeCompare(b.label));
    const totalOpen = fields.reduce((n, f) => n + f.open, 0);
    const totalSettled = fields.reduce((n, f) => n + f.settled, 0);
    const item = (name, label, open, settled, active) =>
      `<button class="ag-fieldbtn${active ? " active" : ""}" data-field="${esc(name)}" title="${esc(label)}">
        <span class="grow">${esc(label)}</span>` +
      `<span class="cnt${open ? "" : " zero"}" title="open">${num(open)}</span>` +
      (settled ? `<span class="cnt settled" title="settled">${num(settled)}</span>` : "") + `</button>`;
    let html = byField ? "" : item("", "All fields", totalOpen, totalSettled, !S.field);
    if (byField) {
      html += fields.map((f) => item(f.name, f.label, f.open, f.settled, S.field === f.name)).join("");
    } else {
      const groups = {};
      fields.forEach((f) => { (groups[f.group] = groups[f.group] || []).push(f); });
      Object.keys(groups).sort().forEach((g) => {
        html += `<div class="ag-fieldgrp">${esc(g)}</div>`;
        groups[g].forEach((f) => { html += item(f.name, f.label, f.open, f.settled, S.field === f.name); });
      });
    }
    $("#ag-fields").innerHTML = html;
    const fc = $("#ag-fieldcount");
    if (fc) fc.textContent = String(fields.length);
  }

  function renderStudyList() {
    const host = $("#ag-studies");
    const count = $("#ag-studycount");
    if (count) count.textContent = String(S.studies.length);
    if (!host) return;
    if (!S.studies.length) {
      host.innerHTML = `<div class="ag-empty">${S.status === "settled" ? "Nothing settled yet." : "No conflicts."}</div>`;
      return;
    }
    host.innerHTML = S.studies.map((s) => {
      const act = s.key === S.study ? " active" : "";
      const done = s.status === "complete" ? " done" : "";
      return `<button type="button" class="ag-studybtn${act}${done}" data-study="${esc(s.key)}" title="${esc(s.label || s.key)}">` +
        `<span class="t">${esc(s.label || s.key)}</span>` +
        (s.n_open ? `<span class="n">${s.n_open}<i>open</i></span>` : "") +
        (s.n_settled ? `<span class="n settled">${s.n_settled}<i>settled</i></span>` : "") +
        `</button>`;
    }).join("");
  }

  // ------------------------------------------- LLM excluded, raters would include
  async function loadLlmExcluded() {
    const host = $("#ag-llmexcl");
    if (!host) return;
    if (S.scope !== "abstract") { host.hidden = true; host.innerHTML = ""; return; }
    host.hidden = false;
    host.innerHTML = `<p class="an-note">Loading…</p>`;
    try {
      renderLlmExcluded(await api("api/agreement/abstract/llm-excluded?" +
        new URLSearchParams({ exclude: excludeParam() })));
    } catch (e) {
      host.innerHTML = `<div class="ag-empty">Could not load the list: ${esc(e.message)}</div>`;
    }
  }

  function renderLlmExcluded(d) {
    const host = $("#ag-llmexcl");
    if (!host || S.scope !== "abstract") return;
    const rows = (d && d.rows) || [];
    host.innerHTML = `<details class="ag-llmexcl"><summary>AI excluded, a coder would include <span class="pill">${rows.length}</span></summary>` +
      (rows.length ? `<div class="ag-llmexcl-list">${rows.map((r) => `
        <div class="ag-llmexcl-row">
          <div class="ag-llmexcl-info">
            <div class="t" title="${esc(r.title || r.key)}">${esc(r.title || r.key)}</div>
            <div class="m">${esc([r.year, "include: " + (r.include_raters || []).join(", ")].filter(Boolean).join(" · "))}</div>
          </div>
          <button class="btn icon" data-act="open-screen" data-uid="${esc(r.key)}" title="Open in screening" aria-label="Open in screening">${icon("i-list")}</button>
        </div>`).join("")}</div>` : `<p class="an-note">None.</p>`) + `</details>`;
  }

  function openInScreening(uid) {
    const id = String(uid || "").trim();
    if (!id) return;
    const tab = document.querySelector('.viewtab[data-view="screening"]');
    if (tab && !tab.classList.contains("active")) tab.click();
    window.dispatchEvent(new CustomEvent("cs:screen-open", { detail: { uid: id } }));
  }

  // ---------------------------------------------------------------- cards
  const caseKey = (r) => [r.key, r.case_id, r.field].join("\u0001");

  function chipHtml(r, who, value, i, extra = "") {
    const name = who === "LLM/base" ? "AI screen" : who;
    const inner = (S.fast && !r.rater_only && i !== null ? `<span class="k">${i + 1}</span>` : "") +
      `<span class="who">${esc(name)}</span><b>${esc(labelOf(r, value))}</b>`;
    if (r.rater_only) return `<span class="ag-chip static">${inner}</span>`;
    const maj = !r.settled && r.majority && r.majority === value;
    return `<button type="button" class="ag-chip${maj ? " majority" : ""}${extra}" data-act="set" data-value="${esc(value)}"` +
      ` title="Settle with ${esc(name)}'s value${maj ? " (the majority)" : ""}">${inner}</button>`;
  }

  function pickerHtml(r) {
    if (r.rater_only) return "";
    let control;
    if (!r.multi && (r.levels || []).length) {
      control = `<select class="select ag-levelsel" aria-label="Another value"><option value="" selected>— choose —</option>` +
        r.levels.map((l) => `<option value="${esc(l)}">${esc(labelOf(r, l))}</option>`).join("") + `</select>`;
    } else {
      control = `<input class="input ag-leveltext" placeholder="Several values: a + b" spellcheck="false" aria-label="Another value">`;
    }
    return `<div class="ag-levels">${control}<button type="button" class="btn ag-levelset" data-act="set" disabled>Settle</button></div>`;
  }

  function cardHtml(r) {
    const settledVal = r.resolution || r.master_value || "";
    const dv = r.dv_name ? ` · ${r.dv_name}` : (r.dv_index !== null && r.dv_index !== undefined ? ` · outcome ${r.dv_index + 1}` : "");
    const expanded = S.expanded.has(caseKey(r));
    const attrs = `data-key="${esc(r.key)}" data-study="${esc(r.study_id)}" data-case="${esc(r.case_id || "")}"` +
      ` data-dv="${r.dv_index === null || r.dv_index === undefined ? "" : r.dv_index}" data-dvname="${esc(r.dv_name || "")}"` +
      ` data-field="${esc(r.field)}" data-label="${esc(r.field_label || r.field)}" data-ck="${esc(caseKey(r))}"`;
    const proof = r.source_quote
      ? `<blockquote class="ag-proof"><span class="ag-proof-tag">p. ${esc(r.source_page || "?")}${r.source_coder ? ` · quoted by ${esc(r.source_coder)}` : ""}</span>${esc(r.source_quote)}</blockquote>`
      : "";
    const chips = Object.entries(r.values || {}).map(([who, val], i) => chipHtml(r, who, val, i)).join("");
    // in the field queue each card names its paper (an abstract record by its title)
    const where = S.scope === "abstract" ? labelForStudy(r.key) : r.key;
    const badges = (r.rater_only ? ` <span class="ag-badge" title="Only in a coder's file: there is no consensus row to settle into">not in consensus</span>` : "") +
      (r.settled && r.applied === false && r.apply_note
        ? ` <span class="ag-badge warn" title="${esc(r.apply_note)}">recorded, not written to consensus</span>` : "");

    if (r.settled) {
      const by = r.settled_by ? `by ${r.settled_by}` : "already in consensus";
      return `<div class="ag-confcard settled${expanded ? " expanded" : ""}" ${attrs} data-settled="1">
        <div class="ag-line">
          <button type="button" class="ag-expand" data-act="expand" aria-expanded="${expanded}" title="${expanded ? "Hide" : "Show"} the coders' values">
            <span class="tick">✓</span>
            <span class="what">${S.group === "field" ? `<b>${esc(where)}</b> · ` : ""}${esc(r.field_label)}${esc(dv)}</span>
            <span class="val">${esc(labelOf(r, settledVal))}</span>
            <span class="by">${esc(by)}</span>
          </button>
          ${r.settled_by ? `<button type="button" class="btn ag-undo" data-act="clear" title="Remove this decision and restore what was there before">Undo</button>` : ""}
        </div>${badges}
        ${expanded ? `${proof}<div class="ag-values">${chips}</div>${pickerHtml(r)}` : ""}
      </div>`;
    }
    return `<div class="ag-confcard${r.rater_only ? " rateronly" : ""}" ${attrs}>
        <div class="ag-confhead">
          ${S.group === "field" ? `<span class="sid">${esc(where)}${S.scope === "abstract" ? "" : ` · ${esc(r.study_id)}`}</span>` : ""}
          <span class="fld">${esc(r.field_label)}${esc(dv)}${badges}</span>
        </div>
        ${proof}
        <div class="ag-values">${chips}</div>
        ${pickerHtml(r)}
      </div>`;
  }

  function conflictCardsHtml(rows) {
    if (!rows.length) return "";
    if (S.group === "field") return rows.map(cardHtml).join("");
    // Multiple experiments per paper: group the cards by Study_ID so every
    // experiment gets its own section instead of one undifferentiated list.
    const groups = new Map();
    rows.forEach((r) => {
      const sid = r.study_id || r.key;
      if (!groups.has(sid)) groups.set(sid, []);
      groups.get(sid).push(r);
    });
    const ordered = [...groups.entries()].sort((a, b) => String(a[0]).localeCompare(String(b[0]), undefined, { numeric: true }));
    return ordered.map(([sid, list]) => {
      const nSettled = list.filter((r) => r.settled).length;
      const nOpen = list.filter((r) => !r.settled && !r.rater_only).length;
      const head = S.scope === "abstract" ? labelForStudy(sid) : sid;
      return `<div class="ag-exphead"><span>${esc(head)}</span><span class="cnts">` +
        (nOpen ? `<span class="cnt">${nOpen} open</span>` : "") +
        (nSettled ? `<span class="cnt settled">${nSettled} settled</span>` : "") +
        `</span></div>` + list.map(cardHtml).join("");
    }).join("");
  }

  function rerenderCards() {
    const host = $("#ag-conflist");
    if (!host || !S.conf) return;
    const activeKey = $("#ag-conflist .ag-confcard.active")?.dataset.ck;
    const html = conflictCardsHtml(S.conf.rows || []);
    if (html) host.innerHTML = html;
    if (activeKey) agCards().forEach((c) => c.classList.toggle("active", c.dataset.ck === activeKey));
  }

  // ---------------------------------------------------------------- fast mode
  const agCards = () => $$("#ag-conflist .ag-confcard");
  const openCards = () => agCards().filter((c) => !c.dataset.settled && !c.classList.contains("rateronly"));
  const viewerShown = () => { const v = $("#ag-viewer"); return !!v && v.offsetParent !== null; };

  async function activateCase(card, { scroll = true } = {}) {
    if (!card) return;
    agCards().forEach((c) => c.classList.toggle("active", c === card));
    if (scroll) { try { card.scrollIntoView({ block: "nearest", behavior: "smooth" }); } catch { /* ignore */ } }
    if (S.group === "field" && card.dataset.key !== S.study) {
      S.study = card.dataset.key;
      resetAgFind();
      await holdStudyLock();
    }
    if (S.viewerStudy !== S.study) await loadViewer();
    if (S.scope !== "fulltext" || !viewerShown()) return;
    await ensurePdfViewer();
    await locateCase(card);
  }

  async function ensurePdfViewer() {
    if (S.scope !== "fulltext" || !S.study) return false;
    if (S.viewer !== "pdf") {
      S.viewer = "pdf";
      syncViewerSeg();
      await loadViewer();
    }
    if (!agWrap() && S.pages == null) await loadViewer();
    return !!agWrap();
  }

  // Terms that locate a field's evidence in the paper (mirrors the coding tab's
  // coder mode).  The rater values are tried after these, then the label.
  const AG_LOCATE = {
    Intervention_Type: ["intervention", "training", "treatment"],
    N_Recruited: ["recruit", "participants", "enrolled"],
    N_Analyzed: ["analy", "final sample", "excluded"],
    N_Reported_Per_Condition: ["participants", "per condition"],
    N_Inference_Method: ["inferred", "estimated"],
    Setting: ["online", "laborator", "classroom", "field"],
    Country: ["countr", "nationwide"],
    Age_Group: ["students", "adults", "age"],
    Age_Reported_As: ["mean age", "years old"],
    Gender_Reported_As: ["female", "male", "gender"],
    control_group_type: ["control group", "control condition", "placebo"],
    within_between: ["between-subjects", "within-subjects", "randomly assigned"],
    unit_of_analysis: ["participants", "items"],
    Modality: ["video", "game"],
    Stimuli: ["headlines", "claims", "stimuli"],
    Synthetic: ["synthetic", "real"],
    Intervention_Duration: ["minutes", "duration", "session"],
    Attention_Cues: ["attention", "warning"],
    Publication: ["published", "journal"],
    dv_domain: ["accuracy", "credibility", "sharing", "belief"],
    veracity: ["true", "false", "fake", "real"],
    contrast_type: ["between-subjects", "within-subjects"],
    dv_polarity: ["reverse", "reverse-coded", "higher"],
    eligible_primary: ["primary outcome", "main outcome", "preregister"],
    score_types: ["accuracy", "belief", "discrimination", "confidence"],
    timepoint: ["posttest", "follow-up", "baseline"],
  };

  async function locateCase(card) {
    if (!agFind || !agWrap()) return;
    agClearMarks();
    // Prefer the coder-recorded proof location (green mark) over a keyword
    // search (blue hit) when the conflict carries a saved source span.
    const row = (S.conf && Array.isArray(S.conf.rows))
      ? S.conf.rows.find((r) => r.key === card.dataset.key
          && String(r.case_id || "") === String(card.dataset.case || "")
          && r.field === card.dataset.field)
      : null;
    const rects = row && Array.isArray(row.source_rects) ? row.source_rects : [];
    const page = row ? row.source_page : null;
    if (page && rects.length) {
      await agEnsurePage(page);
      const w = agWrap();
      const img = w && w.querySelector(`.pdf-page[data-page="${page}"]`);
      if (img) {
        agClearMarks();
        const w = agWrap();
        const layer = document.createElement("div");
        layer.className = "pdf-marklayer";
        w.appendChild(layer);
        rects.forEach((r) => {
          if (!Array.isArray(r) || r.length < 4) return;
          const d = document.createElement("div");
          d.className = "pdf-mark active";
          d.style.left = (img.offsetLeft + r[0] * img.offsetWidth) + "px";
          d.style.top = (img.offsetTop + r[1] * img.offsetHeight) + "px";
          d.style.width = Math.max(3, (r[2] - r[0]) * img.offsetWidth) + "px";
          d.style.height = Math.max(3, (r[3] - r[1]) * img.offsetHeight) + "px";
          layer.appendChild(d);
        });
        w.scrollTop = Math.max(0, img.offsetTop + (rects[0][1] || 0) * img.offsetHeight - 90);
        S.page = page;
        const pi = $("#ag-page-input");
        if (pi) pi.value = page;
        if (agFind) agFind.reset();
        return;
      }
    }
    // Fall back to keyword search (blue) when no saved proof location.  The find
    // bar is not opened: a card is also activated automatically, and opening it
    // would take the keyboard focus away from the card.
    const field = card.dataset.field || "";
    const terms = [];
    (AG_LOCATE[field] || []).forEach((t) => terms.push(t));
    card.querySelectorAll(".ag-chip b").forEach((b) => terms.push(b.textContent));
    if (card.dataset.label) terms.push(card.dataset.label);
    const seen = new Set();
    const inp = $("#ag-find");
    let hit = "";
    for (const raw of terms) {
      const t = String(raw || "").trim();
      if (t.length < 3) continue;
      const k = t.toLowerCase();
      if (seen.has(k)) continue;
      seen.add(k);
      const n = await agFind.search(t, true);
      if (n) { hit = t; break; }
    }
    if (!hit && terms.length) {
      hit = String(terms[0]).trim();
      await agFind.search(hit, true);
    }
    if (inp && hit) inp.value = hit;
  }

  function setFast(on) {
    S.fast = !!on;
    const b = $("#ag-fast");
    if (b) b.setAttribute("aria-pressed", S.fast ? "true" : "false");
    document.body.classList.toggle("ag-fast", S.fast);
    if (S.tab !== "conflicts") { if (S.fast) setTab("conflicts"); return; }
    rerenderCards();
    if (S.fast) { activateCase(openCards()[0]); }
    else agCards().forEach((c) => c.classList.remove("active"));
  }

  /* Keys settle only in Fast resolve, and only an open conflict that is
     visibly selected: never a default, never on key repeat. */
  function fastKeydown(e) {
    if (e.key === "Escape") closeInfo();
    if (!S.fast || window.CS.currentView() !== "agreement" || S.tab !== "conflicts") return;
    if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
    const t = e.target;
    const card = $("#ag-conflist .ag-confcard.active");
    if (t && t.classList && t.classList.contains("ag-levelsel")) {
      if (e.key === "Enter" && t.value && !e.repeat) { e.preventDefault(); resolveCard(t.closest(".ag-confcard"), t.value); }
      return;
    }
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    // Tab / Shift+Tab move between conflicts (Shift+Tab = previous).
    if (e.key === "Tab") {
      const cards = openCards();
      if (!cards.length) return;
      e.preventDefault();
      let idx = card ? cards.indexOf(card) : -1;
      idx = e.shiftKey ? (idx <= 0 ? cards.length - 1 : idx - 1)
                      : (idx >= cards.length - 1 ? 0 : idx + 1);
      activateCase(cards[idx]);
      return;
    }
    if (!card || card.dataset.settled || card.classList.contains("rateronly") || e.repeat) return;
    if (/^[1-9]$/.test(e.key)) {
      const chips = card.querySelectorAll("button.ag-chip[data-value]");
      const chip = chips[Number(e.key) - 1];
      if (chip) { e.preventDefault(); resolveCard(card, chip.dataset.value); }
      return;
    }
    // Enter on a focused button is that button's own click.
    if (e.key === "Enter" && !(t && t.tagName === "BUTTON")) {
      const sel = card.querySelector(".ag-levelsel");
      if (sel && sel.value) { e.preventDefault(); resolveCard(card, sel.value); }
    }
  }

  // ---------------------------------------------------------------- viewer
  function syncViewerSeg() {
    $$("#ag-viewerseg button").forEach((b) => {
      const v = b.dataset.agviewer;
      const avail = S.scope === "abstract" ? v === "abstract" : v !== "abstract";
      b.hidden = !avail;
      b.classList.toggle("active", v === S.viewer);
    });
    const link = $("#ag-open-pdf");
    if (link) {
      const ok = S.scope === "fulltext" && !!S.study;
      link.hidden = !ok;
      if (ok) link.href = `paper/${encodeURIComponent(S.study)}`;
    }
    const findWrap = $("#ag-find-wrap");
    if (findWrap) findWrap.hidden = !(S.scope === "fulltext" && S.viewer === "pdf" && !!S.study);
    agRenderControls();
  }

  /* in-PDF search for the agreement viewer */
  let agFind = null, agFindToggle = null;

  /* make sure a hit page is actually rendered before painting highlights */
  function agEnsurePage(n) {
    const w = agWrap();
    const img = w && w.querySelector(`.pdf-page[data-page="${n}"]`);
    if (img) {
      if (!img.getAttribute("src") && img.dataset.src) img.setAttribute("src", img.dataset.src);
      agEnsureSpans(Number(img.dataset.page));
    }
    return new Promise((resolve) => {
      if (!img) { resolve(); return; }
      if (img.complete && img.naturalWidth) { if (agFind) agFind.refresh(); resolve(); return; }
      let done = false;
      const to = setTimeout(() => { if (!done) { done = true; if (agFind) agFind.refresh(); resolve(); } }, 1500);
      img.addEventListener("load", () => { if (!done) { done = true; clearTimeout(to); if (agFind) agFind.refresh(); resolve(); } }, { once: true });
      img.addEventListener("error", () => { if (!done) { done = true; clearTimeout(to); resolve(); } }, { once: true });
    });
  }

  function initAgFind() {
    if (agFind || !window.PdfSearch) return;
    agFindToggle = window.PdfSearch.bindToggle("ag-find");
    agFind = window.PdfSearch.create({
      getWrap: () => $("#ag-viewer-body .pdf-scroll"),
      getInput: () => $("#ag-find"),
      getCount: () => $("#ag-find-count"),
      getPrev: () => $("#ag-find-prev"),
      getNext: () => $("#ag-find-next"),
      fetch: (q) => api(`api/pdfsearch/${encodeURIComponent(S.study)}?q=${encodeURIComponent(q)}`),
      ensurePage: (p) => agEnsurePage(p),
    });
  }

  function resetAgFind() {
    const i = $("#ag-find"); if (i) i.value = "";
    if (agFind) agFind.reset();
    if (agFindToggle) agFindToggle.reset();
  }

  /* ---- server-rendered PDF pages, on par with the coding viewer ---- */
  let agObserver = null, agScrollHandler = null, agWheelHandler = null, agScrollTimer = null;

  function agWrap() { return $("#ag-viewer-body .pdf-scroll"); }

  function agClearMarks() {
    const w = agWrap();
    if (w) w.querySelectorAll(":scope > .pdf-marklayer").forEach((n) => n.remove());
  }

  function agTeardownPdf() {
    if (agObserver) { agObserver.disconnect(); agObserver = null; }
    const w = agWrap();
    if (w && agScrollHandler) w.removeEventListener("scroll", agScrollHandler);
    agScrollHandler = null;
    if (w && agWheelHandler) w.removeEventListener("wheel", agWheelHandler);
    agWheelHandler = null;
    clearTimeout(agScrollTimer);
  }

  function agRenderControls() {
    const box = $("#ag-pdf-controls");
    if (!box) return;
    const ok = S.scope === "fulltext" && S.viewer === "pdf" && !!S.study && !!S.pages;
    box.hidden = !ok;
    const pi = $("#ag-page-input");
    if (pi) {
      pi.value = S.page;
      if (S.pages) { pi.max = S.pages; pi.disabled = false; }
      else { pi.removeAttribute("max"); pi.disabled = true; }
    }
    const tot = $("#ag-page-total");
    if (tot) tot.textContent = S.pages ? S.pages : "–";
    const ft = $("#ag-fit-toggle");
    if (ft) ft.setAttribute("aria-pressed", S.fit ? "true" : "false");
  }

  function agScrollToPage(n) {
    const w = agWrap();
    if (!w) return;
    const img = w.querySelector(`.pdf-page[data-page="${n}"]`);
    if (img) w.scrollTop = Math.max(0, img.offsetTop - 6);
  }

  function agApplyFit() {
    const w = agWrap();
    if (!w) return;
    w.classList.toggle("fit", S.fit);
    w.classList.toggle("zoom", !S.fit);
    const s = S.pageSize;
    if (s && s.w) w.style.setProperty("--pdf-100-w", Math.round(s.w * 96 / 72 * (S.zoom || 1)) + "px");
    agRenderControls();
    requestAnimationFrame(() => { if (agFind) agFind.refresh(); agPositionTextLayers(); });
  }

  /* ---- selectable text: a transparent layer over each rendered page ---- */
  function agEnsureSpans(n) {
    if (S.spans[n]) return;
    S.spans[n] = "loading";
    api(`api/pdftext/${encodeURIComponent(S.study)}/${n}.json`)
      .then((d) => { S.spans[n] = (d && d.spans) || []; agAddTextLayer(n); })
      .catch(() => { S.spans[n] = []; });
  }

  function agAddTextLayer(n) {
    const spans = S.spans[n];
    if (!spans || spans === "loading" || !spans.length) return;
    const w = agWrap();
    if (!w) return;
    const old = w.querySelector(`:scope > .pdf-textlayer[data-page="${n}"]`);
    if (old) old.remove();
    const layer = document.createElement("div");
    layer.className = "pdf-textlayer";
    layer.dataset.page = String(n);
    spans.forEach((s) => {
      const sp = document.createElement("span");
      sp.className = "pdf-word";
      sp.textContent = String(s[4]).replace(/\s+$/, "") + " ";
      sp.style.left = (s[0] * 100) + "%";
      sp.style.top = (s[1] * 100) + "%";
      sp.style.width = Math.max(0.2, (s[2] - s[0]) * 100) + "%";
      sp.style.height = Math.max(0.2, (s[3] - s[1]) * 100) + "%";
      sp.style.fontSize = Math.max(0.004, (s[3] - s[1])) + "em";
      layer.appendChild(sp);
    });
    w.appendChild(layer);
    agPositionTextLayers();
  }

  function agPositionTextLayers() {
    const w = agWrap();
    if (!w) return;
    const imgs = {};
    w.querySelectorAll(".pdf-page[data-page]").forEach((img) => { imgs[img.dataset.page] = img; });
    w.querySelectorAll(":scope > .pdf-textlayer").forEach((layer) => {
      const img = imgs[layer.dataset.page];
      if (!img || !img.offsetWidth || !img.offsetHeight) return;
      layer.style.left = img.offsetLeft + "px";
      layer.style.top = img.offsetTop + "px";
      layer.style.width = img.offsetWidth + "px";
      layer.style.height = img.offsetHeight + "px";
      layer.style.fontSize = img.offsetHeight + "px";
    });
  }

  function agMountPdf() {
    agTeardownPdf();
    const host = $("#ag-viewer-body");
    host.classList.add("pdf-mode");
    const wrap = document.createElement("div");
    wrap.className = "pdf-scroll" + (S.fit ? " fit" : " zoom");
    const s = S.pageSize;
    if (s && s.w) {
      wrap.style.setProperty("--pdf-100-w", Math.round(s.w * 96 / 72 * (S.zoom || 1)) + "px");
      wrap.style.setProperty("--pdf-ratio", `${s.w} / ${s.h}`);
    }
    host.innerHTML = "";
    host.appendChild(wrap);

    agWheelHandler = (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const step = e.deltaY < 0 ? 0.05 : -0.05;
      if (S.fit) {
        const img = wrap.querySelector(".pdf-page");
        const ss = S.pageSize;
        const base = ss && ss.w ? ss.w * 96 / 72 : 0;
        if (img && base > 0 && img.offsetWidth) S.zoom = img.offsetWidth / base;
        S.fit = false;
      }
      S.zoom = Math.min(3, Math.max(0.5, (S.zoom || 1) + step));
      agApplyFit();
    };
    wrap.addEventListener("wheel", agWheelHandler, { passive: false });

    const io = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (!en.isIntersecting) return;
        const img = en.target;
        const src = img.dataset.src;
        if (src && !img.getAttribute("src")) img.setAttribute("src", src);
        agEnsureSpans(Number(img.dataset.page));
      });
    }, { root: wrap, rootMargin: "1500px 0px" });
    agObserver = io;
    S.spans = {};

    for (let n = 1; n <= S.pages; n += 1) {
      const img = document.createElement("img");
      img.className = "pdf-page";
      img.dataset.page = String(n);
      img.dataset.src = `pageimg/${encodeURIComponent(S.study)}/${n}.png?scale=2`;
      img.alt = `Page ${n}`;
      img.decoding = "async";
      if (s && s.w) img.style.aspectRatio = `${s.w} / ${s.h}`;
      img.addEventListener("error", () => img.classList.add("page-error"));
      io.observe(img);
      wrap.appendChild(img);
    }

    agScrollHandler = () => {
      const w = agWrap();
      if (!w) return;
      clearTimeout(agScrollTimer);
      agScrollTimer = setTimeout(() => {
        const top = w.scrollTop;
        let current = S.page;
        w.querySelectorAll(".pdf-page").forEach((img) => {
          if (img.offsetTop <= top + 30) current = Number(img.dataset.page);
        });
        if (current !== S.page) { S.page = current; agRenderControls(); }
      }, 120);
    };
    wrap.addEventListener("scroll", agScrollHandler);
    requestAnimationFrame(() => {
      agScrollToPage(S.page);
      if (agFind) agFind.refresh();
      agPositionTextLayers();
    });
  }

  async function loadViewer() {
    const host = $("#ag-viewer-body");
    if (!host) return;
    S.viewerStudy = S.study;
    if (S.scope === "abstract") S.viewer = "abstract";
    else if (!S.viewer || S.viewer === "abstract") S.viewer = "pdf";
    syncViewerSeg();
    if (!S.study) {
      S.pages = null;
      host.classList.remove("pdf-mode");
      host.innerHTML = `<p class="side-hint" style="padding:16px">Select a study to read it here.</p>`;
      agRenderControls();
      return;
    }
    if (S.scope === "abstract") {
      S.pages = null;
      host.classList.remove("pdf-mode");
      host.innerHTML = `<p class="side-hint" style="padding:16px">Loading abstract…</p>`;
      try {
        const want = S.study;
        const d = await api(`api/screening/abstract/${encodeURIComponent(want)}`);
        if (want !== S.study || S.scope !== "abstract") return;
        const rec = d.record || {};
        host.innerHTML = `<article class="ag-abs">` +
          `<h2 class="ag-abs-title">${esc(rec.title || "(no title)")}</h2>` +
          `<p class="ag-abs-sub">${esc([rec.authors, rec.year, rec.source].filter(Boolean).join(" · ") || "—")}</p>` +
          `<p class="ag-abs-text">${esc(rec.abstract || "(no abstract)")}</p></article>`;
      } catch (e) {
        host.innerHTML = `<div class="ag-empty">Could not load the abstract: ${esc(e.message)}</div>`;
      }
      return;
    }
    if (S.viewer === "pdf") {
      host.classList.add("pdf-mode");
      host.innerHTML = `<p class="side-hint" style="padding:16px">Loading PDF…</p>`;
      try {
        const want = S.study;
        const info = await api(`api/pdfinfo/${encodeURIComponent(want)}`);
        if (want !== S.study || S.scope !== "fulltext" || S.viewer !== "pdf") return;
        S.pages = info.pages || 0;
        S.pageSize = info.size || null;
        if (!S.pages) {
          host.innerHTML = `<div class="ag-empty">No PDF available.</div>`;
          agRenderControls();
          return;
        }
        agMountPdf();
      } catch (e) {
        S.pages = null;
        host.innerHTML = `<div class="ag-empty">Could not load the PDF: ${esc(e.message)}</div>`;
      }
      agRenderControls();
      return;
    }
    S.pages = null;
    host.classList.remove("pdf-mode");
    host.innerHTML = `<p class="side-hint" style="padding:16px">Loading text…</p>`;
    try {
      const want = S.study;
      const d = await api(`api/text/${encodeURIComponent(want)}`);
      if (want !== S.study || S.scope !== "fulltext" || S.viewer !== "text") return;
      host.innerHTML = d.text
        ? `<pre class="text ag-text">${esc(d.text)}</pre>`
        : `<div class="ag-empty">No extracted text for this study.</div>`;
    } catch (e) {
      host.innerHTML = `<div class="ag-empty">Could not load the text: ${esc(e.message)}</div>`;
    }
  }

  // ---------------------------------------------------------------- writing
  /* A toast with an Undo button, long enough to reach it. */
  function undoToast(message, sub, undo) {
    const host = document.getElementById("toasts");
    if (!host) return;
    host.querySelectorAll(".ag-toast").forEach((n) => n.remove());
    const t = document.createElement("div");
    t.className = "toast ok ag-toast";
    t.innerHTML = `${icon("i-check")}<div class="grow"><div>${esc(message)}</div>` +
      (sub ? `<div class="sub">${esc(sub)}</div>` : "") + `</div><button type="button">Undo</button>`;
    host.appendChild(t);
    const timer = setTimeout(() => t.remove(), 12000);
    $("button", t).addEventListener("click", () => { clearTimeout(timer); t.remove(); undo(); });
  }

  const resolveUrl = (scope) => scope === "abstract" ? "api/agreement/abstract/resolve" : "api/agreement/resolve";

  /* Clear recorded decisions again (the one undo path: resolve with no value). */
  async function unsettle(scope, bodies) {
    if (S.busy) { toast("Still saving — try again", "err"); return; }
    S.busy = true;
    let done = 0, note = "";
    try {
      for (const body of bodies) {
        const res = await post(resolveUrl(scope), { ...body, master: S.master, value: null });
        note = res.note || note;
        done += 1;
      }
      toast(done === 1 ? "Decision undone" : `${done} decisions undone`, "ok", note);
    } catch (e) {
      toast("Could not undo", "err", String(e.message || e));
    } finally {
      S.busy = false;
    }
    if (S.scope === scope && bodies.length) {
      if (S.group === "study") S.study = bodies[0].key;
      await loadConflicts();
    }
  }

  async function resolveCard(card, value) {
    // a dimmed list is about to be replaced: its cards take no decision
    if (S.busy || !card || $("#ag-conflist").classList.contains("ag-stale")) return;
    const clearing = value === null;
    if (!clearing && !String(value).trim()) return;
    S.busy = true;
    const list = agCards();
    const prevIdx = Math.max(0, list.indexOf(card));
    const scope = S.scope;
    const body = { key: card.dataset.key, study_id: card.dataset.study, field: card.dataset.field,
                   case_id: card.dataset.case || "",
                   dv_index: card.dataset.dv === "" ? null : Number(card.dataset.dv),
                   dv_name: card.dataset.dvname || "" };
    const row = (S.conf?.rows || []).find((r) => caseKey(r) === card.dataset.ck);
    let saved = false;
    try {
      if (card.dataset.key !== S.study) S.study = card.dataset.key;
      await holdStudyLock();
      if (lockedNow()) { S.busy = false; return; }
      const res = await post(resolveUrl(scope), { ...body, master: S.master, value });
      saved = true;
      if (clearing) {
        toast("Decision undone", "ok", res.note || "");
      } else {
        const shown = row ? labelOf(row, value) : value;
        undoToast(`Settled: ${card.dataset.label} = ${shown}`,
          res.applied === false && res.apply_note ? res.apply_note
            : `${scope === "abstract" ? "" : card.dataset.key + " · "}as ${S.master}`,
          () => unsettle(scope, [body]));
      }
    } catch (e) {
      toast(clearing ? "Could not undo" : "Could not settle", "err", String(e.message || e));
    }
    try {
      if (!saved) return;
      S.expanded.delete(card.dataset.ck);
      await loadConflicts();
    } finally {
      S.busy = false;
    }
    if (S.tab === "conflicts" && S.fast) {
      const cards = openCards();
      const next = cards.length ? cards[Math.min(prevIdx, cards.length - 1)] : null;
      if (next) await activateCase(next);
    }
  }

  async function settleMajority() {
    const n = (S.conf && S.conf.majority_available) || 0;
    if (S.busy || S.scope !== "fulltext" || !S.study || !n) return;
    if (lockedNow()) return;
    const key = S.study;
    const ok = await window.CS.confirmDialog("Settle by majority?",
      `${n} open conflict${n === 1 ? "" : "s"} in ${key} will take the value most of the selected coders gave ` +
      `(${activeRaters().join(", ")}). It is written into the consensus coding under the name ${S.master}. ` +
      "Judgement fields are left for you.", `Settle ${n}`);
    if (!ok || S.busy) return;
    S.busy = true;
    let res = null;
    try {
      res = await post("api/agreement/settle-bulk", { master: S.master, key, mode: "majority",
        field: S.field || "", exclude: [...S.exclude] });
    } catch (e) {
      toast("Could not settle", "err", String(e.message || e));
    } finally {
      S.busy = false;
    }
    if (!res) return;
    if (res.settled) {
      undoToast(`Settled ${res.settled} conflict${res.settled === 1 ? "" : "s"} by majority`, key,
        () => unsettle("fulltext", res.entries || []));
    }
    await loadConflicts();
  }

  async function toggleStudyComplete() {
    if (S.busy || S.scope !== "fulltext" || !S.study) return;
    if (lockedNow()) return;
    const key = S.study;
    const btn = $("#ag-study-done");
    const status = (btn && btn.dataset.complete === "1") ? "open" : "complete";
    const open = (S.studies.find((s) => s.key === key) || {}).n_open || 0;
    if (status === "complete" && open) {
      const ok = await window.CS.confirmDialog("Mark complete?",
        `${key} still has ${open} open conflict${open === 1 ? "" : "s"}.`, "Mark complete anyway");
      if (!ok) return;
    }
    const send = (value) => post("api/agreement/study-status",
      { master: S.master, key, status: value, scope: "fulltext", exclude: [...S.exclude] });
    S.busy = true;
    try {
      await send(status);
      undoToast(status === "complete" ? "Paper marked complete" : "Paper reopened", key, async () => {
        try { await send(status === "complete" ? "open" : "complete"); await loadConflicts(); }
        catch (e) { toast("Could not undo", "err", String(e.message || e)); }
      });
    } catch (e) {
      toast("Could not update the paper", "err", String(e.message || e));
    } finally {
      S.busy = false;
    }
    await loadConflicts();
  }

  // ---------------------------------------------------------------- wiring
  function refresh() {
    if (S.tab === "reliability") loadReliability();
    else loadConflicts();
  }

  function setTab(tab) {
    S.tab = tab;
    $$("#ag-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.agtab === tab));
    $("#ag-panel-reliability").hidden = tab !== "reliability";
    $("#ag-panel-conflicts").hidden = tab !== "conflicts";
    $("#ag-hint").textContent = "";
    closeInfo();
    refresh();
  }

  function resetSelection() {
    S.field = "";
    S.study = "";
    S.viewerStudy = null;
    S.pages = null;
    S.page = 1;
    S.expanded.clear();
  }

  async function setScope(scope) {
    if (scope === S.scope) return;
    releaseStudyLock();
    S.scope = scope;
    S.seq += 1;                             // answers still on their way are void
    S.relSeq += 1;
    $$("#ag-scope button").forEach((b) => b.classList.toggle("active", b.dataset.agscope === scope));
    resetSelection();
    S.viewer = "";
    // nothing of the other stage may stay on screen while this one loads
    ["#ag-rel-table", "#ag-kpis", "#ag-rel-warn", "#ag-dv-align", "#ag-conflist", "#ag-studies",
     "#ag-fields", "#ag-raters", "#ag-conftail"].forEach((q) => { $(q).innerHTML = ""; });
    S.conf = null; S.studies = [];
    $("#ag-studycount").textContent = $("#ag-fieldcount").textContent = "–";
    syncConflictToolbar(null);
    await loadViewer();
    try { await loadRaters(); } catch (e) { toast("Could not list the coders", "err", String(e.message || e)); }
    refresh();
    loadLlmExcluded();
  }

  function setNarrow(which) {
    const box = $(".ag-conflicts");
    if (!box) return;
    const on = which ? !box.classList.contains(which) : false;
    box.classList.remove("show-list", "show-viewer");
    if (on) box.classList.add(which);
    $("#ag-toggle-list").setAttribute("aria-expanded", String(box.classList.contains("show-list")));
    const v = $("#ag-toggle-viewer");
    const shown = box.classList.contains("show-viewer");
    v.setAttribute("aria-pressed", String(shown));
    v.textContent = shown ? "Back to conflicts" : "Show paper";
    if (shown) {
      requestAnimationFrame(async () => {
        agApplyFit();
        const card = $("#ag-conflist .ag-confcard.active");
        if (card && S.scope === "fulltext" && await ensurePdfViewer()) await locateCase(card);
      });
    }
  }

  async function boot() {
    try { S.master = localStorage.getItem("cs.master") || ""; } catch { /* ignore */ }
    if (!S.master) S.master = "Master";
    const m = $("#ag-master");
    if (m) m.value = S.master;

    $$("#ag-tabs button").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.agtab)));
    $$("#ag-scope button").forEach((b) => b.addEventListener("click", () => setScope(b.dataset.agscope)));
    $$("#ag-group button").forEach((b) => b.addEventListener("click", () => {
      if (S.group === b.dataset.aggroup) return;
      S.group = b.dataset.aggroup;
      $$("#ag-group button").forEach((x) => x.classList.toggle("active", x === b));
      resetSelection();
      loadConflicts();
    }));
    $("#ag-status")?.addEventListener("change", (e) => {
      S.status = e.target.value;
      S.field = "";                         // the paper stays selected when it still qualifies
      S.expanded.clear();
      loadConflicts();
    });
    $("#ag-fast")?.addEventListener("click", (e) => {
      e.currentTarget.blur();             // so Enter and the number keys go to the card
      setFast(!S.fast);
    });
    $("#ag-bulk-majority")?.addEventListener("click", () => settleMajority());
    $("#ag-study-done")?.addEventListener("click", () => toggleStudyComplete());
    $("#ag-toggle-list")?.addEventListener("click", () => setNarrow("show-list"));
    $("#ag-toggle-viewer")?.addEventListener("click", () => setNarrow("show-viewer"));
    document.addEventListener("keydown", fastKeydown);
    document.addEventListener("click", (e) => {
      const i = e.target.closest(".ag-i");
      if (i) { e.preventDefault(); showInfo(i); }
      else if (!e.target.closest(".ag-pop")) closeInfo();
    });

    initAgFind();

    $("#ag-raters")?.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.reset) resetRaters();
      else toggleRater(b.dataset.rater || "");
    });

    $("#ag-studies")?.addEventListener("click", (e) => {
      const b = e.target.closest(".ag-studybtn");
      if (!b) return;
      S.study = b.dataset.study || "";
      S.field = "";
      S.shown = 0;
      resetAgFind();
      setNarrow("");
      loadConflicts();
    });

    $$("#ag-viewerseg button").forEach((b) => b.addEventListener("click", () => {
      S.viewer = b.dataset.agviewer;
      if (S.viewer !== "pdf") resetAgFind();
      syncViewerSeg();
      loadViewer();
      if (S.viewer === "pdf") requestAnimationFrame(() => { if (agFind) agFind.refresh(); });
    }));

    $("#ag-fields")?.addEventListener("click", (e) => {
      const b = e.target.closest(".ag-fieldbtn");
      if (!b) return;
      S.field = b.dataset.field || "";
      setNarrow("");
      loadConflicts();
    });

    $("#ag-conflist")?.addEventListener("click", (e) => {
      const card = e.target.closest(".ag-confcard");
      if (!card || e.target.closest(".ag-i")) return;
      const act = e.target.closest("[data-act]");
      if (!act) { if (!e.target.closest("select, input")) activateCase(card); return; }
      if (act.dataset.act === "expand") {
        const ck = card.dataset.ck;
        if (S.expanded.has(ck)) S.expanded.delete(ck); else S.expanded.add(ck);
        const opened = S.expanded.has(ck);
        rerenderCards();
        if (opened) activateCase(agCards().find((c) => c.dataset.ck === ck));
        return;
      }
      if (act.classList.contains("ag-levelset")) {
        const sel = card.querySelector(".ag-levelsel");
        const txt = card.querySelector(".ag-leveltext");
        resolveCard(card, sel ? sel.value : (txt ? txt.value.trim() : ""));
        return;
      }
      if (act.dataset.act === "set") resolveCard(card, act.dataset.value);
      else if (act.dataset.act === "clear") resolveCard(card, null);
    });

    // "Settle" is only available once a value has been chosen or typed
    const enableSettle = (e) => {
      const box = e.target.closest(".ag-levels");
      if (!box || !e.target.matches(".ag-levelsel, .ag-leveltext")) return;
      $(".ag-levelset", box).disabled = !e.target.value.trim();
    };
    $("#ag-conflist")?.addEventListener("input", enableSettle);
    $("#ag-conflist")?.addEventListener("change", enableSettle);

    $("#ag-pdf-controls")?.addEventListener("click", (e) => {
      if (e.target.closest("#ag-fit-toggle")) { S.fit = !S.fit; agApplyFit(); }
    });
    $("#ag-page-input")?.addEventListener("change", (e) => {
      const n = Math.max(1, Math.min(S.pages || 1, Number(e.target.value) || 1));
      S.page = n;
      agScrollToPage(n);
      agRenderControls();
    });

    $("#ag-llmexcl")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-act='open-screen']");
      if (b) openInScreening(b.dataset.uid);
    });

    syncConflictToolbar(null);
    renderMaster();
    $("#ag-conflist").innerHTML = `<div class="ag-empty">Loading the codings…</div>`;
    await loadRaters();
    setTab("conflicts");
    loadLlmExcluded();
  }

  async function ensureStarted() {
    if (S.started) return;
    S.started = true;
    try { await boot(); }
    catch (e) {
      const host = $("#ag-conflist");
      if (host) host.innerHTML = `<div class="ag-empty">Could not start the agreement tab: ${esc(e.message || e)}</div>`;
    }
  }

  document.addEventListener("cs:view", (e) => {
    if (e.detail === "agreement") {
      // codings may have changed in another tab: show what the files say now
      if (S.started && !S.busy) { loadRaters().then(refresh).catch(() => {}); }
      else ensureStarted();
    } else {
      closeInfo();
      if (S.lockKey) releaseStudyLock();        // leaving the study's edit session
    }
  });
  function boot2() {
    let saved = "coding";
    try { saved = localStorage.getItem("cs.view") || "coding"; } catch { /* ignore */ }
    if (saved === "agreement") ensureStarted();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot2);
  else boot2();
})();
