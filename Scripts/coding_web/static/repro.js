/* ============================================================
   Coding Studio — Reproduction tab
   Study list on the left, one study on the right: verdict and reason,
   then Results (with the written report) · Data & exclusions · Run log.

   Endpoints: /api/repro/overview (+ /progress),
              /api/repro/study/<key>/dossier,
              /api/repro/dossier/files/<key>,
              /api/repro/dossier/log/<key>,
              /api/repro/dossier/edit,
              /api/repro/run/plan, /api/repro/run, /api/repro/run/status.

   Nothing runs without the Run menu / Re-run button AND the confirmation.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, api, toast } = window.CS;

  const S = {
    started: false,
    loading: false,
    overview: null,
    filter: "all",          // all | <status> | review
    q: "",
    sort: "name",
    study: "",
    dossier: null,
    files: [],
    log: null,
    dtab: "results",
    polling: null,
    runActive: false,
    scope: "filtered",      // Run menu: filtered | all
    varq: "",
    fileq: "",
    expanded: {},
    undo: {},
    whyOpen: false,
    /* online edit lock of the open study (its reproduction files are shared) */
    lockKey: "",
    locked: null,
  };

  /* the server maps every historical status word onto these five */
  const CLS = { reproduced: "ok", partial: "warn", not_reproduced: "danger",
                reported_only: "", no_data: "" };
  const LABELS = { reproduced: "Reproduced", partial: "Partial",
                   not_reproduced: "Not reproduced", reported_only: "Reported only",
                   no_data: "No usable data" };
  const ORDER = ["reproduced", "partial", "not_reproduced", "reported_only", "no_data"];
  const MEANING = {
    reproduced: "The recomputed results agree with the paper.",
    partial: "Some results agree, others do not or only in direction.",
    not_reproduced: "The data are there, but the results come out differently.",
    reported_only: "Nothing was recomputed; only the paper's own numbers exist.",
    no_data: "No participant-level data, so nothing can be recomputed.",
  };
  const KIND_LABEL = { generate: "Creating scripts…", harmonizers: "Running harmonizers…",
                       reproducers: "Running reproducers…", dossier: "Updating study details…",
                       study: "Re-running the study…" };
  const DTABS = [["results", "Results"], ["data", "Data & exclusions"], ["log", "Run log"]];
  /* stored value -> shown label (the stored words stay as the pipeline knows them) */
  const OVERRIDES = [["", "— no correction —"], ["REPRODUCED", "Reproduced"],
    ["PARTIAL", "Partial"], ["reproduced in direction", "Partial (same direction only)"],
    ["NOT REPRODUCED", "Not reproduced"], ["NOT COMPARABLE", "Reported only (not comparable)"],
    ["NOT CHECKABLE", "Reported only (could not be checked)"]];
  const GAPS = {
    original_metric_missing: "No value coded from the paper",
    missing_source_location: "Place in the paper not recorded",
    missing_source_quote: "Quote from the paper not recorded",
    no_reproduced_contrast_matched: "No check recorded for this result",
    reproduced_value_missing: "No recomputed number",
    different_estimand_not_differenced: "Recomputed on a different scale",
    no_original_coded: "Not among the coded results",
    no_eligible_primary_contrast_coded: "No primary result is coded for this study",
  };
  const ROLES = {
    "reliability route (SB/MM)": "second-coder copy", "harmonizer": "harmonizer script",
    "reproduction script": "reproduction script", "repro results (D10)": "stored check results",
    "repro facts (D10)": "stored check summary", "harmonized (product)": "harmonised data",
    "prepared (product)": "prepared data", "variables sidecar": "variable list",
    "dv_direction sidecar": "outcome directions", "exclusions sidecar": "exclusion rules",
    "conditions sidecar": "study arms", "assignments sidecar": "coder assignments",
    "provenance": "source note",
  };
  const METRICS = { yi: "effect size", d_val: "d", g_val: "g", t_val: "t", F_val: "F",
                    r_val: "r", z_val: "z", beta_val: "β", log_odds: "log odds",
                    odds_ratio: "odds ratio", eta2_p: "partial η²" };

  const label = (st) => LABELS[st] || st || "–";
  const pill = (st, extra = "") =>
    `<span class="pill ${CLS[st] || ""}"${extra}>${esc(label(st))}</span>`;
  const plural = (n, one, many) => `${Number(n).toLocaleString()} ${n === 1 ? one : (many || one + "s")}`;
  const reviewFlag = (title) =>
    `<span class="pill warn rp-review" title="${esc(title || "")}">⚑ Needs review</span>`;
  const info = (text) =>
    `<button type="button" class="rp-i" data-tip="${esc(text)}" aria-label="More information" aria-expanded="false">i</button>`;
  const fmtInt = (v) => (v === null || v === undefined || v === "") ? "–" : Number(v).toLocaleString();
  const fmtStamp = (v) => {
    if (!v) return "–";
    const d = new Date(v);
    return isNaN(d.getTime()) ? String(v) : d.toLocaleString();
  };
  function fmtNum(v, d = 4) {
    if (v === null || v === undefined || v === "") return "–";
    const n = Number(v);
    if (!isFinite(n)) return String(v);
    if (n !== 0 && Math.abs(n) < 1e-4) return n.toExponential(2);
    if (Math.abs(n) >= 10000) return n.toFixed(0);
    return String(parseFloat(n.toFixed(d)));
  }
  const signNum = (v, d = 4) => (v === null || v === undefined || v === "" ? "–"
    : (Number(v) > 0 ? "+" : "") + fmtNum(v, d));
  function fmtBytes(n) {
    n = Number(n);
    if (!isFinite(n)) return "–";
    const u = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n.toFixed(0)) + " " + u[i];
  }
  function fmtDuration(s) {
    if (s < 90) return `${Math.max(1, Math.round(s))} seconds`;
    if (s < 5400) return `${Math.round(s / 60)} minutes`;
    return `${(s / 3600).toFixed(1)} hours`;
  }
  const shorten = (s, n) => {
    s = String(s || "");
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  };
  function jparse(s, fb) {
    try { return s ? JSON.parse(s) : fb; } catch { return fb; }
  }
  const estLabel = (m) => /d['′]|dprime|discrimination/i.test(String(m || ""))
    ? "discrimination (intervention − control)" : String(m || "");

  // ---------------------------------------------------------------- popover + menu
  let tipEl = null, tipFor = null;

  function closeTip(refocus) {
    if (!tipEl) return false;
    tipEl.remove();
    tipEl = null;
    if (tipFor) {
      tipFor.setAttribute("aria-expanded", "false");
      if (refocus && tipFor.isConnected) tipFor.focus();
    }
    tipFor = null;
    return true;
  }

  function openTip(btn) {
    const same = tipFor === btn;
    closeTip(false);
    if (same) return;
    // appended to <body>: a transformed view container would offset position:fixed
    tipEl = document.createElement("div");
    tipEl.className = "rp-tip";
    tipEl.setAttribute("role", "tooltip");
    tipEl.textContent = btn.dataset.tip || "";
    document.body.appendChild(tipEl);
    const r = btn.getBoundingClientRect();
    const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
    tipEl.style.left = Math.max(8, Math.min(r.left - 12, window.innerWidth - w - 8)) + "px";
    tipEl.style.top = (r.bottom + 6 + h > window.innerHeight ? Math.max(8, r.top - h - 6) : r.bottom + 6) + "px";
    tipFor = btn;
    btn.setAttribute("aria-expanded", "true");
  }

  function closeMenu(refocus) {
    const menu = $("#rp-run-menu");
    if (!menu || menu.hidden) return false;
    menu.hidden = true;
    const btn = $("#rp-run-btn");
    if (btn) {
      btn.setAttribute("aria-expanded", "false");
      if (refocus) btn.focus();
    }
    return true;
  }

  function renderMenu() {
    const menu = $("#rp-run-menu");
    const d = S.overview;
    if (!menu || !d) return;
    const total = d.studies.length;
    const shown = filtered().length;
    const isFiltered = shown < total;
    const scope = isFiltered ? S.scope : "all";
    const sa = d.scripts_available || {};
    const noPy = d.python_available === false
      ? "No Python with pandas was found, so scripts cannot run on this computer." : "";
    const items = [
      ["reproducers", "Run reproducers", "Recompute the results and update the verdicts",
        sa.reproducers ? noPy : "This project has no reproducer runner."],
      ["harmonizers", "Run harmonizers", "Rebuild the harmonised data and the variable mapping",
        sa.harmonizers ? noPy : "This project has no harmonizer runner."],
      ["dossier", "Update study details", "Rebuild the stored result tables and run the checks on them",
        sa.dossier ? noPy : "This project cannot build study details."],
      ["generate", "Create missing scripts", "Write a reproduction script where a study has data but none",
        d.generator_available ? "" : "The script generator is not available."],
    ];
    const scopeHtml = isFiltered
      ? `<div class="seg rp-scope">` +
        `<button type="button" data-scope="filtered" class="${scope === "filtered" ? "active" : ""}">These ${shown} filtered</button>` +
        `<button type="button" data-scope="all" class="${scope === "all" ? "active" : ""}">All ${total}</button></div>`
      : `<div class="rp-muted rp-menu-scope">For all ${total} studies. Search or filter the list to run fewer.</div>`;
    menu.innerHTML = scopeHtml + items.map(([kind, name, what, why]) =>
      `<button type="button" role="menuitem" class="rp-menu-item" data-run="${kind}"` +
      `${why || (scope === "filtered" && !shown) ? " disabled" : ""}>` +
      `<b>${esc(name)}…</b><span>${esc(why || what)}</span></button>`).join("");
    $$("[data-scope]", menu).forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      S.scope = b.dataset.scope;
      renderMenu();
    }));
    $$("[data-run]", menu).forEach((b) => b.addEventListener("click", () => {
      const keys = scope === "filtered" ? filtered().map((r) => r.study_key) : null;
      closeMenu(true);
      startRun(b.dataset.run, keys);
    }));
  }

  function toggleMenu() {
    if (closeMenu(false)) return;
    const menu = $("#rp-run-menu");
    if (!menu || !S.overview) return;
    S.scope = "filtered";
    renderMenu();
    menu.hidden = false;
    $("#rp-run-btn").setAttribute("aria-expanded", "true");
  }

  // ---------------------------------------------------------------- run
  /* POST JSON and surface the server's own error text (and the status, so a
     409 "already running" can attach to the run instead of failing) */
  async function postJSON(path, data) {
    const r = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data || {}),
    });
    let body = null;
    try { body = await r.json(); } catch { body = null; }
    if (!r.ok || (body && body.ok === false)) {
      const err = new Error((body && body.error) || `${path} → HTTP ${r.status}`);
      err.status = r.status;
      throw err;
    }
    return body;
  }

  function setRunning(on, title) {
    S.runActive = !!on;
    const p = $("#rp-status-pill");
    if (p) {
      p.hidden = !on;
      p.className = "pill accent";
      p.textContent = title || "Running…";
    }
    ["#rp-run-btn", "#rp-rerun-btn"].forEach((sel) => {
      const b = $(sel);
      if (b) b.disabled = on;
    });
    if (on) closeMenu(false);
    const cancel = $("#rp-cancel");
    if (cancel) { cancel.hidden = !on; cancel.disabled = false; }
    if (on) {
      const box = $("#rp-runlog");
      if (box) box.hidden = false;
      const t = $("#rp-runlog-title");
      if (t) t.textContent = title || "Run";
    }
  }

  function startPolling() {
    if (S.polling) clearInterval(S.polling);
    S.pollFails = 0;
    S.polling = setInterval(pollRun, 1500);
    pollRun();
  }

  function stopPolling() {
    if (S.polling) { clearInterval(S.polling); S.polling = null; }
  }

  async function pollRun() {
    let s;
    try {
      s = await api("api/repro/run/status");
      S.pollFails = 0;
    } catch (e) {
      // the server went away (app closed / re-rooted): stop instead of polling forever
      S.pollFails = (S.pollFails || 0) + 1;
      if (S.pollFails >= 20) {
        stopPolling();
        setRunning(false);
        toast("Lost contact with the run", "err", String(e.message || e));
      }
      return;
    }
    if (!S.polling) return;  // a late response after the run already finished
    const body = $("#rp-runlog-body");
    if (body) {
      const atEnd = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
      body.textContent = s.log || "(starting…)";
      if (atEnd) body.scrollTop = body.scrollHeight;
    }
    const t = $("#rp-runlog-title");
    if (s.running) {
      if (t && s.steps && s.steps.length > 1 && s.step)
        t.textContent = `${KIND_LABEL[s.kind] || "Run"} step ${(s.step_index || 0) + 1}/${s.steps.length}: ${s.step}`;
      return;
    }
    stopPolling();
    setRunning(false);
    const failed = s.ok === false;
    const warned = (s.warnings || []).length > 0;
    const name = s.cancelled ? "Run cancelled" : (failed ? "Run failed"
      : (warned ? "Run complete (with warnings)" : "Run complete"));
    if (t) { t.textContent = name; t.title = s.log_file ? `Full log: ${s.log_file}` : ""; }
    const sub = [s.error, ...(s.warnings || []), ...(s.notes || [])].filter(Boolean).join(" · ");
    toast(name, failed && !s.cancelled ? "err" : "ok", sub);
    try { await loadOverview(); } catch { /* keep the last view */ }
    if (S.study) openStudy(S.study, true);
  }

  /* what the confirmation says: what runs, on how much, roughly how long */
  function confirmText(kind, plan, keys) {
    const n = plan.n_studies;
    const one = n === 1 ? plan.studies[0] : "";
    const who = one || plural(n, "study", "studies");
    const what = {
      reproducers: `Runs the reproduction script of ${who} and rewrites the reproduction summary for ${n === 1 ? "it" : "them"}.`,
      harmonizers: `Runs the harmonizer of ${who}: the harmonised data and the variable mapping are rewritten.`,
      dossier: `Rebuilds the stored result tables of ${who} and checks them.`,
      generate: `Writes a new reproduction script for ${who}. Existing scripts are not touched.`,
      study: `Runs the reproduction script of ${who}, then rebuilds ${n === 1 ? "its" : "their"} stored results.`,
    }[kind];
    let time;
    if (plan.seconds !== null && plan.seconds !== undefined) {
      time = `The last recorded run times add up to about ${fmtDuration(plan.seconds)}` +
        (plan.n_timed < n ? ` (${plan.n_timed} of ${n} have a recorded time).` : ".") +
        (kind === "study" ? " Rebuilding the results comes on top." : "");
    } else if (kind === "generate") {
      time = "This takes a few seconds.";
    } else {
      time = "No run time is recorded for this step" +
        (n > 20 ? "; with this many studies it can take a long time." : ".");
    }
    const lines = [what, time, "You can cancel while it runs."];
    if (keys && plan.extra.length)
      lines.push(`Also included, because their names contain a selected one: ${plan.extra.join(", ")}.`);
    if (keys && plan.skipped.length)
      lines.push(`${plural(plan.skipped.length, "selected study has", "selected studies have")} nothing to run and will be skipped.`);
    return lines.join("\n\n");
  }

  async function startRun(kind, keys) {
    if (S.runActive || S.planning || lockedNow()) return;
    S.planning = true;
    try {
      const plan = await postJSON("api/repro/run/plan", keys ? { kind, keys } : { kind });
      if (!plan.n_studies) {
        toast("Nothing to run", "ok", "No study in this selection has a script for this step.");
        return;
      }
      const ok = await window.CS.confirmDialog(
        { reproducers: "Run reproducers?", harmonizers: "Run harmonizers?",
          dossier: "Update study details?", generate: "Create missing scripts?",
          study: "Re-run this study?" }[kind],
        confirmText(kind, plan, keys), "Run");
      if (!ok) return;
      const payload = { kind };
      if (kind === "study") payload.only = keys[0];
      else if (keys) payload.keys = keys.filter((k) => !plan.skipped.includes(k));
      try {
        await postJSON("api/repro/run", payload);
      } catch (e) {
        toast("Could not start the run", "err", String(e.message || e));
        if (e.status === 409) { setRunning(true, "Running…"); startPolling(); }
        return;
      }
      setRunning(true, KIND_LABEL[kind] || "Running…");
      const body = $("#rp-runlog-body");
      if (body) body.textContent = "starting…";
      startPolling();
    } catch (e) {
      toast("Could not prepare the run", "err", String(e.message || e));
    } finally {
      S.planning = false;
    }
  }

  async function cancelRun() {
    const b = $("#rp-cancel");
    if (b) b.disabled = true;
    try {
      await postJSON("api/repro/run/cancel", {});
      toast("Cancelling the run…", "ok", "the running step is being stopped");
    } catch (e) {
      if (b) b.disabled = false;
      toast("Could not cancel", "err", String(e.message || e));
    }
  }

  // ---------------------------------------------------------------- list
  function renderStatusBar() {
    const host = $("#rp-statusbar");
    if (!host || !S.overview) return;
    const c = S.overview.counts || {};
    const seg = ORDER.filter((s) => c[s]).map((s) =>
      `<button type="button" class="rp-seg ${s}" data-rfilter="${s}" style="flex-grow:${c[s]}" ` +
      `title="${esc(label(s))}: ${c[s]}" tabindex="-1" aria-hidden="true"></button>`).join("");
    const chip = (f, text, n, dot) =>
      `<button type="button" class="chip${S.filter === f ? " active" : ""}" data-rfilter="${f}" ` +
      `aria-pressed="${S.filter === f}">${dot ? `<i class="rp-dot ${dot}"></i>` : ""}${esc(text)} ` +
      `<span class="cnt">${n}</span></button>`;
    host.innerHTML =
      `<div class="rp-bar">${seg}</div>` +
      `<div class="filters rp-legend">` + chip("all", "All studies", c.studies || 0) +
      ORDER.map((s) => chip(s, label(s), c[s] || 0, s)).join("") +
      `<span class="rp-legend-sep"></span>` +
      chip("review", "⚑ Needs review", c.needs_review || 0) +
      info(ORDER.map((s) => `${label(s)}: ${MEANING[s]}`).join("\n") +
        "\nNeeds review: the automatic check and the written report disagree.") +
      `</div>`;
    $$("[data-rfilter]", host).forEach((b) => b.addEventListener("click", () => {
      S.filter = b.dataset.rfilter === S.filter ? "all" : b.dataset.rfilter;
      renderStatusBar();
      renderList();
    }));
  }

  const SORTS = {
    name: () => 0,
    status: (a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status),
    results: (a, b) => (b.n_contrasts_dossier || 0) - (a.n_contrasts_dossier || 0),
    open: (a, b) => (b.n_gaps_dossier || 0) - (a.n_gaps_dossier || 0),
    run: (a, b) => String(b.last_run || "").localeCompare(String(a.last_run || "")),
  };

  function filtered() {
    const rows = (S.overview && S.overview.studies) || [];
    const q = S.q.toLowerCase();
    return rows.filter((r) => {
      if (S.filter === "review") { if (!r.needs_review) return false; }
      else if (S.filter !== "all" && r.status !== S.filter) return false;
      return !q || String(r.study_key).toLowerCase().includes(q);
    }).sort((a, b) => (SORTS[S.sort] || SORTS.name)(a, b)
      || String(a.study_key).localeCompare(String(b.study_key)));
  }

  function itemSub(r) {
    const n = r.n_contrasts_dossier || 0;
    const tally = [["n_reproduced_dossier", "reproduced"], ["n_partial", "partial"],
                   ["n_not_reproduced", "not reproduced"], ["n_reported_only", "reported only"]]
      .filter(([f]) => r[f]).map(([f, word]) => `${r[f]} ${word}`).join(", ");
    const parts = [n ? plural(n, "result") + (tally ? `: ${tally}` : "") : "no coded result"];
    if (r.n_gaps_dossier) parts.push(plural(r.n_gaps_dossier, "open item"));
    parts.push(plural(r.n_files || 0, "file"));
    return parts.join(" · ");
  }

  function renderList() {
    const host = $("#rp-table");
    if (!host || !S.overview) return;
    const rows = filtered();
    const top = host.scrollTop;
    host.innerHTML = rows.map((r) =>
      `<button type="button" class="rp-item${r.study_key === S.study ? " sel" : ""}" ` +
      `data-key="${esc(r.study_key)}" aria-current="${r.study_key === S.study}">` +
      `<span class="rp-item-top"><span class="rp-item-key">${esc(r.study_key)}</span>${pill(r.status)}</span>` +
      `<span class="rp-item-sub">${r.needs_review ? `<span class="rp-item-flag" title="${esc(r.review_note)}">⚑ Needs review</span> · ` : ""}` +
      `${esc(itemSub(r))}</span></button>`).join("")
      || `<div class="rp-none">No study matches.</div>`;
    host.scrollTop = top;
    $$(".rp-item", host).forEach((b) => b.addEventListener("click", () => openStudy(b.dataset.key)));
    const note = $("#rp-note");
    if (note) note.textContent = `${rows.length} of ${S.overview.studies.length} studies`;
    paintNav();
  }

  function markSelected(scroll) {
    $$("#rp-table .rp-item").forEach((b) => {
      const on = b.dataset.key === S.study;
      b.classList.toggle("sel", on);
      b.setAttribute("aria-current", String(on));
      if (on && scroll) b.scrollIntoView({ block: "nearest" });
    });
  }

  function paintNav() {
    const rows = filtered();
    const i = rows.findIndex((r) => r.study_key === S.study);
    const prev = $("#rp-prev"), next = $("#rp-next"), pos = $("#rp-pos");
    if (prev) prev.disabled = i === 0 || !rows.length;
    if (next) next.disabled = i === rows.length - 1 || !rows.length;
    if (pos) pos.textContent = i >= 0 ? `${i + 1} of ${rows.length}` : "not in list";
  }

  function step(delta) {
    const rows = filtered();
    if (!rows.length) return;
    const i = rows.findIndex((r) => r.study_key === S.study);
    const j = i < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, i + delta));
    if (rows[j].study_key !== S.study) openStudy(rows[j].study_key);
  }

  // ---------------------------------------------------------------- detail
  function renderDetail() {
    const d = S.dossier;
    const empty = $("#rp-detail-empty");
    const body = $("#rp-detail-body");
    if (!empty || !body) return;
    if (!d) { empty.hidden = false; body.hidden = true; return; }
    closeTip(false);
    empty.hidden = true;
    body.hidden = false;

    const v = d.verdict || {};
    const st = d.staleness || {};
    const nWarn = (d.validation_rows || []).length;
    const head =
      `<div class="rp-dhead">` +
      `<div class="rp-nav"><button type="button" class="btn icon" id="rp-prev" title="Previous study in the list" aria-label="Previous study">‹</button>` +
      `<span id="rp-pos" class="rp-muted"></span>` +
      `<button type="button" class="btn icon" id="rp-next" title="Next study in the list" aria-label="Next study">›</button></div>` +
      `<span class="grow"></span>` +
      `<button type="button" class="btn" id="rp-open-paper"${d.has_paper ? "" : " disabled"}>Open paper</button>` +
      `<button type="button" class="btn" id="rp-open-coding"${d.has_coding ? "" : " disabled"}>Open coding</button>` +
      `<button type="button" class="btn" id="rp-rerun-btn"${S.runActive ? " disabled" : ""}>Re-run study…</button>` +
      `</div>` +
      `<div class="rp-dtitle"><h2>${esc(d.study_key)}</h2>` +
      (d.fully_within ? `<span class="pill">No control group</span>${info("Single-group design: everyone got the intervention. Left out of the pooled analysis by default.")}` : "") +
      (st.stale ? `<span class="pill warn">Out of date</span>${info("A data file of this study changed after its stored results were built. Re-run the study to refresh them.")}` : "") +
      (nWarn ? `<span class="pill warn">${esc(plural(nWarn, "consistency warning"))}</span>` : "") +
      `</div>`;

    const long = String(v.why || "").length > 280;
    const source = (v.from === "report" ? "Verdict of the written reproduction report."
      : v.from === "check" ? "Verdict of the automatic check." : "No verdict is on record.") +
      (v.machine ? `\nAutomatic check: ${label(v.machine)}.` : "") +
      (v.documented ? `\nWritten report: ${label(v.documented)}.` : "");
    const verdict =
      `<div class="rp-verdictbox ${v.status || ""}">` +
      `<div class="rp-verdict-line">${pill(v.status)}${v.needs_review ? reviewFlag(v.review_note) : ""}${info(source)}</div>` +
      `<p class="rp-why${long && !S.whyOpen ? " clamp" : ""}"><b>Why:</b> ${esc(v.why || "")}</p>` +
      (long ? `<button type="button" class="rp-more" id="rp-why-more">${S.whyOpen ? "Show less" : "Show more"}</button>` : "") +
      (v.needs_review ? `<p class="rp-reviewnote">${esc(v.review_note)}</p>` : "") +
      `</div>`;

    const n = (d.counts || {}).total || 0;
    const tabs =
      `<div class="an-tabbar"><div class="seg" id="rp-dtabs">` +
      DTABS.map(([t, name]) =>
        `<button type="button" class="${S.dtab === t ? "active" : ""}" data-rdtab="${t}">${esc(name)}` +
        (t === "results" ? ` <span class="cnt">${n}</span>` : "") + `</button>`).join("") +
      `</div><span class="grow"></span>` +
      (S.dtab === "results" && d.report_available
        ? `<button type="button" class="btn ghost" id="rp-report-btn">Written report ↓</button>` : "") +
      `</div>`;

    const panel = S.dtab === "data" ? dataPanel(d)
      : S.dtab === "log" ? logPanel(d) : resultsPanel(d);
    body.innerHTML = head + verdict + `<div class="an-card rp-detail-card">${tabs}${panel}</div>`;
    wireDetail();
    // "Show more" only where the three-line clamp really hides something
    const why = $(".rp-why", body), more = $("#rp-why-more");
    if (why && more && !S.whyOpen && why.scrollHeight <= why.clientHeight + 2) more.hidden = true;
    decorateReport(d);
    paintNav();
    paintLock();
  }

  function originalCell(r) {
    if (r.original_value === null || r.original_value === undefined)
      return `<span class="rp-muted">not coded</span>`;
    const metric = METRICS[r.original_metric] || r.original_metric || "";
    const ci = (r.original_ci_low != null && r.original_ci_high != null)
      ? `<div class="rp-muted">95% CI ${fmtNum(r.original_ci_low, 3)} to ${fmtNum(r.original_ci_high, 3)}</div>` : "";
    const p = r.original_p != null ? `<div class="rp-muted">p = ${fmtNum(r.original_p)}</div>` : "";
    const n = (r.original_n1 != null || r.original_n2 != null)
      ? `<div class="rp-muted">n ${fmtInt(r.original_n1)} / ${fmtInt(r.original_n2)}</div>` : "";
    const loc = r.source_location
      ? `<div class="rp-src">${esc(shorten(r.source_location, 40))}</div>`
      : (r.extra ? "" : `<div class="rp-src rp-missing">place in paper missing</div>`);
    return `<div class="rp-val">${fmtNum(r.original_value)} <span class="rp-metric-tag">${esc(metric)}</span></div>` +
      ci + p + n + loc;
  }

  function recomputedCell(r) {
    const v = r.reproduced_value;
    const est = r.reproduced_estimand || r.reproduced_metric || "";
    let main;
    if (v !== null && v !== undefined && v !== "") main = `<div class="rp-val">${fmtNum(v)}</div>`;
    else if (r.reproduced_text) main = `<div>${esc(shorten(r.reproduced_text, 60))}</div>`;
    else main = `<span class="rp-muted">not recomputed</span>`;
    const estChip = est ? `<div class="rp-muted">${esc(estLabel(est))}</div>` : "";
    const n = r.reproduced_n_used != null ? `<div class="rp-muted">n ${fmtInt(r.reproduced_n_used)}</div>` : "";
    const dom = r.domain_recalc_d != null
      ? `<div class="rp-domrecalc">outcome-group gap ${fmtNum(r.domain_recalc_d)}` +
        ` <span title="Mean(true) − mean(false) for the whole outcome group. Not the coded effect.">(not the coded effect)</span></div>` : "";
    return main + estChip + n + dom;
  }

  function deltaCell(r) {
    if (r.delta_abs === null || r.delta_abs === undefined || r.delta_abs === "")
      return `<span class="rp-muted">–</span>`;
    const rel = (r.delta_rel === null || r.delta_rel === undefined || r.delta_rel === "") ? ""
      : `<div class="rp-muted">${(r.delta_rel * 100).toFixed(1)}%</div>`;
    return `<span class="rp-delta-val">${signNum(r.delta_abs)}</span>${rel}`;
  }

  const hasWoe = (r) => r.woe_d_on != null || r.woe_d_off != null;
  function woeCell(r) {
    if (!hasWoe(r)) return `<span class="rp-muted">not computed</span>`;
    return `<div class="rp-line">${fmtNum(r.woe_d_on)} <span class="rp-muted">with</span></div>` +
      `<div class="rp-line">${fmtNum(r.woe_d_off)} <span class="rp-muted">without</span></div>`;
  }

  function verdictCell(r) {
    return pill(r.plain) +
      (r.verdict_override ? ` <span class="rp-coder">corrected</span>` : "") +
      (r.plain_note ? `<div class="rp-muted">${esc(r.plain_note)}</div>` : "") +
      (r.verdict_override_reason ? `<div class="rp-muted">${esc(r.verdict_override_reason)}</div>` : "");
  }

  function resultsPanel(d) {
    const rows = d.results || [];
    const coded = rows.filter((r) => !r.extra);
    const extra = rows.filter((r) => r.extra);
    const counts = d.counts || {};
    const q = S.varq.toLowerCase();
    const shown = coded.filter((r) => !q || [r.dv_name, r.dv_domain, r.comparison_label, label(r.plain)]
      .some((x) => String(x || "").toLowerCase().includes(q)));
    const woe = coded.some(hasWoe);
    const cols = woe ? 7 : 6;
    const body = shown.map((r) => {
      const gaps = jparse(r.gaps_json, []);
      const cid = String(r.contrast_id || "");
      const open = !!S.expanded[cid];
      const domain = String(r.dv_domain || "").replace(/;/g, ", ");
      return `<tr class="rp-res${open ? " open" : ""}" data-cid="${esc(cid)}">` +
        `<td class="rp-contrast"><button type="button" class="rp-toggle" aria-expanded="${open}">` +
        `<span class="rp-caret">${open ? "▾" : "▸"}</span><span class="rp-dvname">${esc(r.dv_name || "(unnamed result)")}</span></button>` +
        (r.comparison_label ? `<div class="rp-muted rp-cmp" title="${esc(r.comparison_label)}">${esc(shorten(r.comparison_label, 90))}</div>` : "") +
        `<div class="rp-meta">${domain ? `<span class="rp-tag">${esc(domain)}</span>` : ""}` +
        (gaps.length ? `<span class="rp-gapcount" title="${esc(gaps.map((g) => GAPS[g] || g).join("\n"))}">${esc(plural(gaps.length, "open item"))}</span>` : "") +
        `</div></td>` +
        `<td>${originalCell(r)}</td>` +
        `<td>${recomputedCell(r)}</td>` +
        `<td>${deltaCell(r)}</td>` +
        (woe ? `<td>${woeCell(r)}</td>` : "") +
        `<td>${verdictCell(r)}</td>` +
        `</tr>` +
        (open ? `<tr class="rp-exp"><td colspan="${cols - 1}">${expandedRow(r, gaps, d)}</td></tr>` : "");
    }).join("");
    const tally = ORDER.filter((s) => counts[s]).map((s) =>
      `<span class="rp-tally"><i class="rp-dot ${s}"></i>${counts[s]} ${esc(label(s).toLowerCase())}</span>`).join("");
    const table = coded.length
      ? `<div class="an-tablewrap rp-reswrap"><table class="an-table rp-res-table"><thead><tr>` +
        `<th>Result</th><th>Paper</th><th>Recomputed</th><th>Difference</th>` +
        (woe ? `<th>Discrimination with / without exclusions</th>` : "") +
        `<th>Verdict</th></tr></thead><tbody>` +
        (body || `<tr><td colspan="${cols - 1}" class="rp-none">No result matches the filter.</td></tr>`) +
        `</tbody></table></div>`
      : `<p class="rp-none">No primary result is coded for this study.</p>`;
    const extraHtml = extra.length
      ? `<details class="rp-extra"><summary>${esc(plural(extra.length, "recomputed value"))} not matched to a coded result</summary>` +
        `<div class="an-tablewrap"><table class="an-table"><thead><tr><th>Value</th><th>Recorded</th><th>Recomputed</th><th>Verdict</th></tr></thead><tbody>` +
        extra.map((r) => `<tr><td>${esc(r.dv_name)}</td><td>${r.original_value != null ? fmtNum(r.original_value) : "–"}</td>` +
          `<td>${r.reproduced_value != null ? fmtNum(r.reproduced_value) : esc(r.reproduced_text || "–")}</td>` +
          `<td>${verdictCell(r)}</td></tr>`).join("") +
        `</tbody></table></div></details>`
      : "";
    const report = d.report_available
      ? `<section class="rp-report" id="rp-report" tabindex="-1"><h3 class="rp-h">Written report</h3>` +
        `<div class="rp-md">${window.CS.markdown(String(d.report_markdown || "").replace(/<!--[\s\S]*?-->/g, ""))}</div></section>`
      : `<p class="an-note">There is no written report for this study.</p>`;
    const verdict = (d.verdict || {}).status;
    const unchecked = coded.length && counts.reported_only === coded.length
      && ["reproduced", "partial", "not_reproduced"].includes(verdict);
    return `<div class="an-panel">` +
      (unchecked ? `<p class="rp-hint">The verdict above does not come from this table: no coded result could be checked one by one.${d.report_available ? " The written report below has the comparisons." : ""}</p>` : "") +
      (coded.length ? `<div class="rp-mini-kpis">${tally}` +
        info("Paper: the value coded from the paper. Recomputed: the value from the study's data. A difference is only shown when both are on the same scale.") +
        (coded.length > 8 ? `<input class="input rp-varsearch" id="rp-varsearch" placeholder="Filter results…" value="${esc(S.varq)}">` : "") +
        `</div>` : "") +
      table + extraHtml + report + `</div>`;
  }

  function ruleScope(applies) {
    const list = applies || [];
    if (!list.length || list.includes("*")) return "all outcomes";
    return list.map((p) => p.startsWith("domain:") ? `${p.slice(7)} outcomes` : p).join(", ");
  }

  function expandedRow(r, gaps, d) {
    const cid = String(r.contrast_id || "");
    const ex = jparse(r.exclusions_applied_json, {});
    const applied = (ex.rules || []).filter((x) => x.gates_this_domain);
    const rules = applied.length
      ? `<ul class="rp-rules">${applied.map((x) => `<li><code class="rp-code">${esc(x.flag)} ${esc(x.keep || "")}</code> <span class="rp-muted">${esc(x.reason || "")}</span></li>`).join("")}</ul>`
      : `<p class="rp-muted">No exclusion rule applies to this outcome.</p>`;
    const open = gaps.length
      ? `<div class="rp-gaps">${gaps.map((g) => `<span class="rp-gap">${esc(GAPS[g] || g)}</span>`).join("")}</div>`
      : `<p class="rp-muted">Nothing open.</p>`;
    const technical = [r.extraction_ref, r.reproduced_source].filter(Boolean);
    let edit;
    if (d.can_edit) {
      const opts = OVERRIDES.map(([v, name]) =>
        `<option value="${esc(v)}"${String(r.verdict_override || "") === v ? " selected" : ""}>${esc(name)}</option>`).join("");
      edit = `<h4>Your notes and corrections</h4>` +
        `<label class="rp-fld"><span>Place in the paper</span><input class="input" data-ef="source_location" value="${esc(r.source_location || "")}" placeholder="e.g. Table 2, p. 7"></label>` +
        `<label class="rp-fld"><span>Quote from the paper</span><textarea class="input" data-ef="source_quote" rows="2">${esc(r.source_quote || "")}</textarea></label>` +
        `<label class="rp-fld"><span>Corrected verdict</span><select class="input" data-ef="verdict_override">${opts}</select></label>` +
        `<label class="rp-fld"><span>Reason for the correction</span><input class="input" data-ef="verdict_override_reason" value="${esc(r.verdict_override_reason || "")}"></label>` +
        `<label class="rp-fld"><span>Note on what is missing</span><textarea class="input" data-ef="gap_note" rows="2">${esc(r.coder_gap_note || "")}</textarea></label>` +
        `<div class="rp-edit-actions"><button type="button" class="btn primary" data-save="${esc(cid)}">Save</button>` +
        (S.undo[cid] ? `<button type="button" class="btn" data-undo="${esc(cid)}">Undo last save</button>` : "") +
        `<span class="rp-muted">${r.coder_edit_at ? "last saved " + esc(fmtStamp(r.coder_edit_at)) : ""}</span></div>`;
    } else {
      edit = `<h4>Your notes and corrections</h4><p class="rp-muted">They become available once this study's results have been stored (“Re-run study”).</p>`;
    }
    return `<div class="rp-expand"><div class="rp-expand-cols"><div>` +
      (r.check_note ? `<h4>Note of the automatic check</h4><p>${esc(r.check_note)}</p>` : "") +
      (r.source_quote ? `<h4>From the paper</h4><p class="rp-quote">“${esc(r.source_quote)}”</p>` : "") +
      `<h4>Exclusion rules for this outcome</h4>${rules}<h4>Open items</h4>${open}` +
      (technical.length ? `<details class="rp-tech"><summary>Where these values come from</summary>${technical.map((t) => `<code>${esc(t)}</code>`).join("<br>")}</details>` : "") +
      `</div><div class="rp-edit">${edit}</div></div></div>`;
  }

  function dataPanel(d) {
    const prov = d.exclusion_provenance || {};
    const rules = d.exclusion_rules || [];
    const cum = {};
    (prov.cumulative || []).forEach((e) => { cum[(e.rule || {}).flag] = e; });
    const gated = {};
    (d.results || []).filter((r) => !r.extra).forEach((r) => {
      (jparse(r.exclusions_applied_json, {}).rules || []).forEach((x) => {
        if (x.gates_this_domain) gated[x.flag] = (gated[x.flag] || 0) + 1;
      });
    });
    const counted = Object.keys(cum).length > 0;
    const excl = rules.length
      ? `<div class="an-tablewrap rp-exclwrap"><table class="an-table"><thead><tr>` +
        `<th>Rule</th><th>Applies to</th><th>Reason</th>` +
        (counted ? `<th class="num">Participants removed</th>` : "") +
        `<th class="num">Results affected</th></tr></thead><tbody>` +
        rules.map((r) => `<tr><td><code class="rp-code">${esc(r.flag)} ${esc(r.keep || "")}</code></td>` +
          `<td>${esc(ruleScope(r.applies_to))}</td><td>${esc(r.reason || "")}</td>` +
          (counted ? `<td class="num">${esc(fmtInt((cum[r.flag] || {}).n_participants_removed))}</td>` : "") +
          `<td class="num">${gated[r.flag] || 0}</td></tr>`).join("") +
        `</tbody></table></div>` +
        (counted ? "" : `<p class="an-note">How many participants each rule removes has not been computed.</p>`)
      : `<p class="an-note">${d.exclusions_file ? "The study records no exclusion rule." : "No exclusion rules are recorded for this study."}</p>`;

    const files = S.files && S.files.length ? S.files : (d.file_inventory || []);
    const fq = S.fileq.toLowerCase();
    const shown = files.filter((f) => !fq || `${f.file} ${ROLES[f.role] || f.role}`.toLowerCase().includes(fq));
    const fileRows = shown.map((f) => `<tr><td class="mono rp-file">${esc(f.file)}</td>` +
      `<td>${esc(ROLES[f.role] || f.role || "other")}</td><td class="num">${esc(fmtBytes(f.size_bytes))}</td>` +
      `<td class="mono rp-readby">${esc(f.read_by || "")}</td></tr>`).join("");
    const nScripts = files.filter((f) => /\.py$/i.test(f.file)).length;
    const nRaw = files.filter((f) => f.role === "raw data" && !/\.py$/i.test(f.file)).length;

    const failures = String(d.failures || "").split(" | ").map((s) => s.trim()).filter(Boolean);
    const gaps = d.study_gaps || [];
    const warnings = d.validation_rows || [];
    const problems = [
      failures.length ? `<h3 class="rp-h">Discrepancies noted in the report</h3><ul class="rp-bullets">${failures.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : "",
      gaps.length ? `<ul class="rp-bullets">${gaps.map((g) => `<li>${esc(GAPS[g] || g)}</li>`).join("")}</ul>` : "",
      warnings.length ? `<h3 class="rp-h">Consistency warnings</h3><ul class="rp-bullets">${warnings.map((x) => `<li><b>${esc(x.check)}</b> ${esc(x.detail || "")}</li>`).join("")}</ul>` : "",
    ].join("");

    return `<div class="an-panel rp-stack">` +
      `<h3 class="rp-h">Exclusion rules <span class="cnt">${rules.length}</span>${info("The authors' attention and quality checks. A rule keeps the participants that satisfy it.")}</h3>` +
      excl +
      `<h3 class="rp-h">Files <span class="cnt">${files.length}</span></h3>` +
      `<div class="rp-mini-kpis"><span class="rp-muted">${esc(plural(nRaw, "raw data file"))} · ${esc(plural(nScripts, "script"))} · ${esc(plural(files.length - nRaw - nScripts, "other file"))}</span>` +
      (files.length > 8 ? `<input class="input rp-varsearch" id="rp-fileq" placeholder="Filter files…" value="${esc(S.fileq)}">` : "") +
      `</div>` +
      (files.length
        ? `<div class="an-tablewrap rp-fileswrap"><table class="an-table"><thead><tr><th>File</th><th>What it is</th><th class="num">Size</th><th>Used by</th></tr></thead><tbody>${fileRows}</tbody></table></div>`
        : `<p class="an-note">No data files for this study.</p>`) +
      problems + `</div>`;
  }

  function logPanel(d) {
    const run = d.run || {};
    const log = S.log;
    const rows = [
      ["Finished", run.exit_code === null || run.exit_code === undefined || run.exit_code === "" ? "–"
        : (Number(run.exit_code) === 0 ? "without errors" : `with an error (code ${run.exit_code})`)],
      ["Run time", run.runtime_s === null || run.runtime_s === undefined || run.runtime_s === "" ? "–" : `${fmtNum(run.runtime_s, 1)} s`],
      ["Rows analysed", fmtInt(run.n_rows)],
      ["Script", run.script === "wrapper" ? "standard check" : run.script === "bespoke" ? "written for this study" : (run.script || "–")],
    ];
    const logBlock = !log ? `<p class="rp-muted">Loading the log…</p>`
      : log.exists ? `<p class="rp-muted">Saved ${esc(fmtStamp(log.modified))}</p><pre class="rp-logtail">${esc(log.tail || "(empty log)")}</pre>`
      : `<p class="an-note">${esc(log.reason || "No run log is stored for this study.")}</p>`;
    return `<div class="an-panel rp-stack"><h3 class="rp-h">Last recorded run</h3>` +
      rows.map(([k, v]) => `<div class="rp-kv"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("") +
      (run.command ? `<details class="rp-tech"><summary>Command</summary><code>${esc(run.command)}</code></details>` : "") +
      `<h3 class="rp-h">Log</h3>${logBlock}</div>`;
  }

  /* put the plain verdict next to the report's own "Match?" wording */
  function decorateReport(d) {
    const map = d.match_cells || {};
    $$("#rp-report table").forEach((table) => {
      const col = $$("thead th", table).findIndex((th) => /^match/i.test(th.textContent.trim()));
      if (col < 0) return;
      $$("tbody tr", table).forEach((tr) => {
        const td = tr.children[col];
        if (!td) return;
        const st = map[td.textContent.replace(/[*`]/g, "").trim()];
        if (st) td.insertAdjacentHTML("afterbegin", pill(st) + " ");
      });
    });
  }

  // ---------------------------------------------------------------- wiring
  function openInCoding(key, pdf) {
    const tab = document.querySelector('.viewtab[data-view="coding"]');
    if (tab) tab.click();
    window.dispatchEvent(new CustomEvent("cs:open-paper", { detail: { key, pdf } }));
  }

  function refocus(id) {
    const el = $("#" + id);
    if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  }

  function wireDetail() {
    const on = (sel, fn) => { const el = $(sel); if (el) el.addEventListener("click", fn); };
    on("#rp-prev", () => step(-1));
    on("#rp-next", () => step(1));
    on("#rp-open-paper", () => openInCoding(S.study, true));
    on("#rp-open-coding", () => openInCoding(S.study, false));
    on("#rp-rerun-btn", () => { if (S.study) startRun("study", [S.study]); });
    on("#rp-why-more", () => { S.whyOpen = !S.whyOpen; renderDetail(); });
    on("#rp-report-btn", () => {
      const el = $("#rp-report");
      if (el) { el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); }
    });
    $$("#rp-dtabs button").forEach((b) => b.addEventListener("click", () => {
      S.dtab = b.dataset.rdtab;
      renderDetail();
      if (S.dtab === "log" && !S.log) loadLog();
    }));
    [["rp-varsearch", "varq"], ["rp-fileq", "fileq"]].forEach(([id, field]) => {
      const el = $("#" + id);
      if (el) el.addEventListener("input", () => { S[field] = el.value; renderDetail(); refocus(id); });
    });
    $$("#rp-detail-body tr.rp-res").forEach((tr) => tr.addEventListener("click", (ev) => {
      if (window.getSelection && String(window.getSelection())) return;   // selecting text
      const cid = tr.dataset.cid;
      S.expanded[cid] = !S.expanded[cid];
      renderDetail();
      if (ev.detail === 0) {                                            // keyboard: keep focus
        const row = $$("#rp-detail-body tr.rp-res").find((x) => x.dataset.cid === cid);
        if (row) $(".rp-toggle", row).focus();
      }
    }));
    $$("#rp-detail-body [data-save]").forEach((b) => b.addEventListener("click", () => saveEdits(b.dataset.save, b)));
    $$("#rp-detail-body [data-undo]").forEach((b) => b.addEventListener("click", () => undoEdit(b.dataset.undo, b)));
  }

  function editPayload(cid) {
    const row = $$("#rp-detail-body tr.rp-res").find((tr) => tr.dataset.cid === cid);
    const host = row ? row.nextElementSibling : null;
    if (!host) return null;
    const val = (f) => {
      const el = host.querySelector(`[data-ef="${f}"]`);
      return el ? el.value : "";
    };
    return {
      source_location: val("source_location"),
      source_quote: val("source_quote"),
      verdict_override: val("verdict_override"),
      verdict_override_reason: val("verdict_override_reason"),
      gap_note: val("gap_note"),
    };
  }

  async function writeEdit(cid, fields, btn) {
    if (lockedNow()) return null;
    const key = S.study;
    btn.disabled = true;
    try {
      const res = await postJSON("api/repro/dossier/edit",
        { key, contrast_id: cid, coder: localStorage.getItem("cs.coder") || "coder", ...fields });
      if (S.study !== key) return res;
      const r = (S.dossier.results || []).find((x) => String(x.contrast_id) === cid);
      if (r && res.row) {
        ["source_location", "source_quote", "verdict_override", "verdict_override_reason",
         "coder_gap_note", "coder_edit_at", "coder", "plain", "plain_note"].forEach((f) => {
          if (res.row[f] !== undefined) r[f] = res.row[f];
        });
      }
      return res;
    } catch (e) {
      toast("Could not save", "err", String(e.message || e));
      return null;
    } finally {
      btn.disabled = false;
    }
  }

  async function refreshAfterWrite() {
    const key = S.study;
    try {
      const [d] = await Promise.all([
        api("api/repro/study/" + encodeURIComponent(key) + "/dossier"), loadOverview()]);
      if (S.study === key) { S.dossier = d; renderDetail(); }
    } catch { renderDetail(); }
  }

  async function saveEdits(cid, btn) {
    const fields = editPayload(cid);
    if (!fields) return;
    const res = await writeEdit(cid, fields, btn);
    if (!res) return;
    if (res.changed) {
      const previous = {};
      (res.changes || []).forEach((c) => {
        previous[c.field === "coder_gap_note" ? "gap_note" : c.field] = c.old;
      });
      S.undo[cid] = previous;
    }
    toast(res.changed ? "Saved" : "Nothing to change", "ok");
    await refreshAfterWrite();
  }

  async function undoEdit(cid, btn) {
    const previous = S.undo[cid];
    if (!previous) return;
    if (!await writeEdit(cid, previous, btn)) return;
    delete S.undo[cid];
    toast("Undone", "ok");
    await refreshAfterWrite();
  }

  async function loadLog() {
    const key = S.study;
    if (!key) return;
    let log;
    try {
      log = await api("api/repro/dossier/log/" + encodeURIComponent(key));
    } catch (e) {
      log = { exists: false, reason: "Could not load the log: " + String(e.message || e) };
    }
    if (S.study !== key) return;
    S.log = log;
    if (S.dtab === "log") renderDetail();
  }

  // ------------------------------------------------------ online edit lock
  /* Edits write the study's stored results and a run writes Datasets/<Key>/, so
     an online project holds the study's edit lock while it is open.  Local
     projects: inert. */
  const LOCK_OFF = "#rp-run-btn, #rp-rerun-btn";
  const lockHost = () => $("#rp-detail-body");

  function paintLock() {
    const C = window.CSOnline;
    const host = lockHost();
    if (!host) return;
    if (!C || !C.active() || !S.locked) {
      if (C) C.locks.clearNotice(host, LOCK_OFF);
      return;
    }
    C.locks.notice(host, S.study || "", S.locked.holder || {}, LOCK_OFF);
  }

  async function holdStudyLock(key) {
    const C = window.CSOnline;
    if (!C || !C.active() || !key) { S.lockKey = ""; S.locked = null; return; }
    if (S.lockKey === key) return;
    if (S.lockKey) C.locks.end(S.lockKey, {});
    S.lockKey = key;
    const r = await C.locks.begin(key, { task: "reproduce", host: lockHost(), disable: LOCK_OFF });
    S.locked = r.ok ? null : r;
    paintLock();
  }

  function releaseStudyLock() {
    const C = window.CSOnline;
    if (C && S.lockKey) C.locks.end(S.lockKey, { host: lockHost(), disable: LOCK_OFF });
    S.lockKey = "";
    S.locked = null;
  }

  function lockedNow() {
    if (!S.locked) return false;
    toast("This study is locked", "err",
      `Locked by ${S.locked.who || "another coder"} — running or editing is disabled until the lock is released.`);
    return true;
  }

  async function openStudy(key, quiet) {
    const changed = key !== S.study;
    S.study = key;
    if (changed) {
      S.varq = ""; S.fileq = ""; S.expanded = {}; S.undo = {}; S.whyOpen = false;
    }
    S.log = null;
    markSelected(!quiet);
    const empty = $("#rp-detail-empty");
    const body = $("#rp-detail-body");
    if (changed && empty && body) {
      empty.textContent = `Loading ${key}…`;
      empty.hidden = false;
      body.hidden = true;
    }
    let dossier, files;
    try {
      [dossier, files] = await Promise.all([
        api("api/repro/study/" + encodeURIComponent(key) + "/dossier"),
        api("api/repro/dossier/files/" + encodeURIComponent(key)).catch(() => null),
      ]);
    } catch (e) {
      if (S.study !== key) return;
      S.dossier = null;
      if (empty) { empty.textContent = `Could not load ${key}: ${String(e.message || e)}`; empty.hidden = false; }
      if (body) body.hidden = true;
      return;
    }
    if (S.study !== key) return;           // a faster click has moved on
    S.dossier = dossier;
    S.files = (files && files.files) || dossier.file_inventory || [];
    renderDetail();
    if (changed) { const pane = $("#rp-detail"); if (pane) pane.scrollTop = 0; }
    if (S.dtab === "log") loadLog();
    holdStudyLock(key);
  }

  function showProgress() {
    const host = $("#rp-table");
    let done = false;
    const tick = async () => {
      if (done) return;
      try {
        const p = await api("api/repro/overview/progress");
        if (!done && p.building && p.total && host) {
          host.innerHTML = `<div class="rp-progress"><div>${p.phase === "folders" ? "Reading data folders" : "Reading studies"}… ` +
            `${p.done} of ${p.total}</div><progress max="${p.total}" value="${p.done}"></progress>` +
            `<div class="rp-muted">Only the first visit takes this long.</div></div>`;
        }
      } catch { /* the overview request reports errors */ }
      if (!done) setTimeout(tick, 600);
    };
    setTimeout(tick, 1000);
    return () => { done = true; };
  }

  async function loadOverview() {
    const stop = S.overview ? null : showProgress();
    let d;
    try { d = await api("api/repro/overview"); }
    finally { if (stop) stop(); }
    S.overview = d;
    renderStatusBar();
    renderList();
    const run = $("#rp-run-btn");
    if (run) run.disabled = S.runActive;
    if (d.run && d.run.running && !S.polling) {
      setRunning(true, KIND_LABEL[d.run.kind] || "Running…");
      startPolling();
    }
  }

  function wire() {
    const search = $("#rp-search");
    if (search) {
      let t = null;
      search.addEventListener("input", () => {
        clearTimeout(t);
        t = setTimeout(() => { S.q = search.value.trim(); renderList(); }, 150);
      });
    }
    const sort = $("#rp-sort");
    if (sort) sort.addEventListener("change", () => { S.sort = sort.value; renderList(); });
    const close = $("#rp-runlog-close");
    if (close) close.addEventListener("click", () => { $("#rp-runlog").hidden = true; });
    const runBtn = $("#rp-run-btn");
    if (runBtn) runBtn.addEventListener("click", toggleMenu);
    const cancel = $("#rp-cancel");
    if (cancel) cancel.addEventListener("click", cancelRun);

    document.addEventListener("click", (e) => {
      const tip = e.target.closest && e.target.closest("#view-reproduction .rp-i");
      if (tip) { e.preventDefault(); openTip(tip); return; }
      closeTip(false);
      // a re-rendered menu item is no longer attached: that click was inside
      if (e.target.isConnected && !e.target.closest(".rp-menu-wrap")) closeMenu(false);
    });
    document.addEventListener("keydown", (e) => {
      if (window.CS.currentView() !== "reproduction") return;
      if (e.key === "Escape") {
        if (closeTip(true) || closeMenu(true)) e.preventDefault();
        return;
      }
      if ((e.key === "ArrowDown" || e.key === "ArrowUp") && e.target.closest
          && e.target.closest("#rp-table")) {
        e.preventDefault();
        step(e.key === "ArrowDown" ? 1 : -1);
        const sel = $("#rp-table .rp-item.sel");
        if (sel) sel.focus();
      }
    });
    window.addEventListener("scroll", () => closeTip(false), true);
  }

  async function ensureStarted() {
    if (S.loading) return;
    S.loading = true;
    try {
      await loadOverview();     // cached server-side: coming back shows current data
      S.started = true;
    } catch (e) {
      const host = $("#rp-table");
      if (host) host.innerHTML = `<div class="an-empty">Could not load the reproduction overview: ${esc(e.message || e)}</div>`;
    } finally {
      S.loading = false;
    }
  }

  function boot() {
    wire();
    document.addEventListener("cs:view", (e) => {
      if (e.detail === "reproduction") {
        ensureStarted().then(() => {
          if (S.study && window.CS.currentView() === "reproduction") openStudy(S.study, true);
        });
        return;
      }
      closeTip(false);
      closeMenu(false);
      if (S.lockKey) releaseStudyLock();     // leaving the study's edit session
    });
    let saved = "coding";
    try { saved = localStorage.getItem("cs.view") || "coding"; } catch { /* ignore */ }
    if (saved === "reproduction") ensureStarted();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
