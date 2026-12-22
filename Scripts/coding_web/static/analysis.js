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
    model: "bayes",       // default: the three-level Bayesian model (owner decision 2026-12-19);
                          // an explicit Frequentist choice is remembered (cs.an.model)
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
    sdtcomponents: "Additional measures (0–1 difference, d′, c, true / false items)",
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
    { id: "post", name: "Posttest", tip: "Right after the intervention" },
    { id: "persistence", name: "Persistence", tip: "At a later follow-up" },
    { id: "did", name: "Pre\u2192post", tip: "Change from the pretest, against control" },
  ];
  const MODEL_PREF = "cs.an.model";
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
    reported: "Reported effect", "d_sdt": "Discrimination (Hedges’ g)",
    "d_sdt_did": "Change in discrimination (Hedges’ g)",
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
    const note = $("#an-model-note");
    if (note) {
      note.textContent = state.model === "bayes"
        ? "Posterior mean and 95% credible interval of a THREE-LEVEL model (contrasts in experiments in " +
          "studies, the dependence structure of the multilevel headline), with half-normal or half-Cauchy " +
          "priors on the three standard deviations. The three question cards stay multilevel (REML); " +
          "the old single-level Bayesian model is a labelled line in the prior-sensitivity panel."
        : "Multilevel (the headline), single-level (DL) and robust-variance (RVE) estimates.";
    }
    renderChips();
    renderOptionHints();
  }

  // Every setting that differs from the default is visible and removable, also
  // while "More..." is closed.  [label, how to undo it, what it does]
  function changedSettings() {
    const out = [];
    if (state.model === "freq") {
      out.push(["Frequentist", () => { state.model = "bayes"; savePref(MODEL_PREF, null); },
        "Estimation is frequentist (the default is the three-level Bayesian model). Click to return to Bayes."]);
    }
    if (state.model === "bayes" && (state.muSd !== 10 || state.tauSd !== 0.5 || state.tauPrior !== "half-normal")) {
      out.push([`Priors: μ N(0, ${state.muSd}²), τ ${state.tauPrior}(${state.tauSd})`,
        () => { state.muSd = 10; state.tauSd = 0.5; state.tauPrior = "half-normal"; },
        "Non-default Bayesian priors. Click to restore the defaults."]);
    }
    if (state.sens) {
      out.push(["Sensitivity: " + SENS_LABEL[state.sens], () => { state.sens = ""; },
        "A view that mixes timepoints. Click to return to the question."]);
    }
    if (state.cred) {
      out.push(["Credibility outcomes only", () => { state.cred = false; },
        "Only credibility judgements (a study with none contributes its sharing-intention outcome). Click to include every outcome."]);
    }
    if (state.exclusions === "off") {
      out.push(["Author exclusions ignored", () => { state.exclusions = "on"; },
        "The authors' own exclusions are not applied. Click to apply them."]);
    }
    if (state.fullyWithin) {
      out.push(["Fully-within studies included", () => { state.fullyWithin = false; },
        "Single-arm studies without a control group are included. Click to leave them out."]);
    }
    if (state.transfer) {
      out.push(["Transfer outcomes shown", () => { state.transfer = false; },
        "The transfer outcomes' own pool is shown below the estimates; the other numbers do not change."]);
    }
    if (state.preferParts) {
      out.push(["Parts instead of totals", () => { state.preferParts = false; },
        "The parts of a total are pooled instead of the total (from the next Recompute)."]);
    }
    return out;
  }

  function renderChips() {
    const host = $("#an-chips");
    if (!host) return;
    const chips = changedSettings();
    host.innerHTML = chips.map(([label, , tip], i) =>
      `<button class="an-chip" data-i="${i}" title="${esc(tip)}">${esc(label)} <span aria-hidden="true">✕</span></button>`).join("");
    $$("#an-chips .an-chip").forEach((b) => b.addEventListener("click", () => {
      chips[Number(b.dataset.i)][1]();
      selectionChanged();
    }));
  }

  function savePref(key, value) {
    try {
      if (value === null || value === undefined) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch { /* private mode: the choice just is not remembered */ }
  }

  // One short line under each option: what it keeps (counts from the saved tables),
  // and whether it acts at once or only from the next Recompute.
  function renderOptionHints() {
    const set = (id, text) => { const el = $(id); if (el) el.textContent = text; };
    const q = QUESTIONS.find((x) => x.id === state.question) || QUESTIONS[0];
    const allR = headRow(`${q.id}_all`), credR = headRow(`${q.id}_cred`);
    let cred = "Credibility judgements; a study without one contributes its sharing-intention outcome.";
    if (allR && allR.k && credR && credR.k) {
      cred = `${q.name}: ${count(credR.k)} of ${count(allR.k)} contrasts, ${count(credR.n_studies)} of ` +
        `${count(allR.n_studies)} studies. Studies without a credibility judgement count with ` +
        "their sharing-intention outcome.";
    }
    set("#an-cred-hint", cred);
    set("#an-excl-hint", state.exclusions === "off"
      ? "The authors' exclusions are ignored."
      : "The authors' own exclusions (attention checks and the like) are applied.");
    const s = state.overview || {};
    const fwStale = s.available && s.built_fully_within !== null && s.built_fully_within !== undefined &&
      !!s.built_fully_within !== !!state.fullyWithin;
    set("#an-fw-hint", fwStale
      ? "The saved tables were built the other way: press Recompute for the full effect."
      : "Single-arm studies without a control group; left out by default.");
    set("#an-parts-hint", state.preferParts
      ? "Takes effect with the next Recompute (the saved tables pool the totals)."
      : "Default: the total is pooled and its parts are left out. Applies from the next Recompute.");
    set("#an-transfer-hint", state.transfer
      ? "Shown as its own table below the estimates; the numbers above do not change."
      : "Off: no transfer table. When on, it appears below the estimates; the other numbers never change.");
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
  const transferGroup = (g) => /^ALL\b/.test(String(g)) ? "All transfer outcomes (mixed constructs)"
    : (DOMAIN_LABEL[g] || words(g));

  // The transfer outcomes' own pool, as the last run wrote it.  It is shown beside
  // the main estimates and never changes them (by design: the core pools never
  // contain a transfer outcome).  The pool is a product of its own, so when it is
  // missing the card offers to compute exactly that, in minutes, without a Recompute.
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
    const busy = state.runActive || !rightAllowed();
    const button = (label, cls = "") => `<button class="btn ${cls}" id="an-transfer-run"` +
      `${busy ? " disabled" : ""}>${esc(label)}</button>`;
    const head = `<div class="an-trhead"><h3>Transfer outcomes</h3><span class="an-badge">own pool</span></div>` +
      "<p class=\"an-note\">Peripheral outcomes (metacognition, related attitudes and knowledge) are pooled " +
      "on their own, so switching this on <b>does not change the estimates above</b>: the question cards, " +
      "tables and forest plots never contain a transfer outcome. Author exclusions are applied; the " +
      "subgroup and sensitivity settings do not apply here. The line for all of them mixes different constructs.</p>";
    let body, foot = "";
    if (data.failed) body = `<div class="an-empty">${esc(data.failed)}</div>`;
    else if (!data.built) {
      body = `<div class="an-empty">The transfer pool has not been computed for this project yet.<br>` +
        `<span class="an-note">It takes about a minute, writes only this table and changes nothing else.</span><br>` +
        `${button("Compute the transfer pool", "primary")}</div>`;
    } else if (!data.rows.length) body = `<div class="an-empty">No result is coded as a transfer outcome yet.</div>`;
    else {
      body = `<table class="an-table"><thead><tr><th>Question</th><th>Outcomes</th><th>k</th>` +
        `<th>Studies</th><th>Multilevel</th><th>DL</th><th>RVE</th></tr></thead><tbody>` +
        data.rows.map((r) => `<tr><td>${esc(TRANSFER_QUESTION[r.question] || r.question)}</td>` +
          `<td>${esc(transferGroup(r.group))}</td>` +
          `<td class="num">${esc(count(r.dl_k))}</td><td class="num">${esc(count(r.n_studies))}</td>` +
          ["three", "dl", "rve"].map((p) => `<td class="num">${esc(estCI(r, p))}</td>`).join("") +
          `</tr>`).join("") + `</tbody></table>`;
      foot = `<p class="an-note">Computed ${esc(String(data.built_at || "").replace("T", " "))}. ` +
        `${button("Compute again")}</p>`;
    }
    card.innerHTML = head + `<div style="overflow-x:auto">${body}</div>${foot}`;
    $("#an-transfer-run")?.addEventListener("click", askTransferRun);
  }

  async function askTransferRun() {
    if (state.runActive || !rightAllowed()) return;
    const ok = await window.CS.confirmDialog("Compute the transfer pool?",
      "This pools the results coded as transfer outcomes and replaces the saved transfer table " +
      "(temp/pb_transfer.csv). It takes about a minute and no other table or figure changes.",
      "Compute");
    if (ok) run("transfer");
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
        body = `<span class="an-q-val">${fmt(r.three_est)} <small>g</small></span>` +
          `<span class="an-q-ci">${ci(r.three_lo, r.three_hi)} · multilevel</span>` +
          `<span class="an-q-n">${count(r.k)} contrasts · ${count(r.n_studies)} studies</span>`;
      }
      return `<button class="an-q" data-q="${q.id}" aria-pressed="${on}" title="${esc(q.tip)}">` +
        `<span class="an-q-name">${esc(q.name)}</span>${body}</button>`;
    }).join("");
    $$("#an-questions .an-q").forEach((b) => b.addEventListener("click", () => {
      if (!state.sens && state.question === b.dataset.q) return;
      state.question = b.dataset.q;
      state.sens = "";
      selectionChanged();
    }));
  }

  // The other estimators of the same pool, as compact cards in the same row as the
  // three question cards (one strip: question, estimators, bias indicators).
  function renderStrip(bayes = null) {
    const host = $("#an-strip");
    if (!host) return;
    const r = headRow(state.spec);
    if (!r || !r.k) { host.innerHTML = ""; return; }
    const units = state.layer === "sdt"
      ? "g is Hedges’ g (SD units) of the difference between belief in true and in false items, intervention versus control, from participant data. It has the same unit as the meta-analysis g but rests on fewer studies."
      : "g is Hedges’ g (SD units) of the coded intervention-versus-control contrasts; higher is more desirable.";
    const items = [];
    // owner 2026-12-20: in Bayes mode the frequentist-only cards (DL, RVE, DL
    // heterogeneity, the REML multilevel card) are hidden; frequentist mode shows them
    const freq = state.model !== "bayes";
    if (state.sens) {
      items.push(kpi("Sensitivity view", esc(SENS_LABEL[state.sens]), "mixes timepoints", "sens",
        "A view that mixes timepoints; it answers none of the three questions on its own."));
    }
    if (state.sens && freq) {
      items.push(kpi("Multilevel", esc(estCI(r, "three")),
        `${count(r.k)} contrasts · ${count(r.n_studies)} studies`, "",
        "Contrasts in experiments in studies; the variance of each level is estimated (REML)."));
    }
    if (freq) {
      items.push(kpi("Single-level (DL)", esc(estCI(r, "dl")), "", "",
        `Single-level random effects: every contrast is treated as independent. ${units} ` +
        "“Studies” are the sources with at least one poolable contrast in this selection."));
      items.push(kpi("Robust variance (RVE)", esc(estCI(r, "rve")), "", "",
        "Robust variance estimation, clustered by study (correlation .5 assumed within a study, " +
        "small-sample corrected CR2 standard errors)."));
      items.push(kpi("Heterogeneity", num(r.dl_i2) !== null ? `I² ${fmt(r.dl_i2, 0)}%` : "–",
        num(r.dl_tau2) !== null ? `τ² ${fmt(r.dl_tau2, 3)}` : "", "",
        "How much the true effects differ between contrasts (single-level model)."));
    }
    if (state.model === "bayes" && bayes?.pooled) {
      const bp = bayes.pooled;
      items.push(kpi("Bayesian (three-level)", esc(`${fmt(bp.est)} ${ci(bp.lo, bp.hi)}`),
        "posterior mean · 95% CrI", "",
        "Posterior mean and 95% credible interval of the pooled effect: contrasts in experiments in studies, " +
        "like the multilevel estimate."));
    }
    host.innerHTML = items.join("");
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
          kpi("τ total (posterior)", fmt(bp.tau, 3), `95% CrI ${ci(bp.tau_lo, bp.tau_hi, 3)}`, "",
            "Posterior mean of the total standard deviation of the true effects, √(τ²study + τ²experiment + τ²contrast)."),
          kpi("τ study / experiment / contrast",
            [bp.tau_study, bp.tau_experiment, bp.tau_contrast].map((x) => (num(x) === null ? "–" : fmt(x, 2))).join(" / "),
            `study ${ci(bp.tau_study_lo, bp.tau_study_hi, 2)}`, "",
            "Posterior mean standard deviation between studies, between experiments of one study and between " +
            "contrasts of one experiment. A dash: the data cannot separate that level (as in the multilevel model). " +
            "Between-study 95% CrI shown below."),
          bfCard("BF₁₀ (effect)", bfPresent(bp.bf10_present, bp.bf10), bp.bf10,
            "Evidence for a non-zero pooled effect.", "an effect", "no effect"),
          // headline heterogeneity factor: between studies (owner 2026-12-20);
          // the all-levels factor is secondary detail, in the tooltip
          bfCard("BF₀₁ (τ study = 0)", bfPresent(bp.bf01_study_present, bp.bf01_study), bp.bf01_study,
            "Heterogeneity Bayes factor: no true differences between studies, the other levels estimated. " +
            "Above 1 the data favour equal study effects." +
            ` Detail: BF₀₁ with all three standard deviations 0 = ${bfPresent(bp.bf01_tau0_present, bp.bf01_tau0).display}` +
            `; experiments = ${bfPresent(bp.bf01_experiment_present, bp.bf01_experiment).display}` +
            `; contrasts = ${bfPresent(bp.bf01_contrast_present, bp.bf01_contrast).display}.`,
            "no between-study heterogeneity", "between-study heterogeneity"));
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
    // owner 2026-12-20: the frequentist bias tests and SDT component cards have no
    // Bayesian value; in Bayes mode they are hidden (the tables below keep them)
    if (state.model === "bayes") {
      // nothing more: the Bayesian cards above are the whole row
    } else if (state.layer === "sdt") {
      const comp = {};
      (sdtc.rows || []).forEach((r) => { comp[r.component] = r; });
      const all = filtered ? " · all studies" : "";
      [["Difference, 0–1 scale", "Difference (0–1 scale)", "Belief in true minus belief in false items on the 0–1 scale."],
       ["d′", "d′", "Signal-detection measure of the same ability, z(hit rate) − z(false-alarm rate)."],
       ["Response bias (criterion c)", "Response bias (c)", "Positive = more conservative: fewer items of either kind are believed."],
       ["True score", "True items", "Mean score on true items, 0–1 scale."],
       ["Fake score", "False items", "Mean score on false items, 0–1 scale; higher = more rejection."]].forEach(([key, label, tip]) => {
        const c = comp[key];
        cards.push(c ? kpi(label, fmt(c.est), `additional · 95% CI ${ci(c.lo, c.hi)}${all}`, "",
          `Additional measure, not the headline. ${tip} Intervention minus control, multilevel model.`)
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
  async function fetchHeadline(suffixes, withSens = true) {
    // The selected reading first (the cards), the other one afterwards: the
    // "Credibility outcomes" option states how many contrasts it keeps of the other.
    const specs = suffixes.flatMap((suffix) => QUESTIONS.map((q) => `${q.id}_${suffix}`));
    if (state.sens && withSens) specs.push(state.spec);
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
    const sl = d.sensitivity.single_level || null;
    const muRows = (d.sensitivity.mu || []).map((r) => `<tr>
      <td>N(0, ${esc(r.mu_sd)}²)</td><td class="num">${esc(bfFmt(r.bf10))}</td>
      <td class="num">${esc(fmt(r.est))}</td><td class="num">${esc(fmt(r.lo))}, ${esc(fmt(r.hi))}</td></tr>`).join("");
    const tauRows = (d.sensitivity.tau || []).map((r) => `<tr>
      <td>${esc(r.tau_prior)}(${esc(r.tau_sd)})</td><td class="num">${esc(bfFmt(r.bf01_study))}</td>
      <td class="num">${esc(bfFmt(r.bf01_tau0))}</td>
      <td class="num">${esc(fmt(r.tau, 3))}</td><td class="num">${esc(bfFmt(r.bf10))}</td></tr>`).join("");
    host.innerHTML =
      `<p class="an-note">Prior sensitivity (three-level model) — the posterior mean/CrI are stable, but Bayes factors move ` +
      `with the prior. Selected: μ ~ N(0, ${esc(d.prior.mu_sd)}²), τ ~ ${esc(d.prior.tau_prior)}(${esc(d.prior.tau_sd)}) at each level.</p>` +
      (sl ? `<p class="an-note">Single-level sensitivity (every contrast independent; NOT the estimate above): ` +
        `${esc(fmt(sl.est))} ${esc(ci(sl.lo, sl.hi))}, BF₁₀ ${esc(bfFmt(sl.bf10))}, BF₀₁(τ=0) ${esc(bfFmt(sl.bf01_tau0))}. ` +
        `Its interval is too narrow and its Bayes factors too large because the contrasts of one study are not independent.</p>` : "") +
      `<div class="an-sens-grid">` +
      `<div><h4>Effect prior (μ)</h4><table class="an-table"><thead><tr><th>Prior</th><th>BF₁₀</th><th>Mean</th><th>95% CrI</th></tr></thead><tbody>${muRows}</tbody></table></div>` +
      `<div><h4>Heterogeneity prior (τ)</h4><table class="an-table"><thead><tr><th>Prior</th><th>BF₀₁(τ study=0)</th><th>BF₀₁(all τ=0)</th><th>τ</th><th>BF₁₀</th></tr></thead><tbody>${tauRows}</tbody></table></div>` +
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
    const selected = state.cred ? "cred" : "all", other = state.cred ? "all" : "cred";
    const headP = fetchHeadline([selected]).then((rows) => {
      if (!current()) return;
      state.head = rows;
      renderQuestions();
      renderStrip();
      renderOptionHints();
      // the other reading of the same questions: only the option hints use it
      return fetchHeadline([other], false).then((more) => {
        if (!current()) return;
        state.head = state.head.concat(more);
        renderOptionHints();
      }).catch(() => {});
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
                             bf01_study: "BF₀₁ (τ study = 0)", bf01_tau0: "BF₀₁ (all τ = 0)" } };
    const fnote = filtered
      ? `<p class="an-note">Subgroup: <b>${esc(filterLabel())}</b>. The estimates are restricted to it; the ` +
        `publication-bias, data-availability and exclusion tables cover all studies.</p>`
      : "";
    const biasBlock = state.layer === "sdt"
      ? summaryBlock("Additional measures (multilevel): 0–1 difference · d′ · response bias c · true items · false items",
                     compCols, (sdtc.rows || []))
      : summaryBlock("Publication-bias tests",
                     pbCols.filter((c) => c in ((pb.rows || [])[0] || {})), pb.rows || []);
    let blocks;
    if (bayesOn) {
      blocks = ok && ok.pooled ? [
        pooled,
        summaryBlock("Bayesian random-effects model (posterior mean, 95% credible interval)",
          ["k", "n_studies", "est", "lo", "hi", "tau", "bf10", "bf01_study", "bf01_tau0", "p_gt0"],
          [{ ...ok.pooled, bf10: bfPresent(ok.pooled.bf10_present, ok.pooled.bf10).display,
             bf01_study: bfPresent(ok.pooled.bf01_study_present, ok.pooled.bf01_study).display,
             bf01_tau0: bfPresent(ok.pooled.bf01_tau0_present, ok.pooled.bf01_tau0).display }], post),
        summaryBlock("Effects by age (Bayes)", bSubCols, ok.age, post),
        summaryBlock("Effects by intervention type (Bayes)", bSubCols, ok.intervention, post),
        summaryBlock("By primary-data availability (Bayes)", bSubCols, ok.data_available, post),
        summaryBlock("By outcome domain (Bayes)", bDomCols, (ok.domain || []).slice(0, 20), post),
        varBlock, biasBlock,
        summaryBlock("Author exclusions applied vs ignored (DL)", exCols, ex.rows),
      ] : [pooled, `<div class="an-empty">The Bayesian model could not be estimated for this selection` +
        `${bayes && bayes.error ? ` (${esc(bayes.error)})` : ""}. Frequentist estimates are one click away under ` +
        `<b>More… › Estimation</b>.</div>`];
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
        ? "Robustness & bias — additional measures (0–1 difference · d′ · response bias c · true and false items)"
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

  // ---------------------------------------------------------------- forest plots (right bar)
  // Drawn here (SVG) from /api/analysis/forest, so they follow the page's selection -
  // question, layer, estimation, subgroup, outcomes and studies - without a saved figure
  // or a Recompute.  Without a moderator ticked: one plot of the outcome domains.  With
  // one or more ticked: ONE plot per moderator (its levels and the overall pool), each
  // pooled on its own rows, never jointly with another moderator.
  const SVG_NS = "http://www.w3.org/2000/svg";
  const FOREST = { w: 430, labelW: 132, plotX: 140, plotW: 148, valX: 298, rowH: 34, top: 8, axisH: 40 };

  function wrapText(text, width = 23, maxLines = 2) {
    const words = String(text == null ? "" : text).trim().split(/\s+/).filter(Boolean);
    const lines = [];
    let cur = "";
    for (let w of words) {
      while (w.length > width) {            // a word longer than a line is cut
        if (cur) { lines.push(cur); cur = ""; }
        lines.push(w.slice(0, width)); w = w.slice(width);
      }
      if (!cur) cur = w;
      else if ((cur + " " + w).length <= width) cur += " " + w;
      else { lines.push(cur); cur = w; }
    }
    if (cur) lines.push(cur);
    if (lines.length <= maxLines) return lines.length ? lines : [""];
    const kept = lines.slice(0, maxLines);
    kept[maxLines - 1] = kept[maxLines - 1].slice(0, Math.max(1, width - 1)).replace(/\s+$/, "") + "…";
    return kept;
  }

  function niceTicks(lo, hi) {
    const span = Math.max(hi - lo, 1e-9);
    const raw = span / 5;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || mag * 10;
    const out = [];
    for (let t = Math.ceil(lo / step - 1e-9) * step; t <= hi + 1e-9; t += step) out.push(Math.abs(t) < step / 1e6 ? 0 : t);
    return { ticks: out, step };
  }

  const tickText = (t, step) => {
    const d = step >= 1 ? 0 : Math.min(3, Math.max(1, Math.ceil(-Math.log10(step) - 1e-9)));
    return (Math.abs(t) < 1e-9 ? 0 : t).toFixed(d).replace(/^-0(\.0+)?$/, "0$1");
  };

  // One forest as an SVG string.  Row names are wrapped to two lines and cut with an
  // ellipsis (the full name is the tooltip); the estimates sit in a column of their
  // own, so nothing is ever drawn over anything else.
  function forestSvg(plot, crI = "95% CI") {
    const F = FOREST;
    const rows = (plot.rows || []).filter((r) => num(r.est) !== null);
    const overall = plot.overall && num(plot.overall.est) !== null ? plot.overall : null;
    const all = overall ? rows.concat([overall]) : rows;
    let lo = 0, hi = 0;
    all.forEach((r) => {
      lo = Math.min(lo, num(r.lo) ?? num(r.est), num(r.est));
      hi = Math.max(hi, num(r.hi) ?? num(r.est), num(r.est));
    });
    const pad = (hi - lo || 1) * 0.06;
    lo -= pad; hi += pad;
    const x = (v) => F.plotX + (Math.min(Math.max(v, lo), hi) - lo) / (hi - lo) * F.plotW;
    const { ticks, step } = niceTicks(lo, hi);
    const n = rows.length + (overall ? 1 : 0);
    const gap = overall ? 10 : 0;
    const height = F.top + n * F.rowH + gap + F.axisH;
    const out = [`<svg xmlns="${SVG_NS}" viewBox="0 0 ${F.w} ${height}" width="${F.w}" height="${height}" ` +
      `role="img" aria-label="${esc(plot.label || "Forest plot")}" font-family="Segoe UI, system-ui, sans-serif">`,
      `<rect width="${F.w}" height="${height}" fill="#fff"/>`];
    // grid + reference line
    const gridBottom = F.top + n * F.rowH + gap;
    ticks.forEach((t) => out.push(`<line x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="${F.top}" y2="${gridBottom}" ` +
      `stroke="#e6e6e6" stroke-width="1"/>`));
    if (lo < 0 && hi > 0) out.push(`<line x1="${x(0).toFixed(1)}" x2="${x(0).toFixed(1)}" y1="${F.top}" y2="${gridBottom}" ` +
      `stroke="#222" stroke-width="1" stroke-dasharray="4 3"/>`);
    const rowOut = (r, i, isOverall) => {
      const y = F.top + i * F.rowH + (isOverall ? gap : 0) + F.rowH / 2;
      const est = num(r.est), l = num(r.lo) ?? est, h = num(r.hi) ?? est;
      const col = isOverall ? "#b2182b" : "#1f5fa8";
      const lines = wrapText(isOverall ? "All contrasts" : r.label);
      const tspans = lines.map((t, j) => `<tspan x="${F.labelW}" dy="${j === 0 ? (lines.length === 1 ? 0 : -6) : 12}">${esc(t)}</tspan>`).join("");
      const fallback = r.estimator === "dl" ? " †" : "";
      const k = num(r.k) !== null ? `k = ${count(r.k)}` : "";
      const st = num(r.n_studies) !== null ? ` · ${count(r.n_studies)} studies` : "";
      const bits = [];
      bits.push(`<g><title>${esc(isOverall ? "All contrasts of this selection" : r.label)}</title>` +
        `<text x="${F.labelW}" y="${y + 3.5}" text-anchor="end" font-size="10.5" fill="#1a1a1a">${tspans}</text></g>`);
      bits.push(`<line x1="${x(l).toFixed(1)}" x2="${x(h).toFixed(1)}" y1="${y}" y2="${y}" stroke="${isOverall ? col : "#4d4d4d"}" stroke-width="1.6"/>`);
      [l, h].forEach((c) => bits.push(`<line x1="${x(c).toFixed(1)}" x2="${x(c).toFixed(1)}" y1="${y - 4}" y2="${y + 4}" stroke="${isOverall ? col : "#4d4d4d"}" stroke-width="1.2"/>`));
      bits.push(isOverall
        ? `<path d="M${x(est).toFixed(1)} ${y - 6} l6 6 l-6 6 l-6 -6 z" fill="${col}"/>`
        : `<circle cx="${x(est).toFixed(1)}" cy="${y}" r="3.8" fill="${col}"/>`);
      bits.push(`<text x="${F.valX}" y="${y - 1}" font-size="10" fill="#222">${esc(`${fmt(est)} [${fmt(l)}, ${fmt(h)}]${fallback}`)}</text>` +
        `<text x="${F.valX}" y="${y + 11}" font-size="9" fill="#666">${esc(k + st)}</text>`);
      return bits.join("");
    };
    rows.forEach((r, i) => out.push(rowOut(r, i, false)));
    if (overall) {
      out.push(`<line x1="${F.plotX - F.labelW + 4}" x2="${F.w - 4}" y1="${F.top + rows.length * F.rowH + gap / 2}" ` +
        `y2="${F.top + rows.length * F.rowH + gap / 2}" stroke="#d0d0d0" stroke-width="1"/>`);
      out.push(rowOut(overall, rows.length, true));
    }
    // axis
    const ay = gridBottom + 2;
    out.push(`<line x1="${F.plotX}" x2="${F.plotX + F.plotW}" y1="${ay}" y2="${ay}" stroke="#333" stroke-width="1"/>`);
    ticks.forEach((t) => out.push(`<line x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="${ay}" y2="${ay + 4}" stroke="#333"/>` +
      `<text x="${x(t).toFixed(1)}" y="${ay + 15}" text-anchor="middle" font-size="9.5" fill="#333">${esc(tickText(t, step))}</text>`));
    out.push(`<text x="${F.plotX + F.plotW / 2}" y="${ay + 31}" text-anchor="middle" font-size="9.5" fill="#444">` +
      `${esc(`Effect (Hedges’ g, ${crI}); higher = more desirable`)}</text>`);
    out.push(`<text x="${F.valX}" y="${ay + 15}" font-size="9" fill="#666">estimate [${esc(crI)}]</text>`);
    out.push("</svg>");
    return out.join("");
  }

  function forestFigure(plot, crI) {
    const rows = (plot.rows || []).filter((r) => num(r.est) !== null);
    const title = plot.label || "Forest plot";
    const slug = String(plot.name || plot.by || "forest").replace(/[^a-z0-9]+/gi, "_").toLowerCase();
    const body = rows.length
      ? forestSvg(plot, crI)
      : `<div class="an-empty">${esc(plot.error || "Too few contrasts to pool for this selection.")}</div>`;
    const fallback = rows.some((r) => r.estimator === "dl") || (plot.overall && plot.overall.estimator === "dl");
    const notes = [plot.note, fallback ? "† single-level estimate: too few contrasts for the multilevel model." : ""]
      .filter(Boolean).map((t) => `<p class="an-note">${esc(t)}</p>`).join("");
    return `<figure class="an-forest" data-slug="${esc(slug)}"><figcaption>${esc(title)}</figcaption>` +
      `<div class="an-forest-svg">${body}</div>${notes}` +
      (rows.length ? `<div class="an-figlinks"><button class="linklike" data-save="png" title="Save this plot as a picture">PNG</button>` +
        `<button class="linklike" data-save="svg" title="Save this plot as a vector graphic">SVG</button></div>` : "") +
      `</figure>`;
  }

  function saveForest(fig, kind) {
    const svg = fig.querySelector("svg");
    if (!svg) return;
    const name = `forest_${fig.dataset.slug || "plot"}`;
    const text = new XMLSerializer().serializeToString(svg);
    const download = (blob, file) => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = file;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    };
    if (kind === "svg") { download(new Blob([text], { type: "image/svg+xml" }), `${name}.svg`); return; }
    const img = new Image();
    img.onload = () => {
      const scale = 3, c = document.createElement("canvas");
      c.width = svg.viewBox.baseVal.width * scale; c.height = svg.viewBox.baseVal.height * scale;
      const g = c.getContext("2d");
      g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);
      g.drawImage(img, 0, 0, c.width, c.height);
      c.toBlob((b) => b && download(b, `${name}.png`), "image/png");
    };
    img.onerror = () => toast("Could not save the picture", "err");
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(text);
  }

  let forestTimer = null;
  // The one call every change of the selection makes; a burst of ticks draws once.
  function renderEffectsFigure(delay = 0) {
    clearTimeout(forestTimer);
    forestTimer = setTimeout(drawForestRail, delay);
  }

  async function drawForestRail() {
    const host = $("#an-side-plots");
    if (!host) return;
    const current = ticket("forest");
    const mods = Array.from(state.selMods);
    const byMod = mods.length > 0;
    const title = $("#an-side-title"), cap = $("#an-side-cap"), foot = $("#an-side-foot");
    if (title) title.textContent = byMod ? (mods.length > 1 ? "Forest plots by moderator" : "Forest plot by moderator") : "Forest plot";
    if (cap) cap.textContent = `${LAYER_LABEL[state.layer] || ""} · ${SPEC_SHORT[state.spec] || state.spec}`;
    if (foot) foot.innerHTML = "";
    host.innerHTML = loading("Drawing the forest plot…");
    const p = new URLSearchParams({ by: byMod ? "moderators" : "domain", layer: state.layer,
      spec: state.spec, exclusions: state.exclusions, scope: state.cred ? "restricted" : "unrestricted",
      model: state.model });
    priorParams(p);
    filterParams(p);
    if (byMod) p.set("moderators", mods.join(","));
    let d;
    try { d = await api(`api/analysis/forest?${p}`); }
    catch (e) { d = { ok: false, error: String(e.message || e) }; }
    if (!current()) return;
    if (!d || d.ok === false) {
      host.innerHTML = `<div class="an-empty">${esc((d && d.error) || "The forest plot could not be drawn.")}</div>`;
      return;
    }
    const bayes = state.model === "bayes";
    const crI = bayes ? "95% CrI" : "95% CI";
    const how = bayes ? "Posterior mean and 95% credible interval (three-level)."
      : "Multilevel estimate and 95% CI.";
    const plots = byMod ? (d.plots || []) : [{ ...d, label: "By outcome domain", name: "domains" }];
    const intro = byMod
      ? `<p class="an-note">One plot per ticked moderator, each pooled on its own contrasts. ${how}</p>`
      : `<p class="an-note">${how}${$("#an-panel-moderator")?.hidden === false
        ? " Tick a moderator in the Moderator tab to see its forest plot here instead." : ""}</p>`;
    host.innerHTML = intro + plots.map((pl) => forestFigure(pl, crI)).join("");
    $$("#an-side-plots .an-forest").forEach((fig) => $$("[data-save]", fig).forEach((b) =>
      b.addEventListener("click", () => saveForest(fig, b.dataset.save))));
    if (foot) {
      const saved = byMod ? null : savedForest();
      if (saved) {
        const url = `api/analysis/figure/${encodeURIComponent(saved.stem)}`;
        foot.innerHTML = `<span class="an-note">Saved figure from the last Recompute:</span>` +
          `<a href="${url}.png" target="_blank" rel="noopener">PNG</a>` +
          (saved.pdf ? `<a href="${url}.pdf" target="_blank" rel="noopener">PDF</a>` : "");
      }
    }
  }

  // The forest the pipeline saved for exactly this layer and specification, if any.
  function savedForest() {
    const figs = (state.overview?.figures || []).filter((f) =>
      f.ext === ".png" && f.kind === "forest" && f.spec === state.spec);
    return figs.find((x) => x.layer === state.layer) ||
      (state.layer === "meta" ? figs.find((x) => x.layer === "both") : null) || null;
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
      renderEffectsFigure(250);      // the right bar shows one forest plot per ticked moderator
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
        kpi("R² among τ", r2tau === null ? "–" : r2tau,
          (!bayes && r.three_level) ? "total τ² (three levels)" : "between-study variance"),
        ...(bayes ? [
          kpi("τ study", num(r.tau_study) !== null ? Number(r.tau_study).toFixed(3) : "–",
            num(r.tau_study) !== null ? `95% CrI ${ci(r.tau_study_lo, r.tau_study_hi, 3)}` : "not separable"),
          kpi("τ experiment", num(r.tau_experiment) !== null ? Number(r.tau_experiment).toFixed(3) : "–",
            num(r.tau_experiment) !== null ? `95% CrI ${ci(r.tau_experiment_lo, r.tau_experiment_hi, 3)}` : "not separable"),
          kpi("τ contrast", num(r.tau_contrast) !== null ? Number(r.tau_contrast).toFixed(3) : "–",
            num(r.tau_contrast) !== null ? `95% CrI ${ci(r.tau_contrast_lo, r.tau_contrast_hi, 3)}` : "not separable"),
        ] : r.three_level ? [
          // owner 2026-12-20: the frequentist moderator model is three-level (REML)
          kpi("τ study", num(r.tau_study) !== null ? Number(r.tau_study).toFixed(3) : "–",
            num(r.tau_study) !== null ? "REML" : "not separable"),
          kpi("τ experiment", num(r.tau_experiment) !== null ? Number(r.tau_experiment).toFixed(3) : "–",
            num(r.tau_experiment) !== null ? "REML" : "not separable"),
          kpi("τ contrast", num(r.tau_contrast) !== null ? Number(r.tau_contrast).toFixed(3) : "–",
            num(r.tau_contrast) !== null ? "REML" : "not separable"),
        ] : [
          kpi("τ between", (tauB !== null && tauB !== undefined) ? Number(tauB).toFixed(3) : "–",
            (i2B !== null && i2B !== undefined) ? `I² ${fmt(i2B, 0)}%` : ""),
          kpi("τ within", (tauW !== null && tauW !== undefined) ? Number(tauW).toFixed(3) : "–",
            (i2W !== null && i2W !== undefined) ? `I² ${fmt(i2W, 0)}%` : ""),
        ]),
        bayes
          ? kpi("Model", "Bayes · three-level", "posterior mean / 95% CrI")
          : kpi("Q_M", (r.qm === null || r.qm === undefined) ? "–" : Number(r.qm).toFixed(2),
                (r.qm_p !== null && r.qm_p !== undefined) ? pText(r.qm_p) : ""),
      ].join("");
    }
    const rows = (r.terms || []).map((t) => modRow(t, bayes)).join("");
    const heading = modHeading(bayes);
    const note = (bayes
      ? `<p class="an-note">Bayesian three-level random-effects meta-regression fitted on the contrasts: contrasts are nested in experiments in studies (weak Normal prior on the coefficients, the chosen prior on each of the three τ levels). BF₁₀ is the Savage–Dickey Bayes factor for the coefficient.</p>`
      : r.three_level
        ? `<p class="an-note">Three-level random-effects meta-regression (REML) fitted on the contrasts: contrasts are nested in experiments in studies, the dependence structure of the multilevel estimate. Model-based standard errors, z tests and 95% confidence intervals; Q_M is the Wald test of the moderators.</p>`
        : `<p class="an-note">Two-level random-effects meta-regression: stage 1 combines the effects within each study, stage 2 regresses the study estimates on the moderators (between-study τ in the weights, CR1 SEs); within-study τ is reported in the indicator strip above.</p>`) +
      (r2tau !== null
        ? `<p class="an-note">R² among τ = ${esc(r2tau)} — the proportional reduction in ${(!bayes && r.three_level) ? "the total three-level variance" : "between-study variance"} relative to an intercept-only model.</p>`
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
      if (r.ok && state.layer === "sdt") fetchModeratorComponents();
    } catch (e) {
      if (token !== modToken) return;
      state.modResult = { ok: false, error: String(e.message || e) };
      state.modFigures = [];
      renderModResults();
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
    if (name === "moderator") { loadModerators(); renderEffectsFigure(); }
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
      `${state.model === "bayes" ? "Bayesian" : "frequentist"}${filt}. The one-click report keeps the ` +
      "multilevel model as its primary estimate and adds the Bayesian results.";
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
      // The one-click report keeps the multilevel model as its primary estimate (and adds the
      // Bayesian results); only a customised report follows the page's estimation.
      model: preset ? "freq" : state.model,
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
      // Bayes is the default; only an explicit change to the other reading is remembered
      savePref(MODEL_PREF, state.model === "bayes" ? null : state.model);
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
      if (state.transfer) $("#an-transfer-card")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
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
    try {
      const m = localStorage.getItem(MODEL_PREF);
      if (m === "freq" || m === "bayes") state.model = m;
    } catch { /* default: three-level Bayes */ }
    let saved = "coding";
    try { saved = localStorage.getItem("cs.view") || "coding"; } catch { /* ignore */ }
    if (saved === "harmonizer" || saved === "summary") saved = "coding";   // retired tabs
    showView(saved);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
