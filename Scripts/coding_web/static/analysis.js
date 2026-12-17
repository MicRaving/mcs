/* ============================================================
   Coding Studio — Analysis tab
   Publication-bias tables + figures, driven by the Flask
   endpoints under /api/analysis/*.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, toast, api } = window.CS;

  const state = {
    overview: null,
    layer: "meta",
    spec: "post_all",
    question: "post",     // post | persistence | did - never pooled together
    sens: "",             // "" or a mixed-timepoint sensitivity view
    head: null,           // headline rows of the current selection
    exclusions: "on",
    cred: false,
    fullyWithin: false,   // include fully-within (single-arm, no-control) studies
    transfer: false,      // show the transfer outcomes' own pool
    preferParts: false,   // pool the parts of a total instead of the total (next recompute)
    model: "freq",
    muSd: 10,
    tauSd: 0.5,
    tauPrior: "half-normal",
    filterName: "",
    filterValue: "",
    table: "robustness",
    figure: null,
    figLayer: "all",
    figSpec: "all",
    figKind: "all",
    polling: null,
    runActive: false,     // a backend analysis run is in progress
    modFitting: false,    // a /api/analysis/moderate request is in flight
    mods: null,          // moderator catalogue
    selMods: new Set(),  // selected moderator names
    interactions: [],    // [ [a,b], ... ]
    modResult: null,
    modFigures: [],       // one figure per selected moderator (right rail)
    modComponents: null,
    modPanelInited: false,
  };

  const SPEC_ORDER = ["did_all", "did_cred", "post_all", "post_cred",
                      "persistence_all", "persistence_cred",
                      "didpost_all", "didpost_cred", "fupost_all", "fupost_cred",
                      "fudidpost_all", "fudidpost_cred"];
  const KIND_ORDER = ["forest", "forest_four_specs", "funnel", "loo", "moderator",
                      "petpeese", "sdtcomponents", "domain", "intervention_types", "exclusions"];
  const KIND_LABEL = {
    forest: "Forest (overall + domains)", funnel: "Funnel (with Egger line)",
    loo: "Leave-one-out", moderator: "Data-availability moderator", petpeese: "PET-PEESE",
    sdtcomponents: "SDT components (true / fake / response bias)",
    domain: "Susceptibility domains", forest_four_specs: "Four specifications",
    intervention_types: "By intervention type", exclusions: "Exclusions sensitivity",
  };
  // Paper-ready labels (no internal codes).
  const LAYER_LABEL = { meta: "Meta-analysis (reported effects)",
                        sdt: "Re-analysis (signal detection)" };
  const SPEC_LABEL = {
    did_all: "Pretest-corrected difference (DiD), all outcomes",
    did_cred: "Pretest-corrected difference (DiD), credibility",
    post_all: "Posttest, all outcomes",
    post_cred: "Posttest, credibility",
    persistence_all: "Follow-up (persistence), all outcomes",
    persistence_cred: "Follow-up (persistence), credibility",
    didpost_all: "Pretest-corrected where possible, all outcomes",
    didpost_cred: "Pretest-corrected where possible, credibility",
    fupost_all: "Follow-up where available, all outcomes",
    fupost_cred: "Follow-up where available, credibility",
    fudidpost_all: "Follow-up, else pretest-corrected, all outcomes",
    fudidpost_cred: "Follow-up, else pretest-corrected, credibility",
  };
  const SPEC_SHORT = {
    did_all: "DiD - all outcomes", did_cred: "DiD - credibility",
    post_all: "Posttest - all outcomes", post_cred: "Posttest - credibility",
    persistence_all: "Follow-up - all outcomes", persistence_cred: "Follow-up - credibility",
    didpost_all: "DiD where possible - all outcomes", didpost_cred: "DiD where possible - credibility",
    fupost_all: "Follow-up where available - all outcomes",
    fupost_cred: "Follow-up where available - credibility",
    fudidpost_all: "Follow-up else DiD - all outcomes",
    fudidpost_cred: "Follow-up else DiD - credibility",
  };
  const EXCL_LABEL = { on: "Author exclusions applied", off: "Author exclusions ignored" };
  // The three questions, each mapped to the specification metaanalysis.py pools
  // for it.  They are never pooled together.
  const QUESTIONS = [
    { id: "post", name: "Posttest", sub: "Right after the intervention" },
    { id: "persistence", name: "Persistence", sub: "At a later follow-up" },
    { id: "did", name: "Pre\u2192post", sub: "Change from the pretest, against control" },
  ];
  const SENS_LABEL = {
    didpost: "Pretest-corrected where possible, else posttest",
    fupost: "Follow-up where available, else posttest",
    fudidpost: "Follow-up, else pretest-corrected, else posttest",
  };
  const COLUMN_LABEL = {
    layer: "Layer", spec: "Specification", exclusions: "Exclusions",
    study_key: "Study", experiment_id: "Experiment", k: "k",
    n_studies: "Studies in pool", n_quality_excluded: "Excluded (quality guard)",
    n_data_available: "With primary data", n_paper_only: "Paper only",
    n_fallback_sharing: "Sharing fallback",
    dl_est: "Effect (DL, single-level)", est: "Effect (DL)", dl_se: "SE", se: "SE",
    three_est: "Effect (multilevel)", three_lo: "95% CI low (multilevel)",
    three_hi: "95% CI high (multilevel)", two_est: "Effect (two-level)",
    clus_est: "Effect (cluster-robust)", clus_se: "Cluster-robust SE",
    dl_lo: "95% CI low", lo: "95% CI low", dl_hi: "95% CI high", hi: "95% CI high",
    dl_tau2: "Between-study variance", tau2: "Between-study variance", dl_i2: "I-squared (%)",
    i2: "I-squared (%)", two_est: "Two-level random effects", clus_est: "Cluster-robust",
    clus_se: "Cluster-robust SE", n_clusters: "Clusters",
    egger_intercept: "PET (Egger intercept)", egger_se: "PET SE", egger_t: "PET t",
    egger_p: "PET p", egger_slope: "Egger's test slope", egger_slope_se: "Egger slope SE",
    egger_slope_t: "Egger slope t", egger_slope_p: "Egger's test p",
    egger_status: "Egger's test",
    pet: "PET", pet_p: "PET p", peese: "PEESE", peese_p: "PEESE p",
    pet_peese_prefer: "Preferred estimator", pet_peese_est: "PET-PEESE estimate",
    tf_k0: "Trim-and-fill studies added", tf_side: "Trim-and-fill side",
    tf_obs_est: "Observed effect", tf_adj_est: "Adjusted effect", tf_adj_se: "Adjusted SE",
    tf_status: "Trim-and-fill",
    pc_n_sig: "p-curve n (p < .05)", pc_n_below_025: "p < .025",
    pc_prop_below_025: "Proportion p < .025", pc_p_right_skew: "Right-skew p",
    p_uniform_delta: "p-uniform estimate", pcurve_status: "p-curve",
    moderator: "Moderator", level_label: "Level", level: "Level", p: "p",
    moderator_status: "Moderator test",
    dv_domain: "Outcome domain", metric: "Effect metric",
    intervention_type: "Intervention type",
    on_k: "k (applied)", on_est: "Effect (applied)", off_k: "k (ignored)",
    off_est: "Effect (ignored)", delta_off_minus_on: "Change (ignored - applied)",
    unit_type: "Unit", omitted: "Omitted", k_omitted: "k (remaining)",
    full_est: "Full estimate", delta: "Change", influential: "Influential",
    study: "Study", role: "Role", ambiguous: "Ambiguous", n: "n",
    effect_raw: "Effect (unoriented)", effect: "Effect", source: "Source",
    artifact: "Experiment", domain: "Outcome domain", timepoint: "Timepoint",
    veracity: "Veracity", fallback: "Fallback", did_basis: "DiD basis",
    exclusions_embedded: "Exclusions embedded", cond_ambiguous: "Condition ambiguous",
    oriented: "Polarity applied", reported_domain: "Susceptibility domain",
    d_ig: "Discrimination (intervention)", d_cg: "Discrimination (control)",
  };

  function pretty(c) {
    if (COLUMN_LABEL[c]) return COLUMN_LABEL[c];
    const s = String(c).replace(/_/g, " ").trim();
    if (!/^[a-z]/i.test(s)) return s;
    if (s.length <= 3) return s === "p" ? "p" : s.toUpperCase();
    return s.charAt(0).toUpperCase() + s.slice(1);
  }

  const METRIC_LABEL = {
    g: "Standardized mean difference", d: "Standardized mean difference",
    z: "Fisher z", beta: "Regression coefficient", yi: "Reported effect",
    reported: "Reported effect", "d_sdt": "Discrimination (d')",
    "d_sdt_did": "Change in discrimination",
  };
  const LEVEL_LABEL = {
    data_available: "Primary data available", paper_only: "Paper only",
    slope: "Difference (meta-regression)",
  };
  // 2026-09-19: belief_accuracy merged into credibility (retired label omitted).
  const DOMAIN_LABEL = {
    credibility: "Credibility",
    sharing_intention: "Sharing intention", technique_recognition: "Technique recognition",
    attitude_policy: "Attitude / policy",
    search_behavior: "Search behavior", trust: "Trust",
    media_literacy_attitudes: "Media-literacy attitudes",
    critical_thinking: "Critical thinking", information_overload: "Information overload",
    echo_chamber: "Echo chamber", general_transfer: "General transfer", other: "Other",
  };

  function valueLabel(col, v) {
    if (v === null || v === undefined || v === "") return v ?? "";
    if (col === "spec") return SPEC_SHORT[v] || v;
    if (col === "layer") return LAYER_LABEL[v] || v;
    if (col === "exclusions") return EXCL_LABEL[v] || v;
    if (col === "level_label" || col === "moderator") return LEVEL_LABEL[v] || v;
    if (col === "metric") return METRIC_LABEL[v] || v;
    if (col === "dv_domain" || col === "domain") return DOMAIN_LABEL[v] || pretty(v);
    if (col === "veracity") return v === "true_vs_false" ? "True vs. false items" : v;
    return v;
  }

  // ---------------------------------------------------------------- helpers
  const num = (v) => {
    if (v === null || v === undefined || v === "" || v === "nan" || v === "NaN") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  const fmt = (v, d = 2) => {
    const n = num(v);
    if (n === null) return v === "" || v === null || v === undefined ? "–" : String(v);
    const out = n.toFixed(d);
    return Number(out) === 0 ? out.replace(/^-/, "") : out;
  };
  const ci = (lo, hi, d = 2) => `[${fmt(lo, d)}, ${fmt(hi, d)}]`;
  const estCI = (r, pre) => num(r?.[`${pre}_est`]) === null ? "–"
    : `${fmt(r[`${pre}_est`])} ${ci(r[`${pre}_lo`], r[`${pre}_hi`])}`;
  const count = (v) => num(v) === null ? "–" : Number(v).toLocaleString("en-US");

  // Request tokens: a loader takes one when it starts and drops its response
  // when a newer request of the same kind has started since.
  const latest = {};
  function ticket(name) {
    const n = latest[name] = (latest[name] || 0) + 1;
    return () => latest[name] === n;
  }

  function info(text, label = "Explanation") {
    return `<details class="an-info"><summary aria-label="${esc(label)}" title="${esc(label)}">ⓘ</summary>` +
      `<div class="an-pop">${text}</div></details>`;
  }

  const loading = (what) => `<div class="an-empty"><span class="spinner"></span> ${esc(what)}</div>`;

  async function fetchTable(name) {
    const p = new URLSearchParams({ name, limit: "3000" });
    if (state.layer) p.set("layer", state.layer);
    if (state.spec) p.set("spec", state.spec);
    p.set("exclusions", state.exclusions);
    p.set("fully_within", state.fullyWithin ? "1" : "0");
    try { return await api(`api/analysis/table?${p}`); }
    catch (e) { return { rows: [], columns: [], failed: String(e.message || e) }; }
  }

  function renderTable(columns, rows, { numeric = "auto", labels = {} } = {}) {
    if (!rows || !rows.length) return `<div class="an-empty">No rows for this selection.</div>`;
    const isNum = {};
    const isInt = {};
    columns.forEach((c) => {
      if (numeric === "all") { isNum[c] = true; return; }
      let ok = 0, seen = 0, allInt = true;
      for (const r of rows) {
        const v = r[c];
        if (v === "" || v === null || v === undefined) continue;
        seen++;
        const n = num(v);
        if (n !== null) {
          ok++;
          if (Math.abs(n - Math.round(n)) > 1e-9) allInt = false;
        }
      }
      isNum[c] = seen > 0 && ok / seen > 0.7;
      isInt[c] = isNum[c] && allInt;
    });
    const isBool = (c) => /influential|flag|oriented|_embedded|ambiguous|^is_|restricted/i.test(c) &&
      rows.some((r) => ["0", "1"].includes(String(r[c]))) &&
      rows.every((r) => r[c] === "" || r[c] === null || ["0", "1"].includes(String(r[c])));
    const head = columns.map((c) => `<th>${esc(labels[c] || pretty(c))}</th>`).join("");
    const isPCol = (c) => c === "p" || /_p$/.test(c) || c === "pc_p_right_skew";
    const body = rows.map((r) => "<tr>" + columns.map((c) => {
      const v = r[c];
      if (isBool(c) && ["0", "1"].includes(String(v))) {
        const on = String(v) === "1";
        return `<td class="bool-${on ? "true" : "false"}">${on ? "yes" : "no"}</td>`;
      }
      if (isPCol(c) && num(v) !== null) return `<td class="num">${esc(fmtP(v))}</td>`;
      if (isNum[c]) return `<td class="num">${esc(fmt(v, isInt[c] ? 0 : /tau|\u03c4|^vbar$/.test(c) ? 3 : 2))}</td>`;
      return `<td>${esc(valueLabel(c, v))}</td>`;
    }).join("") + "</tr>").join("");
    return `<table class="an-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
  }

  function kpi(label, value, sub = "", cls = "", explain = "") {
    return `<div class="kpi ${cls}">` +
      `<div class="k"><span>${esc(label)}</span>${explain ? info(esc(explain), label) : ""}</div>` +
      `<div class="v">${value}</div>${sub ? `<div class="s">${sub}</div>` : ""}</div>`;
  }

  // ---------------------------------------------------------------- markdown
  function inline(md) {
    return esc(md)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  }

  function renderMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0, list = null;
    const flushList = () => { if (list) { out.push(`<${list.tag}>${list.items.join("")}</${list.tag}>`); list = null; } };
    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line)) {
        flushList();
        const buf = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
        continue;
      }
      if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
        flushList();
        const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const head = cells(line);
        i += 2;
        const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
        out.push("<table><thead><tr>" + head.map((c) => `<th>${inline(c)}</th>`).join("") +
          "</tr></thead><tbody>" + rows.map((r) => "<tr>" + r.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") +
          "</tbody></table>");
        continue;
      }
      const h = line.match(/^(#{1,6})\s+(.*)$/);
      if (h) { flushList(); out.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`); i++; continue; }
      const ul = line.match(/^\s*[-*]\s+(.*)$/);
      const ol = line.match(/^\s*\d+\.\s+(.*)$/);
      if (ul || ol) {
        const tag = ul ? "ul" : "ol";
        if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
        list.items.push(`<li>${inline((ul || ol)[1])}</li>`);
        i++; continue;
      }
      if (/^\s*>\s?/.test(line)) {
        flushList();
        out.push(`<blockquote>${inline(line.replace(/^\s*>\s?/, ""))}</blockquote>`);
        i++; continue;
      }
      if (!line.trim()) { flushList(); i++; continue; }
      flushList();
      out.push(`<p>${inline(line)}</p>`);
      i++;
    }
    flushList();
    return out.join("\n");
  }

  // ---------------------------------------------------------------- view toggle
  function showView(view) {
    // an online member never opens a tab they lack the right for (tabrights.js)
    const rights = window.CS && window.CS.tabRights;
    if (rights) view = rights.guard(view);
    const views = { coding: $("#view-coding"), screening: $("#view-screening"),
                    agreement: $("#view-agreement"),
                    coverage: $("#view-coverage"),
                    analysis: $("#view-analysis"),
                    reproduction: $("#view-reproduction"),
                    scheme: $("#view-scheme"), settings: $("#view-settings") };
    Object.entries(views).forEach(([name, el]) => { if (el) el.hidden = name !== view; });
    $$(".viewtab").forEach((b) => {
      const active = b.dataset.view === view;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    try { localStorage.setItem("cs.view", view); } catch { /* ignore */ }
    document.body.classList.toggle("view-analysis", view === "analysis");
    document.body.classList.toggle("view-screening", view === "screening");
    document.body.classList.toggle("view-agreement", view === "agreement");
    document.body.classList.toggle("view-reproduction", view === "reproduction");
    document.body.classList.toggle("view-scheme", view === "scheme");
    document.body.classList.toggle("view-settings", view === "settings");
    document.dispatchEvent(new CustomEvent("cs:view", { detail: view }));
    if (view === "analysis") {
      if (!state.overview) refresh();
      else loadOverview().catch(() => {});   // freshness may have changed meanwhile
    }
    if (view === "analysis") window.dispatchEvent(new Event("resize"));
    // the tab in use keeps its label, so the strip has to be measured again
    if (window.CS && typeof window.CS.fitTopbar === "function") window.CS.fitTopbar();
  }

  // The scheme editor is a view of its own, and it needs to come back to
  // whatever view the user came from.
  window.CS.showView = showView;

  // ---------------------------------------------------------------- selects
  function fillSelect(el, values, current, labeler = (v) => v) {
    el.innerHTML = values.map((v) =>
      `<option value="${esc(v)}"${String(v) === String(current) ? " selected" : ""}>${esc(labeler(v))}</option>`).join("");
  }

  function specFromState() {
    return `${state.sens || state.question}_${state.cred ? "cred" : "all"}`;
  }

  function syncControls() {
    $$("#an-layer-switch button").forEach((b) =>
      b.classList.toggle("active", b.dataset.layer === state.layer));
    $$("#an-model-switch button").forEach((b) =>
      b.classList.toggle("active", b.dataset.model === state.model));
    const priors = $("#an-priors"); if (priors) priors.hidden = state.model !== "bayes";
    const mu = $("#an-mu-prior"); if (mu) mu.value = String(state.muSd);
    const tp = $("#an-tau-prior"); if (tp) tp.value = `${state.tauPrior}|${state.tauSd}`;
    const sens = $("#an-sens-spec"); if (sens) sens.value = state.sens;
    const cred = $("#an-cred"); if (cred) cred.checked = !!state.cred;
    const ex = $("#an-excl-on"); if (ex) ex.checked = state.exclusions !== "off";
    const fw = $("#an-fully-within"); if (fw) fw.checked = !!state.fullyWithin;
    const tr = $("#an-transfer"); if (tr) tr.checked = !!state.transfer;
    const pp = $("#an-prefer-parts"); if (pp) pp.checked = !!state.preferParts;
    renderChips();
  }

  // Every setting that differs from the default is visible and removable, also
  // while "More..." is closed.
  function changedSettings() {
    const out = [];
    if (state.sens) out.push(["Sensitivity: " + SENS_LABEL[state.sens], () => { state.sens = ""; }]);
    if (state.model === "bayes") out.push(["Bayesian", () => { state.model = "freq"; }]);
    if (state.model === "bayes" && (state.muSd !== 10 || state.tauSd !== 0.5 || state.tauPrior !== "half-normal")) {
      out.push([`Priors: μ N(0, ${state.muSd}²), τ ${state.tauPrior}(${state.tauSd})`,
        () => { state.muSd = 10; state.tauSd = 0.5; state.tauPrior = "half-normal"; }]);
    }
    if (state.cred) out.push(["Credibility only", () => { state.cred = false; }]);
    if (state.exclusions === "off") out.push(["Author exclusions ignored", () => { state.exclusions = "on"; }]);
    if (state.fullyWithin) out.push(["Fully-within included", () => { state.fullyWithin = false; }]);
    if (state.transfer) out.push(["Transfer outcomes shown", () => { state.transfer = false; }]);
    if (state.preferParts) out.push(["Parts instead of totals", () => { state.preferParts = false; }]);
    return out;
  }

  function renderChips() {
    const host = $("#an-chips");
    if (!host) return;
    const chips = changedSettings();
    host.innerHTML = chips.map(([label], i) =>
      `<button class="an-chip" data-i="${i}" title="Remove this setting">${esc(label)} <span aria-hidden="true">✕</span></button>`).join("");
    $$("#an-chips .an-chip").forEach((b) => b.addEventListener("click", () => {
      chips[Number(b.dataset.i)][1]();
      selectionChanged();
    }));
  }

  // The one path for every change of the selection: nothing computed for the old
  // selection stays on screen under the new controls.
  function selectionChanged() {
    state.spec = specFromState();
    syncControls();
    invalidateModerator();
    ticket("prior");
    const prior = $("#an-sens-panel");
    if (prior) { prior.hidden = true; prior.innerHTML = ""; }
    updateFreshness();
    loadSummary();
    refreshQuality();
    renderFigureList();
    renderEffectsFigure();
    scheduleModeratorFit();
    updateHint();
    updateApaStale();
    renderApaEcho();
    loadTransfer();
  }

  const TRANSFER_QUESTION = { posttest: "Posttest", persistence: "Persistence", "pre->post": "Pre\u2192post" };

  // The transfer outcomes' own pool, as the last run wrote it.  It is shown
  // beside the main estimates and never changes them.
  async function loadTransfer() {
    const card = $("#an-transfer-card");
    if (!card) return;
    const current = ticket("transfer");
    card.hidden = !state.transfer;
    if (!state.transfer) { card.innerHTML = ""; return; }
    let data;
    try { data = await api("api/analysis/transfer"); }
    catch (e) { data = { failed: String(e.message || e) }; }
    if (!current()) return;
    const head = "<h3>Transfer outcomes</h3><p class=\"an-note\">A pool of their own: reported " +
      "effects of rows coded as transfer outcomes, author exclusions applied. They are in none " +
      "of the other estimates, and the subgroup and sensitivity settings do not apply here. " +
      "The line for all of them mixes different constructs.</p>";
    let body;
    if (data.failed) body = `<div class="an-empty">${esc(data.failed)}</div>`;
    else if (!data.built) body = `<div class="an-empty">Not computed yet. Press Recompute at the top.</div>`;
    else if (!data.rows.length) body = `<div class="an-empty">No result is coded as a transfer outcome yet.</div>`;
    else body = `<table class="an-table"><thead><tr><th>Question</th><th>Outcomes</th><th>k</th>` +
      `<th>Studies</th><th>Multilevel</th><th>DL</th><th>RVE</th></tr></thead><tbody>` +
      data.rows.map((r) => `<tr><td>${esc(TRANSFER_QUESTION[r.question] || r.question)}</td>` +
        `<td>${esc(String(r.group).replace(/_/g, " "))}</td>` +
        `<td class="num">${esc(count(r.dl_k))}</td><td class="num">${esc(count(r.n_studies))}</td>` +
        ["three", "dl", "rve"].map((p) => `<td class="num">${esc(estCI(r, p))}</td>`).join("") +
        `</tr>`).join("") + `</tbody></table>`;
    card.innerHTML = head + `<div style="overflow-x:auto">${body}</div>`;
  }

  // ---------------------------------------------------------------- render
  // Bayes-factor evidence labels (Jeffreys / Lee & Wagenmakers).  ``yes`` is what a
  // factor above 1 supports, ``no`` what a factor below 1 supports.
  function bfEvidence(bf, yes, no) {
    if (bf === null) return "not estimated";
    const strength = bf >= 1 ? bf : 1 / bf;
    const label = strength >= 100 ? "extreme" : strength >= 30 ? "very strong"
      : strength >= 10 ? "strong" : strength >= 3 ? "moderate" : "anecdotal";
    return `${label} evidence for ${bf >= 1 ? yes : no}`;
  }

  function bfFmt(v) {
    const n = num(v);
    if (n === null) return "–";
    if (!isFinite(n)) return ">1,000,000";
    if (n >= 1e6) return ">1,000,000";
    if (n > 1000) return ">1,000";
    if (n <= 1 / 1e6) return "<1/1,000,000";
    if (n < 1 / 1000) return "<1/1,000";
    return n.toFixed(3);
  }

  // W6-AN: the normal-normal Bayes factor over thousands of contrasts can
  // overflow to ~1e200.  The backend sends a guarded presentation
  // (`*_present`: {display, log10, capped, note}); fall back to a local cap when
  // an older backend omits it.  The posterior mean and P(effect > 0) are the
  // headline; the BF is never rendered raw.
  function bfPresent(present, rawValue) {
    if (present && typeof present === "object" && present.display) {
      return { display: present.display, log10: num(present.log10),
               capped: !!present.capped, note: present.note || "" };
    }
    const n = num(rawValue);
    const capped = n !== null && (!isFinite(n) || n >= 1e6 || n <= 1 / 1e6);
    return { display: bfFmt(rawValue), log10: (n !== null && isFinite(n) && n > 0) ? Math.log10(n) : null,
             capped, note: capped ? "raw Bayes factor is numerically extreme" : "" };
  }

  const unitName = () => state.layer === "sdt" ? "Δd′" : "g";

  function headRow(spec) {
    return (state.head || []).find((r) => r.spec === spec) || null;
  }

  // The three questions are the selector: each card carries its own multilevel
  // estimate for the current layer, subgroup and settings.
  function renderQuestions(status = "") {
    const host = $("#an-questions");
    if (!host) return;
    const suffix = state.cred ? "cred" : "all";
    host.innerHTML = QUESTIONS.map((q) => {
      const r = headRow(`${q.id}_${suffix}`);
      const on = !state.sens && state.question === q.id;
      let body;
      if (status === "loading") body = `<span class="an-q-val"><span class="spinner"></span></span>`;
      else if (!r || !r.k || num(r.three_est) === null) {
        body = `<span class="an-q-val">–</span><span class="an-q-ci">${status === "error" ? "Could not load" : "Not computed for this selection"}</span>`;
      } else {
        body = `<span class="an-q-val">${fmt(r.three_est)} <small>${unitName()}, multilevel</small></span>` +
          `<span class="an-q-ci">95% CI ${ci(r.three_lo, r.three_hi)}</span>` +
          `<span class="an-q-n">${count(r.k)} contrasts · ${count(r.n_studies)} studies</span>`;
      }
      return `<button class="an-q" data-q="${q.id}" aria-pressed="${on}">` +
        `<span class="an-q-name">${esc(q.name)}</span><span class="an-q-sub">${esc(q.sub)}</span>${body}</button>`;
    }).join("");
    $$("#an-questions .an-q").forEach((b) => b.addEventListener("click", () => {
      if (!state.sens && state.question === b.dataset.q) return;
      state.question = b.dataset.q;
      state.sens = "";
      selectionChanged();
    }));
  }

  function stripItem(label, value, sub = "") {
    return `<div class="an-stripitem"><span class="l">${esc(label)}</span><b>${esc(value)}</b>` +
      `${sub ? `<span class="s">${esc(sub)}</span>` : ""}</div>`;
  }

  // The other estimators of the same pool, beside the multilevel headline.
  function renderStrip(bayes = null) {
    const host = $("#an-strip");
    if (!host) return;
    const r = headRow(state.spec);
    if (!r || !r.k) { host.innerHTML = ""; return; }
    const units = state.layer === "sdt"
      ? "Δd′ is the intervention-minus-control difference in discrimination (probit units), from studies with true and false items. It is not comparable with the meta-analysis g."
      : "g is Hedges’ g (SD units) of the coded intervention-versus-control contrasts; higher is more desirable.";
    const explain =
      `<p><b>Multilevel</b> (headline): contrasts in experiments in studies. The variance at each level is ` +
      `estimated (REML), and the weights and interval allow for contrasts of one study belonging together.</p>` +
      `<p><b>DL</b>: single-level random effects, every contrast treated as independent.</p>` +
      `<p><b>RVE</b> (robust variance estimation): clustered by study. Each study is weighted by its mean ` +
      `sampling variance plus the between-study variance (correlation .5 assumed within a study), with ` +
      `small-sample corrected (CR2) standard errors.</p>` +
      `<p>${units}</p>` +
      `<p>“Studies” are the sources with at least one poolable contrast in this selection, fewer than the studies included in the review or coded.</p>`;
    const items = [];
    if (state.sens) {
      items.push(`<div class="an-stripitem sens"><span class="l">Sensitivity view</span><b>${esc(SENS_LABEL[state.sens])}</b>` +
        `<span class="s">Mixes timepoints</span></div>`);
      items.push(stripItem("Multilevel", estCI(r, "three"), `${count(r.k)} contrasts · ${count(r.n_studies)} studies`));
    }
    items.push(stripItem("Single-level (DL)", estCI(r, "dl")));
    items.push(stripItem("Robust variance (RVE)", estCI(r, "rve")));
    items.push(stripItem("Heterogeneity", num(r.dl_i2) !== null ? `I² ${fmt(r.dl_i2, 0)}%` : "–",
      num(r.dl_tau2) !== null ? `τ² ${fmt(r.dl_tau2, 3)}` : ""));
    if (state.model === "bayes" && bayes?.pooled) {
      const bp = bayes.pooled;
      items.push(stripItem("Bayesian (single-level)", `${fmt(bp.est)} ${ci(bp.lo, bp.hi)}`, "95% credible interval"));
    }
    host.innerHTML = items.join("") + info(explain, "What these estimates are");
  }

  function renderKpis(pb, bayes, sdtc) {
    const pbr = (pb.rows || [])[0] || null;
    const filtered = !!(state.filterName && state.filterValue);
    const cards = [];
    if (state.model === "bayes") {
      if (bayes?.pooled) {
        const bp = bayes.pooled;
        const bfCard = (label, present, raw, explain, yes, no) => {
          const short = String(present.display).replace(/\s*\(effectively certain[^)]*\)/, "");
          const log = present.log10 !== null ? ` Log\u2081\u2080 BF = ${present.log10.toFixed(1)}.` : "";
          return kpi(label, esc(short), esc(bfEvidence(num(raw), yes, no)), "",
            [explain + log, present.note].filter(Boolean).join(" "));
        };
        cards.push(
          kpi("P(effect > 0)", fmt(bp.p_gt0, 3), "posterior", bp.p_gt0 >= 0.95 ? "" : "warn",
            "Posterior probability that the pooled effect is positive."),
          kpi("τ (posterior)", fmt(bp.tau, 3), `95% CrI ${ci(bp.tau_lo, bp.tau_hi, 3)}`, "",
            "Between-contrast standard deviation of the true effects."),
          bfCard("BF₁₀ (effect)", bfPresent(bp.bf10_present, bp.bf10), bp.bf10,
            "Evidence for a non-zero pooled effect.", "an effect", "no effect"),
          bfCard("BF₀₁ (τ = 0)", bfPresent(bp.bf01_tau0_present, bp.bf01_tau0), bp.bf01_tau0,
            "Above 1 the data favour no heterogeneity.", "no heterogeneity", "heterogeneity"));
        const bb = bayes.bias;
        if (bb) {
          cards.push(
            kpi("PET (Bayes)", fmt(bb.pet), `95% CrI ${ci(bb.pet_lo, bb.pet_hi)}`, "",
              "Intercept of the effect on its standard error: a bias-adjusted effect."),
            kpi("Egger slope (Bayes)", fmt(bb.egger_slope),
              `95% CrI ${ci(bb.egger_slope_lo, bb.egger_slope_hi)}`,
              num(bb.egger_p_pos) > 0.95 ? "warn" : "",
              "Small-study asymmetry: slope of the effect on its standard error."));
        }
      } else {
        cards.push(kpi("Bayesian estimate", "–", "not estimated for this selection"));
      }
    }
    if (state.layer === "sdt") {
      const comp = {};
      (sdtc.rows || []).forEach((r) => { comp[r.component] = r; });
      [["True score", "True items"], ["Fake score", "False items"],
       ["Response bias (criterion c)", "Response bias (c)"]].forEach(([key, label]) => {
        const c = comp[key];
        cards.push(c ? kpi(label, fmt(c.est), `95% CI ${ci(c.lo, c.hi)}`)
          : kpi(label, "–", "not computed"));
      });
    } else if (pbr) {
      const all = filtered ? " · all studies" : "";
      const eggerP = num(pbr.egger_slope_p);
      cards.push(
        kpi("Egger’s test", fmt(pbr.egger_slope), (eggerP !== null ? pText(eggerP) : "not assessed") + all,
          eggerP !== null && eggerP < 0.05 ? "warn" : "",
          "Slope of the effect on its standard error; a small p suggests small-study bias."),
        kpi("PET", fmt(pbr.egger_intercept), (num(pbr.egger_p) !== null ? pText(pbr.egger_p) : "not assessed") + all, "",
          "Bias-adjusted effect: intercept of the effect on its standard error."),
        kpi("PET-PEESE", pbr.pet_peese_prefer ? fmt(pbr.pet_peese_est) : "–",
          (pbr.pet_peese_prefer ? `uses ${esc(pbr.pet_peese_prefer)}` : "not assessed") + all, "",
          "Bias-adjusted effect; PEESE replaces PET when PET differs from zero."),
        kpi("Trim-and-fill", num(pbr.tf_adj_est) !== null ? fmt(pbr.tf_adj_est) : "–",
          (num(pbr.tf_k0) !== null ? `${count(pbr.tf_k0)} contrasts filled in` : "not assessed") + all, "",
          "Effect after filling in the contrasts a symmetric funnel would contain."));
    }
    $("#an-kpis").innerHTML = cards.join("") || (state.layer === "sdt" ? ""
      : `<p class="an-note">Publication-bias tests are not computed for this view.</p>`);
  }

  function summaryBlock(title, columns, rows, opts) {
    if (!rows || !rows.length) return "";
    return `<div><h3>${esc(title)}</h3>${renderTable(columns, rows, opts)}</div>`;
  }

  function filterParams(p) {
    if (state.filterName && state.filterValue) {
      p.set("filter_name", state.filterName);
      p.set("filter_value", state.filterValue);
    }
    p.set("fully_within", state.fullyWithin ? "1" : "0");
    return p;
  }

  // The prior controls apply to every Bayesian pool on the page, not only to
  // /bayes: without them /subgroup and /pooled silently used the default prior.
  function priorParams(p) {
    p.set("mu_sd", String(state.muSd));
    p.set("tau_sd", String(state.tauSd));
    p.set("tau_prior", state.tauPrior);
    return p;
  }

  async function fetchSubgroup(by, bayes = false) {
    // scope: the subgroup rows must come from the same (restricted/unrestricted)
    // row set as the pooled estimate shown beside them.
    const p = new URLSearchParams({ by, layer: state.layer, spec: state.spec,
                                    exclusions: state.exclusions,
                                    scope: (state.cred ? "restricted" : "unrestricted") });
    if (bayes) { p.set("model", "bayes"); priorParams(p); }
    filterParams(p);
    try { return await api(`api/analysis/subgroup?${p}`); } catch { return { rows: [] }; }
  }

  // Multilevel, DL and RVE for the three questions (and the sensitivity view).
  async function fetchHeadline() {
    const suffix = state.cred ? "cred" : "all";
    const specs = QUESTIONS.map((q) => `${q.id}_${suffix}`);
    if (state.sens) specs.push(state.spec);
    const p = new URLSearchParams({ name: "headline", layer: state.layer, spec: specs.join(","),
                                    exclusions: state.exclusions });
    filterParams(p);
    return (await api(`api/analysis/table?${p}`)).rows || [];
  }

  async function fetchBayes(sensitivity = false) {
    const p = new URLSearchParams({ layer: state.layer, spec: state.spec,
                                    exclusions: state.exclusions,
                                    scope: (state.cred ? "restricted" : "unrestricted"),
                                    mu_sd: String(state.muSd),
                                    tau_sd: String(state.tauSd),
                                    tau_prior: state.tauPrior });
    filterParams(p);
    if (sensitivity) p.set("sensitivity", "1");
    try { return await api(`api/analysis/bayes?${p}`); } catch { return null; }
  }

  async function showSensitivity() {
    const host = $("#an-sens-panel");
    if (!host) return;
    const current = ticket("prior");
    host.hidden = false;
    host.innerHTML = loading("Computing prior sensitivity…");
    const d = await fetchBayes(true);
    if (!current()) return;
    if (!d || !d.ok || !d.sensitivity) {
      host.innerHTML = `<div class="an-empty">Prior sensitivity unavailable for this selection.</div>`;
      return;
    }
    const muRows = (d.sensitivity.mu || []).map((r) => `<tr>
      <td>N(0, ${esc(r.mu_sd)}²)</td><td class="num">${esc(bfFmt(r.bf10))}</td>
      <td class="num">${esc(fmt(r.est))}</td><td class="num">${esc(fmt(r.lo))}, ${esc(fmt(r.hi))}</td></tr>`).join("");
    const tauRows = (d.sensitivity.tau || []).map((r) => `<tr>
      <td>${esc(r.tau_prior)}(${esc(r.tau_sd)})</td><td class="num">${esc(bfFmt(r.bf01_tau0))}</td>
      <td class="num">${esc(fmt(r.tau, 3))}</td><td class="num">${esc(bfFmt(r.bf10))}</td></tr>`).join("");
    host.innerHTML =
      `<p class="an-note">Prior sensitivity — the posterior mean/CrI are stable, but Bayes factors move ` +
      `with the prior. Selected: μ ~ N(0, ${esc(d.prior.mu_sd)}²), τ ~ ${esc(d.prior.tau_prior)}(${esc(d.prior.tau_sd)}).</p>` +
      `<div class="an-sens-grid">` +
      `<div><h4>Effect prior (μ)</h4><table class="an-table"><thead><tr><th>Prior</th><th>BF₁₀</th><th>Mean</th><th>95% CrI</th></tr></thead><tbody>${muRows}</tbody></table></div>` +
      `<div><h4>Heterogeneity prior (τ)</h4><table class="an-table"><thead><tr><th>Prior</th><th>BF₀₁(τ=0)</th><th>τ</th><th>BF₁₀</th></tr></thead><tbody>${tauRows}</tbody></table></div>` +
      `</div>`;
  }

  // "0.22 [0.21, 0.23]" per estimator: multilevel first, DL and RVE beside it.
  const EST_COLS = ["Multilevel [95% CI]", "DL [95% CI]", "RVE [95% CI]"];
  const estCells = (r) => ({ [EST_COLS[0]]: estCI(r, "three"), [EST_COLS[1]]: estCI(r, "dl"),
                             [EST_COLS[2]]: estCI(r, "rve") });

  function levelBlock(title, data) {
    const rows = (data.rows || []).map((r) => ({
      Level: r.label, k: r.k, Studies: r.n_studies,
      ...estCells({ ...r, dl_est: r.est, dl_lo: r.lo, dl_hi: r.hi }), "I² (%)": fmt(r.i2, 0),
    }));
    return summaryBlock(title, ["Level", "k", "Studies", ...EST_COLS, "I² (%)"], rows);
  }

  async function loadSummary() {
    const current = ticket("summary");
    const bayesOn = state.model === "bayes";
    const host = $("#an-summary");
    state.head = null;
    renderQuestions("loading");
    $("#an-strip").innerHTML = "";
    $("#an-kpis").innerHTML = "";
    host.innerHTML = loading("Loading results…");
    const headP = fetchHeadline().then((rows) => {
      if (!current()) return;
      state.head = rows;
      renderQuestions();
      renderStrip();
    }).catch((e) => {
      if (!current()) return;
      renderQuestions("error");
      toast("Could not load the estimates", "err", String(e.message || e));
    });
    const [pb, mod, ex, age, itype, dom, bayes, sdtc] = await Promise.all([
      fetchTable("publication_bias"), fetchTable("moderator"), fetchTable("exclusions_onoff"),
      fetchSubgroup("Age_Group", bayesOn), fetchSubgroup("Intervention_Type", bayesOn),
      bayesOn ? Promise.resolve({ rows: [] }) : fetchSubgroup("dv_domain"),
      bayesOn ? fetchBayes() : Promise.resolve(null),
      state.layer === "sdt" ? fetchTable("sdt_components") : Promise.resolve({ rows: [], columns: [] }),
    ]);
    await headP;
    if (!current()) return;
    const ok = bayes && bayes.ok ? bayes : null;
    renderStrip(ok);
    renderKpis(pb, ok, sdtc);

    const filtered = !!(state.filterName && state.filterValue);
    const head = headRow(state.spec);
    const pooled = head && head.k ? summaryBlock("Pooled estimates",
      ["k", "Studies", ...EST_COLS, "I² (%)", "τ² (DL)"],
      [{ k: head.k, Studies: head.n_studies, ...estCells(head), "I² (%)": fmt(head.dl_i2, 0),
         "τ² (DL)": fmt(head.dl_tau2, 3) }]) : "";
    // Tables published before the contrast-level component existed carry no
    // tau2_effect; their tau2_cluster was the spread between contrasts.
    const hasEffectLevel = head && num(head.tau2_effect) !== null;
    const varBlock = head && num(head.tau2_study) !== null
      ? summaryBlock("Variance components (multilevel model)", ["Level", "τ²"], [
          { Level: "Between contrasts of one experiment",
            "τ²": fmt(hasEffectLevel ? head.tau2_effect : head.tau2_cluster, 3) },
          ...(hasEffectLevel
            ? [{ Level: "Between experiments of one study", "τ²": fmt(head.tau2_cluster, 3) }]
            : []),
          { Level: "Between studies", "τ²": fmt(head.tau2_study, 3) },
        ])
      : "";
    const pbCols = ["k", "n_studies", "n_quality_excluded",
      "egger_slope", "egger_slope_p", "egger_intercept", "egger_p",
      "pet", "peese", "pet_peese_prefer", "pet_peese_est", "tf_k0", "tf_adj_est",
      "pc_n_sig", "pcurve_status"];
    const compCols = ["component", "k", "n_studies", "est", "lo", "hi", "tau2", "i2"];
    const modCols = ["moderator", "level_label", "k", "est", "lo", "hi", "p", "moderator_status"];
    const exCols = ["layer", "spec", "on_k", "on_est", "off_k", "off_est", "delta_off_minus_on"];
    const bSubCols = ["label", "k", "n_studies", "est", "lo", "hi", "tau", "p_gt0"];
    const bDomCols = ["dv_domain", "k", "n_studies", "est", "lo", "hi", "tau", "p_gt0"];
    const post = { labels: { est: "Posterior mean", lo: "95% CrI low", hi: "95% CrI high",
                             tau: "τ", p_gt0: "P(effect > 0)", bf10: "BF₁₀",
                             bf01_tau0: "BF₀₁ (τ = 0)" } };
    const fnote = filtered
      ? `<p class="an-note">Subgroup: <b>${esc(filterLabel())}</b>. The estimates are restricted to it; the ` +
        `publication-bias, data-availability and exclusion tables cover all studies.</p>`
      : "";
    const biasBlock = state.layer === "sdt"
      ? summaryBlock("SDT components — true items · false items · response bias",
                     compCols, (sdtc.rows || []))
      : summaryBlock("Publication-bias tests",
                     pbCols.filter((c) => c in ((pb.rows || [])[0] || {})), pb.rows || []);
    let blocks;
    if (bayesOn) {
      blocks = ok && ok.pooled ? [
        pooled,
        summaryBlock("Bayesian random-effects model (posterior mean, 95% credible interval)",
          ["k", "n_studies", "est", "lo", "hi", "tau", "bf10", "bf01_tau0", "p_gt0"],
          [{ ...ok.pooled, bf10: bfPresent(ok.pooled.bf10_present, ok.pooled.bf10).display,
             bf01_tau0: bfPresent(ok.pooled.bf01_tau0_present, ok.pooled.bf01_tau0).display }], post),
        summaryBlock("Effects by age (Bayes)", bSubCols, ok.age, post),
        summaryBlock("Effects by intervention type (Bayes)", bSubCols, ok.intervention, post),
        summaryBlock("By primary-data availability (Bayes)", bSubCols, ok.data_available, post),
        summaryBlock("By outcome domain (Bayes)", bDomCols, (ok.domain || []).slice(0, 20), post),
        varBlock, biasBlock,
        summaryBlock("Author exclusions applied vs ignored (DL)", exCols, ex.rows),
      ] : [pooled, `<div class="an-empty">The Bayesian model could not be estimated for this selection.</div>`];
    } else {
      blocks = [
        pooled, varBlock,
        levelBlock("Effects by age", age),
        levelBlock("Effects by intervention type", itype),
        levelBlock("Effects by outcome domain", dom),
        biasBlock,
        summaryBlock("Primary data available vs paper only (DL)", modCols, mod.rows),
        summaryBlock("Author exclusions applied vs ignored (DL)", exCols, ex.rows),
      ];
    }
    const body = blocks.join("");
    const failed = [pb, mod, ex, sdtc].some((t) => t && t.failed)
      ? `<p class="an-warn">Some tables could not be loaded.</p>` : "";
    host.innerHTML = body ? fnote + failed + body
      : failed + `<div class="an-empty">No results for this selection yet. Press <b>Recompute</b> at the top to build the tables.</div>`;
  }

  function filterLabel() {
    const sel = $("#an-filter");
    if (!sel || !sel.selectedOptions || !sel.selectedOptions.length) return "";
    return sel.selectedOptions[0].textContent.trim().replace(/\s*\(\d+\)$/, "");
  }

  let filterLoaded = false;
  async function loadFilterOptions() {
    if (filterLoaded) return;
    const sel = $("#an-filter");
    if (!sel) return;
    try {
      const d = await moderatorCatalog();
      let html = `<option value="">All studies</option>`;
      (d.featured || []).forEach((m) => {
        const levels = m.levels || [];
        if (!levels.length) return;
        html += `<optgroup label="${esc(m.label)}">`;
        levels.forEach((lv) => {
          html += `<option value="${esc(m.name)}|${esc(lv.value)}">` +
                  `${esc(m.label)}: ${esc(lv.label)} (${lv.n_studies})</option>`;
        });
        html += `</optgroup>`;
      });
      sel.innerHTML = html;
      sel.value = state.filterName ? `${state.filterName}|${state.filterValue}` : "";
      filterLoaded = true;
      if (!$("#an-panel-figures").hidden) renderFigureList();
    } catch { /* keep "All studies" */ }
  }

  // ---------------------------------------------------------------- quality
  function qualityVisible() {
    const p = $("#an-panel-tables");
    return p && !p.hidden;
  }

  function refreshQuality() {
    if (qualityVisible()) loadQuality();
  }

  async function loadQuality() {
    const host = $("#an-quality");
    if (!host) return;
    const current = ticket("quality");
    host.innerHTML = loading("Loading quality checks…");
    $("#an-quality-note").textContent = "";
    const [rob, loo, inv, exc, aud] = await Promise.all([
      fetchTable("robustness"), fetchTable("loo_summary"), fetchTable("spec_inventory"),
      fetchTable("specs_excluded"), fetchTable("condition_audit"),
    ]);
    if (!current()) return;
    const blocks = [];
    const note = (t) => (t ? `<p class="an-note">${t}</p>` : "");
    blocks.push(summaryBlock(
      state.layer === "sdt"
        ? "Robustness & bias — SDT components (true score · fake score · response bias)"
        : "Robustness & bias — publication bias, exclusions, effect-size metric",
      rob.columns, rob.rows) ||
      `<div class="an-empty">No robustness rows for this selection.</div>`);
    blocks.push(summaryBlock("Leave-one-out — mean · min · max and outlier studies",
      loo.columns, loo.rows));
    blocks.push(summaryBlock("Specification inventory", inv.columns, (inv.rows || []).slice(0, 40)));
    if (exc && exc.rows && exc.rows.length) {
      blocks.push(summaryBlock("Pre→post contrasts excluded by the quality guard", exc.columns, exc.rows));
      blocks.push(note(exc.note ? "Quality-guard criterion: " + esc(exc.note) : ""));
    }
    if (aud && aud.rows && aud.rows.length) {
      blocks.push(summaryBlock("SDT condition audit — ambiguous arm roles only",
        aud.columns, aud.rows));
      blocks.push(note(aud.note ? esc(aud.note) : ""));
    }
    host.innerHTML = blocks.join("") ||
      `<div class="an-empty">No quality tables yet. Press <b>Recompute</b> at the top.</div>`;
    const f = state.filterName && state.filterValue ? ` · subgroup filter: ${filterLabel()}` : "";
    $("#an-quality-note").textContent =
      `${state.layer === "sdt" ? "Re-analysis" : "Meta-analysis"} · ${SPEC_SHORT[state.spec] || state.spec}` +
      ` · ${EXCL_LABEL[state.exclusions].toLowerCase()}${f}. These checks use single-level (DL) estimates.`;
  }

  // ---------------------------------------------------------------- figures
  const words = (s) => {
    const t = String(s || "").replace(/_/g, " ").trim()
      .replace(/\bsd\b/g, "SD").replace(/\bweird\b/g, "WEIRD").replace(/\bn\b/g, "N")
      .replace(/\bicap\b/g, "ICAP").replace(/\bdv\b/g, "outcome");
    return t.charAt(0).toUpperCase() + t.slice(1);
  };
  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60);
  // modsingle_<moderator>_<hash>: pictures of single moderators saved by an
  // earlier version, which Recompute does not rewrite.
  const MODSINGLE = /^modsingle_(.+)_[0-9a-f]{8}$/;

  function figTitle(f) {
    const m = MODSINGLE.exec(f.stem || "");
    if (m) {
      const mod = (state.mods || []).find((x) => slug(x.name) === m[1]);
      return mod ? mod.label : words(m[1]);
    }
    return [KIND_LABEL[f.kind] || words(f.kind), LAYER_LABEL[f.layer] || "",
            SPEC_SHORT[f.spec] || words(f.spec)].filter(Boolean).join(" · ");
  }

  const figKind = (f) => MODSINGLE.test(f.stem || "") ? "modsingle" : f.kind;
  const kindLabel = (k) => k === "modsingle" ? "Single moderators (older pictures)"
    : (KIND_LABEL[k] || words(k));

  function specRow(layer, spec) {
    return (state.overview?.specs || []).find((s) =>
      s.layer === layer && s.spec === spec && s.exclusions === state.exclusions) || null;
  }

  function figCaption(f) {
    const row = specRow(f.layer === "both" ? state.layer : f.layer, f.spec);
    const est = row && num(row.three_est) !== null
      ? ` · ${count(row.k)} contrasts, multilevel ${fmt(row.three_est)}` : "";
    const saved = f.modified ? ` · saved ${f.modified.slice(0, 10)}` : "";
    return figTitle(f) + est + saved;
  }

  function figSpecRank(f) {
    const i = SPEC_ORDER.indexOf(f.spec || "");
    return i < 0 ? SPEC_ORDER.length : i;
  }

  function figureSort(a, b) {
    const rank = (f) => (f.layer === "meta" ? 0 : f.layer === "sdt" ? 1 : 2);
    return (rank(a) - rank(b)) || (figSpecRank(a) - figSpecRank(b))
      || String(a.stem).localeCompare(String(b.stem));
  }

  function renderFigureFilters() {
    const figs = (state.overview?.figures || []).filter((f) => f.ext === ".png");
    const kinds = [...new Set(figs.map(figKind))];
    const specs = SPEC_ORDER.filter((s) => figs.some((f) => f.spec === s));
    const host = $("#an-fig-filters");
    if (!host) return;
    const sel = (id, label, opts, val) =>
      `<label class="field-inline"><span>${label}</span><select class="select" id="${id}">` +
      opts.map(([v, t]) => `<option value="${esc(v)}"${v === val ? " selected" : ""}>${esc(t)}</option>`).join("") +
      `</select></label>`;
    host.innerHTML =
      sel("an-fig-layer", "Layer",
          [["all", "All"], ["meta", "Meta-analysis"], ["sdt", "Re-analysis"], ["both", "No layer"]],
          state.figLayer) +
      sel("an-fig-spec", "Specification",
          [["all", "All"]].concat(specs.map((s) => [s, SPEC_LABEL[s] || s])), state.figSpec) +
      sel("an-fig-kind", "Type",
          [["all", "All"]].concat(
            KIND_ORDER.filter((k) => kinds.includes(k))
              .concat(kinds.filter((k) => !KIND_ORDER.includes(k)))
              .map((k) => [k, kindLabel(k)])),
          state.figKind);
    $("#an-fig-layer")?.addEventListener("change", (e) => { state.figLayer = e.target.value; renderFigureList(); });
    $("#an-fig-spec")?.addEventListener("change", (e) => { state.figSpec = e.target.value; renderFigureList(); });
    $("#an-fig-kind")?.addEventListener("change", (e) => { state.figKind = e.target.value; renderFigureList(); });
  }

  // An image that is missing or cannot be read becomes a plain sentence, never a
  // broken picture in a white box.
  function figurePlaceholder(text) {
    const img = $("#an-fig-img");
    img.hidden = true;
    img.removeAttribute("src");
    $("#an-fig-cap").textContent = text;
  }

  function renderFigureList() {
    renderFigureFilters();
    const all = (state.overview?.figures || []).filter((f) => f.ext === ".png");
    const figs = all.filter((f) =>
      (state.figLayer === "all" || f.layer === state.figLayer) &&
      (state.figSpec === "all" || f.spec === state.figSpec) &&
      (state.figKind === "all" || figKind(f) === state.figKind));
    const host = $("#an-fig-list");
    if (!figs.length) {
      host.innerHTML = `<div class="an-empty">${all.length ? "No figures match these filters."
        : "No figures computed yet."}</div>`;
      figurePlaceholder("");
      return;
    }
    const byKind = {};
    figs.forEach((f) => { (byKind[figKind(f)] = byKind[figKind(f)] || []).push(f); });
    const kinds = KIND_ORDER.filter((k) => byKind[k])
      .concat(Object.keys(byKind).filter((k) => !KIND_ORDER.includes(k)));
    host.innerHTML = kinds.map((k) => {
      const items = byKind[k].slice().sort(figureSort)
        .sort((a, b) => figTitle(a).localeCompare(figTitle(b)));
      const seen = {};
      return `<div class="an-figgroup">${esc(kindLabel(k))} <span class="an-figcount">${items.length}</span></div>` +
        items.map((f) => {
          const title = figTitle(f);
          seen[title] = (seen[title] || 0) + 1;
          return `<button class="an-figbtn${f.stem === state.figure ? " active" : ""}" data-stem="${esc(f.stem)}">` +
            `${esc(title)}${seen[title] > 1 ? ` (${seen[title]})` : ""}</button>`;
        }).join("");
    }).join("");
    $$("#an-fig-list .an-figbtn").forEach((b) =>
      b.addEventListener("click", () => selectFigure(b.dataset.stem)));
    if (!figs.some((f) => f.stem === state.figure)) {
      state.figure = $("#an-fig-list .an-figbtn")?.dataset.stem || figs[0].stem;
      $(`#an-fig-list .an-figbtn`)?.classList.add("active");
    }
    selectFigure(state.figure, false);
  }

  function selectFigure(stem, rerender = true) {
    state.figure = stem;
    const f = (state.overview?.figures || []).find((x) => x.stem === stem && x.ext === ".png");
    if (!f) return;
    if (rerender) {
      $$("#an-fig-list .an-figbtn").forEach((b) => b.classList.toggle("active", b.dataset.stem === stem));
    }
    // Do not pull the (large) image until the Figures tab is actually open.
    if ($("#an-panel-figures")?.hidden) return;
    const img = $("#an-fig-img");
    img.onerror = () => figurePlaceholder("This figure is not computed yet.");
    img.src = `api/analysis/figure/${encodeURIComponent(stem)}.png?t=${encodeURIComponent(f.modified || "")}`;
    img.alt = figTitle(f);
    img.hidden = false;
    $("#an-fig-cap").innerHTML = `${esc(figCaption(f))}<br><span class="an-figlinks">` +
      `<a href="api/analysis/figure/${encodeURIComponent(stem)}.png" target="_blank" rel="noopener">PNG</a>` +
      (f.pdf ? ` <a href="api/analysis/figure/${encodeURIComponent(stem)}.pdf" target="_blank" rel="noopener">PDF</a>` : "") +
      `</span>`;
  }

  // ---------------------------------------------------------------- effects figure (right)
  // Only the forest plot of exactly this layer and specification: another
  // question's plot beside these numbers would be read as theirs.
  function renderEffectsFigure() {
    renderModFigures();
    const img = $("#an-side-img"), wrap = $("#an-side-imgwrap"), cap = $("#an-side-cap");
    const none = $("#an-side-none"), png = $("#an-side-png"), pdf = $("#an-side-pdf");
    const note = $("#an-side-note");
    if (!img) return;
    const figs = (state.overview?.figures || []).filter((f) =>
      f.ext === ".png" && f.kind === "forest" && f.spec === state.spec);
    const f = figs.find((x) => x.layer === state.layer) ||
      (state.layer === "meta" ? figs.find((x) => x.layer === "both") : null);
    const missing = () => {
      wrap.hidden = true;
      none.hidden = false;
      png.hidden = pdf.hidden = note.hidden = true;
    };
    cap.textContent = `${LAYER_LABEL[state.layer] || ""} · ${SPEC_SHORT[state.spec] || state.spec}`;
    if (!f) { missing(); return; }
    const url = `api/analysis/figure/${encodeURIComponent(f.stem)}`;
    none.hidden = true;
    wrap.hidden = false;
    img.onerror = missing;
    img.src = `${url}.png?t=${encodeURIComponent(f.modified || "")}`;
    png.href = url + ".png"; png.hidden = false;
    pdf.href = url + ".pdf"; pdf.hidden = !f.pdf;
    note.hidden = !(state.filterName && state.filterValue);
  }

  // ---------------------------------------------------------------- moderator panel
  /* One figure per selected moderator, stacked in the right rail.  These are the
     per-moderator level/association plots (independent of the fitted model), so
     every selected moderator always has its own picture even before/without a
     successful meta-regression fit. */
  function renderModFigures() {
    const host = $("#an-side-figs");
    const wrap = $("#an-side-figwrap");
    if (!host) return;
    const figs = state.modFigures || [];
    if (!figs.length) { host.innerHTML = ""; if (wrap) wrap.hidden = true; return; }
    if (wrap) wrap.hidden = false;
    host.innerHTML = figs.map((f) => {
      const stem = String(f.file || "").replace(/\.png$/, "");
      if (!stem) return "";
      const url = `api/analysis/figure/${encodeURIComponent(stem)}`;
      const label = esc(f.label || f.name);
      return `<figure class="an-sidefig"><figcaption>${label}</figcaption>` +
        `<img src="${url}.png?t=${Date.now()}" alt="${label}">` +
        `<div class="an-figlinks"><a href="${url}.png" target="_blank" rel="noopener">PNG</a>` +
        `<a href="${url}.pdf" target="_blank" rel="noopener">PDF</a></div></figure>`;
    }).join("");
  }

  const modKindLabel = (kind) => kind === "continuous" ? "continuous"
    : kind === "binary" ? "yes/no" : "categorical";

  // One fetch of the catalogue, shared by the subgroup filter, the figure names
  // and the Moderator tab.
  let catalogPromise = null;
  function moderatorCatalog() {
    if (!catalogPromise) {
      catalogPromise = api("api/analysis/moderators").then((d) => {
        state.mods = d.moderators || [];
        state.featured = d.featured || [];
        state.modGroups = d.groups || [];
        state.modModuleGroups = d.module_groups || [];
        return d;
      }).catch((e) => { catalogPromise = null; throw e; });
    }
    return catalogPromise;
  }

  async function loadModerators() {
    const groupsHost = $("#an-mod-groups");
    if (!state.mods && groupsHost) groupsHost.innerHTML = loading("Loading moderators…");
    try {
      await moderatorCatalog();
    } catch (e) {
      if (groupsHost) groupsHost.innerHTML = `<div class="an-empty">Could not load moderators: ${esc(e.message)}</div>`;
      return;
    }
    renderModerators();
    if (state.selMods.size && !state.modResult) scheduleModeratorFit();
  }

  function modItem(m) {
    const warn = m.module
      ? `<span class="an-modwarn" title="Intervention-module field (${esc(m.module_label || m.module)}). Only studies coded for this module have a value, so selecting it restricts the model to those studies.">⚠</span>`
      : "";
    return `<label class="an-moditem"><input type="checkbox" data-mod="${esc(m.name)}"` +
      (state.selMods.has(m.name) ? " checked" : "") + `>` +
      `<span>${warn}${esc(m.label)}</span><span class="kind">${esc(modKindLabel(m.kind))}` +
      `${m.kind !== "continuous" && m.levels ? " · " + m.levels.length + " lv" : ""}</span></label>`;
  }

  function syncModChecks() {
    $$('.an-moditem input[type=checkbox]').forEach((c) => {
      c.checked = state.selMods.has(c.dataset.mod);
    });
  }

  function renderModerators() {
    const feat = $("#an-mod-featured"), groups = $("#an-mod-groups");
    const keep = (m) => !m.sdt_only || state.layer === "sdt";
    if (feat) feat.innerHTML = (state.featured || []).filter(keep).map(modItem).join("");
    let html = (state.modGroups || []).map((g) => {
      const mods = (g.moderators || []).filter(keep);
      if (!mods.length) return "";
      return `<details class="an-modcat"><summary>${esc(g.group)}` +
        `<span class="cnt">${mods.length}</span></summary>` +
        `<div class="an-modlist">${mods.map(modItem).join("")}</div></details>`;
    }).join("");
    const mg = (state.modModuleGroups || []).map((g) => ({
      ...g, moderators: (g.moderators || []).filter(keep) })).filter((g) => g.moderators.length);
    if (mg.length) {
      const n = mg.reduce((a, g) => a + g.moderators.length, 0);
      html += `<details class="an-modcat an-modcat-modules"><summary>` +
        `<span>Intervention-specific variables</span><span class="cnt">${n}</span></summary>` +
        `<div class="an-modmodules">` + mg.map((g) =>
          `<h5 class="an-modsubhead">${esc(g.label)}<span class="cnt">${g.moderators.length}</span></h5>` +
          `<div class="an-modlist">${g.moderators.map(modItem).join("")}</div>`).join("") +
        `</div></details>`;
    }
    if (groups) groups.innerHTML = html;
    $$('.an-moditem input[type=checkbox]').forEach((c) => c.addEventListener("change", () => {
      if (c.checked) state.selMods.add(c.dataset.mod); else state.selMods.delete(c.dataset.mod);
      state.interactions = state.interactions.filter(([a, b]) => state.selMods.has(a) && state.selMods.has(b));
      syncModChecks();
      renderInteractionSelects(); renderInteractions();
      scheduleModeratorFit();
    }));
    renderInteractionSelects(); renderInteractions();
  }

  // Two different moderators by default, or nothing: never "Age x Age".
  function renderInteractionSelects() {
    const a = $("#an-int-a"), b = $("#an-int-b");
    if (!a || !b) return;
    const chosen = Array.from(state.selMods);
    const prevA = a.value, prevB = b.value;
    const opts = `<option value="">Choose…</option>` + chosen.map((n) => {
      const m = (state.mods || []).find((x) => x.name === n) || { label: n };
      return `<option value="${esc(n)}">${esc(m.label)}</option>`;
    }).join("");
    a.innerHTML = opts;
    b.innerHTML = opts;
    const first = chosen.includes(prevA) ? prevA : (chosen.length > 1 ? chosen[0] : "");
    a.value = first;
    b.value = chosen.includes(prevB) && prevB !== first ? prevB
      : (chosen.length > 1 ? chosen.find((n) => n !== first) : "");
    syncInteractionAdd();
  }

  function syncInteractionAdd() {
    const a = $("#an-int-a"), b = $("#an-int-b"), add = $("#an-int-add");
    if (!add) return;
    add.disabled = !a.value || !b.value || a.value === b.value;
    add.title = state.selMods.size < 2 ? "Tick two moderators first"
      : add.disabled ? "Choose two different moderators" : "Add the interaction";
  }

  function renderInteractions() {
    const host = $("#an-int-list");
    if (!host) return;
    host.innerHTML = state.interactions.map(([a, b], i) => {
      const ma = (state.mods || []).find((x) => x.name === a) || { label: a };
      const mb = (state.mods || []).find((x) => x.name === b) || { label: b };
      return `<span class="an-intchip">${esc(ma.label)} × ${esc(mb.label)}` +
        `<button data-i="${i}" title="Remove">✕</button></span>`;
    }).join("");
    $$("#an-int-list button").forEach((btn) => btn.addEventListener("click", () => {
      state.interactions.splice(Number(btn.dataset.i), 1);
      renderInteractions();
      scheduleModeratorFit();
    }));
  }

  function fmtP(p) {
    const n = num(p);
    if (n === null) return "\u2013";
    return n < 0.001 ? "< .001" : n.toFixed(3).replace(/^0/, "");
  }

  const pText = (p) => { const f = fmtP(p); return f.startsWith("<") ? `p ${f}` : `p = ${f}`; };

  function humanTerm(term) {
    // Humanise the moderator variable names in a term label (backend keeps the
    // raw names; only the display is humanised).
    let out = String(term == null ? "" : term);
    const labels = {};
    (state.mods || []).forEach((m) => { if (m && m.name) labels[m.name] = m.label || m.name; });
    Object.keys(labels).sort((a, b) => b.length - a.length).forEach((name) => {
      out = out.split(name).join(labels[name]);
    });
    return out;
  }

  function modHeading(bayes) {
    return bayes
      ? `<tr><th>Term</th><th>k</th><th>Post. mean</th><th>Post. SD</th><th>95% CrI</th><th>BF₁₀</th><th>P(&gt;0)</th></tr>`
      : `<tr><th>Term</th><th>k</th><th>Estimate</th><th>SE</th><th>95% CI</th><th>z</th><th>p</th></tr>`;
  }

  function modRow(t, bayes) {
    const est = esc(fmt(t.estimate, 2));
    const se = esc(fmt(t.se, 2));
    const kk = (t.k === null || t.k === undefined || t.k === "") ? "–" : esc(t.k);
    const ci = `${esc(fmt(t.lo, 2))}, ${esc(fmt(t.hi, 2))}`;
    if (bayes) {
      const bf = num(t.bf10);
      const sig = (bf !== null && (bf > 3 || bf < 1 / 3)) ? ' class="num p-sig"' : ' class="num"';
      return `<tr><td>${esc(humanTerm(t.term))}</td><td class="num">${kk}</td>` +
        `<td class="num">${est}</td><td class="num">${se}</td>` +
        `<td class="num">${ci}</td><td${sig}>${esc(bfFmt(t.bf10))}</td>` +
        `<td class="num">${esc(fmt(t.prob_gt0, 3))}</td></tr>`;
    }
    // A non-estimable term carries p/z = null (the backend never sends NaN):
    // Number(null) is 0, which would print "0.00" and mark the term significant.
    const pn = num(t.p);
    const sig = (pn !== null && pn < 0.05) ? ' class="num p-sig"' : ' class="num"';
    return `<tr><td>${esc(humanTerm(t.term))}</td><td class="num">${kk}</td>` +
      `<td class="num">${est}</td><td class="num">${se}</td>` +
      `<td class="num">${ci}</td><td class="num">${esc(fmt(t.z, 2))}</td>` +
      `<td${sig}>${esc(fmtP(t.p))}</td></tr>`;
  }

  const SDT_COMPONENTS = [
    ["true_score", "True score"],
    ["fake_score", "Fake score"],
    ["criterion", "Response bias (criterion c)"],
  ];

  function renderModComponents() {
    if (state.layer !== "sdt" || !state.modComponents) return "";
    const bayes = state.model === "bayes";
    const blocks = SDT_COMPONENTS.map(([key, label]) => {
      const cr = state.modComponents[key];
      const head = `<h4 class="an-subhead">${esc(label)} — moderation</h4>`;
      if (!cr) return head + `<div class="an-empty">not estimated</div>`;
      if (!cr.ok) return head + `<div class="an-empty">${esc(cr.error || "not estimated")}</div>`;
      const body = (cr.terms || []).map((t) => modRow(t, cr.model === "bayes")).join("");
      return head + `<div class="an-tablewrap"><table class="an-table">` +
        `<thead>${modHeading(cr.model === "bayes")}</thead><tbody>${body}</tbody></table></div>` +
        `<p class="an-note">k = ${esc(cr.k)} · ${esc(cr.n_studies)} studies · ` +
        `τ between = ${cr.tau_between !== undefined && cr.tau_between !== null ? Number(cr.tau_between).toFixed(3) : "–"}</p>`;
    }).join("");
    return `<h3 class="an-subhead" style="font-size:12.5px">SDT decomposition — moderation of true score, fake score and response bias</h3>` + blocks;
  }

  function renderModResults() {
    const host = $("#an-mod-results");
    const kpis = $("#an-mod-kpis");
    if (!host) return;
    const r = state.modResult;
    if (kpis) kpis.innerHTML = "";
    if (!r) { host.innerHTML = ""; return; }
    if (!r.ok) { host.innerHTML = `<div class="an-empty">${esc(r.error || "Model failed")}</div>`; return; }
    const bayes = r.model === "bayes";
    const tauB = r.tau_between !== undefined ? r.tau_between : r.tau;
    const tauW = r.tau_within;
    const i2B = r.i2_between, i2W = r.i2_within;
    const r2tau = (r.r2_tau !== null && r.r2_tau !== undefined && isFinite(r.r2_tau))
      ? Number(r.r2_tau).toFixed(2) : null;
    if (kpis) {
      kpis.innerHTML = [
        kpi("Moderator k", esc(r.k), `${esc(r.n_studies)} studies`),
        kpi("R² explained",
          (r.r2 !== null && r.r2 !== undefined && isFinite(r.r2)) ? Number(r.r2).toFixed(2) : "–",
          bayes ? "posterior fit" : ""),
        kpi("R² among τ", r2tau === null ? "–" : r2tau, "between-study variance"),
        kpi("τ between", (tauB !== null && tauB !== undefined) ? Number(tauB).toFixed(3) : "–",
          (i2B !== null && i2B !== undefined) ? `I² ${fmt(i2B, 0)}%` : ""),
        kpi("τ within", (tauW !== null && tauW !== undefined) ? Number(tauW).toFixed(3) : "–",
          (i2W !== null && i2W !== undefined) ? `I² ${fmt(i2W, 0)}%` : ""),
        bayes
          ? kpi("Model", "Bayes · two-level", "posterior mean / 95% CrI")
          : kpi("Q_M", (r.qm === null || r.qm === undefined) ? "–" : Number(r.qm).toFixed(2),
                (r.qm_p !== null && r.qm_p !== undefined) ? pText(r.qm_p) : ""),
      ].join("");
    }
    const rows = (r.terms || []).map((t) => modRow(t, bayes)).join("");
    const heading = modHeading(bayes);
    const note = (bayes
      ? `<p class="an-note">Bayesian two-level random-effects meta-regression: effects are nested in studies (weak Normal prior on the coefficients, half-normal priors on both τ levels). BF₁₀ is the Savage–Dickey Bayes factor for the coefficient.</p>`
      : `<p class="an-note">Two-level random-effects meta-regression: stage 1 combines the effects within each study, stage 2 regresses the study estimates on the moderators (between-study τ in the weights, CR1 SEs); within-study τ is reported in the indicator strip above.</p>`) +
      (r2tau !== null
        ? `<p class="an-note">R² among τ = ${esc(r2tau)} — the proportional reduction in between-study variance relative to an intercept-only model.</p>`
        : "");
    const lv = r.levels || {};
    const levelBlocks = Object.keys(lv).map((name) => {
      const entries = lv[name] || [];
      if (!entries.length) return "";
      const m = (state.mods || []).find((x) => x.name === name) || { label: name };
      const body = entries.map((l) => {
        const tau = (l.tau === null || l.tau === undefined) ? "–" : fmt(l.tau, 2);
        const i2 = (l.i2 === null || l.i2 === undefined) ? "–" : `${fmt(l.i2, 0)}%`;
        return `<tr><td>${esc(l.label)}</td><td class="num">${esc(l.k)}</td>` +
          `<td class="num">${esc(l.n_studies)}</td><td class="num">${esc(fmt(l.estimate, 2))}</td>` +
          `<td class="num">${esc(fmt(l.lo, 2))}, ${esc(fmt(l.hi, 2))}</td>` +
          `<td class="num">${esc(tau)}</td><td class="num">${esc(i2)}</td></tr>`;
      }).join("");
      return `<h4 class="an-subhead">${esc(m.label)} — all levels</h4>` +
        `<div class="an-tablewrap"><table class="an-table"><thead><tr><th>Level</th><th>k</th>` +
        `<th>Studies</th><th>${bayes ? "Post. mean" : "Estimate"}</th>` +
        `<th>95% ${bayes ? "CrI" : "CI"}</th><th>τ</th><th>I²</th></tr></thead>` +
        `<tbody>${body}</tbody></table></div>`;
    }).join("");
    const modWarn = (r.moderators || [])
      .map((n) => (state.mods || []).find((x) => x.name === n))
      .filter((m) => m && m.module)
      .map((m) => `${m.label} (${m.module_label || m.module})`);
    const warnNote = modWarn.length
      ? `<p class="an-warn">⚠ Module-specific moderator${modWarn.length > 1 ? "s" : ""}: ` +
        `${esc(modWarn.join(", "))}. Only studies coded for ` +
        `${modWarn.length > 1 ? "those intervention modules" : "that intervention module"} enter this model` +
        `${r.dropped ? ` (${esc(r.dropped)} contrast(s) dropped)` : ""}.</p>`
      : "";
    const subNote = (r.substitutions || []).length
      ? `<p class="an-note">Multi-valued moderator substitution: ` +
        (r.substitutions || []).map((s) => {
          const m = (state.mods || []).find((x) => x.name === s.moderator);
          const lab = m ? m.label : s.moderator;
          return `${esc(lab)} (${esc(s.n_studies)} stud${Number(s.n_studies) === 1 ? "y" : "ies"})`;
        }).join("; ") +
        " — multi-type studies assigned their first intervention label " +
        "(primary/first value) instead of being dropped.</p>"
      : "";
    host.innerHTML = note + warnNote + subNote +
      (r.dropped_terms && r.dropped_terms.length
        ? `<p class="an-note">Dropped collinear term(s): ${esc(r.dropped_terms.map(humanTerm).join("; "))}</p>` : "") +
      `<div class="an-tablewrap"><table class="an-table"><thead>${heading}</thead>` +
      `<tbody>${rows}</tbody></table></div>` +
      renderModComponents() +
      (levelBlocks
        ? `<p class="an-note">All moderator levels: an intercept-only random-effects model is fitted to each ` +
          `level (the easy equivalent of Patzl et al.'s separate per-level models), so every level is disclosed — ` +
          `not just the non-reference dummy coefficients above.</p>${levelBlocks}`
        : "");
  }

  let modTimer = null;
  let modToken = 0;          // identifies the newest moderator fit request
  let modPending = false;    // a selection changed while a fit was in flight

  // Drop a fit made for another selection, also one still in flight.
  function invalidateModerator() {
    clearTimeout(modTimer);
    modToken++;
    compToken++;
    modPending = false;
    state.modFitting = false;
    state.modResult = null;
    state.modComponents = null;
    state.modFigures = [];
    renderModResults();
    syncModWait();
  }

  function clearModeratorModel() {
    state.modResult = null;
    state.modComponents = null;
    state.modFigures = [];
    renderModResults();
    renderEffectsFigure();
  }

  function scheduleModeratorFit() {
    // Moderator models are refit automatically whenever the selected moderators,
    // interactions, model, priors or subgroup filter change — no run button.
    // A change made while a fit is already in flight must not be dropped: mark it
    // pending and refit as soon as the in-flight request settles.
    clearTimeout(modTimer);
    if (state.modFitting) { modPending = true; return; }
    modTimer = setTimeout(() => {
      const panel = $("#an-panel-moderator");
      if (!panel || panel.hidden) return;
      if (!state.selMods.size) { clearModeratorModel(); return; }
      runModerator();
    }, 350);
  }

  let compToken = 0;

  async function fetchModeratorComponents() {
    const token = ++compToken;
    const base = { layer: state.layer, spec: state.spec, exclusions: state.exclusions,
                   scope: (state.cred ? "restricted" : "unrestricted"),
                   moderators: Array.from(state.selMods), interactions: state.interactions,
                   model: state.model, mu_sd: state.muSd, tau_sd: state.tauSd,
                   tau_prior: state.tauPrior,
                   filter_name: state.filterName, filter_value: state.filterValue,
                   fully_within: state.fullyWithin };
    const out = {};
    for (const oc of ["true_score", "fake_score", "criterion"]) {
      try {
        out[oc] = await api("api/analysis/moderate", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(Object.assign({}, base, { outcome: oc })),
        });
      } catch (e) {
        out[oc] = { ok: false, error: String(e.message || e) };
      }
    }
    if (token !== compToken) return;
    state.modComponents = out;
    renderModResults();
  }

  async function runModerator() {
    if (!state.selMods.size) { clearModeratorModel(); return; }
    const token = ++modToken;
    state.modComponents = null;
    state.modFitting = true;
    syncModWait();
    try {
      const r = await api("api/analysis/moderate", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ layer: state.layer, spec: state.spec, exclusions: state.exclusions,
                               scope: (state.cred ? "restricted" : "unrestricted"),
                               moderators: Array.from(state.selMods),
                               interactions: state.interactions,
                               model: state.model,
                               mu_sd: state.muSd, tau_sd: state.tauSd, tau_prior: state.tauPrior,
                               filter_name: state.filterName, filter_value: state.filterValue,
                               fully_within: state.fullyWithin }),
      });
      if (token !== modToken) return;   // superseded by a newer selection
      state.modResult = r;
      renderModResults();
      // one picture per moderator, under the specification's forest plot
      state.modFigures = r.figures || [];
      renderEffectsFigure();
      if (r.ok && state.layer === "sdt") fetchModeratorComponents();
    } catch (e) {
      if (token !== modToken) return;
      state.modResult = { ok: false, error: String(e.message || e) };
      state.modFigures = [];
      renderModResults();
      renderEffectsFigure();
    } finally {
      if (token === modToken) {
        state.modFitting = false;
        syncModWait();
        if (modPending) { modPending = false; scheduleModeratorFit(); }
      }
    }
  }

  // ---------------------------------------------------------------- methods
  async function loadMethods() {
    const host = $("#an-methods");
    try {
      const n = await api("api/analysis/note");
      if (!n.available) {
        host.innerHTML = `<div class="an-empty">No methods note yet.</div>`;
        return;
      }
      const secs = n.sections || [];
      const stale = n.stale_sections || 0;
      const banner = `<div class="an-method-banner">`
        + `Methods note · ${secs.length} section${secs.length === 1 ? "" : "s"}`
        + (n.tables_at ? ` · tables updated ${esc(n.tables_at)}` : "")
        + (stale
            ? ` · <b class="an-stale">${stale} stale</b>`
            : ` · <b class="an-fresh">up to date</b>`)
        + `</div>`;
      const staleIdx = secs.map((s, i) => (s.stale ? i : -1)).filter((i) => i >= 0);
      const bar = secs.length > 1
        ? `<div class="an-methodbar">`
          + `<label class="an-jump"><span>Jump to section</span>`
          + `<select id="an-method-jump"><option value="">Choose…</option>`
          + secs.map((s, i) => `<option value="${i}">${esc(s.title)}</option>`).join("")
          + `</select></label>`
          + (staleIdx.length
              ? `<span class="an-hint warn">${staleIdx.length} stale</span>` : "")
          + `<span class="grow"></span>`
          + `<button class="btn ghost" id="an-method-expand">Expand all</button>`
          + `<button class="btn ghost" id="an-method-collapse">Collapse all</button>`
          + `</div>`
        : "";
      const blocks = secs.map((s, i) => {
        const badge = s.generated
          ? `<span class="an-badge ${s.stale ? "warn" : "ok"}">generated ${esc(s.generated)}`
            + `${s.writer ? " · " + esc(s.writer) : ""}</span>`
          : `<span class="an-badge">hand-written</span>`;
        return `<details class="section an-methodsec" data-mi="${i}" ${i === 0 ? "open" : ""}>`
          + `<summary><span class="an-methodtitle">${esc(s.title)}</span>${badge}</summary>`
          + `<div class="group-body md">${renderMarkdown(s.markdown)}</div></details>`;
      }).join("");
      host.innerHTML = banner + bar + blocks;
      const secEls = $$("#an-methods .an-methodsec");
      const jump = $("#an-method-jump");
      if (jump) jump.addEventListener("change", () => {
        const t = secEls[Number(jump.value)];
        if (t) { t.open = true; t.scrollIntoView({ block: "start", behavior: "smooth" }); }
        jump.value = "";
      });
      const exp = $("#an-method-expand");
      if (exp) exp.addEventListener("click", () => secEls.forEach((d) => { d.open = true; }));
      const col = $("#an-method-collapse");
      if (col) col.addEventListener("click", () => secEls.forEach((d) => { d.open = false; }));
    } catch {
      host.innerHTML = `<div class="an-empty">Methods note unavailable.</div>`;
    }
  }

  // ---------------------------------------------------------------- run
  // A single place decides whether the "Fitting moderator model…" indicator is
  // active: only while a backend run is in progress, a moderator fit is being
  // requested, or a fit has been queued behind the run.  Idle otherwise.
  function syncModWait() {
    const wait = $("#an-mod-wait");
    if (wait) wait.hidden = !(state.runActive || state.modFitting);
  }

  // An online project's analysis runs on this computer for the owner and for
  // members the project admin granted the "Run analyses" right; the overview
  // says which (right.allowed / right.reason) and what a run still downloads.
  function rightAllowed() {
    const r = (state.overview || {}).right;
    return !r || r.allowed !== false;
  }

  function updateRightNote() {
    const o = state.overview || {};
    const btn = $("#an-full-top");
    const note = $("#an-right-note");
    const allowed = rightAllowed();
    if (btn) {
      btn.disabled = state.runActive || !allowed;
      btn.title = allowed
        ? "Rebuild the analysis tables and figures (asks first)"
        : (o.right && o.right.reason) || "You may not run the analyses of this project.";
    }
    if (!note) return;
    let text = "";
    if (!allowed) {
      text = (o.right && o.right.reason) || "";
    } else if (o.online && o.download && o.download.pending > 0) {
      text = `A run first downloads ${o.download.pending} dataset file${o.download.pending === 1 ? "" : "s"} ` +
        `(${o.download.mb} MB in all, ${o.download.local_mb} MB already here).`;
    }
    note.hidden = !text;
    note.textContent = text;
    note.className = allowed ? "an-note" : "an-warn";
  }

  function setRunning(on) {
    state.runActive = !!on;
    const b = $("#an-full-top"); if (b) b.disabled = on || !rightAllowed();
    if (on) {
      $("#an-runlog").hidden = false;
      $("#an-runlog-title").textContent = "Recomputing tables and figures…";
    }
    syncModWait();
    updateFreshness();
  }

  // The top-bar hint doubles as the startup progress indicator: while the
  // prerequisite tables are being recomputed it shows a progress bar and a
  // status line instead of the plain "N tables · M figures" summary.
  function setProgress(text, busy = false) {
    const host = $("#an-hint"), txt = $("#an-hint-text"), bar = $("#an-hint-bar");
    if (txt) txt.textContent = text || "";
    if (host) host.classList.toggle("warn", false);
    if (bar) bar.hidden = !busy;
  }

  function clearProgress() {
    const bar = $("#an-hint-bar");
    if (bar) bar.hidden = true;
  }

  async function pollRun() {
    try {
      const s = await api("api/analysis/run/status");
      $("#an-runlog-body").textContent = s.log || "(starting…)";
      $("#an-runlog-body").scrollTop = $("#an-runlog-body").scrollHeight;
      setProgress("Recomputing prerequisite tables and figures…", true);
      if (s.finished || !s.running) {
        clearInterval(state.polling); state.polling = null;
        setRunning(false);
        clearProgress();
        $("#an-runlog-title").textContent = s.ok === false ? "Run failed" : "Run complete";
        await refresh();
        return;
      }
    } catch { /* keep polling */ }
  }

  async function run(kind) {
    try {
      const res = await api("api/analysis/run", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, fully_within: state.fullyWithin, transfer: state.transfer,
          prefer_parts: state.preferParts }),
      });
      if (res && res.cached) {
        toast("Already up to date", "ok", "Nothing changed since the last run.");
        await refresh();
        return;
      }
      if (res && res.ok === false) throw new Error(res.error || "the run did not start");
      setRunning(true);
      setProgress("Recomputing prerequisite tables and figures…", true);
      $("#an-runlog-body").textContent = "starting…";
      state.polling = setInterval(pollRun, 1500);
    } catch (e) {
      state.runActive = false;
      syncModWait();
      toast("Could not start the run", "err", String(e.message || e));
    }
  }

  // Recompute is the only way a run starts: never on opening the tab, never on a
  // changed setting.  It overwrites saved results, so it asks first.
  async function askRecompute() {
    if (state.runActive) return;
    if (!rightAllowed()) {
      toast("You may not run the analyses", "err", (state.overview.right || {}).reason || "");
      return;
    }
    const within = (state.fullyWithin ? " Fully-within studies will be included." : "") +
      (state.transfer ? " Transfer outcomes will be pooled separately." : "") +
      (state.preferParts ? " The parts of a total will be pooled instead of the total." : "");
    const ok = await window.CS.confirmDialog("Recompute the analysis?",
      "This rebuilds the effect tables, the pooled models, the publication-bias tests and the " +
      "figures from the current codings and datasets, and replaces the saved results. " +
      "It usually takes 15 minutes or more; you can keep working meanwhile." + within,
      "Recompute");
    if (ok) run("full");
  }

  // The pill says what is on screen: amber when the saved tables are older than
  // the data or were built under a different fully-within setting.
  function staleReasons() {
    const s = state.overview || {};
    const out = [];
    if (!s.available) return out;
    if (s.data_newer) out.push("Codings or datasets changed after the tables were computed.");
    if (s.built_fully_within !== null && s.built_fully_within !== undefined &&
        !!s.built_fully_within !== !!state.fullyWithin) {
      out.push(s.built_fully_within
        ? "The saved tables include fully-within studies; this view excludes them."
        : "The saved tables were built without fully-within studies.");
    }
    return out;
  }

  function updateFreshness() {
    const pill = $("#an-gen");
    const s = state.overview;
    if (!pill) return;
    let text = "Checking\u2026", cls = "", title = "";
    const reasons = staleReasons();
    if (state.runActive) { text = "Recomputing\u2026"; cls = "accent"; }
    else if (s && !s.available) { text = "No results yet"; cls = "warn"; }
    else if (s && reasons.length) { text = "Out of date"; cls = "warn"; }
    else if (s) { text = "Up to date"; cls = "ok"; }
    if (s && s.built_at) title = "Tables computed " + s.built_at.replace("T", " ");
    pill.textContent = text;
    pill.className = "pill" + (cls ? " " + cls : "");
    pill.title = [title].concat(reasons).filter(Boolean).join("\n");
    const note = $("#an-stale-note");
    if (note) {
      note.hidden = !reasons.length || state.runActive;
      note.textContent = reasons.length
        ? reasons.join(" ") + " Press Recompute at the top to update." : "";
    }
  }

  // ---------------------------------------------------------------- refresh
  async function loadOverview() {
    const current = ticket("overview");
    const overview = await api(`api/analysis/overview?fully_within=${state.fullyWithin ? "1" : "0"}`);
    if (!current()) return false;
    state.overview = overview;
    // Reconcile with the backend's run state (a run started before a reload).
    const backendRunning = !!(overview.run && overview.run.running);
    if (backendRunning) {
      state.runActive = true;
      setProgress("Recomputing…", true);
      if (!state.polling) state.polling = setInterval(pollRun, 1500);
    } else if (!state.polling) {
      state.runActive = false;
    }
    syncModWait();
    updateFreshness();
    updateRightNote();
    return true;
  }

  // Reads only: opening or reloading the tab never starts a run.
  async function refresh() {
    state.spec = specFromState();
    syncControls();
    updateFreshness();
    const summary = loadSummary();
    loadFilterOptions();
    loadTransfer();
    try {
      if (!await loadOverview()) return;
    } catch (e) {
      $("#an-summary").innerHTML = `<div class="an-empty">Could not load the analysis overview: ${esc(e.message)}</div>`;
      return;
    }
    renderFigureList();
    renderEffectsFigure();
    updateHint();
    await summary;
    if (!$("#an-panel-tables").hidden) await loadQuality();
  }

  function updateHint() {
    const busy = state.runActive;
    setProgress(busy ? "Recomputing…" : "", busy);
  }

  // ---------------------------------------------------------------- wiring
  function tabPanel(name) {
    ["summary", "tables", "moderator", "figures", "methods", "apa"].forEach((t) => {
      $(`#an-panel-${t}`).hidden = t !== name;
    });
    $$("#an-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    if (name === "tables") loadQuality();
    if (name === "moderator") loadModerators();
    if (name === "figures") renderFigureList();
    if (name === "methods") loadMethods();
    if (name === "apa") { renderApaControls(); updateApaModNote(); }
  }

  // ---------------------------------------------------------------- APA7 report
  const APA_DESC = [["sample", "Sample sizes"], ["age", "Age group"], ["setting", "Setting"],
                    ["design", "Design"], ["randomisation", "Randomisation"], ["paradigm", "Research paradigm"],
                    ["control", "Control type"], ["intervention", "Intervention type"],
                    ["domains", "Outcome domains"], ["year", "Publication year"],
                    ["wereid", "Western sample"]];
  const APA_AN = [["pooled_freq", "Pooled estimates (multilevel, RVE, DL)"],
                  ["heterogeneity", "Heterogeneity (Q, variance by level, I²)"],
                  ["pooled_bayes", "Bayesian pooled (+ BF)"],
                  ["domain", "By outcome domain"],
                  ["intervention", "By intervention type"], ["data_available", "By data availability"],
                  ["metric", "By metric family"], ["r_sensitivity", "r sensitivity"],
                  ["one_sided", "Sensitivity without one-sided stand-ins"],
                  ["non_randomised", "Sensitivity without non-randomised designs"],
                  ["quality", "Sensitivity without studies with a quality concern"],
                  ["family", "Sensitivity without report families (e.g. Apuke)"],
                  ["exclusions", "Exclusions sensitivity"],
                  ["leave_one_out", "Leave-one-out influence"],
                  ["bias", "Publication bias"],
                  ["reliability", "Inter-rater reliability"],
                  ["figures", "Embed figures (forest / moderator)"]];
  const APA_AN_DEFAULT = APA_AN.map((x) => x[0]);
  let apaInited = false;

  function apaChecks(host, items, checked) {
    const el = $(host);
    if (!el) return;
    el.innerHTML = items.map(([v, label]) =>
      `<label><input type="checkbox" value="${esc(v)}"${checked.includes(v) ? " checked" : ""}> ` +
      `${esc(label)}</label>`).join("");
  }

  function apaChecked(host) {
    return $$(`${host} input:checked`).map((c) => c.value);
  }

  function renderApaControls() {
    apaChecks("#apa-desc", APA_DESC,
              apaChecked("#apa-desc").length ? apaChecked("#apa-desc") : APA_DESC.map((x) => x[0]));
    apaChecks("#apa-an", APA_AN,
              apaChecked("#apa-an").length ? apaChecked("#apa-an") : APA_AN_DEFAULT);
    renderApaEcho();
    updateApaModNote();
    updateApaStale();
  }

  function renderApaEcho() {
    const host = $("#apa-echo");
    if (!host) return;
    const nd = apaChecked("#apa-desc").length, na = apaChecked("#apa-an").length;
    const filt = (state.filterName && state.filterValue) ? ` · subgroup: ${esc(filterLabel())}` : "";
    host.innerHTML = `For the current selection: <b>${esc(LAYER_LABEL[state.layer] || state.layer)}</b> · ` +
      `<b>${esc(SPEC_LABEL[state.spec] || state.spec)}</b> · ${esc(EXCL_LABEL[state.exclusions].toLowerCase())} · ` +
      `${state.model === "bayes" ? "Bayesian" : "frequentist"}${filt}.`;
    const pick = $("#apa-picked");
    if (pick) pick.textContent = `${na} analys${na === 1 ? "is" : "es"} and ${nd} descriptives ticked.`;
  }

  function updateApaStale() {
    const el = $("#apa-stale");
    if (!el) return;
    const s = state.overview || {};
    if (staleReasons().length) {
      el.hidden = false;
      el.textContent = "⚠ The saved tables are out of date — press Recompute first if the " +
        "report should reflect the current data.";
    } else {
      el.hidden = true;
    }
  }

  function setApaAll(on) {
    $$("#apa-desc input, #apa-an input").forEach((c) => { c.checked = on; });
    renderApaEcho();
  }

  function updateApaModNote() {
    const note = $("#apa-mod-note");
    if (!note) return;
    const mods = (state.mods || []).filter((m) => state.selMods.has(m.name))
      .map((m) => m.label);
    const inter = state.interactions.map(([a, b]) => {
      const la = ((state.mods || []).find((m) => m.name === a) || { label: a }).label;
      const lb = ((state.mods || []).find((m) => m.name === b) || { label: b }).label;
      return `${la} × ${lb}`;
    });
    note.innerHTML = mods.length
      ? `Taken from the <b>Moderator</b> tab: ${mods.map(esc).join(", ")} — each fitted separately, ` +
        `plus one combined model for all${inter.length ? ` with interactions ${inter.map(esc).join(", ")}` : ""}.`
      : "No moderators selected in the <b>Moderator</b> tab; only the pooled model will be reported.";
  }

  function previewPrisma() {
    const img = $("#apa-prisma-img");
    if (!img) return;
    img.hidden = false;
    img.src = `api/analysis/prisma.png?t=${Date.now()}`;
    renderPrismaCounts();
  }

  // The labelled numbers behind the diagram, so the boxes can never be read
  // as each other: records identified = master rows; studies included in
  // review = screening verdict; coded but excluded at full text = the flow's
  // excluded branch; papers coded = the larger coding corpus.
  async function renderPrismaCounts() {
    const host = $("#apa-prisma-counts");
    if (!host) return;
    try {
      const c = await api("api/analysis/prisma/counts");
      if (!c || !c.available) {
        host.hidden = true;
        return;
      }
      const src = Object.entries(c.other_sources || {})
        .map(([k, v]) => `${esc(k)}: ${Number(v).toLocaleString()}`).join(" · ");
      const exclCrit = Object.entries(c.coded_excluded_by_criterion || {})
        .map(([k, v]) => `${esc(k)}: ${Number(v).toLocaleString()}`).join("; ");
      const nExcl = Number(c.coded_excluded_at_fulltext || 0).toLocaleString();
      host.hidden = false;
      host.innerHTML =
        `Records identified: <b>${Number(c.records_identified).toLocaleString()}</b> ` +
        `(every row of the screening list; database searches ${Number(c.database_records).toLocaleString()}` +
        `${src ? ` + other sources ${Number(c.other_records).toLocaleString()} — ${src}` : ""}) · ` +
        `duplicate records removed: <b>${Number(c.duplicates_removed).toLocaleString()}</b> · ` +
        `reports screened: <b>${Number(c.reports).toLocaleString()}</b> · ` +
        `studies included in review (screening verdict “Include”): <b>${Number(c.included_studies).toLocaleString()}</b> · ` +
        `coded but excluded at full text: <b>${nExcl}</b>` +
        `${exclCrit ? ` (${exclCrit}; a paper can fail several criteria)` : ""} · ` +
        `papers coded: <b>${Number(c.coded_papers).toLocaleString()}</b> ` +
        `(studies excluded at full text are still coded, so this is larger than the included set; ` +
        `included records ${Number(c.included_records).toLocaleString()}, of which ` +
        `${Number(c.duplicate_included_records).toLocaleString()} duplicate copies) · ` +
        `pooled-analysis studies: the study count on the question cards above.`;
    } catch {
      host.hidden = true;
    }
  }

  // "Report" is the preset (Word, everything); "Customise" sends the ticks.
  async function downloadApa(preset) {
    const fmt = preset ? "docx" : ($("#apa-fmt")?.value || "docx");
    const body = {
      layer: state.layer, spec: state.spec, exclusions: state.exclusions,
      scope: (state.cred ? "restricted" : "unrestricted"),
      model: state.model,
      priors: { mu_sd: state.muSd, tau_sd: state.tauSd, tau_prior: state.tauPrior },
      descriptives: preset ? APA_DESC.map((x) => x[0]) : apaChecked("#apa-desc"),
      analyses: preset ? APA_AN_DEFAULT : apaChecked("#apa-an"),
      moderators: Array.from(state.selMods),
      interactions: state.interactions,
      filter_name: state.filterName || "", filter_value: state.filterValue || "",
      fully_within: state.fullyWithin,
      format: fmt,
    };
    if (!body.analyses.length) { toast("Tick at least one analysis", "err"); return; }
    toast("Building the report…", "ok", "This can take a few seconds.");
    try {
      const r = await fetch("api/analysis/apa", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) {
        let msg = `${r.status} ${r.statusText}`;
        try { const j = await r.json(); if (j && j.error) msg = j.error; } catch { /* non-JSON */ }
        throw new Error(msg);
      }
      const blob = await r.blob();
      const cd = r.headers.get("Content-Disposition") || "";
      const m = cd.match(/filename\*?=(?:UTF-8''|")?([^";]+)/i);
      const name = m ? decodeURIComponent(m[1].replace(/"/g, "")) : `analysis_report.${fmt}`;
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(a.href);
      toast("Report downloaded", "ok", name);
    } catch (e) {
      toast("Report failed", "err", String(e.message || e));
    }
  }

  // ---------------------------------------------------------------- export
  function exportResults() {
    const fmt = $("#an-export-fmt")?.value || "xlsx";
    const p = new URLSearchParams({ fmt, layer: state.layer, spec: state.spec,
                                    exclusions: state.exclusions,
                                    scope: (state.cred ? "restricted" : "unrestricted") });
    p.set("fully_within", state.fullyWithin ? "1" : "0");
    const url = `api/analysis/export?${p}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function init() {
    $$(".viewtab").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
    $$("#an-layer-switch button").forEach((b) => b.addEventListener("click", () => {
      state.layer = b.dataset.layer;
      // participant-level moderators are SDT-only: drop them when leaving SDT
      if (state.layer !== "sdt") {
        Array.from(state.selMods).forEach((n) => {
          const m = (state.mods || []).find((x) => x.name === n);
          if (m && m.sdt_only) state.selMods.delete(n);
        });
      }
      if (state.mods) renderModerators();
      selectionChanged();
    }));
    $$("#an-model-switch button").forEach((b) => b.addEventListener("click", () => {
      state.model = b.dataset.model;
      selectionChanged();
    }));
    $("#an-mu-prior")?.addEventListener("change", (e) => {
      state.muSd = Number(e.target.value) || 10;
      selectionChanged();
    });
    $("#an-tau-prior")?.addEventListener("change", (e) => {
      const [kind, sd] = String(e.target.value).split("|");
      state.tauPrior = kind || "half-normal";
      state.tauSd = Number(sd) || 0.5;
      selectionChanged();
    });
    $("#an-sens")?.addEventListener("click", showSensitivity);
    $("#an-sens-spec")?.addEventListener("change", (e) => { state.sens = e.target.value; selectionChanged(); });
    $("#an-cred")?.addEventListener("change", (e) => { state.cred = e.target.checked; selectionChanged(); });
    $("#an-excl-on")?.addEventListener("change", (e) => {
      state.exclusions = e.target.checked ? "on" : "off";
      selectionChanged();
    });
    // Only changes what is shown; the saved tables are rebuilt on Recompute.
    $("#an-fully-within")?.addEventListener("change", (e) => {
      state.fullyWithin = e.target.checked;
      selectionChanged();
    });
    $("#an-transfer")?.addEventListener("change", (e) => {
      state.transfer = e.target.checked;
      selectionChanged();
    });
    // Takes effect with the next Recompute: the saved tables were built under the old setting.
    $("#an-prefer-parts")?.addEventListener("change", (e) => {
      state.preferParts = e.target.checked;
      selectionChanged();
    });
    $("#an-filter")?.addEventListener("change", (e) => {
      const parts = String(e.target.value).split("|");
      state.filterName = e.target.value ? parts[0] : "";
      state.filterValue = e.target.value ? parts.slice(1).join("|") : "";
      selectionChanged();
    });
    $("#an-more-btn")?.addEventListener("click", () => {
      const panel = $("#an-more");
      panel.hidden = !panel.hidden;
      $("#an-more-btn").setAttribute("aria-expanded", String(!panel.hidden));
    });
    // ⓘ popovers: one open at a time, closed by a click elsewhere or Escape,
    // and kept inside the window.
    const closeInfo = (except) => $$("details.an-info[open]").forEach((d) => { if (d !== except) d.open = false; });
    document.addEventListener("click", (e) => closeInfo(e.target.closest?.("details.an-info")));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeInfo(); });
    document.addEventListener("toggle", (e) => {
      const d = e.target;
      if (!d.matches?.("details.an-info") || !d.open) return;
      const pop = d.querySelector(".an-pop");
      pop.style.marginLeft = "0px";
      const box = pop.getBoundingClientRect();
      const over = box.right - (document.documentElement.clientWidth - 8);
      if (over > 0) pop.style.marginLeft = `${-Math.min(over, box.left - 8)}px`;
    }, true);
    $("#an-full-top")?.addEventListener("click", askRecompute);
    $("#an-export").addEventListener("click", exportResults);
    $("#apa-preview")?.addEventListener("click", previewPrisma);
    $("#apa-report")?.addEventListener("click", () => downloadApa(true));
    $("#apa-download")?.addEventListener("click", () => downloadApa(false));
    $("#apa-all")?.addEventListener("click", () => setApaAll(true));
    $("#apa-none")?.addEventListener("click", () => setApaAll(false));
    $("#apa-fmt")?.addEventListener("change", renderApaEcho);
    $("#apa-an")?.addEventListener("change", renderApaEcho);
    $("#apa-desc")?.addEventListener("change", renderApaEcho);
    $("#an-runlog-close").addEventListener("click", () => { $("#an-runlog").hidden = true; });
    $$("#an-tabs button").forEach((b) => b.addEventListener("click", () => tabPanel(b.dataset.tab)));
    $("#an-int-a")?.addEventListener("change", syncInteractionAdd);
    $("#an-int-b")?.addEventListener("change", syncInteractionAdd);
    $("#an-int-add")?.addEventListener("click", () => {
      const a = $("#an-int-a")?.value, b = $("#an-int-b")?.value;
      if (!a || !b || a === b) return;
      if (state.interactions.some(([x, y]) => (x === a && y === b) || (x === b && y === a))) return;
      state.interactions.push([a, b]);
      renderInteractions();
      scheduleModeratorFit();
    });
    let saved = "coding";
    try { saved = localStorage.getItem("cs.view") || "coding"; } catch { /* ignore */ }
    if (saved === "harmonizer" || saved === "summary") saved = "coding";   // retired tabs
    showView(saved);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
