/* ============================================================
   Coding Studio — Harmonization tab: the study list

   One compact row per study: how many questions are open, how far the ten
   essential slots are answered, and which pools the study can enter.  The list
   is fetched once (GET /api/coverage?lite=1); search, filter and sort happen
   here.  It is fetched again only after a save or an undo.

   Colours: amber = open, blue = suggested, green = done,
   grey = not applicable.

   The workspace for one study is static/assignment.js.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, api, toast } = window.CS;

  const state = {
    data: null, filter: "all", q: "", sort: "open", dir: 1,
    started: false, loading: false, token: 0, checksOpen: false,
  };

  const FILTERS = [
    ["all", "With a dataset", "Studies whose public dataset is acquired and harmonized.",
      (s) => s.has_dataset],
    ["blocks_sdt", "Not in signal detection",
      "Cannot enter the signal detection (discrimination) pool yet: arm roles, a true/false pair or a 0–1 copy of an outcome is missing.",
      (s) => s.has_dataset && s.blocks_sdt === 1],
    ["blocks_did", "Not in pre-post",
      "Cannot enter the pre-post pool yet: the participant ID, the group column or a 0–1 copy of an outcome is missing.",
      (s) => s.has_dataset && s.blocks_did === 1],
    ["needs_na_verdict", "True/false open",
      "At least one open question about true versus false stories: label the columns, or record that the study has no true/false split.",
      (s) => s.has_dataset && s.needs_na_verdict === 1],
    ["blocks_exclusions_on", "Drop rules missing",
      "The data has the authors' attention or comprehension checks, but no rule says which rows to drop.",
      (s) => s.has_dataset && s.blocks_exclusions_on === 1],
    ["paper_only", "No public dataset", "Included papers without a public dataset: nothing to label here.",
      (s) => !s.has_dataset],
  ];

  const SORTS = {
    open: ["Open questions", (s) => s.open_count],
    study: ["Study name", (s) => s.study_key.toLowerCase()],
    progress: ["Slots answered", (s) => answered(s)],
    weighted: ["Weighted: pool blockers count more", (s) => s.missingness_score],
  };

  // ---------------------------------------------------------------- helpers
  const uiSlots = () => state.data.ui_slots || [];
  const answered = (s) => (s.unchecked ? null
    : uiSlots().filter((m) => !(s.open_by_slot || {})[m.code]).length);
  const day = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined,
    { day: "numeric", month: "short", year: "numeric" }) : "never");
  const plural = (n, one, many) => (n === 1 ? one : many);

  function visible() {
    const flt = (FILTERS.find((f) => f[0] === state.filter) || FILTERS[0])[3];
    const q = state.q.toLowerCase();
    const val = SORTS[state.sort][1];
    const dir = state.dir;
    const rows = (state.data.studies || []).filter(
      (s) => flt(s) && (!q || s.study_key.toLowerCase().includes(q)));
    // studies with nothing open stay at the end of the work-queue orders
    const rank = (s) => (state.sort !== "study" && dir === 1 && !s.open_count && !s.unchecked ? 1 : 0);
    return rows.sort((a, b) => {
      if (rank(a) !== rank(b)) return rank(a) - rank(b);
      const x = val(a), y = val(b);
      if (x !== y) {
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : 1) * dir;
      }
      return a.study_key.localeCompare(b.study_key);
    });
  }

  // ---------------------------------------------------------------- loading
  async function load(force = false) {
    if ((state.data && !force) || (state.loading && !force)) return;
    const token = ++state.token;
    state.loading = true;
    const host = $("#cv-table");
    if (!state.data && host) {
      host.innerHTML = `<div class="cv-loading"><span class="spinner"></span> Reading what every study still needs…</div>`;
    }
    let data;
    try {
      data = await api("api/coverage?lite=1");
    } catch (e) {
      if (token !== state.token) return;
      state.loading = false;
      toast("Could not load the study list", "err", String(e.message || e));
      if (!state.data && host) {
        host.innerHTML = `<div class="empty"><b>Could not load the study list</b>` +
          `<p><button type="button" class="btn" id="cv-retry">Try again</button></p></div>`;
        $("#cv-retry").addEventListener("click", () => load(true));
      }
      return;
    }
    if (token !== state.token) return;
    state.loading = false;
    state.data = data;
    render();
  }

  // ------------------------------------------------------------ headline
  function renderHeadline() {
    const host = $("#cv-funnel");
    if (!host) return;
    const f = (state.data.funnel || {}).pools || {};
    // nothing checked at all: pool counts of zero would be a false statement
    const blind = f.unchecked && f.unchecked === f.datasets;
    host.innerHTML = blind
      ? `<span class="cv-head-main"><b>${esc(f.datasets)}</b> datasets</span>` +
        (state.data.warning ? `<span class="cv-warning" role="status">${esc(state.data.warning)}</span>` : "")
      : `<span class="cv-head-main"><b>${esc(f.any ?? "–")}</b> of ${esc(f.datasets ?? "–")} datasets can enter a pool</span>` +
      `<span title="The intervention-vs-control effect on discrimination (Hedges’ g), pooled across studies."><b class="ok">${esc(f.sdt ?? "–")}</b> signal detection</span>` +
      `<span title="The pretest-to-posttest effect, pooled across studies that measured twice."><b class="ok">${esc(f.did ?? "–")}</b> pre-post</span>` +
      `<span title="The data has author checks, but no rule says which rows to drop."><b class="open">${esc(f.exclusions_on ?? "–")}</b> without drop rules</span>` +
      `<span class="cv-grow"></span>` +
      (f.unchecked ? `<span class="cv-muted" title="Studies the last coverage run does not cover. Open one to check it.">${esc(f.unchecked)} not checked yet</span>` : "") +
      `<span class="cv-muted" title="The pool counts come from the last coverage run; studies you save here are updated at once.">as of ${esc(day(state.data.generated_at))}</span>` +
      (state.data.warning ? `<span class="cv-warning" role="status">${esc(state.data.warning)}</span>` : "");
  }

  // ------------------------------------------------------------ data checks
  const CHECK_WORDS = {
    parity: "A saved label is not in the data",
    stale_key: "A saved label points at a column that no longer exists",
    veracity_of: "A column's name and its true/false label disagree",
    no_flag_01: "A check column was rescaled by mistake",
    exclusions_flag: "A drop rule names a column that is not there",
    conditions_cover: "Arm roles do not match the group values in the data",
  };
  function detailWords(text) {
    return String(text || "")
      .replace(/observed not covered:/g, "in the data without a role:")
      .replace(/codes not observed:/g, "listed but not in the data:")
      .replace(/decoded=/g, "name says ")
      .replace(/sidecar=/g, "label says ");
  }

  function renderChecks() {
    const host = $("#cv-audit");
    if (!host) return;
    const a = state.data.audit || {};
    const parity = a.parity || { ok: 0, bad: 0, n: 0 };
    const findings = a.findings || [];
    const nConf = a.conflicts || 0;
    const nVer = a.needs_veracity || 0;

    let parityCls = "na";
    let parityText = "No confirmed labels yet, so there is nothing to compare with the data";
    if (parity.bad) {
      parityCls = "open";
      parityText = `${parity.bad} ${plural(parity.bad, "study has", "studies have")} a saved label that is not in the data`;
    } else if (parity.n) {
      parityCls = "done";
      parityText = `All ${parity.n} confirmed ${plural(parity.n, "label is", "labels are")} in the data`;
    }

    const summary = [
      findings.length ? `${findings.length} ${plural(findings.length, "finding", "findings")}` : "no findings",
      nConf ? `${nConf} ${plural(nConf, "disagreement", "disagreements")}` : "",
    ].filter(Boolean).join(" · ");

    host.innerHTML =
      `<details class="cv-drawer"${state.checksOpen ? " open" : ""}>` +
      `<summary><b>Data checks</b><span class="cv-dot ${findings.length || nConf ? "open" : "done"}"></span>` +
      `<span>${esc(summary)}</span>` +
      `<span class="cv-muted">last checked ${esc(day(a.checked_at))}</span></summary>` +
      `<div class="cv-checks">` +
      `<p><span class="cv-dot ${parityCls}"></span>${esc(parityText)}.</p>` +
      `<p><span class="cv-dot ${nConf ? "open" : "done"}"></span>` +
      (nConf
        ? `${nConf} ${plural(nConf, "label", "labels")} where a coder disagreed with the existing one.`
        : "No labelling disagreements recorded.") + `</p>` +
      `<p><span class="cv-dot ${nVer ? "open" : "done"}"></span>` +
      (nVer
        ? `<button type="button" class="cv-textbtn" data-showfilter="needs_na_verdict">${nVer} ${plural(nVer, "study has", "studies have")} an open true/false question</button>`
        : "No open true/false question.") + `</p>` +
      (findings.length
        ? `<div class="cv-findlist">` + findings.map((f) =>
          `<button type="button" class="cv-finding" data-key="${esc(f.study_key)}" title="${esc(f.check + ": " + (f.detail || ""))}">` +
          `<b>${esc(f.study_key)}</b>` +
          `<span>${esc(CHECK_WORDS[f.check] || f.check)}</span>` +
          `<span class="cv-muted">${esc(detailWords(f.detail))}</span></button>`).join("") + `</div>`
        : "") +
      `</div></details>`;

    const drawer = $(".cv-drawer", host);
    drawer.addEventListener("toggle", () => { state.checksOpen = drawer.open; });
    $$(".cv-finding", host).forEach((b) =>
      b.addEventListener("click", () => openStudy(b.dataset.key, "")));
    $$("[data-showfilter]", host).forEach((b) => b.addEventListener("click", () => {
      state.filter = b.dataset.showfilter;
      renderFilters();
      renderTable();
    }));
  }

  // ------------------------------------------------------------ filters
  function renderFilters() {
    const host = $("#cv-filters");
    if (!host) return;
    const studies = state.data.studies || [];
    host.innerHTML = FILTERS.map(([id, label, hint, test]) =>
      `<button type="button" class="chip${id === state.filter ? " active" : ""}" data-cfilter="${id}" ` +
      `aria-pressed="${id === state.filter}" title="${esc(hint)}">${esc(label)} ` +
      `<span class="cv-count">${studies.filter(test).length}</span></button>`).join("") +
      `<label class="cv-sort">Sort <select class="select" id="cv-sort">` +
      Object.entries(SORTS).map(([id, [label]]) =>
        `<option value="${id}"${id === state.sort ? " selected" : ""}>${esc(label)}</option>`).join("") +
      `</select></label>` +
      `<button type="button" class="btn ghost cv-dirbtn" id="cv-dir" title="Reverse the order">` +
      `${state.dir === 1 ? "↑" : "↓"}</button>`;
    $$("[data-cfilter]", host).forEach((c) => c.addEventListener("click", () => {
      state.filter = c.dataset.cfilter;
      renderFilters();
      renderTable();
    }));
    $("#cv-sort").addEventListener("change", (e) => {
      state.sort = e.target.value;
      state.dir = state.sort === "progress" ? -1 : 1;
      renderFilters();
      renderTable();
    });
    $("#cv-dir").addEventListener("click", () => {
      state.dir = -state.dir;
      renderFilters();
      renderTable();
    });
  }

  // ------------------------------------------------------------ table
  function poolChips(s) {
    const pools = s.pools || {};
    const chip = (cls, text, title, slot) =>
      `<button type="button" class="cv-pool ${cls}" data-key="${esc(s.study_key)}" ` +
      `data-slot="${esc(slot || "")}" title="${esc(title)}">${text}</button>`;
    const pool = (p, name) => {
      const missing = p.missing && p.missing.length ? " Still missing: " + p.missing.join("; ") + "." : "";
      return chip(p.joins ? "done" : "open", `${p.joins ? "✓" : "○"} ${name}`,
        (p.define || "") + (p.joins ? " This study can enter it." : " Not yet." + missing));
    };
    const excl = pools.excl || {};
    const ex = excl.state === "applied" ? ["done", "✓ drop rules", "The authors' drop rules are in place."]
      : excl.state === "none" ? ["na", "no checks", "The data has no author checks: nothing to drop."]
        : ["open", "○ drop rules", "The data has author checks, but no rule says which rows to drop."];
    return pool(pools.sdt || {}, "signal detection") + pool(pools.did || {}, "pre-post") + chip(ex[0], ex[1], ex[2], "S9");
  }

  function progressCell(s) {
    const slots = uiSlots();
    const done = answered(s);
    const open = slots.filter((m) => (s.open_by_slot || {})[m.code])
      .map((m) => `${m.short}: ${s.open_by_slot[m.code]} open`);
    const title = open.length ? open.join("\n") : "All ten slots are answered.";
    return `<span class="cv-progress" title="${esc(title)}">` +
      `<span class="cv-bar${done === slots.length ? " full" : ""}"><span style="width:${slots.length ? (done / slots.length) * 100 : 0}%"></span></span>` +
      `<span class="cv-progress-n">${done}/${slots.length}</span></span>`;
  }

  function renderTable() {
    const host = $("#cv-table");
    if (!host) return;
    const rows = visible();
    if (!rows.length) {
      const none = !state.q && state.filter === "all"
        && !(state.data.studies || []).some((s) => s.has_dataset);
      host.innerHTML = none
        ? `<div class="empty"><b>No harmonized dataset yet</b><p>A study appears here once its folder in Datasets/ ` +
          `holds the harmonized data. Papers without one are under "No public dataset".</p></div>`
        : `<div class="empty"><b>No studies match</b><p>Try another filter or search.</p></div>`;
      return;
    }
    const th = (key, label, cls, title) =>
      `<span class="${cls}"><button type="button" class="cv-th${state.sort === key ? " active" : ""}" ` +
      `data-sort="${key}" title="${esc(title)}">${esc(label)}${state.sort === key ? (state.dir === 1 ? " ↑" : " ↓") : ""}</button></span>`;
    const head = `<div class="cv-row cv-headrow">` +
      th("study", "Study", "cv-study", "Sort by study name") +
      th("open", "Open", "cv-num", "Sort by the number of open questions") +
      th("progress", "Slots answered", "cv-prog", "Sort by how many of the ten essential slots are answered") +
      `<span class="cv-flags" title="The signal detection pool (discrimination), the pre-post pool, and the authors' drop rules">Pools</span>` +
      `<span class="cv-open"></span></div>`;
    host.innerHTML = head + rows.map((s) => {
      const key = esc(s.study_key);
      if (!s.has_dataset) {
        return `<div class="cv-row nodata" tabindex="0" data-paper="${key}" aria-label="${key}: open in Coding">` +
          `<span class="cv-study"><button type="button" class="cv-link" tabindex="-1" data-paper="${key}">${key}</button></span>` +
          `<span class="cv-num">–</span><span class="cv-prog cv-muted">no public dataset</span><span class="cv-flags"></span>` +
          `<span class="cv-open"><button type="button" class="btn ghost cv-openbtn" tabindex="-1" data-paper="${key}">Open in Coding</button></span></div>`;
      }
      if (s.unchecked) {
        return `<div class="cv-row" tabindex="0" data-key="${key}" data-slot="" aria-label="${key}: not checked yet. Press Enter to open.">` +
          `<span class="cv-study"><button type="button" class="cv-link" tabindex="-1" data-key="${key}" data-slot="">${key}</button></span>` +
          `<span class="cv-num">-</span><span class="cv-prog cv-muted">not checked yet</span><span class="cv-flags"></span>` +
          `<span class="cv-open"><button type="button" class="btn cv-openbtn" tabindex="-1" data-key="${key}" data-slot="">Open</button></span></div>`;
      }
      return `<div class="cv-row" tabindex="0" data-key="${key}" data-slot="${esc(s.first_open)}" ` +
        `aria-label="${key}: ${s.open_count} open ${plural(s.open_count, "question", "questions")}. Press Enter to open.">` +
        `<span class="cv-study"><button type="button" class="cv-link" tabindex="-1" data-key="${key}" data-slot="${esc(s.first_open)}">${key}</button></span>` +
        `<span class="cv-num${s.open_count ? " open" : ""}">${esc(s.open_count)}</span>` +
        `<span class="cv-prog">${progressCell(s)}</span>` +
        `<span class="cv-flags">${poolChips(s)}</span>` +
        `<span class="cv-open">` +
        (s.open_count
          ? `<button type="button" class="btn cv-openbtn" tabindex="-1" data-key="${key}" data-slot="${esc(s.first_open)}">Answer</button>`
          : `<button type="button" class="btn ghost cv-openbtn done" tabindex="-1" data-key="${key}" data-slot="">✓ Done</button>`) +
        `</span></div>`;
    }).join("");
  }

  function onTableKey(e) {
    // only the row itself: its chips are buttons and handle their own keys
    if ((e.key !== "Enter" && e.key !== " ") || !e.target.matches(".cv-row[tabindex]")) return;
    e.preventDefault();
    e.target.click();
  }

  function onTableClick(e) {
    const b = e.target.closest("button") || e.target.closest(".cv-row[tabindex]");
    if (!b) return;
    if (b.dataset.sort) {
      if (state.sort === b.dataset.sort) state.dir = -state.dir;
      else { state.sort = b.dataset.sort; state.dir = state.sort === "progress" ? -1 : 1; }
      renderFilters();
      renderTable();
    } else if (b.dataset.paper) {
      document.querySelector('.viewtab[data-view="coding"]')?.click();
      window.dispatchEvent(new CustomEvent("cs:open-paper", { detail: { key: b.dataset.paper } }));
    } else if (b.dataset.key) {
      openStudy(b.dataset.key, b.dataset.slot);
    }
  }

  function render() {
    if (!state.data) return;
    renderHeadline();
    renderChecks();
    renderFilters();
    renderTable();
  }

  function openStudy(key, slot) {
    if (key && window.CSAssign) window.CSAssign.open(key, slot || "");
  }

  /* The next study with open questions after `key`, in the order on screen. */
  function next(key) {
    if (!state.data) return null;
    const rows = visible().filter((s) => s.has_dataset);
    const at = rows.findIndex((s) => s.study_key === key);
    const ring = rows.slice(at + 1).concat(rows.slice(0, Math.max(at, 0)));
    const hit = ring.find((s) => s.open_count && s.study_key !== key);
    return hit ? hit.study_key : null;
  }

  // ------------------------------------------------------------ wiring
  function init() {
    if (state.started) return;
    state.started = true;
    if (window.CSAssign) window.CSAssign.mount($("#cv-assign-host"));
    $("#cv-table")?.addEventListener("click", onTableClick);
    $("#cv-table")?.addEventListener("keydown", onTableKey);
    const search = $("#cv-search");
    if (search) {
      let t = null;
      search.addEventListener("input", () => {
        clearTimeout(t);
        t = setTimeout(() => { state.q = search.value.trim(); if (state.data) renderTable(); }, 120);
      });
    }
    // the body class hides the Coding tab's Save / Next buttons on this tab
    const show = () => {
      const v = $("#view-coverage");
      if (v) v.hidden = false;
      document.body.classList.add("view-coverage");
      load();
    };
    document.addEventListener("cs:view", (e) => {
      const view = $("#view-coverage");
      if (!view) return;
      const on = e.detail === "coverage";
      view.hidden = !on;
      document.body.classList.toggle("view-coverage", on);
      // the open study's online edit lock is held only while this tab is on
      if (window.CSAssign && window.CSAssign.onView) window.CSAssign.onView(on);
      if (on) load();
    });
    // own tab click (analysis.js's showView fires cs:view which shows us)
    document.querySelector('.viewtab[data-view="coverage"]')?.addEventListener("click", show);
    let saved = "coding";
    try { saved = localStorage.getItem("cs.view") || "coding"; } catch { /* ignore */ }
    if (saved === "coverage") show();
  }

  window.CSCoverage = { reload: () => load(true), next };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
