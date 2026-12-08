/* ============================================================
   Coding Studio - the Scheme tab

   Edits the project's coding scheme and screening criteria:
   Fields (list | editor | preview and corpus), Screening
   criteria, Versions and Export.

   The draft IS the server's document (GET /api/scheme): the
   editor changes values in place and sends the whole document
   back, so a key it does not show is never lost.  Nothing is
   written before "Review & save".

   Exposes window.CSScheme = { open, close, isOpen }.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, api, toast } = window.CS;
  const icon = window.CS.svgEl;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  const clone = (v) => JSON.parse(JSON.stringify(v));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const plural = (n, word, many) => `${n.toLocaleString("en")} ${n === 1 ? word : (many || word + "s")}`;
  const pct = (n, of) => (of ? Math.round((100 * n) / of) : 0);
  const isNum = (v) => /^-?\d+(\.\d+)?$/.test(String(v).trim());

  /* ================================================================ words */
  const PLACES = [["outcome", "Outcome"], ["contrast", "Comparison"], ["numbers", "Numbers"], ["detail", "Details"]];
  const OPS = [
    ["equals", "is"], ["not_equals", "is not"], ["in", "is one of"], ["not_in", "is none of"],
    ["not_empty", "has an answer"], ["empty", "has no answer"], ["contains", "contains"],
    ["gt", "is greater than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"],
  ];
  const OP_WORD = Object.fromEntries(OPS);
  const VALUELESS = ["not_empty", "empty"];
  const LIST_OPS = ["in", "not_in"];

  const KINDS = [["one", "One choice"], ["several", "Several"], ["number", "Number"], ["text", "Text"], ["yesno", "Yes/No"]];
  const KIND_WORD = { one: "One choice", several: "Several choices", number: "Number", text: "Text", yesno: "Yes/No", table: "Table", pairs: "Named values", json: "Structured data", date: "Date", module: "Module picker" };
  const KIND_ICON = { one: "◉", several: "☑", number: "#", text: "Aa", yesno: "±", table: "▦", pairs: "≔", json: "{}", date: "▣", module: "◆" };

  const FAMILY_LABEL = {
    descriptives: "Descriptives (n, M, SD)", t: "t statistic", F: "F statistic", r: "Correlation r",
    fisher_z: "Fisher z", yi: "Effect size yi", d_g: "Cohen's d / Hedges' g",
    odds_ratio: "Odds ratio", risk_ratio: "Risk ratio", beta: "Regression beta",
    eta2p: "Partial eta squared", chi2: "Chi-square / p-value",
  };
  /* Standard result-row fields per effect-size family: name, label, type, role. */
  const fam = (...rows) => rows.map(([name, label, type, role]) => ({ name, label, type, role }));
  const FAMILY_FIELDS = {
    descriptives: fam(["n1i", "N (group 1)", "integer", "n1"], ["m1i", "Mean (group 1)", "number", "m1"],
      ["sd1i", "SD (group 1)", "number", "sd1"], ["n2i", "N (group 2)", "integer", "n2"],
      ["m2i", "Mean (group 2)", "number", "m2"], ["sd2i", "SD (group 2)", "number", "sd2"]),
    t: fam(["t_val", "t statistic", "number", "t"], ["df_den", "df (denominator)", "number", "df_den"]),
    F: fam(["F_val", "F statistic", "number", "F"], ["df_num", "df (numerator)", "number", "df_num"],
      ["df_den", "df (denominator)", "number", "df_den"]),
    r: fam(["r_val", "Correlation r", "number", "r"], ["n_total", "Total N", "integer", "n_total"]),
    fisher_z: fam(["fisher_z", "Fisher z", "number", "fisher_z"], ["fisher_z_se", "Fisher z standard error", "number", "fisher_z_se"],
      ["n_total", "Total N", "integer", "n_total"]),
    yi: fam(["yi", "Effect size yi", "number", "yi"], ["vi", "Variance vi", "number", "vi"], ["sei", "Standard error sei", "number", "sei"]),
    d_g: fam(["d_val", "Cohen's d", "number", "d"], ["g_val", "Hedges' g", "number", "g"],
      ["d_ci_low", "d CI low", "number", "d_ci_low"], ["d_ci_high", "d CI high", "number", "d_ci_high"],
      ["g_ci_low", "g CI low", "number", "g_ci_low"], ["g_ci_high", "g CI high", "number", "g_ci_high"],
      ["d_se", "d standard error", "number", "d_se"], ["g_se", "g standard error", "number", "g_se"]),
    odds_ratio: fam(["or_val", "Odds ratio", "number", "or"], ["or_ci_low", "OR CI low", "number", "or_ci_low"],
      ["or_ci_high", "OR CI high", "number", "or_ci_high"], ["log_odds", "Log odds", "number", "log_odds"],
      ["rr", "Risk ratio", "number", "rr"]),
    beta: fam(["beta_val", "Regression beta", "number", "beta"], ["beta_se", "Beta standard error", "number", "beta_se"]),
    eta2p: fam(["eta2p", "Partial eta squared", "number", "eta2p"], ["eta2p_ci_low", "Partial eta² CI low", "number", "eta2p_ci_low"],
      ["eta2p_ci_high", "Partial eta² CI high", "number", "eta2p_ci_high"]),
    chi2: fam(["chi2_val", "Chi-square", "number", "chi2"], ["p_val", "p-value", "number", "p"],
      ["p_censored", "p censored (e.g. < .001)", "boolean", "p_censored"]),
  };

  /* ================================================================ state */
  const state = {
    draft: null, base: null,          // the scheme, edited / as saved
    criteria: null, criteriaBase: null, criteriaError: "",
    origin: new Map(),                // field object -> its saved name
    stash: new WeakMap(),             // field -> choices set aside by a type change
    named: new WeakSet(),             // new fields whose name was typed by hand
    placed: new WeakMap(),            // field -> its result-row placement before it left
    loaded: false, loading: null, stale: false, loadedRoot: "",
    source: null, roles: { study: [], metric: [] }, usage: null,
    tab: "fields",
    seg: "all", query: "",
    open: new Set(),                  // open list sections
    selected: null,                   // the selected field object
    pendingCond: new WeakMap(),       // object -> conditions opened, no field yet
    tech: false,
    crit: null,                       // {stage, item}
    problems: [], checking: false,
    versions: null, compare: null,
    previousView: "",
  };

  /* ================================================================ model */
  const metricsGroup = () => (state.draft.metrics && state.draft.metrics.group) || "DV_Metrics";

  function allFields(doc = state.draft) {
    if (!doc) return [];
    const out = (doc.fields || []).slice();
    out.push(...((doc.metrics && doc.metrics.fields) || []));
    Object.values(doc.modules || {}).forEach((m) => out.push(...(m.fields || [])));
    return out;
  }

  function scopeOf(f, doc = state.draft) {
    if ((doc.fields || []).includes(f)) return "study";
    if (((doc.metrics && doc.metrics.fields) || []).includes(f)) return "metric";
    return "module";
  }

  function listOf(f) {
    const scope = scopeOf(f);
    if (scope === "study") return state.draft.fields;
    if (scope === "metric") return state.draft.metrics.fields;
    const mod = Object.values(state.draft.modules).find((m) => (m.fields || []).includes(f));
    return mod ? mod.fields : null;
  }

  const moduleKeyOf = (f) => Object.keys(state.draft.modules).find((k) => (state.draft.modules[k].fields || []).includes(f));

  const fieldByName = (name) => allFields().find((f) => f.name === name) || null;
  const labelOf = (f) => f.label || f.name || "(new field)";

  function isYesNo(f) {
    if (f.editor === "boolean") return true;
    const o = f.options || [];
    return f.editor === "select" && o.length === 2
      && o.map((x) => String(x.value)).sort().join() === "0,1"
      && o.map((x) => String(x.label).trim().toLowerCase()).sort().join() === "no,yes";
  }

  function kindOf(f) {
    if (isYesNo(f)) return "yesno";
    switch (f.editor) {
      case "select": return "one";
      case "multiselect":
      case "chips": return "several";
      case "number": return "number";
      case "text":
      case "textarea": return "text";
      case "objectlist": return "table";
      case "kv": return "pairs";
      case "json": return "json";
      case "date": return "date";
      case "module-select": return "module";
      default: return "text";
    }
  }

  /* The choices a coder is offered: the vocabulary of a multi-answer field,
     else the option list (the same order the coding form reads them in). */
  function choicesOf(f) {
    const options = f.options || [];
    const vocab = f.vocab || [];
    if (f.editor !== "select" && vocab.length) {
      return vocab.map((v) => {
        const o = options.find((x) => String(x.value) === String(v));
        return { value: v, label: o ? o.label : String(v), option: o || null };
      });
    }
    return options.map((o) => ({ value: o.value, label: o.label, option: o }));
  }

  /* A level lives in up to three lists (options, vocab, controlled values):
     a change goes to every list that carries it.  The level is addressed by
     its row, so two codes that are equal while one is being corrected never
     swap places.  `next === null` removes it. */
  function editChoice(f, index, next) {
    const choice = choicesOf(f)[index];
    if (!choice) return;
    const useVocab = f.editor !== "select" && (f.vocab || []).length;
    for (const key of ["vocab", "controlled_values"]) {
      const list = f[key] || [];
      const i = key === "vocab" && useVocab ? index : list.findIndex((v) => String(v) === String(choice.value));
      if (i >= 0) { if (next === null) list.splice(i, 1); else list[i] = String(next); }
    }
    const i = choice.option ? f.options.indexOf(choice.option) : -1;
    if (i >= 0) { if (next === null) f.options.splice(i, 1); else f.options[i].value = next; }
  }

  function codeValue(f, raw) {
    const others = choicesOf(f).map((c) => c.value);
    const numeric = f.type === "integer" || f.type === "number"
      || (others.length && others.every((v) => typeof v === "number"));
    return numeric && isNum(raw) ? Number(raw) : raw;
  }

  function addChoice(f) {
    const current = choicesOf(f).map((c) => c.value);
    const nums = current.filter(isNum).map(Number);
    const numbered = f.editor === "select" && (!current.length || nums.length === current.length);
    const value = numbered ? (nums.length ? Math.max(...nums) + 1 : 1) : "";
    const useVocab = f.editor !== "select" && (f.vocab || []).length;
    if (useVocab) {
      f.vocab.push(String(value));
      if ((f.controlled_values || []).length) f.controlled_values.push(String(value));
    }
    if (!useVocab || (f.options || []).length) f.options.push({ value, label: "" });
    if (numbered && !state.origin.has(f)) setType(f, "integer");
  }

  function moveChoice(f, index, delta) {
    for (const key of ["options", "vocab", "controlled_values"]) {
      const list = f[key] || [];
      const j = index + delta;
      if (list.length === choicesOf(f).length && j >= 0 && j < list.length) {
        [list[index], list[j]] = [list[j], list[index]];
      }
    }
  }

  function setType(f, type) {
    f.type = type;
    f.base_type = type;
  }

  function setKind(f, kind) {
    const was = kindOf(f);
    if (was === kind) return;
    const hadChoices = was === "one" || was === "several";
    const wantsChoices = kind === "one" || kind === "several";
    if (hadChoices && !wantsChoices) {
      state.stash.set(f, { options: f.options, vocab: f.vocab, controlled_values: f.controlled_values });
      f.options = []; f.vocab = []; f.controlled_values = [];
    }
    if (wantsChoices && !hadChoices) {
      const kept = state.stash.get(f);
      if (kept) Object.assign(f, kept);
      else if (was === "yesno") f.options = f.options || [];
    }
    if (kind === "one") {
      f.editor = "select";
      const values = choicesOf(f).map((c) => c.value);
      setType(f, values.every((v) => typeof v === "number") ? "integer" : "string");
    } else if (kind === "several") {
      f.editor = "multiselect";
      setType(f, "list");
    } else if (kind === "number") {
      f.editor = "number";
      setType(f, "number");
    } else if (kind === "text") {
      f.editor = "text";
      setType(f, "string");
    } else if (kind === "yesno") {
      f.editor = "select";
      setType(f, "integer");
      f.options = [{ value: 0, label: "No" }, { value: 1, label: "Yes" }];
      f.vocab = []; f.controlled_values = [];
    }
  }

  /* ---------------------------------------------------------- help text */
  /* The description holds the help and, for a closed field, one line per
     level: "<code> - <name>: <explanation>".  The editor shows the two parts
     apart and writes them back into the same one string. */
  function parseHelp(f) {
    const codes = choicesOf(f).map((c) => String(c.value)).filter(Boolean)
      .sort((a, b) => b.length - a.length);
    const intro = [];
    const lines = [];
    String(f.description || "").split("\n").forEach((line) => {
      const code = codes.find((c) => line.startsWith(c + " - "));
      if (code !== undefined) lines.push({ code, rest: line.slice(code.length + 3) });
      else intro.push(line);
    });
    return { intro: intro.join("\n").replace(/\n+$/, ""), lines };
  }

  function composeHelp(f, intro, lines) {
    f.description = [intro, ...lines.map((l) => `${l.code} - ${l.rest}`)].filter((t) => t !== "").join("\n");
  }

  function splitRest(rest, label) {
    if (rest === label) return { name: rest, why: "" };
    if (label && rest.startsWith(label + ":")) return { name: label, why: rest.slice(label.length + 1).trim() };
    const i = rest.indexOf(": ");
    return i < 0 ? { name: rest, why: "" } : { name: rest.slice(0, i), why: rest.slice(i + 2) };
  }

  function whyOf(f, choice) {
    const line = parseHelp(f).lines.find((l) => l.code === String(choice.value));
    return line ? splitRest(line.rest, String(choice.label)).why : "";
  }

  function setWhy(f, choice, why) {
    const { intro, lines } = parseHelp(f);
    const code = String(choice.value);
    if (!code) return;
    let line = lines.find((l) => l.code === code);
    if (!line) {
      if (!why) return;
      // the list is either complete or absent: name the other levels too
      choicesOf(f).forEach((c) => {
        const other = String(c.value);
        if (other && !lines.some((l) => l.code === other)) lines.push({ code: other, rest: String(c.label || other) });
      });
      line = lines.find((l) => l.code === code);
    }
    const name = line.rest ? splitRest(line.rest, String(choice.label)).name : String(choice.label || code);
    line.rest = why ? `${name}: ${why}` : name;
    composeHelp(f, intro, lines);
  }

  /* Keep a level's help line in step with its code and name. */
  function renameHelpLine(f, oldCode, newCode, oldLabel, newLabel) {
    const { intro, lines } = parseHelp(f);
    const own = lines.filter((l) => l.code === String(oldCode));
    const line = own.find((l) => splitRest(l.rest, String(oldLabel)).name === String(oldLabel)) || own[0];
    if (!line) return;
    const parts = splitRest(line.rest, String(oldLabel));
    const name = parts.name === String(oldLabel) ? String(newLabel) : parts.name;
    line.code = String(newCode);
    line.rest = parts.why ? `${name}: ${parts.why}` : name;
    composeHelp(f, intro, lines);
  }

  function dropHelpLine(f, code) {
    const { intro, lines } = parseHelp(f);
    composeHelp(f, intro, lines.filter((l) => l.code !== String(code)));
  }

  /* ---------------------------------------------------------- names */
  function slugify(text) {
    const slug = String(text == null ? "" : text).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
    if (!slug) return "";
    return /^[0-9]/.test(slug) ? "f_" + slug : slug;
  }

  function freeName(wanted, f) {
    const taken = new Set(allFields().filter((x) => x !== f).map((x) => x.name));
    if (!wanted || !taken.has(wanted)) return wanted;
    let n = 2;
    while (taken.has(`${wanted}_${n}`)) n += 1;
    return `${wanted}_${n}`;
  }

  function conditions(doc, visit) {
    allFields(doc).forEach((f) => { visit(f, "show_if"); visit(f, "required_if"); });
    (doc.groups || []).forEach((g) => visit(g, "show_if"));
    Object.values(doc.modules || {}).forEach((m) => visit(m, "show_if"));
  }

  const dependentsOf = (name) => allFields().filter((f) =>
    (f.show_if && f.show_if.field === name) || (f.required_if && f.required_if.field === name));

  function replaceInLayout(node, from, to) {
    if (Array.isArray(node)) {
      for (let i = node.length - 1; i >= 0; i -= 1) {
        if (node[i] === from) { if (to === null) node.splice(i, 1); else node[i] = to; }
        else replaceInLayout(node[i], from, to);
      }
    } else if (node && typeof node === "object") {
      Object.values(node).forEach((v) => replaceInLayout(v, from, to));
    }
  }

  /* A new stored name: every reference inside the scheme follows.  A saved
     field is only renamed while no coding holds an answer for it (see
     lockedBy), so no old spelling has to be remembered. */
  function renameField(f, name) {
    const old = f.name;
    if (old) {
      conditions(state.draft, (o, key) => { if (o[key] && o[key].field === old) o[key].field = name; });
      replaceInLayout(state.draft.metrics.layout, old, name);
      // spellings the scheme already accepts for this field stay with it
      const aliases = state.draft.field_aliases;
      if (aliases && aliases[old]) {
        aliases[name] = aliases[old];
        delete aliases[old];
      }
    }
    f.name = name;
  }

  function deleteField(f) {
    const list = listOf(f);
    if (!list) return;
    list.splice(list.indexOf(f), 1);
    if (f.name) replaceInLayout(state.draft.metrics.layout, f.name, null);
    state.origin.delete(f);
    state.selected = null;
  }

  function blankField(scope, group) {
    return {
      name: "", label: "", group, scope, type: "string", base_type: "string", nullable: true,
      editor: "text", options: [], vocab: [], controlled_values: [], legacy_options: [], columns: [],
      role: null, layer: null, advanced: false, required: false, derived: false, moderator: true,
      description: "", instruction: "", show_if: null, required_if: null,
      module: scope === "module" ? group : null, module_options: {}, kind: null, source: {}, coder: {},
    };
  }

  function addField(scope, group) {
    if (scope === "study" && !state.draft.groups.length) {
      state.draft.groups.push({ name: "Study", label: "Study", description: "", show_if: null });
    }
    const target = group
      || (scope === "study" ? state.draft.groups[0].name : scope === "metric" ? metricsGroup() : Object.keys(state.draft.modules)[0]);
    const f = blankField(scope, target);
    if (scope === "study") state.draft.fields.push(f);
    else if (scope === "metric") { state.draft.metrics.fields.push(f); state.draft.metrics.enabled = true; }
    else (state.draft.modules[target].fields || (state.draft.modules[target].fields = [])).push(f);
    state.selected = f;
    state.query = "";
    if (state.seg !== "all") state.seg = scope === "study" ? "study" : scope === "metric" ? "row" : "modules";
    state.open.add(sectionIdOf(f));
    changed();
    render();
    const input = $("#sc-label");
    if (input) input.focus();
  }

  function moveToScope(f, scope, group) {
    const from = listOf(f);
    from.splice(from.indexOf(f), 1);
    f.scope = scope;
    f.module = scope === "module" ? group : null;
    f.group = group;
    if (scope !== "metric") {
      if (from === state.draft.metrics.fields) state.placed.set(f, { layer: f.layer, advanced: f.advanced });
      f.layer = null;
      f.advanced = false;
    } else if (state.placed.has(f)) {
      Object.assign(f, state.placed.get(f));
    }
    if (scope === "study") state.draft.fields.push(f);
    else if (scope === "metric") state.draft.metrics.fields.push(f);
    else (state.draft.modules[group].fields || (state.draft.modules[group].fields = [])).push(f);
    state.open.add(sectionIdOf(f));
  }

  /* ---------------------------------------------------------- sections */
  function sections() {
    const d = state.draft;
    const out = [];
    const known = new Set(d.groups.map((g) => g.name));
    d.groups.forEach((g) => out.push({ id: "group:" + g.name, seg: "study", label: g.label || g.name, group: g, fields: d.fields.filter((f) => f.group === g.name) }));
    const orphans = d.fields.filter((f) => !known.has(f.group));
    if (orphans.length) out.push({ id: "group:?", seg: "study", label: "No section", fields: orphans });
    const rows = d.metrics.fields || [];
    PLACES.concat([["", "Not placed"]]).forEach(([layer, label]) => {
      const fields = rows.filter((f) => (layer ? f.layer === layer : !PLACES.some((p) => p[0] === f.layer)));
      if (fields.length) out.push({ id: "row:" + layer, seg: "row", label: "Result row · " + label, fields, layer });
    });
    Object.entries(d.modules).forEach(([key, m]) => out.push({ id: "module:" + key, seg: "modules", label: m.label || key, module: key, fields: m.fields || [] }));
    return out;
  }

  function sectionIdOf(f) {
    const hit = sections().find((s) => s.fields.includes(f));
    return hit ? hit.id : "";
  }

  /* ================================================================ dirty, checks */
  const schemeDirty = () => !!state.draft && !same(state.draft, state.base);
  const criteriaDirty = () => !!state.criteria && !same(state.criteria, state.criteriaBase);
  const isDirty = () => schemeDirty() || criteriaDirty();

  let checkTimer = null;
  let checkSeq = 0;
  let lineTimer = null;

  function changed() {
    paintBar();
    state.checking = true;
    clearTimeout(checkTimer);
    checkTimer = setTimeout(check, 350);
    clearTimeout(lineTimer);
    lineTimer = setTimeout(paintPromptLine, 500);
    paintPreview();
  }

  async function postJson(path, body, method) {
    let res = null;
    try {
      res = await fetch(path, {
        method: method || "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
    } catch (err) {
      return { ok: false, status: 0, data: { error: String((err && err.message) || err) } };
    }
    let data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    return { ok: res.ok && !(data && data.ok === false), status: res.status, data: data || {} };
  }

  const quoted = (message) => (String(message).match(/'([^']*)'/g) || []).map((s) => s.slice(1, -1));

  /* The validator's wording is for files; the editor says it plainly. */
  function plainProblem(p) {
    const q = quoted(p.message);
    const words = {
      duplicate_field: "Two fields have the same stored name.",
      role_collision: "Another field already gives the analysis this value.",
      invalid_layer: "The placement in the result row is not one of the four.",
      layer_outside_rows: "A placement only applies to result-row fields.",
      unknown_group: "The field sits in a section that does not exist.",
      no_options: "Add at least one choice.",
      duplicate_option: "Two choices have the same code.",
      unknown_condition_target: "The condition points at a field that does not exist.",
      condition_cycle: "The conditions lead back to this field.",
      empty_group: "This section has no fields.",
      no_role: "The analysis does not read this field.",
      empty_metrics: "The result row has no fields.",
      unknown_kind: `The template “${q[1] || ""}” does not exist.`,
    };
    return words[p.code] || p.message;
  }

  /* Problems the server cannot see: it drops a field without a name. */
  function localProblems() {
    const out = [];
    allFields().forEach((f) => {
      const add = (level, code, message) => out.push({ level, code, message, field: f });
      if (!f.name || !String(f.label).trim()) add("error", "no_label", "Write the question coders see.");
      if (kindOf(f) === "one" || kindOf(f) === "several") {
        const choices = choicesOf(f);
        if (choices.some((c) => c.value === "" || c.value === null)) add("error", "no_code", "Every choice needs a code.");
        const seen = new Set(choices.map((c) => String(c.value)));
        if (seen.size !== choices.length && !(f.options || []).length) add("error", "duplicate_option", "Two choices have the same code.");
      }
    });
    return out;
  }

  async function check() {
    const seq = ++checkSeq;
    state.checking = true;
    const [scheme, criteria] = await Promise.all([
      postJson("api/scheme/validate", { scheme: state.draft }),
      state.criteria ? postJson("api/criteria/validate", { criteria: state.criteria }) : null,
    ]);
    if (seq !== checkSeq) return;
    const out = localProblems();
    for (const p of (scheme.data.problems || [])) {
      const m = String(p.where || "").match(/^(field|group|kind) '(.*)'$/);
      const item = { level: p.level, code: p.code, message: plainProblem(p) };
      if (m && m[1] === "field") item.field = fieldByName(m[2]);
      if (m && m[1] === "group") item.group = m[2];
      if (item.code === "no_options" && out.some((x) => x.field === item.field && x.code === "no_options")) continue;
      out.push(item);
    }
    if (!scheme.ok && !scheme.data.problems) out.push({ level: "error", message: "The scheme could not be checked: " + (scheme.data.error || scheme.status) });
    if (criteria) {
      for (const p of (criteria.data.problems || [])) {
        const key = quoted(`${p.where || ""} ${p.message || ""}`)[0] || p.key;
        out.push({ level: p.level, code: p.code, message: p.message, criterion: key || "", criteria: true });
      }
    }
    state.problems = out;
    state.checking = false;
    paintBar();
    paintProblems();
  }

  const problemsOf = (f) => state.problems.filter((p) => p.field === f);
  const worst = (list) => (list.some((p) => p.level === "error") ? "error" : list.length ? "warning" : "");

  /* ================================================================ header */
  function schemeTitle() {
    const d = state.draft;
    if (!d) return "Scheme";
    const label = d.label || d.name || "Scheme";
    const m = label.match(/^(.*?)\s*\((v[\d.]+)\)\s*$/);
    return m ? `${m[1]} ${m[2]}` : `${label} v${d.scheme_version || 3}`;
  }

  function paintBar() {
    const title = $("#sc-title-text");
    if (title) title.textContent = schemeTitle();
    $$("#sc-tabs button").forEach((b) => {
      const on = b.dataset.tab === state.tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    const chip = $("#sc-status");
    if (chip) {
      const errors = state.problems.filter((p) => p.level === "error").length;
      const warnings = state.problems.length - errors;
      const parts = [];
      if (errors) parts.push(plural(errors, "error"));
      if (warnings) parts.push(plural(warnings, "warning"));
      chip.textContent = !state.draft ? "…" : parts.length ? parts.join(" · ") : "✓ No problems";
      chip.className = "sc-status" + (errors ? " bad" : warnings ? " warn" : "");
    }
    const dirty = isDirty();
    const discard = $("#sc-discard");
    if (discard) discard.hidden = !dirty;
    const save = $("#sc-save");
    if (save) save.disabled = !dirty;
  }

  /* ---------------------------------------------------------- menus */
  let menu = null;

  function closeMenu() {
    if (!menu) return;
    menu.node.remove();
    menu.anchor.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", menu.down, true);
    document.removeEventListener("keydown", menu.key, true);
    menu = null;
  }

  /* items: {label, run, disabled, danger, note} | "-" | {node} */
  function openMenu(anchor, items, cls) {
    const reopen = menu && menu.anchor === anchor;
    closeMenu();
    if (reopen) return;
    const node = el("div", "cs-pop sc-menu " + (cls || ""));
    node.setAttribute("role", "menu");
    for (const it of items) {
      if (it === "-") { node.appendChild(el("div", "sc-menu-line")); continue; }
      if (it.node) { node.appendChild(it.node); continue; }
      const b = el("button", "sc-menu-item" + (it.danger ? " danger" : ""));
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.appendChild(el("span", null, it.label));
      if (it.note) b.appendChild(el("span", "sc-menu-note", it.note));
      b.disabled = !!it.disabled;
      b.addEventListener("click", () => { closeMenu(); it.run(); });
      node.appendChild(b);
    }
    $("#view-scheme").appendChild(node);
    const r = anchor.getBoundingClientRect();
    node.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - node.offsetWidth - 8))}px`;
    node.style.top = `${Math.max(8, Math.min(r.bottom + 4, window.innerHeight - node.offsetHeight - 8))}px`;
    anchor.setAttribute("aria-expanded", "true");
    const down = (e) => { if (!node.contains(e.target) && !anchor.contains(e.target)) closeMenu(); };
    const key = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(); anchor.focus(); } };
    document.addEventListener("pointerdown", down, true);
    document.addEventListener("keydown", key, true);
    menu = { node, anchor, down, key };
  }

  function moreButton(label, items) {
    const b = el("button", "sc-more", "⋯");
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.setAttribute("aria-haspopup", "menu");
    b.addEventListener("click", (e) => { e.stopPropagation(); openMenu(b, items()); });
    return b;
  }

  /* ---------------------------------------------------------- dialogs */
  /* The tab's own sheet (a form needs more than the app's yes/no dialog).
     `build(body, ok)` fills it; resolves true on OK. */
  function sheet({ title, build, okLabel, cancelLabel, danger, wide }) {
    return new Promise((resolve) => {
      const dlg = $("#sc-dialog");
      const ok = $("#sc-dialog-ok");
      const cancel = $("#sc-dialog-cancel");
      const body = $("#sc-dialog-body");
      if (dlg.open) dlg.close();
      $("#sc-dialog-title").textContent = title;
      body.textContent = "";
      ok.textContent = okLabel || "OK";
      ok.className = "btn " + (danger ? "danger" : "primary");
      ok.disabled = false;
      ok.hidden = okLabel === null;
      cancel.textContent = cancelLabel || "Cancel";
      dlg.classList.toggle("wide", !!wide);
      let settled = false;
      const done = (value) => {
        if (settled) return;
        settled = true;
        ok.removeEventListener("click", yes);
        cancel.removeEventListener("click", no);
        dlg.removeEventListener("close", closed);
        if (dlg.open) dlg.close();
        resolve(value);
      };
      const yes = () => done(true);
      const no = () => done(false);
      // a "close" queued by the sheet before this one must not answer it
      const closed = () => { if (!dlg.open) done(false); };
      if (build) build(body, ok);
      ok.addEventListener("click", yes);
      cancel.addEventListener("click", no);
      dlg.addEventListener("close", closed);
      dlg.showModal();
    });
  }

  const confirmSheet = (title, lines, okLabel, danger) => sheet({
    title, okLabel, danger,
    build: (body) => lines.filter(Boolean).forEach((t) => body.appendChild(el("p", "sc-dialog-p", t))),
  });

  /* ================================================================ controls */
  function input(value, onInput, attrs) {
    const i = el("input", "input");
    i.type = "text";
    i.value = value == null ? "" : value;
    i.spellcheck = false;
    Object.entries(attrs || {}).forEach(([k, v]) => i.setAttribute(k, v));
    if (onInput) i.addEventListener("input", () => onInput(i.value, i));
    return i;
  }

  function area(value, onInput, rows, attrs) {
    const t = el("textarea", "textarea");
    t.rows = rows || 3;
    t.value = value || "";
    Object.entries(attrs || {}).forEach(([k, v]) => t.setAttribute(k, v));
    t.addEventListener("input", () => onInput(t.value));
    return t;
  }

  /* tall enough to read the text that is there */
  const rowsFor = (text) => Math.min(9, Math.max(2, String(text || "").split("\n").length + Math.floor(String(text || "").length / 90)));

  function select(options, value, onChange, label) {
    const s = el("select", "select");
    if (label) s.setAttribute("aria-label", label);
    let group = null;
    for (const o of options) {
      const opt = el("option", null, o.label);
      opt.value = o.value;
      if (o.group) {
        if (!group || group.label !== o.group) {
          group = el("optgroup");
          group.label = o.group;
          s.appendChild(group);
        }
        group.appendChild(opt);
      } else {
        s.appendChild(opt);
      }
    }
    s.value = value == null ? "" : String(value);
    s.addEventListener("change", () => onChange(s.value));
    return s;
  }

  /* Radio-like buttons; `items` is [[value, label], ...]. */
  function segmented(label, items, value, onPick) {
    const wrap = el("div", "seg sc-seg");
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", label);
    for (const [v, text] of items) {
      const b = el("button", v === value ? "active" : "", text);
      b.type = "button";
      b.setAttribute("aria-pressed", String(v === value));
      b.addEventListener("click", () => onPick(v));
      wrap.appendChild(b);
    }
    return wrap;
  }

  /* One switch with ONE label. */
  function toggle(text, checked, onChange) {
    const lab = el("label", "sc-switch");
    const cb = el("input");
    cb.type = "checkbox";
    cb.checked = !!checked;
    cb.setAttribute("role", "switch");
    cb.addEventListener("change", () => onChange(cb.checked));
    lab.appendChild(cb);
    lab.appendChild(el("span", "sc-switch-track"));
    lab.appendChild(el("span", null, text));
    return lab;
  }

  /* A labelled block of the editor, with room for its problems. */
  function block(title, ...children) {
    const wrap = el("div", "sc-block");
    if (title) wrap.appendChild(el("div", "sc-label", title));
    children.filter(Boolean).forEach((c) => wrap.appendChild(c));
    return wrap;
  }

  const issueSlot = (codes) => {
    const slot = el("div", "sc-issues");
    slot.dataset.codes = codes.join(" ");
    return slot;
  };

  function iconButton(label, glyph, run, cls) {
    const b = el("button", "sc-more " + (cls || ""), glyph);
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.addEventListener("click", run);
    return b;
  }

  async function copyText(text, what) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (err) {
      const ta = el("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      if (!ok) { toast("Could not copy", "err"); return; }
    }
    toast(what + " copied");
  }

  /* ================================================================ field list */
  function renderList(host) {
    host.textContent = "";
    const head = el("div", "sc-list-head");
    const search = input(state.query, (v) => { state.query = v; paintListBody(); },
      { type: "search", placeholder: "Find a field…", "aria-label": "Find a field" });
    search.type = "search";
    search.id = "sc-search";
    head.appendChild(search);
    head.appendChild(segmented("Which fields", [["all", "All"], ["study", "Study"], ["row", "Result row"], ["modules", "Modules"]],
      state.seg, (v) => { state.seg = v; renderList(host); }));
    host.appendChild(head);
    const body = el("div", "sc-list-body");
    body.id = "sc-list-body";
    host.appendChild(body);
    const foot = el("div", "sc-list-foot");
    const add = el("button", "btn", "+ Add field");
    add.type = "button";
    add.addEventListener("click", () => {
      const f = state.selected;
      const scope = state.seg === "study" ? "study" : state.seg === "row" ? "metric" : state.seg === "modules" ? "module" : (f ? scopeOf(f) : "study");
      const group = f && scopeOf(f) === scope ? (scope === "module" ? moduleKeyOf(f) : f.group) : null;
      addField(scope, group);
    });
    const section = el("button", "btn ghost", "+ Section");
    section.type = "button";
    section.title = "Add a section to the study fields";
    section.addEventListener("click", addSection);
    foot.appendChild(add);
    foot.appendChild(section);
    host.appendChild(foot);
    paintListBody();
  }

  function paintListBody() {
    const body = $("#sc-list-body");
    if (!body) return;
    const top = body.scrollTop;
    body.textContent = "";
    const q = state.query.trim().toLowerCase();
    let shown = 0;
    for (const s of sections()) {
      if (state.seg !== "all" && s.seg !== state.seg) continue;
      const fields = q ? s.fields.filter((f) => `${f.label} ${f.name}`.toLowerCase().includes(q)) : s.fields;
      if (q && !fields.length) continue;
      const open = q ? true : state.open.has(s.id);
      const wrap = el("div", "sc-section");
      wrap.dataset.section = s.id;
      const head = el("div", "sc-section-head");
      const btn = el("button", "sc-section-btn");
      btn.type = "button";
      btn.setAttribute("aria-expanded", String(open));
      btn.appendChild(el("span", "sc-chevron", open ? "▾" : "▸"));
      btn.appendChild(el("span", "sc-section-name", s.label));
      btn.appendChild(el("span", "sc-count", String(fields.length)));
      const issues = state.problems.filter((p) => fields.includes(p.field) || (s.group && p.group === s.group.name));
      if (worst(issues)) btn.appendChild(dot(issues));
      btn.addEventListener("click", () => {
        if (state.open.has(s.id)) state.open.delete(s.id); else state.open.add(s.id);
        paintListBody();
      });
      head.appendChild(btn);
      if (s.group) head.appendChild(moreButton(`Section “${s.label}”`, () => sectionMenu(s)));
      else if (s.module) head.appendChild(moreButton(`Module “${s.label}”`, () => [{ label: "Add a field here", run: () => addField("module", s.module) }]));
      wrap.appendChild(head);
      if (open) {
        const ul = el("ul", "sc-fields");
        if (!fields.length) ul.appendChild(el("li", "sc-empty", "No fields yet."));
        fields.forEach((f) => ul.appendChild(listRow(f)));
        wrap.appendChild(ul);
      }
      body.appendChild(wrap);
      shown += 1;
    }
    if (!shown) body.appendChild(el("div", "sc-empty", q ? "No field matches." : "No fields yet."));
    body.scrollTop = top;
  }

  function dot(issues) {
    const level = worst(issues);
    const d = el("span", "sc-dot " + level);
    d.title = issues.map((p) => p.message).join("\n");
    d.setAttribute("aria-label", level === "error" ? "has an error" : "has a warning");
    return d;
  }

  function listRow(f) {
    const li = el("li");
    const b = el("button", "sc-row" + (state.selected === f ? " active" : ""));
    b.type = "button";
    if (state.selected === f) b.setAttribute("aria-current", "true");
    const kind = kindOf(f);
    const k = el("span", "sc-kind", KIND_ICON[kind]);
    k.title = KIND_WORD[kind];
    b.appendChild(k);
    b.appendChild(el("span", "sc-row-label", labelOf(f)));
    if (f.role) {
      const lock = el("span", "sc-lock");
      lock.title = "The analysis reads this field";
      lock.appendChild(icon("i-lock", 11));
      b.appendChild(lock);
    }
    const issues = problemsOf(f);
    if (issues.length) b.appendChild(dot(issues));
    b.addEventListener("click", () => selectField(f));
    li.appendChild(b);
    return li;
  }

  function selectField(f, reveal) {
    state.selected = f;
    if (reveal) {
      state.query = "";
      state.seg = "all";
      state.open.add(sectionIdOf(f));
    }
    if (state.tab !== "fields" || reveal) {
      state.tab = "fields";
      render();
      const row = $(".sc-row.active");
      if (row) row.scrollIntoView({ block: "center" });
      return;
    }
    paintListBody();
    renderEditor();
    renderSide();
  }

  /* ---------------------------------------------------------- sections */
  function sectionMenu(s) {
    const g = s.group;
    const i = state.draft.groups.indexOf(g);
    const move = (delta) => {
      const gs = state.draft.groups;
      [gs[i], gs[i + delta]] = [gs[i + delta], gs[i]];
      changed();
      paintListBody();
    };
    return [
      { label: "Add a field here", run: () => addField("study", g.name) },
      { label: "Rename…", run: () => renameSection(g) },
      { label: "Shown only when…", note: g.show_if ? "set" : "", run: () => sectionCondition(g) },
      { label: "Move up", disabled: i <= 0, run: () => move(-1) },
      { label: "Move down", disabled: i >= state.draft.groups.length - 1, run: () => move(1) },
      "-",
      {
        label: "Delete section", danger: true, disabled: !!s.fields.length, note: s.fields.length ? "move its fields first" : "",
        run: () => { state.draft.groups.splice(i, 1); changed(); paintListBody(); },
      },
    ];
  }

  async function sectionNameSheet(title, current, okLabel) {
    let value = current;
    const ok = await sheet({
      title, okLabel,
      build: (body, okBtn) => {
        const field = input(current, (v) => { value = v; okBtn.disabled = !v.trim(); }, { "aria-label": "Section name" });
        body.appendChild(field);
        okBtn.disabled = !current.trim();
        setTimeout(() => field.focus(), 0);
      },
    });
    return ok ? value.trim() : "";
  }

  async function addSection() {
    const name = await sectionNameSheet("New section", "", "Add section");
    if (!name) return;
    if (state.draft.groups.some((g) => g.name === name)) { toast("That section already exists", "err"); return; }
    state.draft.groups.push({ name, label: name, description: "", show_if: null });
    state.open.add("group:" + name);
    if (state.seg !== "all") state.seg = "study";
    changed();
    render();
  }

  async function renameSection(g) {
    const name = await sectionNameSheet("Rename section", g.label || g.name, "Rename");
    if (!name) return;
    // the stored name stays: only what coders read changes
    g.label = name;
    changed();
    render();
  }

  async function sectionCondition(g) {
    const holder = { show_if: g.show_if ? clone(g.show_if) : null };
    const ok = await sheet({
      title: `“${g.label || g.name}” is shown`, okLabel: "Apply", wide: true,
      build: (body) => body.appendChild(conditionEditor(holder, "show_if", {
        candidates: state.draft.fields.filter((f) => f.group !== g.name),
        always: "Always", onChange: () => {},
      })),
    });
    if (!ok) return;
    g.show_if = holder.show_if;
    changed();
    paintListBody();
  }

  /* ================================================================ conditions */
  const isPending = (obj, key) => !!(state.pendingCond.get(obj) || {})[key];
  const setPending = (obj, key, on) => state.pendingCond.set(obj, Object.assign({}, state.pendingCond.get(obj), { [key]: on }));

  /* "Always | Only when [field] [operator] [value]", writing obj[key]. */
  function conditionEditor(obj, key, opts) {
    const wrap = el("div", "sc-cond");
    const draw = () => {
      wrap.textContent = "";
      const cond = obj[key];
      const only = !!cond || isPending(obj, key);
      wrap.appendChild(segmented("When", [["always", opts.always], ["when", "Only when"]], only ? "when" : "always", (v) => {
        setPending(obj, key, v !== "always");
        if (v === "always") { obj[key] = null; opts.onChange(); }
        draw();
      }));
      if (!only) return;
      const row = el("div", "sc-cond-row");
      const candidates = opts.candidates.slice();
      if (cond && !candidates.some((f) => f.name === cond.field)) {
        const f = fieldByName(cond.field);
        candidates.unshift(f || { name: cond.field, label: `${cond.field} (missing)`, group: "" });
      }
      const sectionWord = (f) => {
        const g = state.draft.groups.find((x) => x.name === f.group);
        if (g) return g.label || g.name;
        if (f.scope === "metric") return "Result row";
        const m = state.draft.modules[f.group];
        return m ? m.label : "Other";
      };
      row.appendChild(select([{ value: "", label: "Choose a field…" }].concat(
        candidates.map((f) => ({ value: f.name, label: labelOf(f), group: sectionWord(f) }))),
      cond ? cond.field : "", (name) => {
        const ref = fieldByName(name);
        obj[key] = name ? { field: name, op: cond ? cond.op : (ref && kindOf(ref) === "several" ? "contains" : "equals"), value: null } : null;
        setPending(obj, key, true);
        opts.onChange();
        draw();
      }, "Field the condition looks at"));
      if (cond) {
        row.appendChild(select(OPS.map(([value, label]) => ({ value, label })), cond.op, (op) => {
          cond.op = op;
          if (VALUELESS.includes(op)) cond.value = null;
          else if (LIST_OPS.includes(op)) cond.value = cond.value == null || cond.value === "" ? [] : [].concat(cond.value);
          else if (Array.isArray(cond.value)) cond.value = cond.value.length ? cond.value[0] : null;
          opts.onChange();
          draw();
        }, "Comparison"));
        row.appendChild(conditionValue(cond, opts.onChange));
      }
      wrap.appendChild(row);
    };
    draw();
    return wrap;
  }

  function conditionValue(cond, onChange) {
    const ref = fieldByName(cond.field);
    const choices = ref ? choicesOf(ref) : [];
    if (VALUELESS.includes(cond.op)) return el("span");
    if (choices.length && LIST_OPS.includes(cond.op)) {
      const box = el("div", "choice-row sc-cond-many");
      const wanted = () => [].concat(cond.value == null ? [] : cond.value).map(String);
      choices.forEach((c) => {
        const b = el("button", "choice-btn", c.label || String(c.value));
        b.type = "button";
        b.setAttribute("aria-pressed", String(wanted().includes(String(c.value))));
        b.addEventListener("click", () => {
          const on = wanted().includes(String(c.value));
          cond.value = [].concat(cond.value == null ? [] : cond.value).filter((v) => String(v) !== String(c.value));
          if (!on) cond.value.push(c.value);
          b.setAttribute("aria-pressed", String(!on));
          onChange();
        });
        box.appendChild(b);
      });
      return box;
    }
    if (choices.length) {
      return select([{ value: "", label: "Choose…" }].concat(choices.map((c) => ({ value: String(c.value), label: c.label || String(c.value) }))),
        cond.value == null ? "" : String(cond.value), (v) => {
          const hit = choices.find((c) => String(c.value) === v);
          cond.value = hit ? hit.value : null;
          onChange();
        }, "Value");
    }
    const many = LIST_OPS.includes(cond.op);
    return input(Array.isArray(cond.value) ? cond.value.join(", ") : cond.value, (v) => {
      const num = (t) => (isNum(t) ? Number(t) : t);
      cond.value = many ? v.split(",").map((s) => s.trim()).filter(Boolean).map(num) : (v === "" ? null : num(v));
      onChange();
    }, { "aria-label": "Value", placeholder: many ? "value, value, …" : "value" });
  }

  /* ================================================================ editor */
  function renderEditor() {
    const host = $("#sc-editor");
    if (!host) return;
    const keep = host.scrollTop;
    const was = host.dataset.field;
    host.textContent = "";
    const f = state.selected;
    if (!f) {
      host.dataset.field = "";
      host.appendChild(el("div", "sc-blank", "Choose a field on the left, or add one."));
      return;
    }
    host.dataset.field = f.name;
    const card = el("div", "sc-card");
    const scope = scopeOf(f);
    const kind = kindOf(f);

    const title = el("h2", "sc-h", labelOf(f));
    card.appendChild(title);
    const where = sections().find((s) => s.fields.includes(f));
    const scopeWord = scope === "study" ? "Study field" : scope === "metric" ? "Result-row field" : "Module field";
    const whereWord = !where ? "" : scope === "metric" ? where.label.replace("Result row · ", "") : where.label;
    card.appendChild(el("div", "sc-sub", [scopeWord, whereWord].filter(Boolean).join(" · ")));
    card.appendChild(issueSlot(["duplicate_field", "unknown_group"]));

    const label = input(f.label, (v) => {
      f.label = v;
      if (!state.origin.has(f) && !state.named.has(f)) {
        renameField(f, freeName(slugify(v), f));
        const code = $("#sc-name");
        if (code) code.textContent = f.name || "(from the question)";
      }
      title.textContent = labelOf(f);
      const row = $(".sc-row.active .sc-row-label");
      if (row) row.textContent = labelOf(f);
      changed();
    }, { id: "sc-label", "aria-label": "Question shown to coders" });
    card.appendChild(block("Question shown to coders", label, issueSlot(["no_label"])));

    const help = parseHelp(f);
    card.appendChild(block("Help (behind ⓘ)", area(help.intro, (v) => {
      composeHelp(f, v, parseHelp(f).lines);
      changed();
    }, rowsFor(help.intro), { "aria-label": "Help text" })));

    /* answer type */
    const used = usageOf(f);
    const typeBlock = block("Answer type", segmented("Answer type", KINDS, kind, async (v) => {
      if (v === "yesno" && choicesOf(f).length && !isYesNo(f)) {
        const ok = await confirmSheet("Replace the choices with Yes and No?",
          ["The current choices are removed from this field.", used && used.n ? `${plural(used.n, unitWord(used))} already hold an answer.` : ""], "Replace");
        if (!ok) return;
      }
      setKind(f, v);
      changed();
      renderEditor();
      renderSide();
      paintListBody();
    }));
    if (!KINDS.some((k) => k[0] === kind)) {
      typeBlock.appendChild(el("div", "sc-note", `This field uses a special control: ${KIND_WORD[kind].toLowerCase()}. Picking a type above replaces it.`));
    }
    if (kind === "number") {
      typeBlock.appendChild(toggle("Whole numbers only", f.type === "integer", (v) => { setType(f, v ? "integer" : "number"); changed(); }));
    }
    if (kind === "text") {
      typeBlock.appendChild(toggle("Several lines", f.editor === "textarea", (v) => { f.editor = v ? "textarea" : "text"; changed(); }));
    }
    if (kind === "several") {
      typeBlock.appendChild(toggle("Show as a tag box (coders type or pick)", f.editor === "chips", (v) => { f.editor = v ? "chips" : "multiselect"; changed(); }));
    }
    const savedKind = state.origin.has(f) ? kindOf(allFields(state.base).find((x) => x.name === state.origin.get(f)) || f) : kind;
    if (savedKind !== kind && used && used.n) {
      typeBlock.appendChild(el("div", "sc-issue warning", `${plural(used.n, unitWord(used))} already hold an answer of the old type. They are not converted.`));
    }
    card.appendChild(typeBlock);

    if (kind === "one" || kind === "several") card.appendChild(choicesBlock(f));
    if (kind === "table") card.appendChild(columnsBlock(f));

    /* shown */
    const candidates = allFields().filter((x) => x !== f && x.name
      && (scope === "metric" ? scopeOf(x) === "metric" : scopeOf(x) !== "metric"));
    const condChanged = () => { changed(); };
    card.appendChild(block("Shown", conditionEditor(f, "show_if", { candidates, always: "Always", onChange: condChanged }),
      issueSlot(["unknown_condition_target", "condition_cycle"])));

    const required = block("Required", toggle("Coders must answer", f.required, (v) => {
      f.required = v;
      changed();
      renderEditor();
    }));
    if (!f.required && (f.required_if || isPending(f, "required_if"))) {
      required.appendChild(el("div", "sc-note", "…but required in these cases:"));
      required.appendChild(conditionEditor(f, "required_if", {
        candidates, always: "Never",
        onChange: () => { changed(); if (!f.required_if && !isPending(f, "required_if")) renderEditor(); },
      }));
    } else if (!f.required) {
      const some = el("button", "btn ghost", "Required only in some cases…");
      some.type = "button";
      some.addEventListener("click", () => { setPending(f, "required_if", true); renderEditor(); });
      required.appendChild(some);
    }
    card.appendChild(required);

    if (scope === "metric") {
      card.appendChild(block("Place in the result row",
        segmented("Place in the result row", PLACES, f.layer, (v) => {
          f.layer = f.layer === v ? null : v;
          state.open.add(sectionIdOf(f));
          changed();
          renderEditor();
          paintListBody();
        }),
        toggle("Behind More", f.advanced, (v) => { f.advanced = v; changed(); }),
        issueSlot(["invalid_layer", "layer_outside_rows"])));
    }

    card.appendChild(technical(f, scope, candidates));
    host.appendChild(card);
    host.scrollTop = was === f.name ? keep : 0;
    paintIssues();
  }

  function choicesBlock(f) {
    const choices = choicesOf(f);
    const used = usageOf(f);
    const vocabOnly = f.editor !== "select" && (f.vocab || []).length && !(f.options || []).length;
    const words = choices.some((c) => !isNum(c.value) && c.value !== "");
    const table = el("table", "sc-choices" + (words ? " words" : ""));
    const head = el("tr");
    ["Code", "Label", "Explanation", "Records", ""].forEach((t, i) => head.appendChild(el("th", i === 3 ? "num" : "", t)));
    table.appendChild(el("thead")).appendChild(head);
    const body = table.appendChild(el("tbody"));
    choices.forEach((c, i) => {
      const tr = el("tr");
      const cell = (node, cls) => { const td = el("td", cls); td.appendChild(node); tr.appendChild(td); };
      /* a code is committed when the box is left, not key by key */
      const codeBox = input(c.value, null, { "aria-label": `Code of choice ${i + 1}` });
      codeBox.addEventListener("change", () => {
        const next = codeValue(f, codeBox.value.trim());
        const old = c.value;
        if (next === "" && old !== "") { codeBox.value = old; return; }
        if (next === old) return;
        const label = c.label;
        const follows = String(label) === String(old);
        const newLabel = follows ? String(next) : label;
        renameHelpLine(f, old, next, label, newLabel);
        editChoice(f, i, next);
        if (c.option && follows) c.option.label = String(next);
        c.value = next;
        c.label = newLabel;
        changed();
      });
      cell(codeBox, "code");
      if (vocabOnly) {
        cell(el("span", "sc-faint", "same as code"));
      } else {
        cell(input(c.label, (v) => {
          renameHelpLine(f, c.value, c.value, c.label, v);
          if (!c.option) { c.option = { value: c.value, label: v }; f.options.push(c.option); }
          c.option.label = v;
          c.label = v;
          changed();
        }, { "aria-label": `Label of choice ${i + 1}` }));
      }
      cell(input(whyOf(f, c), (v) => { setWhy(f, c, v); changed(); }, { "aria-label": `Explanation of choice ${i + 1}`, placeholder: "Optional" }), "why");
      const count = used ? (used.values[String(c.value)] || 0) : null;
      const rec = el("span", count ? "" : "sc-faint", count === null ? "…" : count.toLocaleString("en"));
      rec.title = count === null ? "" : `${plural(count, unitWord(used))} in the corpus use this code`;
      cell(rec, "num");
      const actions = el("span", "sc-actions");
      actions.appendChild(iconButton("Move up", "↑", () => { moveChoice(f, i, -1); changed(); renderEditor(); }));
      actions.appendChild(iconButton("Move down", "↓", () => { moveChoice(f, i, 1); changed(); renderEditor(); }));
      actions.appendChild(iconButton("Remove choice", "×", async () => {
        if (count) {
          const ok = await confirmSheet("Remove this choice?",
            [`${plural(count, unitWord(used))} in the corpus use “${c.label || c.value}” (code ${c.value}).`,
              "Their stored code stays; the form shows it as “not in list”."], "Remove choice", true);
          if (!ok) return;
        }
        if (choices.filter((x) => String(x.value) === String(c.value)).length === 1) dropHelpLine(f, c.value);
        editChoice(f, i, null);
        changed();
        renderEditor();
        renderSide();
      }));
      cell(actions, "act");
      body.appendChild(tr);
    });
    const wrap = block("Choices");
    const scroll = el("div", "sc-table-wrap");
    scroll.appendChild(table);
    if (choices.length) wrap.appendChild(scroll);
    const add = el("button", "btn", "+ Add choice");
    add.type = "button";
    add.addEventListener("click", () => {
      addChoice(f);
      changed();
      renderEditor();
      renderSide();
      const rows = $$(".sc-choices tbody tr");
      const last = rows[rows.length - 1];
      if (last) {
        const inputs = $$("input", last);
        const empty = inputs.find((i) => !i.value) || inputs[0];
        empty.focus();
      }
    });
    wrap.appendChild(add);
    if (f.editor === "chips") wrap.appendChild(el("div", "sc-note", "Suggestions: coders can also type their own answer."));
    if ((f.legacy_options || []).length) {
      wrap.appendChild(el("div", "sc-note", "Old codes still accepted but no longer offered: " + f.legacy_options.map((o) => o.value).join(", ")));
    }
    wrap.appendChild(issueSlot(["no_options", "duplicate_option", "no_code"]));
    return wrap;
  }

  function columnsBlock(f) {
    const list = el("div", "sc-stack");
    f.columns.forEach((c, i) => {
      const row = el("div", "sc-line");
      row.appendChild(input(c.name, (v) => { c.name = v; changed(); }, { "aria-label": "Column name" }));
      row.appendChild(select([["string", "Text"], ["number", "Number"], ["integer", "Whole number"], ["list", "List"], ["boolean", "Yes/No"]]
        .map(([value, label]) => ({ value, label })), c.type, (v) => { c.type = v; changed(); }, "Column type"));
      row.appendChild(iconButton("Remove column", "×", () => { f.columns.splice(i, 1); changed(); renderEditor(); renderSide(); }));
      list.appendChild(row);
    });
    const add = el("button", "btn", "+ Add column");
    add.type = "button";
    add.addEventListener("click", () => { f.columns.push({ name: "", type: "string" }); changed(); renderEditor(); });
    return block("Table columns", list, add);
  }

  /* ---------------------------------------------------------- technical */
  function technical(f, scope) {
    const det = el("details", "sc-tech");
    det.open = state.tech;
    det.appendChild(el("summary", null, "Technical"));
    det.addEventListener("toggle", () => { state.tech = det.open; });

    const name = el("div", "sc-line");
    const code = el("code", "sc-code", f.name || "(from the question)");
    code.id = "sc-name";
    name.appendChild(code);
    const locked = lockedBy(f);
    const why = locked && `The stored name cannot change ${locked} To change what coders see, edit “Question shown to coders”.`;
    if (!why) {
      const rename = el("button", "btn", "Rename…");
      rename.type = "button";
      rename.disabled = !f.name;
      rename.addEventListener("click", () => renameSheet(f));
      name.appendChild(rename);
    }
    const savedName = state.origin.get(f);
    if (savedName && savedName !== f.name) {
      const undo = el("button", "btn ghost", "Undo rename");
      undo.type = "button";
      undo.addEventListener("click", () => {
        renameField(f, savedName);
        changed();
        renderEditor();
        renderSide();
        paintListBody();
      });
      name.appendChild(undo);
    }
    det.appendChild(block("Stored name", name, why ? el("div", "sc-note", why) : null));

    const roles = scope === "metric" ? state.roles.metric : state.roles.study;
    const options = [{ value: "", label: "Nothing - the analysis ignores it" }]
      .concat(roles.map((r) => ({ value: r, label: r.replace(/_/g, " ") })));
    if (f.role && !roles.includes(f.role)) options.push({ value: f.role, label: f.role.replace(/_/g, " ") });
    const role = block("Analysis reads this as", select(options, f.role || "", (v) => {
      f.role = v || null;
      changed();
      renderEditor();
      paintListBody();
    }, "Analysis reads this as"), issueSlot(["role_collision", "no_role"]));
    const saved = state.origin.has(f) && allFields(state.base).find((x) => x.name === state.origin.get(f));
    if (saved && saved.role && saved.role !== f.role) {
      role.appendChild(el("div", "sc-issue warning", `The analysis will no longer find “${saved.role.replace(/_/g, " ")}” here.`));
    }
    det.appendChild(role);

    det.appendChild(block(null, toggle("Use as moderator", f.moderator, (v) => { f.moderator = v; changed(); })));

    const modules = Object.entries(state.draft.modules);
    const kinds = [["study", "Study field"], ["metric", "Result-row field"]].concat(modules.length ? [["module", "Module field"]] : []);
    const place = el("div", "sc-line");
    const kindSelect = select(kinds.map(([value, label]) => ({ value, label })), scope, async (v) => {
      if (state.origin.has(f) && levelOf(v) !== levelOf(scope) && levelOf(v) !== savedLevel(f)) {
        // someone may have coded the field since the tab was opened
        await fetchUsage();
        if (lockedBy(f)) {
          renderEditor();
          renderSide();
          return;
        }
      }
      const group = v === "study" ? (state.draft.groups[0] || {}).name || "Study" : v === "metric" ? metricsGroup() : modules[0][0];
      moveToScope(f, v, group);
      changed();
      render();
    }, "Kind of field");
    if (locked) {
      Array.from(kindSelect.options).forEach((o) => { o.disabled = levelOf(o.value) !== savedLevel(f); });
    }
    place.appendChild(kindSelect);
    if (scope !== "metric") {
      const groups = scope === "study"
        ? state.draft.groups.map((g) => ({ value: g.name, label: g.label || g.name }))
        : modules.map(([k, m]) => ({ value: k, label: m.label || k }));
      place.appendChild(select(groups, scope === "study" ? f.group : moduleKeyOf(f), (v) => {
        if (scope === "study") { f.group = v; state.open.add("group:" + v); } else moveToScope(f, "module", v);
        changed();
        render();
      }, "Section"));
    }
    const stays = locked && el("div", "sc-note", savedLevel(f) === "row"
      ? `It stays a result-row field ${locked}`
      : `It cannot become a result-row field ${locked}`);
    det.appendChild(block("Where it belongs", place, stays));

    const order = el("div", "sc-line");
    const move = (delta) => {
      const s = sections().find((x) => x.fields.includes(f));
      const i = s.fields.indexOf(f);
      const other = s.fields[i + delta];
      if (!other) return;
      const list = listOf(f);
      const a = list.indexOf(f);
      const b = list.indexOf(other);
      [list[a], list[b]] = [list[b], list[a]];
      changed();
      paintListBody();
    };
    for (const [text, delta] of [["Move up", -1], ["Move down", 1]]) {
      const b = el("button", "btn", text);
      b.type = "button";
      b.addEventListener("click", () => move(delta));
      order.appendChild(b);
    }
    det.appendChild(block("Order in its section", order));

    if (state.draft.kinds.length) {
      det.appendChild(block("Template", select([{ value: "", label: "None" }].concat(
        state.draft.kinds.map((k) => ({ value: k.id, label: k.label || k.id }))), f.kind || "", (v) => {
        f.kind = v || null;
        const k = state.draft.kinds.find((x) => x.id === f.kind);
        if (k) {
          setType(f, k.base_type);
          f.editor = k.editor;
          if (k.options && k.options.length) f.options = clone(k.options);
          if (!f.role && k.role) f.role = k.role;
        }
        changed();
        renderEditor();
        renderSide();
      }, "Template"), issueSlot(["unknown_kind"])));
    }

    const del = el("button", "btn danger", "Delete field…");
    del.type = "button";
    del.addEventListener("click", () => deleteSheet(f));
    det.appendChild(block(null, del));
    if (state.problems.some((p) => p.field === f && ["role_collision", "unknown_kind"].includes(p.code))) det.open = true;
    return det;
  }

  /* How many codings hold an answer, as a sentence. */
  function affectedText(f) {
    if (!state.origin.has(f)) return "The field is new, so no coding holds an answer yet.";
    const u = usageOf(f);
    if (!u) return "The number of affected records is still being counted.";
    if (!u.n && !u.coder_n) return "No coding holds an answer for it.";
    return `${plural(u.n, unitWord(u))} in the corpus and ${plural(u.coder_n, unitWord(u))} in coder files `
      + `(${plural(u.coder_files, "file")}) hold an answer.`;
  }

  /* Codings are not rewritten, so a field that holds answers keeps its stored
     name and its level (experiment record or result row).  Returns "" when
     both may change, else the end of the sentence saying why not. */
  function lockedBy(f) {
    if (!state.origin.has(f)) return "";
    const u = usageOf(f);
    if (!u) return state.usage ? "until its answers can be counted." : "until its answers are counted.";
    if (!u.locked) return "";
    const unread = state.usage.totals.unread;
    if (!u.n && !u.coder_n) {
      return `until every coding file can be counted: ${plural(unread, "file")} cannot be read or `
        + `${unread === 1 ? "is" : "are"} not on this computer.`;
    }
    return `while answers use it: ${plural(u.n, unitWord(u))} in the corpus, `
      + `${plural(u.coder_n, unitWord(u))} in coder files.`;
  }

  /* study and module fields are stored on the experiment, the others per row */
  const levelOf = (scope) => (scope === "metric" ? "row" : "record");
  const savedLevel = (f) => {
    const name = state.origin.get(f);
    return levelOf((state.base.metrics.fields || []).some((x) => x.name === name) ? "metric" : "study");
  };

  async function renameSheet(f) {
    if (state.origin.has(f)) {
      // someone may have coded the field since the tab was opened
      await fetchUsage();
      if (lockedBy(f)) {
        renderEditor();
        renderSide();
        return;
      }
    }
    let value = f.name;
    const ok = await sheet({
      title: "Rename the stored name", okLabel: "Rename",
      build: (body, okBtn) => {
        body.appendChild(el("p", "sc-dialog-p", affectedText(f)));
        if (f.role) body.appendChild(el("p", "sc-dialog-p", "The analysis reads this field, and some scripts look for the stored name."));
        const note = el("div", "sc-issue error");
        const field = input(f.name, (v) => {
          value = v.trim();
          const bad = !/^[A-Za-z_][A-Za-z0-9_]*$/.test(value) ? "Use letters, digits and _ only, starting with a letter."
            : allFields().some((x) => x !== f && x.name === value) ? "Another field already has this name." : "";
          note.textContent = bad;
          okBtn.disabled = !!bad || value === f.name;
        }, { "aria-label": "New stored name" });
        body.appendChild(field);
        body.appendChild(note);
        okBtn.disabled = true;
        setTimeout(() => field.focus(), 0);
      },
    });
    if (!ok) return;
    renameField(f, value);
    if (!state.origin.has(f)) state.named.add(f);
    changed();
    renderEditor();
    renderSide();
    paintListBody();
  }

  async function deleteSheet(f) {
    const dependents = dependentsOf(f.name);
    const ok = await confirmSheet(`Delete “${labelOf(f)}”?`, [
      affectedText(f),
      "Their stored values stay in the files; the form no longer shows them.",
      f.role ? "The analysis reads this field and will not find it any more." : "",
      dependents.length ? `${plural(dependents.length, "field")} depend${dependents.length === 1 ? "s" : ""} on it: ${dependents.map(labelOf).join(", ")}.` : "",
    ], "Delete field", true);
    if (!ok) return;
    deleteField(f);
    changed();
    render();
  }

  /* ---------------------------------------------------------- inline issues */
  function paintIssues() {
    const host = $("#sc-editor");
    const f = state.selected;
    if (!host || !f) return;
    const issues = problemsOf(f);
    $$(".sc-issues", host).forEach((slot) => {
      const codes = slot.dataset.codes.split(" ");
      slot.textContent = "";
      issues.filter((p) => codes.includes(p.code)).forEach((p) => slot.appendChild(el("div", "sc-issue " + p.level, p.message)));
    });
  }

  /* ================================================================ right pane */
  const usageOf = (f) => {
    const name = state.origin.get(f);
    return name && state.usage ? state.usage.fields[name] || null : (state.usage && !name ? { n: 0, coder_n: 0, coder_files: 0, values: {}, distinct: 0, unit: "experiments" } : null);
  };
  const unitWord = (u) => (u && u.unit === "results" ? "result row" : "experiment");

  function renderSide() {
    const host = $("#sc-side");
    if (!host) return;
    host.textContent = "";
    const f = state.selected;
    if (!f) return;
    const preview = el("section", "sc-side-block");
    preview.appendChild(el("h3", null, "As coders see it"));
    const box = el("div", "sc-preview");
    box.id = "sc-preview";
    preview.appendChild(box);
    host.appendChild(preview);

    const corpus = el("section", "sc-side-block");
    corpus.appendChild(el("h3", null, "In the corpus"));
    corpus.appendChild(corpusView(f));
    host.appendChild(corpus);

    const ai = el("section", "sc-side-block");
    ai.appendChild(el("h3", null, "In the AI prompt"));
    const line = el("div", "sc-prompt-line");
    line.id = "sc-prompt-line";
    ai.appendChild(line);
    const extra = el("details", "sc-ai-extra");
    extra.open = !!state.aiOpen;
    extra.addEventListener("toggle", () => { state.aiOpen = extra.open; });
    extra.appendChild(el("summary", null, "Extra instruction for AI coders"));
    extra.appendChild(area(f.instruction, (v) => { f.instruction = v; changed(); }, 4,
      { "aria-label": "Extra instruction for AI coders" }));
    extra.appendChild(el("div", "sc-note", "Added after the help text in the prompt. Coders do not see it."));
    ai.appendChild(extra);
    host.appendChild(ai);
    paintPreview();
    paintPromptLine();
  }

  /* ---------------------------------------------------------- preview */
  /* The same markup the coding form builds (styles.css: .field, .choice-btn,
     .help-btn, .combo-btn), with the same rules for when a list is buttons. */
  const SEG_MAX = 6;
  const SEG_LABEL_MAX = 32;
  const SEG_TOTAL_MAX = 100;
  const dropRemark = (text) => text.replace(/\s*\(.*\)\s*$/, "") || text;

  function plainLabel(value, full) {
    let text = String(full);
    if (text === String(value) && /^[a-z0-9]+(_[a-z0-9]+)+$/.test(text)) text = text.replace(/_/g, " ");
    text = text.replace(/\s*\((?:specify|say)\b[^()]*\)\s*$/i, "");
    return /^[a-z]{2}/.test(text) ? text[0].toUpperCase() + text.slice(1) : text;
  }

  function shortLabels(labels) {
    if (!labels.length || labels.length > SEG_MAX) return null;
    const fits = (l) => l.every((t) => t.length <= SEG_LABEL_MAX) && l.reduce((n, t) => n + t.length, 0) <= SEG_TOTAL_MAX;
    if (fits(labels)) return labels;
    const cut = labels.map(dropRemark);
    return new Set(cut).size === cut.length && fits(cut) ? cut : null;
  }

  function pairLabels(full) {
    const [off, on] = full.map(dropRemark);
    const low = off.toLowerCase();
    if (low === "not" || low === "no" || (/^(not|no) /.test(low) && on.length > 28)) return ["No", "Yes"];
    return off === on ? full : [off, on];
  }

  let helpPop = null;
  function closeHelp() {
    if (helpPop) { helpPop.remove(); helpPop = null; }
  }

  function helpButton(f) {
    const b = el("button", "help-btn");
    b.type = "button";
    b.setAttribute("aria-label", `About ${labelOf(f)}`);
    const show = () => {
      closeHelp();
      const codes = new Set(choicesOf(f).map((c) => String(c.value)));
      const text = String(f.description).split("\n").map((line) => {
        const m = line.match(/^(\S+) - /);
        return m && codes.has(m[1]) ? line.slice(m[0].length) : line;
      }).join("\n");
      helpPop = el("div", "cs-pop help-pop", text);
      $("#view-scheme").appendChild(helpPop);
      const r = b.getBoundingClientRect();
      helpPop.style.width = "300px";
      helpPop.style.maxHeight = "360px";
      helpPop.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - 308))}px`;
      helpPop.style.top = `${Math.max(8, Math.min(r.bottom + 6, window.innerHeight - helpPop.offsetHeight - 8))}px`;
    };
    b.addEventListener("mouseenter", show);
    b.addEventListener("focus", show);
    b.addEventListener("click", show);
    b.addEventListener("mouseleave", closeHelp);
    b.addEventListener("blur", closeHelp);
    return b;
  }

  function buttonRow(labels, titles, multi) {
    const row = el("div", "choice-row cs-choice");
    const buttons = labels.map((t, i) => {
      const b = el("button", "choice-btn");
      b.type = "button";
      b.title = titles[i];
      b.appendChild(el("span", null, t));
      b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", () => {
        const on = b.getAttribute("aria-pressed") !== "true";
        if (!multi) buttons.forEach((x) => x.setAttribute("aria-pressed", "false"));
        b.setAttribute("aria-pressed", String(on));
      });
      row.appendChild(b);
      return b;
    });
    return row;
  }

  function combo(labels, multi) {
    const wrap = el("div", "combo");
    const sel = select([{ value: "", label: multi ? "+ Add…" : "Not set" }].concat(labels.map((l, i) => ({ value: String(i), label: l }))), "", () => {}, "Preview");
    wrap.appendChild(sel);
    wrap.appendChild(el("div", "sc-faint", `Searchable list of ${labels.length}`));
    return wrap;
  }

  function previewControl(f) {
    const choices = choicesOf(f);
    const labels = choices.map((c) => plainLabel(c.value, c.label || c.value));
    const titles = choices.map((c) => `${c.label || c.value} (saved as ${c.value})`);
    const editor = f.editor;
    if (editor === "select") {
      const short = choices.length === 2 ? pairLabels(labels) : shortLabels(labels);
      return short ? buttonRow(short, titles, false) : combo(labels, false);
    }
    if (editor === "multiselect" || editor === "chips") {
      if (!choices.length) return input("", null, { placeholder: "Type, then Enter", "aria-label": "Preview" });
      const short = shortLabels(labels);
      if (!short) return combo(labels, true);
      const row = buttonRow(short, titles, true);
      const other = el("button", "choice-btn choice-add", "+ other");
      other.type = "button";
      row.appendChild(other);
      return row;
    }
    if (editor === "number") {
      const i = input("", null, { type: "number", placeholder: "—", "aria-label": "Preview" });
      i.type = "number";
      i.classList.add("num", "mono-val");
      return i;
    }
    if (editor === "textarea") return area("", () => {}, 2, { placeholder: "—", "aria-label": "Preview" });
    if (editor === "objectlist") {
      const box = el("div", "sc-preview-table");
      box.appendChild(el("div", "sc-faint", f.columns.map((c) => c.name).join(" · ") || "no columns"));
      const b = el("button", "btn", "+ Add row");
      b.type = "button";
      box.appendChild(b);
      return box;
    }
    if (editor === "kv" || editor === "json") return area("", () => {}, 2, { placeholder: editor === "kv" ? "name: value" : "{ }", "aria-label": "Preview" });
    return input("", null, { placeholder: "—", "aria-label": "Preview" });
  }

  function paintPreview() {
    const box = $("#sc-preview");
    const f = state.selected;
    if (!box || !f) return;
    closeHelp();
    box.textContent = "";
    const coder = f.coder || {};
    if (coder.form === "hide") {
      box.appendChild(el("div", "sc-faint", "Coders do not see this field. It is filled in automatically."));
      return;
    }
    const row = el("div", "field");
    const lab = el("div", "field-label");
    lab.appendChild(el("span", "field-label-text", labelOf(f)));
    if (f.required) { const r = el("span", "req", "*"); r.title = "required"; lab.appendChild(r); }
    if (f.description) lab.appendChild(helpButton(f));
    row.appendChild(lab);
    const control = el("div", "control");
    control.appendChild(previewControl(f));
    row.appendChild(control);
    box.appendChild(row);
    if (f.show_if) box.appendChild(el("div", "sc-faint", "Appears only when " + conditionText(f.show_if) + "."));
    if (f.layer && scopeOf(f) === "metric") {
      const place = (PLACES.find((p) => p[0] === f.layer) || [])[1];
      if (place) box.appendChild(el("div", "sc-faint", `In a result row under ${place}${f.advanced ? ", behind More" : ""}.`));
    }
  }

  function conditionText(cond) {
    if (!cond || !cond.field) return "";
    const ref = fieldByName(cond.field);
    const name = (v) => {
      const hit = ref && choicesOf(ref).find((c) => String(c.value) === String(v));
      return hit ? plainLabel(hit.value, hit.label || hit.value) : String(v);
    };
    const op = OP_WORD[cond.op] || cond.op;
    const value = VALUELESS.includes(cond.op) ? "" : [].concat(cond.value == null ? "…" : cond.value).map(name).join(", ");
    return `“${ref ? labelOf(ref) : cond.field}” ${op} ${value}`.trim();
  }

  /* ---------------------------------------------------------- corpus */
  function bar(label, count, total, off) {
    const row = el("div", "sc-meter" + (off ? " off" : ""));
    const top = el("div", "sc-meter-top");
    top.appendChild(el("span", "sc-meter-label", label));
    top.appendChild(el("span", "sc-meter-num", `${count.toLocaleString("en")} · ${pct(count, total)} %`));
    row.appendChild(top);
    const track = el("div", "sc-meter-track");
    const fill = el("div", "sc-meter-fill");
    fill.style.width = `${pct(count, total)}%`;
    track.appendChild(fill);
    row.appendChild(track);
    return row;
  }

  function corpusView(f) {
    const box = el("div", "sc-corpus");
    if (!state.usage) { box.appendChild(el("div", "sc-faint", "Counting…")); return box; }
    if (!state.origin.has(f)) { box.appendChild(el("div", "sc-faint", "A new field: nothing is coded yet.")); return box; }
    const u = usageOf(f);
    if (!u) { box.appendChild(el("div", "sc-faint", "No count for this field.")); return box; }
    const total = state.usage.totals[u.unit];
    box.appendChild(el("div", "sc-note", `Answered in ${u.n.toLocaleString("en")} of ${plural(total, unitWord(u))}.`));
    const choices = choicesOf(f);
    if (choices.length) {
      const listed = new Set(choices.map((c) => String(c.value)));
      choices.forEach((c) => box.appendChild(bar(plainLabel(c.value, c.label || c.value), u.values[String(c.value)] || 0, u.n)));
      Object.entries(u.values).filter(([v]) => !listed.has(v)).slice(0, 8)
        .forEach(([v, n]) => box.appendChild(bar(`${v} (not in list)`, n, u.n, true)));
    } else if (u.range && kindOf(f) === "number") {
      box.appendChild(el("div", "sc-note", `Smallest ${u.range[0]} · middle ${u.range[1]} · largest ${u.range[2]}`));
    } else if (u.n > 1 && u.distinct === u.n) {
      box.appendChild(el("div", "sc-note", "Every answer is different."));
    } else if (u.n && u.distinct) {
      box.appendChild(el("div", "sc-note", `${plural(u.distinct, "different answer")}. Most frequent:`));
      Object.entries(u.values).slice(0, 5).forEach(([v, n]) => box.appendChild(bar(v.length > 60 ? v.slice(0, 57) + "…" : v, n, u.n)));
    }
    return box;
  }

  let lineSeq = 0;
  async function paintPromptLine() {
    const host = $("#sc-prompt-line");
    const f = state.selected;
    if (!host || !f) return;
    const seq = ++lineSeq;
    const r = await postJson("api/scheme/prompt-line", { scheme: state.draft, name: f.name });
    if (seq !== lineSeq || !host.isConnected) return;
    host.textContent = r.ok ? (r.data.line || "Not in the prompt until the field has a name.") : "The prompt line could not be built.";
  }

  /* ================================================================ screening criteria */
  const STAGES = [["abstract", "Abstract screening"], ["fulltext", "Full-text exclusion"]];
  const CRIT_KINDS = [["verdict", "Verdict"], ["classify", "Category"], ["number", "Number"]];

  const critList = (stage) => (state.criteria && state.criteria[stage]) || [];
  const reorder = (stage) => critList(stage).forEach((c, i) => { c.order = i; });
  const splitList = (text) => String(text || "").split(",").map((s) => s.trim()).filter(Boolean);

  /* A rule's expression, compiled the way criteria_lib compiles it. */
  function ruleError(pattern) {
    let body = String(pattern || "");
    let flags = "i";
    if (body.startsWith("(?-i)")) { body = body.slice(5); flags = ""; }
    if (!body.trim()) return "empty";
    try { new RegExp(body, flags); return ""; } catch (err) { return String(err.message || err); }
  }

  function addCriterion(stage) {
    const list = critList(stage);
    const taken = new Set(list.map((c) => c.key));
    let n = 1;
    while (taken.has("C" + n)) n += 1;
    const c = {
      key: "C" + n, label: "", kind: "verdict", options: ["Yes", "No", "Unsure"], pass_values: ["Yes"],
      exclude_reason: "", gating: true, help: "", prompt_text: "", keywords: [], order: list.length, auto_approve: {},
    };
    list.push(c);
    state.crit = { stage, item: c };
    changed();
    renderBody();
    const first = $("#sc-crit-label");
    if (first) first.focus();
  }

  function criterionMenu(stage, c) {
    const list = critList(stage);
    const i = list.indexOf(c);
    const move = (d) => { [list[i], list[i + d]] = [list[i + d], list[i]]; reorder(stage); changed(); renderBody(); };
    return [
      { label: "Move up", disabled: i <= 0, run: () => move(-1) },
      { label: "Move down", disabled: i >= list.length - 1, run: () => move(1) },
      "-",
      {
        label: "Delete…", danger: true,
        run: async () => {
          const ok = await confirmSheet(`Delete criterion ${c.key}?`,
            ["Its auto-approval rules go with it. Verdicts already given for it are left without a criterion."], "Delete criterion", true);
          if (!ok) return;
          list.splice(list.indexOf(c), 1);
          reorder(stage);
          if (state.crit && state.crit.item === c) state.crit = null;
          changed();
          renderBody();
        },
      },
    ];
  }

  function renderScreening(host) {
    const grid = el("div", "sc-grid two");
    const list = el("aside", "sc-list");
    const body = el("div", "sc-list-body");
    if (state.criteriaError) body.appendChild(el("div", "sc-empty", "The criteria could not be loaded: " + state.criteriaError));
    if (!state.crit || !critList(state.crit.stage).includes(state.crit.item)) {
      const stage = STAGES.find(([s]) => critList(s).length);
      state.crit = stage ? { stage: stage[0], item: critList(stage[0])[0] } : null;
    }
    for (const [stage, label] of STAGES) {
      const wrap = el("div", "sc-section");
      const head = el("div", "sc-section-head sc-stage");
      head.appendChild(el("span", "sc-section-name", label));
      head.appendChild(el("span", "sc-count", String(critList(stage).length)));
      wrap.appendChild(head);
      const ul = el("ul", "sc-fields");
      for (const c of critList(stage)) {
        const li = el("li", "sc-crit-li");
        const b = el("button", "sc-row" + (state.crit && state.crit.item === c ? " active" : ""));
        b.type = "button";
        b.title = c.label;
        b.appendChild(el("span", "sc-row-label", c.label || "(no label)"));
        b.appendChild(el("span", "sc-key", c.key || "?"));
        const issues = state.problems.filter((p) => p.criteria && p.criterion === c.key);
        if (issues.length || Object.values(c.auto_approve || {}).some((p) => ruleError(p) && ruleError(p) !== "empty")) {
          b.appendChild(dot(issues.length ? issues : [{ level: "warning", message: "A rule does not work" }]));
        }
        b.addEventListener("click", () => { state.crit = { stage, item: c }; renderBody(); });
        li.appendChild(b);
        li.appendChild(moreButton(`Criterion ${c.key}`, () => criterionMenu(stage, c)));
        ul.appendChild(li);
      }
      wrap.appendChild(ul);
      const add = el("button", "btn ghost sc-add", "+ Add criterion");
      add.type = "button";
      add.addEventListener("click", () => addCriterion(stage));
      wrap.appendChild(add);
      body.appendChild(wrap);
    }
    list.appendChild(body);
    grid.appendChild(list);
    const main = el("div", "sc-editor");
    if (state.crit) main.appendChild(criterionEditor(state.crit.item, state.crit.stage));
    else main.appendChild(el("div", "sc-blank", "No criteria yet."));
    grid.appendChild(main);
    host.appendChild(grid);
  }

  function criterionEditor(c, stage) {
    const card = el("div", "sc-card");
    const title = el("h2", "sc-h", c.label || "(new criterion)");
    card.appendChild(title);
    card.appendChild(el("div", "sc-sub", `${STAGES.find((s) => s[0] === stage)[1]} · ${c.key}`));
    const set = (key) => (v) => { c[key] = v; changed(); };
    card.appendChild(block("Question shown to screeners", input(c.label, (v) => {
      c.label = v;
      title.textContent = v || "(new criterion)";
      const row = $(".sc-row.active .sc-row-label");
      if (row) row.textContent = v || "(no label)";
      changed();
    }, { id: "sc-crit-label", "aria-label": "Criterion question" })));
    card.appendChild(block("Help", area(c.help, set("help"), rowsFor(c.help), { "aria-label": "Help" })));
    card.appendChild(block("Instruction for AI screeners", area(c.prompt_text, set("prompt_text"), rowsFor(c.prompt_text), { "aria-label": "Instruction for AI screeners" })));
    card.appendChild(block("Answer type", segmented("Answer type", CRIT_KINDS, c.kind, (v) => { c.kind = v; changed(); renderBody(); })));
    const passes = el("div", "choice-row");
    const drawPasses = () => {
      passes.textContent = "";
      (c.options || []).forEach((o) => {
        const b = el("button", "choice-btn", o);
        b.type = "button";
        b.setAttribute("aria-pressed", String(c.pass_values.includes(o)));
        b.addEventListener("click", () => {
          c.pass_values = c.pass_values.includes(o) ? c.pass_values.filter((x) => x !== o) : c.pass_values.concat(o);
          changed();
          drawPasses();
        });
        passes.appendChild(b);
      });
    };
    if (c.kind !== "number") {
      card.appendChild(block("Choices (separated by commas)", input(c.options.join(", "), (v) => {
        c.options = splitList(v);
        c.pass_values = c.pass_values.filter((x) => c.options.includes(x));
        changed();
        drawPasses();
      }, { "aria-label": "Choices" })));
      drawPasses();
      card.appendChild(block("The study passes when the answer is", passes));
    } else {
      card.appendChild(block("Passing values (separated by commas)", input(c.pass_values.join(", "), (v) => { c.pass_values = splitList(v); changed(); }, { "aria-label": "Passing values" })));
    }
    card.appendChild(block("If it fails", toggle("Exclude the study", c.gating, set("gating")),
      input(c.exclude_reason, set("exclude_reason"), { "aria-label": "Exclusion reason", placeholder: "Reason recorded for the exclusion" })));
    card.appendChild(block("Words to highlight (separated by commas)", input((c.keywords || []).join(", "), (v) => { c.keywords = splitList(v); changed(); }, { "aria-label": "Words to highlight" })));
    card.appendChild(ruleBlock(c));

    const det = el("details", "sc-tech");
    det.open = state.tech;
    det.addEventListener("toggle", () => { state.tech = det.open; });
    det.appendChild(el("summary", null, "Technical"));
    det.appendChild(block("Stored key", input(c.key, (v) => { c.key = v.trim(); changed(); }, { "aria-label": "Criterion key" }),
      el("div", "sc-note", "Saved verdicts refer to this key. Changing it leaves them without a criterion.")));
    card.appendChild(det);
    return card;
  }

  function ruleBlock(c) {
    const list = el("div", "sc-stack");
    Object.keys(c.auto_approve || {}).forEach((name) => {
      let key = name;
      const row = el("div", "sc-line sc-rule");
      const state_ = el("span", "sc-rule-state");
      const mark = (pattern) => {
        const err = ruleError(pattern);
        state_.textContent = !err ? "✓" : err === "empty" ? "empty" : "broken";
        state_.className = "sc-rule-state" + (err && err !== "empty" ? " bad" : "");
        state_.title = !err ? "The expression works" : err === "empty" ? "Approves nothing yet" : err;
      };
      const n = input(name, (v) => {
        const next = v.trim();
        if (!next || next === key || c.auto_approve[next] !== undefined) return;
        c.auto_approve = Object.fromEntries(Object.entries(c.auto_approve).map(([k, p]) => [k === key ? next : k, p]));
        key = next;
        changed();
      }, { "aria-label": "Rule name" });
      n.classList.add("sc-rule-name");
      row.appendChild(n);
      row.appendChild(input(c.auto_approve[name], (v) => { c.auto_approve[key] = v; mark(v); changed(); }, { "aria-label": "Rule expression" }));
      row.appendChild(state_);
      row.appendChild(iconButton("Delete rule", "×", () => { delete c.auto_approve[key]; changed(); renderBody(); }));
      mark(c.auto_approve[name]);
      list.appendChild(row);
    });
    const add = el("button", "btn", "+ Add rule");
    add.type = "button";
    add.addEventListener("click", () => {
      const rules = c.auto_approve || (c.auto_approve = {});
      let n = 1;
      while (rules["rule " + n] !== undefined) n += 1;
      rules["rule " + n] = "";
      changed();
      renderBody();
    });
    return block("Auto-approval rules", el("div", "sc-note",
      "When an expression matches the abstract, the answer is filled in with the first passing value. Not case-sensitive unless it starts with (?-i)."),
    list, add);
  }

  /* ================================================================ differences */
  const WORDS = {
    description: "Help text", instruction: "AI instruction", show_if: "When it is shown", required_if: "When it is required",
    required: "Required", layer: "Place in the result row", advanced: "Behind More", role: "Analysis role",
    moderator: "Use as moderator", group: "Section", columns: "Table columns", kind: "Template",
  };

  /* Field-level differences from document `a` to document `b`.  `before(f)`
     answers the name field `f` of `b` had in `a`. */
  function diffScheme(a, b, before) {
    const out = [];
    const old = new Map(allFields(a).map((f) => [f.name, f]));
    const seen = new Set();
    for (const f of allFields(b)) {
      const was = before(f);
      const o = was ? old.get(was) : null;
      if (!o) { out.push({ type: "added", name: f.name, label: labelOf(f), details: [KIND_WORD[kindOf(f)]] }); continue; }
      seen.add(was);
      const details = [];
      const item = { type: "changed", name: f.name, was, label: labelOf(f), details, kind: false, removedCodes: [] };
      if (f.name !== o.name) { item.type = "renamed"; details.push(`Stored name: ${o.name} → ${f.name}`); }
      if (f.label !== o.label) details.push(`Question: “${o.label}” → “${f.label}”`);
      if (f.type !== o.type || f.editor !== o.editor) {
        item.kind = kindOf(o) !== kindOf(f);
        details.push(item.kind ? `Answer type: ${KIND_WORD[kindOf(o)]} → ${KIND_WORD[kindOf(f)]}` : "How it is entered");
      }
      const lv = new Map(choicesOf(o).map((c) => [String(c.value), String(c.label)]));
      const rv = new Map(choicesOf(f).map((c) => [String(c.value), String(c.label)]));
      rv.forEach((label, code) => {
        if (!lv.has(code)) details.push(`New choice ${code}: ${label}`);
        else if (lv.get(code) !== label) details.push(`Choice ${code}: “${lv.get(code)}” → “${label}”`);
      });
      lv.forEach((label, code) => {
        if (!rv.has(code)) { details.push(`Removed choice ${code}: ${label}`); item.removedCodes.push(code); }
      });
      if (lv.size === rv.size && Array.from(lv.keys()).every((k) => rv.has(k)) && Array.from(lv.keys()).join("|") !== Array.from(rv.keys()).join("|")) details.push("Order of the choices");
      for (const [key, word] of Object.entries(WORDS)) {
        if (key === "group" && scopeOf(f, b) !== "study") continue;
        if (!same(f[key] === undefined ? null : f[key], o[key] === undefined ? null : o[key])) details.push(word);
      }
      if (scopeOf(f, b) !== scopeOf(o, a)) details.push("Kind of field (study, result row or module)");
      if (details.length) out.push(item);
    }
    old.forEach((o, name) => {
      if (!seen.has(name)) out.push({ type: "removed", name, was: name, label: labelOf(o), details: [] });
    });

    const sectionOf = (doc) => new Map((doc.groups || []).map((g) => [g.name, g]));
    const ga = sectionOf(a);
    const gb = sectionOf(b);
    const part = (label, details, type) => out.push({ type: type || "changed", label, details });
    gb.forEach((g, name) => {
      if (!ga.has(name)) part(`Section “${g.label}”`, [], "added");
      else if (!same(g, ga.get(name))) part(`Section “${g.label}”`, ["Name or condition"]);
    });
    ga.forEach((g, name) => { if (!gb.has(name)) part(`Section “${g.label}”`, [], "removed"); });
    if (Array.from(ga.keys()).filter((k) => gb.has(k)).join("|") !== Array.from(gb.keys()).filter((k) => ga.has(k)).join("|")) part("Sections", ["Order"]);
    const names = (doc) => allFields(doc).map((f) => f.name);
    const na = names(a);
    const nb = names(b);
    if (na.length === nb.length && na.join("|") !== nb.join("|") && na.slice().sort().join("|") === nb.slice().sort().join("|")) part("Fields", ["Order"]);
    for (const [key, word] of [["name", "Scheme name"], ["label", "Scheme title"], ["description", "Scheme description"]]) {
      if (a[key] !== b[key]) part(word, [`“${a[key]}” → “${b[key]}”`]);
    }
    if (!same(a.prompts, b.prompts)) part("Opening instruction for AI coders", []);
    const settings = (d) => [d.metrics.enabled, d.metrics.group, d.metrics.label, d.effect_families];
    if (!same(settings(a), settings(b))) part("Effect-size settings", []);
    if (!same(a.kinds, b.kinds)) part("Field templates", []);
    if (!out.length && !same(a, b)) part("Other details of the scheme", []);
    return out;
  }

  function diffCriteria(a, b) {
    const out = [];
    for (const [stage, stageLabel] of STAGES) {
      const old = new Map(((a && a[stage]) || []).map((c) => [c.key, c]));
      const next = (b && b[stage]) || [];
      for (const c of next) {
        const o = old.get(c.key);
        const label = `${stageLabel}: ${c.key} ${c.label}`;
        if (!o) { out.push({ type: "added", label, details: [] }); continue; }
        old.delete(c.key);
        const details = Object.entries({
          label: "Question", help: "Help", prompt_text: "AI instruction", kind: "Answer type", options: "Choices",
          pass_values: "Passing values", gating: "Excludes the study", exclude_reason: "Exclusion reason",
          keywords: "Highlighted words", auto_approve: "Auto-approval rules", order: "Order",
        }).filter(([key]) => !same(c[key], o[key])).map(([, word]) => word);
        if (details.length) out.push({ type: "changed", label, details });
      }
      old.forEach((c) => out.push({ type: "removed", label: `${stageLabel}: ${c.key} ${c.label}`, details: [] }));
    }
    return out;
  }

  const TYPE_WORD = { added: "Added", removed: "Removed", changed: "Changed", renamed: "Renamed" };

  function changeList(changes, affected) {
    const ul = el("ul", "sc-changes");
    for (const c of changes) {
      const li = el("li");
      const head = el("div", "sc-change-head");
      head.appendChild(el("span", "sc-change-type " + c.type, TYPE_WORD[c.type]));
      head.appendChild(el("b", null, c.label));
      li.appendChild(head);
      if (c.details.length) li.appendChild(el("div", "sc-change-details", c.details.join(" · ")));
      const note = affected && affected(c);
      if (note) li.appendChild(el("div", "sc-change-affected", note));
      ul.appendChild(li);
    }
    return ul;
  }

  /* What a change does to codings that exist. */
  function affectedNote(c) {
    const u = c.was && state.usage && state.usage.fields[c.was];
    if (!u) return "";
    const unit = unitWord(u);
    if (c.removedCodes && c.removedCodes.length) {
      const n = c.removedCodes.reduce((sum, code) => sum + (u.values[code] || 0), 0);
      if (n) return `${plural(n, unit)} use a removed code.`;
    }
    if ((c.type === "removed" || c.type === "renamed" || c.kind) && (u.n || u.coder_n)) {
      return `${plural(u.n, unit)} in the corpus and ${plural(u.coder_n, unit)} in coder files hold an answer.`;
    }
    return u.n ? `Used by ${plural(u.n, unit)}.` : "";
  }

  /* ================================================================ save */
  async function reviewAndSave() {
    if (!isDirty()) return;
    clearTimeout(checkTimer);
    await check();
    const errors = state.problems.filter((p) => p.level === "error");
    const changes = (schemeDirty() ? diffScheme(state.base, state.draft, (f) => state.origin.get(f)) : [])
      .concat(criteriaDirty() ? diffCriteria(state.criteriaBase, state.criteria) : []);
    const ok = await sheet({
      title: "Review & save", okLabel: "Save", wide: true,
      build: (body, okBtn) => {
        if (errors.length) {
          okBtn.disabled = true;
          body.appendChild(el("div", "sc-issue error", `Fix ${plural(errors.length, "error")} first: ${errors.slice(0, 4).map((p) => (p.field ? labelOf(p.field) + ": " : "") + p.message).join(" ")}`));
        }
        body.appendChild(el("p", "sc-dialog-p", "Saved codings are not rewritten. The version before this one is kept under Versions."));
        body.appendChild(changeList(changes, affectedNote));
      },
    });
    if (ok) await save();
  }

  async function save() {
    const button = $("#sc-save");
    button.disabled = true;
    const selected = state.selected ? state.selected.name : "";
    const wantScheme = schemeDirty();
    const wantCriteria = criteriaDirty();
    if (wantScheme) {
      const renamed = new URLSearchParams();
      state.origin.forEach((was, f) => { if (was !== f.name) renamed.append("renamed", was); });
      const query = renamed.toString();
      const r = await postJson("api/scheme" + (query ? "?" + query : ""), state.draft, "PUT");
      if (!r.ok) {
        toast("The scheme was not saved", "err", r.data.error || ("HTTP " + r.status));
        paintBar();
        if (r.status === 409) loadUsage();
        return;
      }
      adopt(r.data.scheme, selected);
    }
    if (wantCriteria) {
      const r = await postJson("api/criteria", state.criteria, "PUT");
      if (!r.ok) {
        const first = (r.data.problems || [])[0];
        toast("The criteria were not saved", "err", (first && first.message) || r.data.error || ("HTTP " + r.status));
        paintBar();
        return;
      }
      adoptCriteria(r.data.criteria);
    }
    await fetchSource();
    state.loadedRoot = (state.source && state.source.root) || state.loadedRoot;
    state.versions = null;
    toast("Saved");
    render();
    check();
    loadUsage();
    window.dispatchEvent(new CustomEvent("cs:scheme-saved"));
  }

  async function discard() {
    const ok = await confirmSheet("Discard your changes?", ["Everything since the last save is undone."], "Discard", true);
    if (!ok) return;
    adopt(state.base, state.selected ? (state.origin.get(state.selected) || "") : "");
    adoptCriteria(state.criteriaBase);
    render();
    check();
  }

  /* ================================================================ versions */
  async function renderVersions(host) {
    const page = el("div", "sc-page");
    page.appendChild(el("h2", "sc-h", "Versions"));
    page.appendChild(el("div", "sc-sub", "Every save keeps the version before it. Restoring keeps the current one too."));
    host.appendChild(page);
    if (!state.versions) {
      const wait = page.appendChild(el("div", "sc-faint", "Loading…"));
      try {
        state.versions = (await api("api/scheme/history")).versions;
      } catch (err) {
        wait.textContent = "The versions could not be loaded.";
        return;
      }
      wait.remove();
      if (!page.isConnected) return;
    }
    if (!state.versions.length) { page.appendChild(el("div", "sc-empty", "No earlier versions yet.")); return; }
    const list = el("ul", "sc-versions");
    for (const v of state.versions) {
      const li = el("li");
      const row = el("div", "sc-version");
      row.appendChild(el("span", "sc-version-when", v.saved.slice(0, 16)));
      row.appendChild(el("span", "sc-faint", v.kind === "scheme" ? "Fields" : "Screening criteria"));
      row.appendChild(el("span", "sc-grow"));
      const open = state.compare && state.compare.name === v.name;
      const cmp = el("button", "btn", open ? "Hide" : "Compare");
      cmp.type = "button";
      cmp.addEventListener("click", () => compare(v, open));
      const restore = el("button", "btn", "Restore");
      restore.type = "button";
      restore.addEventListener("click", () => restoreVersion(v));
      row.appendChild(cmp);
      row.appendChild(restore);
      li.appendChild(row);
      if (open) {
        const box = el("div", "sc-compare");
        box.appendChild(el("div", "sc-note", state.compare.changes.length
          ? "What changed from this version to the saved one:" : "The same as the saved one."));
        box.appendChild(changeList(state.compare.changes));
        li.appendChild(box);
      }
      list.appendChild(li);
    }
    page.appendChild(list);
  }

  async function compare(v, open) {
    if (open) { state.compare = null; renderBody(); return; }
    let data = null;
    try { data = await api("api/scheme/history/" + encodeURIComponent(v.name)); } catch (err) { toast("That version could not be read", "err"); return; }
    const doc = data.document;
    const changes = data.kind === "scheme" ? diffScheme(doc, state.base, (f) => f.name) : diffCriteria(doc, state.criteriaBase);
    state.compare = { name: v.name, changes };
    renderBody();
  }

  async function restoreVersion(v) {
    const ok = await confirmSheet(`Restore the version of ${v.saved.slice(0, 16)}?`, [
      `It becomes the current ${v.kind === "scheme" ? "set of fields" : "screening criteria"}. What you have now is kept as a new version.`,
      isDirty() ? "Your unsaved changes are discarded." : "",
    ], "Restore");
    if (!ok) return;
    const r = await postJson(`api/scheme/history/${encodeURIComponent(v.name)}/restore`, {});
    if (!r.ok) { toast("The version was not restored", "err", r.data.error || ""); return; }
    toast("Version restored");
    await reload();
  }

  /* ================================================================ export */
  const FILES = [
    ["All in one file", "Loads again with “Load a scheme file”", "bundle", (id) => `${id}-bundle.json`],
    ["Coding prompt", "What an AI coder reads", "prompt", () => "prompt.md"],
    ["Screening prompt", "What an AI screener reads", "screening-prompt", () => "screening-prompt.md"],
    ["Scheme", "Fields, sections and modules", "scheme", () => "scheme.json"],
    ["Screening criteria", "Criteria and rules", "criteria", () => "criteria.json"],
    ["JSON Schema", "Checks a coded record", "json-schema", () => "json-schema.json"],
    ["API description", "OpenAPI", "openapi", () => "openapi.json"],
  ];

  function download(name, text) {
    const a = el("a");
    a.href = URL.createObjectURL(new Blob([text], { type: name.endsWith(".md") ? "text/markdown" : "application/json" }));
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  async function copyPrompt(key, what) {
    const r = await postJson("api/scheme/prompt", { scheme: state.draft, criteria: state.criteria });
    if (!r.ok) { toast("The prompt could not be built", "err", r.data.error || ""); return; }
    copyText(r.data[key], what);
  }

  function renderExport(host) {
    const page = el("div", "sc-page");
    page.appendChild(el("h2", "sc-h", "Export"));
    page.appendChild(el("div", "sc-sub", isDirty() ? "Copy includes your unsaved changes; the downloads are the saved version." : "The saved scheme."));

    const copy = el("div", "sc-line");
    for (const [label, key, what, cls] of [["Copy coding prompt", "prompt", "Coding prompt", "btn primary"], ["Copy screening prompt", "screening_prompt", "Screening prompt", "btn"]]) {
      const b = el("button", cls, label);
      b.type = "button";
      b.addEventListener("click", () => copyPrompt(key, what));
      copy.appendChild(b);
    }
    page.appendChild(block(null, copy));

    const files = el("ul", "sc-versions");
    for (const [label, note, key, filename] of FILES) {
      const li = el("li");
      const row = el("div", "sc-version");
      row.appendChild(el("span", "sc-version-when", label));
      row.appendChild(el("span", "sc-faint", note));
      row.appendChild(el("span", "sc-grow"));
      const b = el("button", "btn", "Download");
      b.type = "button";
      b.addEventListener("click", async () => {
        let bundle = null;
        try { bundle = await api("api/scheme/bundle"); } catch (err) { toast("The export could not be built", "err"); return; }
        const value = key === "bundle" ? bundle : bundle[key];
        download(filename(state.base.id || "scheme"), typeof value === "string" ? value : JSON.stringify(value, null, 1));
      });
      row.appendChild(b);
      li.appendChild(row);
      files.appendChild(li);
    }
    page.appendChild(block("Files", files));

    page.appendChild(block("Opening instruction for AI coders", area(state.draft.prompts.system, (v) => {
      state.draft.prompts.system = v;
      if (!v) delete state.draft.prompts.system;
      changed();
    }, 4, { "aria-label": "Opening instruction for AI coders", placeholder: "Optional text at the top of the coding prompt" })));

    const info = state.source || {};
    const where = el("dl", "sc-paths");
    const line = (term, value) => {
      if (!value) return;
      where.appendChild(el("dt", null, term));
      where.appendChild(el("dd", null, value));
    };
    const src = info.source || {};
    line("Comes from", SOURCE_WORD[src.kind] || "");
    line("Scheme folder", info.scheme_dir);
    line("Project folder", info.root);
    if (src.kind !== "library") line("Note", src.message);
    page.appendChild(block("Where it is stored", where));
    host.appendChild(page);
  }

  const SOURCE_WORD = {
    library: "The app's scheme library",
    project: "The copy this project carries",
    legacy: "Converted from the project's old schema.json",
    empty: "No scheme yet",
  };

  /* ================================================================ scheme menu */
  function replaceWarning() {
    return isDirty() ? "Your unsaved changes are discarded." : "";
  }

  function schemeMenu() {
    if (!state.draft) return;
    const info = state.source || {};
    const installed = Array.isArray(info.schemes) ? info.schemes : [];
    const items = [
      { label: "Name and description…", run: detailsSheet },
      { label: "Effect-size settings…", run: effectSheet },
      { label: "Field templates…", run: templateSheet },
      "-",
      { label: "Load a scheme file…", run: loadSchemeFromFile },
    ];
    if (installed.length) {
      items.push("-", { node: el("div", "sc-menu-head", "Installed schemes") });
      installed.forEach((s) => items.push({
        label: s.label || s.id,
        note: s.id === info.active_id ? "in use" : "",
        disabled: s.id === info.active_id,
        run: () => switchScheme(s.id),
      }));
    }
    openMenu($("#sc-title"), items);
  }

  /* The sheets of the scheme menu edit a copy and apply it on "Apply". */
  async function editSheet(title, keys, build) {
    const copy = {};
    keys.forEach((k) => { copy[k] = clone(state.draft[k]); });
    const ok = await sheet({ title, okLabel: "Apply", wide: true, build: (body) => build(body, copy) });
    if (!ok) return;
    keys.forEach((k) => { state.draft[k] = copy[k]; });
    changed();
    render();
  }

  function detailsSheet() {
    editSheet("Name and description", ["name", "label", "description"], (body, d) => {
      body.appendChild(block("Title", input(d.label, (v) => { d.label = v; }, { "aria-label": "Title" })));
      body.appendChild(block("Short name", input(d.name, (v) => { d.name = v; }, { "aria-label": "Short name" })));
      body.appendChild(block("Description", area(d.description, (v) => { d.description = v; }, 3, { "aria-label": "Description" })));
    });
  }

  function effectSheet() {
    editSheet("Effect-size settings", ["metrics", "effect_families"], (body, d) => {
      /* the field objects stay the same objects: only the block's settings
         are copied */
      d.metrics.fields = state.draft.metrics.fields.slice();
      body.appendChild(toggle("Code results (effect sizes) for each study", d.metrics.enabled, (v) => { d.metrics.enabled = v; }));
      body.appendChild(block("Section title in the coding form", input(d.metrics.label, (v) => { d.metrics.label = v; }, { "aria-label": "Section title" })));
      const checks = el("div", "sc-checks");
      const names = Object.keys(FAMILY_LABEL);
      d.effect_families.forEach((f) => { if (!names.includes(f)) names.push(f); });
      for (const name of names) {
        checks.appendChild(toggle(FAMILY_LABEL[name] || name, d.effect_families.includes(name), (v) => {
          d.effect_families = v ? d.effect_families.concat(name) : d.effect_families.filter((x) => x !== name);
        }));
      }
      body.appendChild(block("Statistics the AI coder should prefer", checks));
      const presets = el("button", "btn", "Add the standard fields for these");
      presets.type = "button";
      presets.addEventListener("click", () => {
        const existing = new Set(allFields().map((f) => f.name).concat(d.metrics.fields.map((f) => f.name)));
        let added = 0;
        d.effect_families.forEach((family) => (FAMILY_FIELDS[family] || []).forEach((p) => {
          if (existing.has(p.name)) return;
          existing.add(p.name);
          d.metrics.fields.push(Object.assign(blankField("metric", d.metrics.group), {
            name: p.name, label: p.label, type: p.type, base_type: p.type,
            editor: p.type === "boolean" ? "boolean" : "number", role: p.role, layer: "numbers",
          }));
          added += 1;
        }));
        d.metrics.enabled = true;
        toast(added ? `${plural(added, "field")} added - press Apply` : "Every standard field is already there");
      });
      body.appendChild(presets);
    });
  }

  function templateSheet() {
    editSheet("Field templates", ["kinds"], (body, d) => {
      const list = el("div", "sc-stack");
      const draw = () => {
        list.textContent = "";
        if (!d.kinds.length) list.appendChild(el("div", "sc-empty", "No templates. A template gives several fields the same answer type and choices."));
        d.kinds.forEach((k, i) => {
          const row = el("div", "sc-line");
          row.appendChild(input(k.label, (v) => { k.label = v; }, { "aria-label": "Template name" }));
          row.appendChild(select(KINDS.slice(0, 4).map(([value, label]) => ({ value, label })),
            k.editor === "select" ? "one" : k.editor === "multiselect" ? "several" : k.editor === "number" ? "number" : "text", (v) => {
              k.editor = { one: "select", several: "multiselect", number: "number", text: "text" }[v];
              k.base_type = { one: "string", several: "list", number: "number", text: "string" }[v];
            }, "Answer type"));
          row.appendChild(input((k.options || []).map((o) => o.value).join(", "), (v) => {
            k.options = splitList(v).map((value) => ({ value, label: value }));
          }, { "aria-label": "Choices", placeholder: "choices, comma separated" }));
          row.appendChild(iconButton("Delete template", "×", () => { d.kinds.splice(i, 1); draw(); }));
          list.appendChild(row);
        });
      };
      draw();
      body.appendChild(list);
      const add = el("button", "btn", "+ Add template");
      add.type = "button";
      add.addEventListener("click", () => {
        let n = 1;
        while (d.kinds.some((k) => k.id === `kind_${n}`)) n += 1;
        d.kinds.push({ id: `kind_${n}`, label: `Template ${n}`, base_type: "string", editor: "text", description: "", options: [], columns: [], role: null });
        draw();
      });
      body.appendChild(add);
    });
  }

  /* the desktop dialog when the window offers one, else a browser upload */
  function pickFile() {
    const desktop = window.pywebview && window.pywebview.api;
    if (desktop && typeof desktop.choose_file === "function") {
      return Promise.resolve(desktop.choose_file()).then((path) => (path ? { path: String(path) } : null));
    }
    return new Promise((resolve) => {
      const file = el("input");
      file.type = "file";
      file.accept = ".json,application/json";
      file.style.display = "none";
      document.body.appendChild(file);
      file.addEventListener("change", () => {
        const picked = file.files && file.files[0];
        file.remove();
        if (!picked) { resolve(null); return; }
        const reader = new FileReader();
        reader.onload = () => {
          try {
            resolve({ document: JSON.parse(String(reader.result || "")), filename: picked.name });
          } catch (err) {
            toast("That file is not JSON", "err", picked.name);
            resolve(null);
          }
        };
        reader.onerror = () => { toast("The file could not be read", "err", picked.name); resolve(null); };
        reader.readAsText(picked);
      }, { once: true });
      file.click();
    });
  }

  async function loadSchemeFromFile() {
    const picked = await pickFile();
    if (!picked) return;
    if (!await confirmSheet("Use this scheme for the project?",
      ["It is installed in the app's library and assigned to the open project. The scheme in use now stays installed.", replaceWarning()], "Load scheme")) return;
    let r = await postJson("api/scheme/import", picked);
    if (!r.ok && r.status === 409 && r.data.conflict) {
      const id = r.data.scheme_id;
      if (await confirmSheet("Replace the installed scheme?",
        [`A different scheme called “${id}” is already installed, and other projects may use it.`, "Cancel to install the file as a new scheme instead."], `Replace “${id}”`, true)) {
        r = await postJson("api/scheme/import", Object.assign({}, picked, { overwrite: true }));
      } else {
        if (!await confirmSheet("Install as a new scheme?", [`The file is installed as “${r.data.suggested_id || id + "-2"}”; “${id}” stays as it is.`], "Install as new")) return;
        r = await postJson("api/scheme/import", Object.assign({}, picked, { as_new: true }));
      }
    }
    if (!r.ok) {
      const first = (r.data.problems || []).find((p) => p.level === "error");
      toast("The scheme was not loaded", "err", (first && first.message) || r.data.error || ("HTTP " + r.status));
      return;
    }
    toast("Scheme loaded");
    await reload();
  }

  async function switchScheme(id) {
    if (!await confirmSheet("Switch the project's scheme?", [`The open project will use “${id}”. The scheme in use now stays installed.`, replaceWarning()], "Switch")) return;
    const r = await postJson("api/scheme/assign", { scheme_id: id });
    if (!r.ok) { toast("The scheme was not switched", "err", r.data.error || ("HTTP " + r.status)); return; }
    toast("Scheme switched");
    await reload();
  }

  /* ================================================================ problems panel */
  function problemItems() {
    const where = (p) => (p.field ? labelOf(p.field) : p.group ? `Section “${p.group}”` : p.criteria ? `Criterion ${p.criterion}` : "Scheme");
    return state.problems.slice().sort((a, b) => (a.level === "error" ? 0 : 1) - (b.level === "error" ? 0 : 1)).map((p) => {
      const b = el("button", "sc-problem");
      b.type = "button";
      b.appendChild(el("span", "sc-dot " + p.level));
      const text = el("span", "sc-problem-text");
      text.appendChild(el("b", null, where(p)));
      text.appendChild(el("span", null, p.message));
      b.appendChild(text);
      b.addEventListener("click", () => { closeMenu(); jump(p); });
      return { node: b };
    });
  }

  function jump(p) {
    if (p.field) {
      if (["role_collision", "unknown_kind"].includes(p.code)) state.tech = true;
      selectField(p.field, true);
    } else if (p.criteria) {
      state.tab = "screening";
      for (const [stage] of STAGES) {
        const item = critList(stage).find((c) => c.key === p.criterion);
        if (item) state.crit = { stage, item };
      }
      render();
    } else if (p.group) {
      state.tab = "fields";
      state.seg = "all";
      state.query = "";
      state.open.add("group:" + p.group);
      render();
      const node = $$(".sc-section").find((s) => s.dataset.section === "group:" + p.group);
      if (node) node.scrollIntoView({ block: "center" });
    }
  }

  function showProblems() {
    if (!state.draft) return;
    if (!state.problems.length) { openMenu($("#sc-status"), [{ node: el("div", "sc-menu-head", "The scheme and the criteria have no problems.") }]); return; }
    openMenu($("#sc-status"), problemItems(), "sc-problems");
  }

  function paintProblems() {
    if (state.tab === "fields") { paintListBody(); paintIssues(); }
  }

  /* ================================================================ rendering */
  function renderBody() {
    const host = $("#sc-body");
    if (!host || !state.draft) return;
    closeMenu();
    closeHelp();
    const keepList = $("#sc-list-body") ? $("#sc-list-body").scrollTop : ($(".sc-list-body", host) || {}).scrollTop;
    host.textContent = "";
    if (state.tab === "fields") {
      const grid = el("div", "sc-grid");
      const list = el("aside", "sc-list");
      list.setAttribute("aria-label", "Fields");
      const editor = el("div", "sc-editor");
      editor.id = "sc-editor";
      const side = el("aside", "sc-side");
      side.id = "sc-side";
      grid.append(list, editor, side);
      host.appendChild(grid);
      renderList(list);
      renderEditor();
      renderSide();
    } else if (state.tab === "screening") {
      renderScreening(host);
    } else if (state.tab === "versions") {
      renderVersions(host);
    } else {
      renderExport(host);
    }
    const body = $(".sc-list-body", host);
    if (body && keepList) body.scrollTop = keepList;
  }

  function render() {
    paintBar();
    renderBody();
  }

  function message(title, detail, retry) {
    const host = $("#sc-body");
    if (!host) return;
    host.textContent = "";
    const box = el("div", "sc-blank");
    box.appendChild(el("b", null, title));
    if (detail) box.appendChild(el("p", null, detail));
    if (retry) {
      const again = el("button", "btn", "Try again");
      again.type = "button";
      again.addEventListener("click", () => load());
      box.appendChild(again);
    }
    host.appendChild(box);
  }

  /* ================================================================ loading */
  function adopt(doc, selectedName) {
    const d = clone(doc);
    d.prompts = d.prompts || {};
    d.metrics = d.metrics || { enabled: false, group: "DV_Metrics", label: "Effect sizes", fields: [], layout: {} };
    d.kinds = d.kinds || [];
    d.effect_families = d.effect_families || [];
    state.base = clone(d);
    state.draft = d;
    state.origin = new Map(allFields(d).map((f) => [f, f.name]));
    state.selected = (selectedName && fieldByName(selectedName)) || allFields(d)[0] || null;
    if (state.selected) state.open.add(sectionIdOf(state.selected));
  }

  function adoptCriteria(doc) {
    const d = clone(doc || { version: 1, abstract: [], fulltext: [] });
    for (const [stage] of STAGES) {
      d[stage] = (d[stage] || []).map((c) => Object.assign({ options: [], pass_values: [], keywords: [], auto_approve: {} }, c));
    }
    const key = state.crit && state.crit.item.key;
    state.criteriaBase = clone(d);
    state.criteria = d;
    if (state.crit) {
      const item = (d[state.crit.stage] || []).find((c) => c.key === key);
      state.crit = item ? { stage: state.crit.stage, item } : null;
    }
  }

  async function fetchSource() {
    try { state.source = await api("api/scheme/source"); } catch (err) { state.source = null; }
    return state.source;
  }

  async function fetchUsage() {
    try { state.usage = await api("api/scheme/usage"); } catch (err) { state.usage = { fields: {}, totals: { experiments: 0, results: 0, unread: 0 } }; }
  }

  async function loadUsage() {
    await fetchUsage();
    if (state.tab === "fields" && state.draft) {
      /* do not pull the editor from under a typing user */
      renderSide();
      const active = document.activeElement;
      if (!active || !$("#sc-editor") || !$("#sc-editor").contains(active)) renderEditor();
    }
  }

  /* One load at a time: the tab click and the view change both ask for it. */
  function load() {
    if (!state.loading) state.loading = loadNow().finally(() => { state.loading = null; });
    return state.loading;
  }

  async function loadNow() {
    message("Loading the scheme…");
    let doc = null;
    try {
      doc = await api("api/scheme");
    } catch (err) {
      message("The scheme could not be loaded", "The app did not answer.", true);
      return;
    }
    const selected = state.selected ? state.selected.name : "";
    adopt(doc, selected);
    state.criteriaError = "";
    try {
      adoptCriteria(await api("api/criteria"));
    } catch (err) {
      adoptCriteria(null);
      state.criteriaError = String((err && err.message) || err);
    }
    await fetchSource();
    state.loadedRoot = (state.source && state.source.root) || "";
    try {
      const r = await api("api/scheme/roles");
      state.roles = { study: r.study || [], metric: r.metric || [] };
    } catch (err) {
      state.roles = { study: [], metric: [] };
    }
    state.loaded = true;
    state.stale = false;
    state.versions = null;
    state.compare = null;
    state.usage = null;
    render();
    check();
    loadUsage();
  }

  async function reload() {
    state.loaded = false;
    await load();
    // the coding form and the screening view read the scheme too
    window.dispatchEvent(new CustomEvent("cs:scheme-saved"));
  }

  /* The scheme belongs to the open project: reload when the project (or its
     scheme) changed - asking first when there are unsaved edits. */
  async function reloadIfProjectChanged() {
    const before = (state.source && state.source.source) || {};
    const info = await fetchSource();
    if (!info) return;
    const now = info.source || {};
    const moved = state.stale || info.root !== state.loadedRoot || before.kind !== now.kind || before.scheme_id !== now.scheme_id;
    if (!moved) return;
    if (isDirty()) {
      const ok = await confirmSheet("The project changed", [`Load the scheme of ${info.root} and discard your unsaved changes?`], "Load", true);
      if (!ok) return;
    }
    state.selected = null;
    state.crit = null;
    state.open.clear();
    await load();
  }

  /* ================================================================ public */
  function isOpen() {
    const view = $("#view-scheme");
    return !!(view && !view.hidden);
  }

  function open() {
    if (!$("#view-scheme")) return;
    if (!isOpen() && typeof window.CS.showView === "function") window.CS.showView("scheme");
    if (state.loaded) reloadIfProjectChanged();
    else load();
  }

  async function close() {
    closeMenu();
    closeHelp();
    if (typeof window.CS.showView === "function") window.CS.showView(state.previousView || "coding");
  }

  function wire() {
    $("#sc-title").addEventListener("click", schemeMenu);
    $("#sc-status").addEventListener("click", showProblems);
    $("#sc-save").addEventListener("click", reviewAndSave);
    $("#sc-discard").addEventListener("click", discard);
    $$("#sc-tabs button").forEach((b) => b.addEventListener("click", () => {
      if (state.tab === b.dataset.tab) return;
      state.tab = b.dataset.tab;
      state.compare = null;
      if (state.tab === "versions") state.versions = null;
      render();
    }));
    const tab = document.querySelector('.viewtab[data-view="scheme"]');
    if (tab) tab.addEventListener("click", () => open());
    window.addEventListener("cs:root", () => {
      state.stale = true;
      if (isOpen()) reloadIfProjectChanged();
    });
    window.addEventListener("beforeunload", (e) => { if (state.loaded && isDirty()) e.preventDefault(); });
    document.addEventListener("keydown", (e) => {
      if (!isOpen() || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "s") return;
      e.preventDefault();
      e.stopPropagation();
      if (!$("#sc-dialog").open) reviewAndSave();
    }, true);
    let current = "";
    document.addEventListener("cs:view", (e) => {
      const name = e && e.detail;
      if (!name) return;
      if (name === "scheme") {
        // the app can come back to this view without a click on its tab
        if (!state.loaded) load();
      } else {
        closeMenu();
        closeHelp();
        if (current === "scheme" && state.loaded && isDirty()) {
          toast("The scheme has unsaved changes", "err", "Open the Scheme tab to save or discard them.");
        }
        state.previousView = name;
      }
      current = name;
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();

  window.CSScheme = { open, close, isOpen };
})();
