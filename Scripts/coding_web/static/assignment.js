/* ============================================================
   Coding Studio — Harmonization tab: the workspace for one study

   It walks the study's open questions one card at a time, with three panes:
     (a) the study as the coding records it,
     (b) the current question, its evidence and the answer,
     (c) the pools, the ten slots and a preview of the data.

   Nothing is written until the user presses Save.  Answers are staged per
   card; Save posts them to POST /api/assignments/<key>, and "Undo save" puts
   the files back (POST /api/assignments/<key>/undo).  A suggestion is never
   saved by a key press: Enter confirms only an answer the user touched.

   Keys: Enter confirm · N not applicable · ← → previous / next question.

   Endpoints:
     GET  /api/gapwalk/<key>          questions, evidence, suggestions
     POST /api/assignments/<key>      save the staged answers
     POST /api/assignments/<key>/undo undo one save
     GET  /api/rawvar/<key>           data preview
     GET  /api/harmonizer/decode      what a column name implies
     GET  /api/pdfsearch/<key>        page of a paper quote

   Exposes window.CSAssign: open(key, slot), close(), mount(el), onView(on).
   ============================================================ */
(() => {
  "use strict";

  const { $, esc, api, toast } = window.CS;
  const enc = encodeURIComponent;

  const SLOT_FIELD = { S5: "dv_domain", S6: "veracity", S7: "timepoint", S8: "dv_polarity" };
  const FIELD_LABEL = {
    dv_domain: "What it measures", veracity: "True or false stories",
    timepoint: "When it was measured", dv_polarity: "Is a higher number better?",
  };
  const VALUE_WORDS = {
    true: "True stories", false: "False stories",
    pre: "Before the intervention", post: "Right after", followup: "Later (follow-up)",
    higher_is_better: "Higher is better", higher_is_worse: "Higher is worse",
  };
  const words = (v) => VALUE_WORDS[v] || String(v || "").replace(/_/g, " ");
  const ARM_ROLES = [
    ["intervention", "Intervention", "gets the misinformation intervention"],
    ["control", "Control", "gets no misinformation intervention"],
    ["active_control", "Active control", "a comparison group that gets a different intervention"],
    ["other", "Other group", "left out of the comparison"],
    ["not_an_arm", "Not a group", "test rows or leftovers, left out of the comparison"],
  ];
  const ARM_WORDS = Object.fromEntries(ARM_ROLES.map((r) => [r[0], r[1]]));
  const RAW_ROLES = [["dv", "Outcome"], ["covariate", "Covariate"], ["flag", "Check column"],
    ["condition", "Group"], ["id", "Participant ID"], ["other", "Something else"]];
  const LABEL_FIELDS = ["uniform_variable", "role", "dv_domain", "veracity", "timepoint", "dv_polarity"];

  const state = {
    key: null, host: null, token: 0, open: false, busy: false,
    data: null, queue: [], rawCards: [],
    session: {}, idx: 0, touched: false,
    context: null, contextLoading: false, decode: null,
    undo: null, flash: null,
    /* online edit lock of the open study (its files are shared) */
    lockKey: "", locked: null,
  };

  // --------------------------------------------------------------- coder
  function readCoder() {
    try { return (localStorage.getItem("cs.coder") || "").trim(); } catch { return ""; }
  }

  // --------------------------------------------------------------- dialog
  /* The app's confirm sheet has two buttons; leaving unsaved answers needs
     three, and the coder prompt needs a field.  Same sheet styling. */
  function sheet({ title, text, input, buttons }) {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog");
      dlg.className = "sheet gw-sheet";
      dlg.innerHTML = `<div class="sheet-body"><h3>${esc(title)}</h3><p>${esc(text)}</p>` +
        (input ? `<input class="input" maxlength="24" placeholder="${esc(input)}" aria-label="${esc(input)}" autocomplete="off" spellcheck="false">` : "") +
        `</div><div class="sheet-foot">` +
        buttons.map((b) => `<button type="button" class="btn ${b.cls || "ghost"}" data-v="${esc(b.value)}">${esc(b.label)}</button>`).join("") +
        `</div>`;
      document.body.appendChild(dlg);
      const field = dlg.querySelector("input");
      let done = false;
      const finish = (v) => {
        if (done) return;
        done = true;
        const typed = field ? field.value.trim() : "";
        if (dlg.open) dlg.close();
        dlg.remove();
        resolve({ value: v, text: typed });
      };
      dlg.addEventListener("click", (e) => {
        const b = e.target.closest("button[data-v]");
        if (b) finish(b.dataset.v);
      });
      dlg.addEventListener("close", () => finish("cancel"));
      field?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); finish("ok"); }
      });
      dlg.showModal();
      field?.focus();
    });
  }

  async function ensureCoder() {
    const have = readCoder();
    if (have) return have;
    const r = await sheet({
      title: "Who is answering?",
      text: "Every label records who decided it. Enter your initials or name.",
      input: "Initials",
      buttons: [{ value: "cancel", label: "Cancel" }, { value: "ok", label: "Use this name", cls: "primary" }],
    });
    if (r.value !== "ok" || !r.text.replace(/[ .]/g, "")) return "";
    const box = document.getElementById("coder-input");
    if (box) box.value = r.text;
    if (window.CS.app && window.CS.app.setCoder) await window.CS.app.setCoder(r.text);
    else { try { localStorage.setItem("cs.coder", r.text); } catch { /* ignore */ } }
    return r.text;
  }

  /* Before anything drops staged answers.  True = go on. */
  async function settleStaged() {
    const n = stagedCount();
    if (!n) return true;
    const r = await sheet({
      title: `${n} unsaved ${n === 1 ? "answer" : "answers"}`,
      text: `Your answers for ${state.key} are not written yet.`,
      buttons: [
        { value: "cancel", label: "Cancel" },
        { value: "discard", label: "Discard", cls: "danger" },
        { value: "save", label: "Save", cls: "primary" },
      ],
    });
    if (r.value === "discard") { state.session = {}; return true; }
    if (r.value === "save") return saveAll();
    return false;
  }

  // ----------------------------------------------------------- staged rows
  const stagedCount = () => Object.values(state.session).filter((s) => s.staged).length;

  /* Several cards can label the same column (domain, timing, direction): one
     assignment row holds them all, so they are merged, never overwritten. */
  function stagedRows() {
    const out = new Map();
    Object.values(state.session).filter((s) => s.staged).forEach((s) => s.rows.forEach((r) => {
      const key = [r.artifact || "*", r.original_variable, r.item_scope, r.target_uniform || ""].join("\u0001");
      const cur = out.get(key);
      if (!cur) { out.set(key, { ...r }); return; }
      LABEL_FIELDS.concat(["evidence"]).forEach((f) => { if (r[f]) cur[f] = r[f]; });
      cur.note = [cur.note, r.note].filter(Boolean).join("; ");
      cur.slot_fix = mergeSlotFix(cur.slot_fix, r.slot_fix);
    }));
    return [...out.values()];
  }

  function mergeSlotFix(a, b) {
    if (!a || !b || a === b) return b || a;
    if (a.startsWith("na:") && b.startsWith("na:")) return a + "," + b.slice(3);
    return b;
  }

  // -------------------------------------------------------- card list
  const pendingCards = () => state.queue.filter((c) => !state.session[c.id]);
  function currentCard() {
    const pend = pendingCards();
    if (!pend.length) return null;
    state.idx = ((state.idx % pend.length) + pend.length) % pend.length;
    return pend[state.idx];
  }
  function indexOfSlot(slot) {
    const pend = pendingCards();
    const item = (state.data.checklist || []).find((i) => i.code === slot);
    const codes = item ? item.includes : [slot];
    return pend.findIndex((c) => codes.includes(c.slot));
  }

  const condColumn = () => {
    const cols = state.data.wide_columns || [];
    return cols.includes("condition") ? "condition" : (cols.includes("condition_raw") ? "condition_raw" : "");
  };
  const studyColumn = () => condColumn() ||
    (state.data.wide_columns || []).find((c) => c.startsWith("dv_")) || "(study)";

  // =============================================================== panes
  function progressHtml() {
    if (state.data.warning) return "";
    const pend = pendingCards();
    const left = pend.length;
    const done = state.queue.length - left + (state.data.counts.answered || 0);
    const total = left + done || 1;
    return `<div class="gw-progress">` +
      `<div class="gw-progress-head">${progressSentence(pend)}</div>` +
      `<div class="gw-bar" role="progressbar" aria-valuenow="${Math.round((done / total) * 100)}" aria-valuemin="0" aria-valuemax="100">` +
      `<div class="gw-bar-fill" style="width:${(done / total) * 100}%"></div></div></div>`;
  }

  /* What is true NOW (saved data): which pools the study can enter, and which
     of the open questions stand in the way. */
  function progressSentence(pend) {
    const pools = state.data.pools || {};
    const list = [["sdt", "signal detection"], ["did", "pre-post"]];
    const n = pend.length;
    const unsaved = stagedCount();
    const head = (n ? `<b>${n} open ${n === 1 ? "question" : "questions"}.</b> ` : "<b>No open questions.</b> ") +
      (unsaved ? `${unsaved} answered but not saved. ` : "");
    const joins = list.filter(([k]) => (pools[k] || {}).joins).map(([, l]) => l);
    if (joins.length === 2) {
      return head + `This study can already enter both pools${n ? "; the answers complete its labels" : ""}.`;
    }
    const blocked = list.filter(([k]) => !(pools[k] || {}).joins).map(([k, label]) => {
      const slots = (pools[k] || {}).slots || [];
      const k_n = pend.filter((c) => slots.includes(c.slot)).length;
      return k_n ? `${k_n} of them ${k_n === 1 ? "blocks" : "block"} the ${label} pool`
        : `it cannot enter the ${label} pool`;
    });
    return head + (joins.length ? `It can already enter the ${joins[0]} pool. ` : "It cannot enter a pool yet. ") +
      esc(blocked.join("; ").replace(/^./, (c) => c.toUpperCase())) + ".";
  }

  // --------------------------------------------------- pane (a): study
  function studyPaneHtml() {
    const d = state.data;
    const facts = (d.facts || [])[0] || {};
    const parts = [`<div class="gw-pane-h">The study</div>`];
    if (facts.title) parts.push(`<div class="gw-fact-t">${esc(facts.title)}</div>`);
    const meta = [
      facts.n_analyzed != null && facts.n_analyzed !== "" && ["Analysed", `${facts.n_analyzed} people`],
      facts.n_arms && ["Groups", facts.n_arms],
      facts.control_group_label && ["Control", facts.control_group_label],
      facts.intervention_types && ["Intervention", facts.intervention_types],
      facts.setting && ["Setting", facts.setting],
    ].filter(Boolean);
    if (meta.length) {
      parts.push(`<dl class="gw-facts">${meta.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`);
    }
    parts.push(`<div class="gw-paper-actions">` +
      `<button type="button" class="btn ghost" id="gw-open-pdf">Open the PDF</button>` +
      `<button type="button" class="btn ghost" id="gw-open-coding">Open in Coding</button></div>`);
    if (facts.description) {
      parts.push(`<details class="gw-more"><summary>Description</summary><p>${esc(facts.description)}</p></details>`);
    }
    const dvs = (facts.dvs || []).slice(0, 24);
    if (dvs.length) {
      parts.push(`<details class="gw-more"><summary>Coded outcomes (${dvs.length})</summary>` +
        dvs.map((dv) => {
          const tags = [dv.domain && words(dv.domain), dv.timepoint_1,
            dv.polarity === null || dv.polarity === "" || dv.polarity === undefined ? ""
              : (String(dv.polarity) === "1" ? "higher is better" : "higher is worse")].filter(Boolean);
          return `<div class="gw-dv-row"><span>${esc(dv.name)}</span>` +
            `<span class="gw-dim">${esc(tags.join(" · "))}</span></div>`;
        }).join("") + `</details>`);
    }
    if (d.notes) {
      parts.push(`<details class="gw-more"><summary>Coding notes</summary>` +
        `<pre class="gw-notes-pre">${esc(d.notes.slice(0, 2400))}</pre></details>`);
    }
    return parts.join("");
  }

  // ------------------------------------------- evidence blocks on cards
  function quoteHtml(card) {
    const quotes = card.paper_quotes || [];
    if (!quotes.length) return "";
    return `<details class="gw-evidence"${card.kind === "select" || card.kind === "pair" ? " open" : ""}>` +
      `<summary>In the paper (${quotes.length})</summary>` +
      quotes.map((q) =>
        `<div class="gw-quote"><span>“${esc(q.text)}”</span> ` +
        `<button type="button" class="gw-textbtn" data-quote="${esc(q.text)}">show in PDF</button></div>`).join("") +
      `</details>`;
  }

  /* Suggestions are blue and are never pre-selected. */
  function suggestionsHtml(card) {
    const out = [];
    const add = (value, source, detail) => {
      if (!value) return;
      out.push(`<div class="gw-suggest"><span>Suggested: <b>${esc(card.kind === "column" ? value : words(value))}</b> ` +
        `<span class="gw-dim">${esc(source)}${detail ? " · " + esc(detail) : ""}</span></span>` +
        `<button type="button" class="btn ghost" data-use="${esc(value)}">Use</button></div>`);
    };
    if (card.kind === "select") {
      const p = card.prefill;
      if (p && p.value) add(p.value, "from the coding", p.detail);
      const g = card.harmonizer_guess;
      if (g && (!p || p.value !== g.value) && (card.answer.options || []).includes(g.value)) {
        add(g.value, g.detail || "guess");
      }
    } else if (card.kind === "column" && card.answer.guess) {
      add(card.answer.guess, "from the column names");
    } else if (card.kind === "roles" && card.prefill && card.prefill.detail) {
      out.push(`<div class="gw-suggest"><span>${esc(card.prefill.detail)}</span></div>`);
    }
    return out.join("");
  }

  // -------------------------------------------------- pane (b): answers
  const options = (list, labels) => list.map((v) =>
    `<option value="${esc(v)}">${esc(labels ? labels(v) : v)}</option>`).join("");

  /* Up to this many fixed answers are shown as buttons, more as a list. */
  const MAX_CHOICES = 4;

  function selectAnswerHtml(card) {
    const field = SLOT_FIELD[card.slot] || "";
    const label = esc(FIELD_LABEL[field] || field);
    const opts = card.answer.options || [];
    if (opts.length <= MAX_CHOICES) {
      return `<div class="gw-answer"><span class="gw-answer-l" id="gw-choice-label">${label}</span>` +
        `<div class="gw-choices" role="group" aria-labelledby="gw-choice-label">` +
        opts.map((v) => `<button type="button" class="chip" data-choice="${esc(v)}" aria-pressed="false">${esc(words(v))}</button>`).join("") +
        `</div></div>`;
    }
    return `<div class="gw-answer"><label for="gw-select">${label}</label>` +
      `<select class="select" id="gw-select"><option value="">Choose…</option>` +
      options(opts, words) + `</select></div>`;
  }

  function choose(value) {
    state.host.querySelectorAll("[data-choice]").forEach((c) => {
      const on = c.dataset.choice === value;
      c.classList.toggle("active", on);
      c.setAttribute("aria-pressed", String(on));
      if (on) c.focus();
    });
    state.touched = true;
  }

  function columnAnswerHtml(card) {
    const cands = card.answer.candidates || [];
    return `<div class="gw-answer"><label for="gw-answer-input">Column name</label>` +
      `<input class="input mono-val" id="gw-answer-input" placeholder="Type or pick a column" autocomplete="off" spellcheck="false">` +
      (cands.length ? `<div class="gw-cands">` + cands.slice(0, 24).map((c) => {
        const stats = c.numeric ? `mean ${c.mean} · ${c.min} to ${c.max}`
          : (c.top || []).slice(0, 3).join(", ");
        return `<button type="button" class="gw-cand${c.guess ? " guess" : ""}" data-cand="${esc(c.name)}">` +
          `<span class="gw-cand-name">${esc(c.name)}</span><span class="gw-dim">${esc(stats)}</span></button>`;
      }).join("") +
        (cands.length > 24 ? `<span class="gw-dim">${cands.length - 24} more columns: type the name.</span>` : "") +
        `</div>` : `<p class="gw-dim">No readable column list for this study: type the column name.</p>`) +
      `</div>`;
  }

  function pairAnswerHtml(card) {
    const all = card.answer.dv_columns || [];
    const free = all.filter((c) => !c.veracity).map((c) => c.name);
    const labelled = all.filter((c) => c.veracity);
    const side = (id, label) =>
      `<div><label for="gw-pair-${id}">${label}</label>` +
      `<select class="select" id="gw-pair-${id}" data-pair="${id}"><option value="">Choose…</option>${options(free)}</select></div>`;
    return `<div class="gw-answer gw-answer-pair">` +
      side("true", "Column about TRUE stories") + side("false", "Column about FALSE stories") +
      (labelled.length ? `<span class="gw-dim">Already labelled: ` +
        labelled.slice(0, 6).map((c) => `${esc(c.name)} (${esc(c.veracity)})`).join(" · ") + `</span>` : "") +
      `<div><button type="button" class="btn ghost" id="gw-confirm-na" title="${esc(card.answer.na_hint || "")}">` +
      `${esc(card.answer.na_label || "This study has no true/false split")}</button></div></div>`;
  }

  function rolesAnswerHtml(card) {
    const obs = card.answer.observed || [];
    if (!obs.length) {
      return `<p class="gw-dim">The data table has no group column with values, so there is nothing to give a role to. ` +
        `Answer “Which column says which group a person was in?” first, or mark this question not applicable.</p>`;
    }
    if ((card.answer.n_values || 0) > obs.length) {
      return `<p class="gw-warning">The group column has ${esc(card.answer.n_values)} different values: ` +
        `too many to be groups. Check which column holds the groups.</p>`;
    }
    return `<div class="gw-answer gw-roles" role="group" aria-label="Role of each group">` + obs.map((o) => {
      const have = o.role && ARM_WORDS[o.role] ? o.role : "";
      const preset = have || o.suggest || "";
      const source = have ? "already recorded" : (o.suggest ? "from the coding"
        : (o.guess ? `without an answer the analysis assumes: ${ARM_WORDS[o.guess].toLowerCase()}` : ""));
      return `<div class="gw-role-row">` +
        `<span class="gw-role-code" title="${esc(o.label || o.code)}">${esc(o.code)}</span>` +
        `<span class="gw-dim">${esc(o.n)} rows</span>` +
        `<select class="select${preset ? " suggested" : ""}" data-role-code="${esc(o.code)}" aria-label="Role of ${esc(o.code)}">` +
        `<option value="">Choose…</option>` +
        ARM_ROLES.map(([v, l, h]) => `<option value="${v}" title="${esc(h)}"${v === preset ? " selected" : ""}>${esc(l)}</option>`).join("") +
        `</select>` +
        (source ? `<span class="gw-role-src${have || o.suggest ? " suggested" : ""}">${esc(source)}</span>` : "") +
        `</div>`;
    }).join("") + `<p class="gw-dim" id="gw-roles-note"></p></div>`;
  }

  function exclusionsAnswerHtml(card) {
    const flags = card.answer.flags || [];
    if (!flags.length) return `<p class="gw-dim">The data table has no check columns: there is nothing to drop.</p>`;
    return `<div class="gw-answer gw-roles">` + flags.map((f) =>
      `<div class="gw-role-row"><span class="gw-role-code">${esc(f.name)}</span>` +
      `<span class="gw-dim">values ${esc((f.top || []).join(", ") || "?")}</span>` +
      `<select class="select" data-flag="${esc(f.name)}" aria-label="Rule for ${esc(f.name)}">` +
      `<option value="">Choose…</option>` +
      `<option value="keep0">Keep rows where it is 0</option>` +
      `<option value="keep1">Keep rows where it is 1</option>` +
      `<option value="na">Not an exclusion</option></select></div>`).join("") +
      `<label for="gw-note-input">Reason (one line)</label>` +
      `<input class="input" id="gw-note-input" placeholder="e.g. drop people who failed the attention check"></div>`;
  }

  function renameAnswerHtml(card) {
    return `<div class="gw-answer"><label for="gw-answer-input">Name of this column</label>` +
      `<input class="input mono-val" id="gw-answer-input" value="${esc(card.uniform_variable || "")}" autocomplete="off" spellcheck="false">` +
      `<label for="gw-note-area">Or a note</label>` +
      `<textarea class="textarea" id="gw-note-area" rows="2" placeholder="What is wrong with this column?"></textarea></div>`;
  }

  function noteAnswerHtml() {
    return `<div class="gw-answer"><label for="gw-note-area">Your note</label>` +
      `<textarea class="textarea" id="gw-note-area" rows="2" placeholder="One line the harmonizer owner can act on"></textarea></div>`;
  }

  function rawAnswerHtml() {
    return `<div class="gw-answer"><label for="gw-raw-role">Kind of column</label>` +
      `<select class="select" id="gw-raw-role"><option value="">Choose…</option>` +
      RAW_ROLES.map(([v, l]) => `<option value="${v}">${l}</option>`).join("") + `</select>` +
      `<label for="gw-raw-uv">Name in the pooled data</label>` +
      `<input class="input mono-val" id="gw-raw-uv" placeholder="e.g. dv_credibility_true_post" autocomplete="off" spellcheck="false"></div>`;
  }

  const ANSWER_HTML = {
    select: selectAnswerHtml, column: columnAnswerHtml, pair: pairAnswerHtml, roles: rolesAnswerHtml,
    exclusions: exclusionsAnswerHtml, rename: renameAnswerHtml, raw: rawAnswerHtml,
  };

  function cardHtml(card) {
    const pend = pendingCards();
    const splittable = card.slot === "S6" || card.slot === "S6cell" || card.kind === "raw";
    const info = [card.hint, card.writes].filter(Boolean);
    return `<div class="gw-card-top">` +
      `<span class="gw-status open">Open</span>` +
      `<span class="gw-card-slot" title="${esc(card.slot || "")}">${esc(card.short)}</span>` +
      `<span class="gw-grow"></span>` +
      `<button type="button" class="btn ghost gw-nav" id="gw-prev" title="Previous question (←)" aria-label="Previous question">‹</button>` +
      `<span class="gw-dim">${state.idx + 1} of ${pend.length}</span>` +
      `<button type="button" class="btn ghost gw-nav" id="gw-next" title="Next question (→)" aria-label="Next question">›</button>` +
      `</div>` +
      `<h4 class="gw-question">${esc(card.question)}</h4>` +
      (card.sub ? `<div class="gw-card-sub">${esc(card.sub)}</div>` : "") +
      (info.length ? `<details class="gw-info"><summary title="${esc(card.auto_detail || "")}">ⓘ About this question</summary>` +
        info.map((t) => `<p>${esc(t)}</p>`).join("") + `</details>` : "") +
      quoteHtml(card) + suggestionsHtml(card) +
      (ANSWER_HTML[card.kind] || noteAnswerHtml)(card) +
      `<div class="gw-actions">` +
      `<button type="button" class="btn" id="gw-confirm">Confirm <kbd>Enter</kbd></button>` +
      (card.kind === "raw" ? "" : `<button type="button" class="btn ghost" id="gw-na">Not applicable <kbd>N</kbd></button>`) +
      `<button type="button" class="btn ghost" id="gw-skip">Skip</button>` +
      (splittable ? `<button type="button" class="btn ghost" id="gw-split" title="Turn one mixed column into a true-side and a false-side column">Split true/false…</button>` : "") +
      `</div>` +
      `<div class="gw-naform" id="gw-naform" hidden>` +
      `<label for="gw-na-reason" id="gw-na-label">Why does this not apply? (one line)</label>` +
      `<input class="input" id="gw-na-reason" autocomplete="off">` +
      `<div class="gw-naform-actions"><button type="button" class="btn" id="gw-na-go">Record “not applicable”</button>` +
      `<button type="button" class="btn ghost" id="gw-na-cancel">Cancel</button></div></div>` +
      (splittable ? `<div class="gw-splitform" id="gw-splitform" hidden><div class="gw-split-grid">` +
        `<label>Participant column<input class="input" id="split-pid" value="pid"></label>` +
        `<label>Values meaning true<input class="input" id="split-true" placeholder="1,true,real"></label>` +
        `<label>Values meaning false<input class="input" id="split-false" placeholder="0,false,fake"></label>` +
        `<label>Source file<input class="input" id="split-file" placeholder="trial-level data file"></label>` +
        `</div><button type="button" class="btn" id="split-add">Stage the split</button></div>` : "") +
      `<div class="gw-decode" id="gw-decode">${decodeHtml()}</div>`;
  }

  function stagedCardHtml(card, entry) {
    return `<div class="gw-answered">` +
      `<span class="gw-status ${entry.staged ? "staged" : "done"}">${entry.staged ? "Not saved yet" : "Saved"}</span>` +
      `<span class="gw-answered-text"><b>${esc(card.short)}</b> ${esc(entry.summary)}` +
      (card.scope === "variable" ? ` <span class="gw-dim">${esc(card.target)}</span>` : "") + `</span>` +
      (entry.staged ? `<button type="button" class="gw-textbtn" data-unstage="${esc(card.id)}">Undo</button>` : "") +
      `</div>`;
  }

  function queuePaneHtml() {
    const parts = [`<div class="gw-pane-h">Open questions</div>`, progressHtml()];
    if (state.data.warning) parts.push(`<div class="gw-warning">${esc(state.data.warning)}</div>`);
    state.queue.filter((c) => state.session[c.id])
      .forEach((c) => parts.push(stagedCardHtml(c, state.session[c.id])));
    const cur = currentCard();
    if (cur) {
      parts.push(`<div class="gw-card" id="gw-current-card">${cardHtml(cur)}</div>`);
    } else if (!state.data.warning) {
      parts.push(`<div class="gw-done-note">` +
        (stagedCount() ? "Every question has an answer. Press Save to write them."
          : "This study has no open questions.") +
        `<br><button type="button" class="btn" id="gw-next-study">Next study →</button></div>`);
    }
    const prev = (state.data.answered || []).slice(0, 40);
    if (prev.length) {
      parts.push(`<details class="gw-more"><summary>${prev.length} answered earlier</summary>` +
        prev.map((a) => `<div class="gw-answered">` +
          `<span class="gw-status ${a.status === "na" ? "na" : "done"}">${a.status === "na" ? "Not applicable" : "Done"}</span>` +
          `<span class="gw-answered-text"><b>${esc(a.short)}</b> ${esc(a.scope === "variable" ? a.target : "")}</span>` +
          (a.coder ? `<span class="gw-dim">${esc(a.coder)}</span>` : "") + `</div>`).join("") + `</details>`);
    }
    if (state.rawCards.length) {
      parts.push(`<details class="gw-more"><summary>${state.rawCards.length} columns not in the pooled data (optional)</summary>` +
        state.rawCards.slice(0, 12).map((c, i) =>
          `<button type="button" class="gw-rawcard-btn" data-rawidx="${i}">${esc(c.target)}</button>`).join("") +
        `</details>`);
    }
    return parts.join("");
  }

  // ------------------------------------ pane (c): pools, slots, data
  function checklistHtml() {
    const items = state.data.checklist || [];
    const pools = state.data.pools || {};
    const pool = (k, label) => {
      const p = pools[k] || {};
      const miss = p.missing && p.missing.length ? " Still missing: " + p.missing.join("; ") + "." : "";
      return `<span class="cv-pool ${p.joins ? "done" : "open"}" title="${esc((p.define || "") + (p.joins ? " This study can enter it." : " Not yet." + miss))}">` +
        `${p.joins ? "✓" : "○"} ${label}</span>`;
    };
    const ex = (pools.excl || {}).state;
    return `<div class="gw-pane-h">Pools</div><div class="gw-pools">` +
      pool("sdt", "signal detection") + pool("did", "pre-post") +
      `<span class="cv-pool ${ex === "applied" ? "done" : (ex === "none" ? "na" : "open")}">` +
      `${ex === "applied" ? "✓ drop rules" : (ex === "none" ? "no checks to drop" : "○ drop rules")}</span></div>` +
      (items.length ? `<div class="gw-pane-h">The ten essential slots</div><div class="gw-checklist">` +
        items.map((it) => {
          const open = pendingCards().filter((c) => it.includes.includes(c.slot)).length;
          const staged = state.queue.some((c) => it.includes.includes(c.slot) && (state.session[c.id] || {}).staged);
          const [cls, text] = open ? ["open", `${open} open`] : staged ? ["staged", "not saved"]
            : it.status === "na" ? ["na", "not applicable"] : ["done", "done"];
          return `<button type="button" class="gw-check ${cls}" data-check-slot="${esc(it.code)}" title="${esc(it.question + "\n" + it.hint + "\n(" + it.includes.join(", ") + ")")}">` +
            `<span class="gw-check-dot"></span><span>${esc(it.short)}</span><span class="gw-check-n">${esc(text)}</span></button>`;
        }).join("") + `</div>` : "");
  }

  function previewHtml() {
    const c = state.context;
    const head = `<div class="gw-pane-h">Data preview</div>`;
    if (state.contextLoading) return head + `<p class="gw-dim"><span class="spinner"></span> Reading the data…</p>`;
    const dp = c && c.dataset_preview;
    if (!dp) return head + `<p class="gw-dim">No readable participant data for this study.</p>`;
    const cls = (col) => (col === dp.highlight ? ' class="hl"' : "");
    const kind = dp.kind === "harmonized" ? "Harmonized table" : (dp.kind === "prepared" ? "Prepared data" : "Original data");
    return head +
      `<div class="gw-dim" title="${esc(dp.file || "")}">${kind} · ${esc(dp.n_rows)} rows × ${esc(dp.n_cols)} columns</div>` +
      `<div class="ctx-tablewrap"><table class="ctx-table"><thead><tr>` +
      (dp.columns || []).map((col) => `<th${cls(col)}>${esc(col)}</th>`).join("") + `</tr></thead><tbody>` +
      (dp.rows || []).map((row) => `<tr>` + (dp.columns || []).map((col, i) =>
        `<td${cls(col)}>${esc(row[i] == null ? "" : row[i])}</td>`).join("") + `</tr>`).join("") +
      `</tbody></table></div>`;
  }

  // ------------------------------------------------------------- chrome
  function headHtml() {
    const n = stagedCount();
    return `<header class="assign-head">` +
      `<b>${esc(state.key || "")}</b>` +
      `<span class="gw-status staged" ${n ? "" : "hidden"}>${n} not saved</span>` +
      `<span class="gw-grow"></span>` +
      (state.undo ? `<button type="button" class="btn ghost" id="assign-undo">Undo last save</button>` : "") +
      `<button type="button" class="btn primary" id="assign-save-all" ${n && !state.busy && !state.locked ? "" : "disabled"}>` +
      `Save${n ? ` (${n})` : ""}</button>` +
      `<button type="button" class="btn ghost" id="gw-head-next">Next study →</button>` +
      `<button type="button" class="btn ghost" id="assign-close">Close</button>` +
      `</header>`;
  }

  function renderHost() {
    const host = state.host;
    if (!host) return;
    if (!state.open || !state.key || !state.data) {
      host.hidden = true;
      host.innerHTML = "";
      return;
    }
    host.hidden = false;
    host.innerHTML = `<section class="assign-ws gw-ws" id="assign-ws" tabindex="-1">${headHtml()}` +
      `<div class="assign-status" id="assign-status" role="status"></div>` +
      `<div class="gw-grid">` +
      `<div class="gw-pane gw-study">${studyPaneHtml()}</div>` +
      `<div class="gw-pane gw-queue" id="gw-queue">${queuePaneHtml()}</div>` +
      `<div class="gw-pane gw-unlock"><div id="gw-slots">${checklistHtml()}</div><div id="gw-preview">${previewHtml()}</div></div>` +
      `</div></section>`;
    if (state.flash) setStatus(state.flash[0], state.flash[1]);
    paintRolesNote();
    paintLock();
  }

  function rerender() {
    const host = state.host;
    if (!host || !state.data) return;
    state.touched = false;
    const head = host.querySelector(".assign-head");
    if (head) head.outerHTML = headHtml();
    const q = host.querySelector("#gw-queue");
    if (q) q.innerHTML = queuePaneHtml();
    const s = host.querySelector("#gw-slots");
    if (s) s.innerHTML = checklistHtml();
    paintRolesNote();
    paintLock();
  }

  function setStatus(msg, kind = "") {
    state.flash = msg ? [msg, kind] : null;
    const el = state.host && state.host.querySelector("#assign-status");
    if (el) { el.textContent = msg || ""; el.className = "assign-status " + kind; }
  }

  // -------------------------------------------------------------- load
  async function loadStudy(key, slot) {
    const token = state.token;
    let walk = null;
    try { walk = await api("api/gapwalk/" + enc(key)); } catch { walk = null; }
    if (token !== state.token) return;
    const fallback = {
      key, counts: { open: 0, answered: 0 }, queue: [], answered: [], checklist: [],
      pools: {}, facts: [], notes: "", raw_targets: [], wide_columns: [],
    };
    if (!walk) {
      state.data = Object.assign(fallback, { warning: "Could not load the questions for this study. Try again." });
    } else if (walk.exists === false) {
      state.data = Object.assign(fallback, walk, { warning: "This study has no dataset folder. Open it in the Coding tab instead." });
    } else {
      state.data = Object.assign(fallback, walk);
      if (walk.warning) state.data.warning = "The coverage table has not been built yet, so there are no questions to show.";
    }
    state.queue = (state.data.queue || []).slice();
    state.rawCards = (state.data.raw_targets || []).map((t) => ({
      id: "raw|" + t.target, slot: "", kind: "raw", scope: "variable", target: t.target,
      question: "What is this column?", short: "Extra column", sub: t.target,
      hint: "This column of the original data is not in the pooled data.",
      uniform_variable: t.uniform_variable || "", original_variable: t.original_variable || t.target,
      artifact: t.artifact || "", item_scope: t.item_scope || "", paper_quotes: [],
    }));
    state.idx = 0;
    if (slot) {
      const i = indexOfSlot(slot);
      if (i >= 0) state.idx = i;
    }
  }

  async function open(key, slot) {
    if (!key) return;
    if (!state.host) mount(document.getElementById("cv-assign-host"));
    if (!state.host) return;
    if (state.open && state.key === key && state.data) {
      // the same study: keep the staged answers, just jump
      const i = slot ? indexOfSlot(slot) : -1;
      if (i >= 0) { state.idx = i; rerender(); fetchContext(); }
      scrollToHost();
      return;
    }
    if (state.open && !(await settleStaged())) return;
    const token = ++state.token;
    Object.assign(state, {
      key, open: true, busy: false, idx: 0, touched: false, session: {},
      context: null, decode: null, data: null, undo: null, flash: null,
    });
    state.host.hidden = false;
    state.host.innerHTML = `<section class="assign-ws gw-ws" id="assign-ws"><header class="assign-head">` +
      `<b>${esc(key)}</b></header><p class="gw-pane"><span class="spinner"></span> Reading the study…</p></section>`;
    await loadStudy(key, slot || "");
    if (token !== state.token) return;    // a newer open() superseded this one
    renderHost();
    fetchContext();
    holdStudyLock(key);
    scrollToHost();
    // the keys act on the card at once, not on the list button just clicked
    state.host.querySelector("#assign-ws")?.focus({ preventScroll: true });
  }

  function scrollToHost() {
    try { state.host.scrollIntoView({ block: "start" }); } catch { /* ignore */ }
  }

  async function close() {
    if (!(await settleStaged())) return;
    releaseStudyLock();
    state.token++;
    Object.assign(state, { open: false, data: null, queue: [], session: {}, context: null, decode: null });
    if (state.host) { state.host.hidden = true; state.host.innerHTML = ""; }
  }

  function nextStudy() {
    const key = window.CSCoverage && window.CSCoverage.next(state.key);
    if (key) open(key, "");
    else toast("No other study in this list has open questions", "ok");
  }

  // ---------------------------------------------------- row construction
  function baseRow(card) {
    return {
      artifact: card.artifact || "*", original_variable: card.original_variable || "",
      item_scope: card.item_scope || "", uniform_variable: card.uniform_variable || "",
      role: "", dv_domain: "", veracity: "", timepoint: "", dv_polarity: "",
      slot_fix: "", source_file: "", evidence: "", note: "", status: "confirmed",
    };
  }

  /* A decision about the whole study: it labels no variable. */
  function studyRow(slot, extra) {
    return Object.assign(baseRow({}), { original_variable: studyColumn(), item_scope: slot }, extra);
  }

  function stage(card, rows, summary) {
    // A per-variable answer names the variable it labels, so the server can
    // refuse it when its original column feeds several variables: only the
    // first of them would be labelled.
    if (card.scope === "variable" && (card.kind === "select" || card.kind === "rename") && card.uniform_variable) {
      rows.forEach((r) => {
        if (!r.target_uniform) r.target_uniform = card.uniform_variable;
        if (!r.original_variable) r.original_variable = card.uniform_variable;
      });
    }
    state.session[card.id] = { rows, summary, staged: true };
    setStatus("");
    rerender();
    fetchContext();
  }

  const val = (sel) => {
    const el = state.host.querySelector(sel);
    return el ? el.value.trim() : "";
  };

  /* {rows, summary} from the card's inputs, or a string saying what is missing. */
  function collectAnswer(card) {
    if (card.kind === "select") {
      const chip = state.host.querySelector("[data-choice].active");
      const value = chip ? chip.dataset.choice : val("#gw-select");
      if (!value) return "Choose an answer first.";
      const row = baseRow(card);
      row[SLOT_FIELD[card.slot]] = value;
      if (card.prefill && card.prefill.value === value) row.note = "confirmed the coding's answer";
      return { rows: [row], summary: words(value) };
    }
    if (card.kind === "column") {
      const col = val("#gw-answer-input");
      if (!col) return "Pick or type a column first.";
      const row = baseRow(card);
      row.uniform_variable = card.slot === "S1" ? "pid" : "condition";
      row.role = card.slot === "S1" ? "id" : "condition";
      row.original_variable = col;
      row.item_scope = "";
      row.note = `${card.slot}: picked from the column list`;
      return { rows: [row], summary: col };
    }
    if (card.kind === "rename") {
      const name = val("#gw-answer-input");
      const note = val("#gw-note-area");
      const renamed = name && name !== card.uniform_variable;
      if (!renamed && !note) return "Change the name or write a note first.";
      const row = baseRow(card);
      if (renamed) row.uniform_variable = name;
      row.note = [renamed ? `rename: ${card.uniform_variable} -> ${name}` : "", note].filter(Boolean).join("; ");
      return { rows: [row], summary: renamed ? `renamed to ${name}` : `note: ${note.slice(0, 80)}` };
    }
    if (card.kind === "pair") {
      const t = val("#gw-pair-true");
      const f = val("#gw-pair-false");
      if (!t && !f) return "Choose the two columns first.";
      if (t === f) return "The true and the false column must differ.";
      const cols = card.answer.dv_columns || [];
      const rows = [[t, "true"], [f, "false"]].filter(([name]) => name).map(([name, ver]) => {
        const meta = cols.find((c) => c.name === name) || {};
        return Object.assign(baseRow({}), {
          uniform_variable: name, original_variable: meta.original_variable || name,
          artifact: meta.artifact || "*", item_scope: meta.item_scope || "", veracity: ver,
          note: `${ver}-side column of the discernment pair`,
        });
      });
      return { rows, summary: `true: ${t || "?"} · false: ${f || "?"}` };
    }
    if (card.kind === "roles") {
      const sels = Array.from(state.host.querySelectorAll("[data-role-code]"));
      if (!sels.length) return "There are no group values to answer for. Use “Not applicable” if that is right.";
      const unset = sels.filter((s) => !s.value).length;
      if (unset) return `Choose a role for every group (${unset} left). Use “Not a group” for leftovers.`;
      const rows = sels.map((s) => studyRow("S3:" + s.dataset.roleCode, {
        original_variable: card.answer.column || studyColumn(), slot_fix: "S3",
        evidence: JSON.stringify({ code: s.dataset.roleCode, role: s.value }),
        note: `group "${s.dataset.roleCode}" is ${s.value}`,
      }));
      return { rows, summary: sels.map((s) => `${s.dataset.roleCode}: ${ARM_WORDS[s.value]}`).join(" · ") };
    }
    if (card.kind === "exclusions") {
      const picked = Array.from(state.host.querySelectorAll("[data-flag]")).filter((s) => s.value);
      if (!picked.length) return "Choose a rule for at least one check column.";
      const reason = val("#gw-note-input");
      const rows = picked.map((s) => studyRow("S9", {
        original_variable: s.dataset.flag,
        evidence: JSON.stringify({ flag: s.dataset.flag, rule: s.value,
          keep: s.value === "keep0" ? "== 0" : (s.value === "keep1" ? "== 1" : ""),
          applies_to: "*", reason: reason || "author exclusion check" }),
        note: `${s.dataset.flag} -> ${s.value}`,
      }));
      return { rows, summary: picked.map((s) => `${s.dataset.flag}: ${s.selectedOptions[0].textContent}`).join(" · ") };
    }
    if (card.kind === "raw") {
      const role = val("#gw-raw-role");
      const uv = val("#gw-raw-uv");
      if (!role || (role !== "other" && !uv)) return "Choose the kind of column and give it a name.";
      const row = baseRow(card);
      row.role = role;
      row.uniform_variable = uv;
      row.note = "mapped an extra column";
      return { rows: [row], summary: `${card.target} → ${uv || role}` };
    }
    const note = val("#gw-note-area");
    if (!note) return "Write a note first.";
    const row = studyRow(card.slot || "S11", { note, evidence: card.slot || "" });
    return { rows: [row], summary: `note: ${note.slice(0, 80)}` };
  }

  // ------------------------------------------------------------- staging
  function confirmCard() {
    const card = currentCard();
    if (!card) return;
    const got = collectAnswer(card);
    if (typeof got === "string") { setStatus(got, "err"); return; }
    stage(card, got.rows, got.summary);
  }

  function unstage(cardId) {
    delete state.session[cardId];
    const i = pendingCards().findIndex((c) => c.id === cardId);
    if (i >= 0) state.idx = i;
    setStatus("Answer removed. Nothing was written.");
    rerender();
    fetchContext();
  }

  function move(step) {
    if (pendingCards().length < 2) return;
    state.idx += step;
    state.decode = null;
    setStatus("");
    rerender();
    fetchContext();
  }

  function openNaForm(label) {
    const form = state.host.querySelector("#gw-naform");
    if (!form) return;
    form.hidden = false;
    if (label) state.host.querySelector("#gw-na-label").textContent = label;
    state.host.querySelector("#gw-na-reason").focus();
  }

  function recordNa() {
    const card = currentCard();
    if (!card) return;
    const reason = val("#gw-na-reason") || "not applicable";
    let rows;
    if (card.kind === "pair") {
      const cols = card.answer.dv_columns || [];
      rows = (card.answer.confirm_na_targets || []).map((uv) => {
        const meta = cols.find((c) => c.name === uv) || {};
        return Object.assign(baseRow({}), {
          uniform_variable: uv, original_variable: meta.original_variable || uv,
          artifact: meta.artifact || "*", item_scope: meta.item_scope || "",
          role: "na", slot_fix: "na:S6", note: reason,
        });
      });
      rows.push(studyRow("S6cell", { role: "na", slot_fix: "S6cell", note: reason }));
    } else if (card.scope === "variable") {
      const row = baseRow(card);
      row.original_variable = row.original_variable || card.uniform_variable;
      row.role = "na";
      row.slot_fix = "na:" + card.slot;
      row.note = reason;
      rows = [row];
    } else {
      rows = [studyRow(card.slot, { role: "na", slot_fix: card.slot, note: reason })];
    }
    stage(card, rows, `not applicable: ${reason}`);
  }

  function addSplit() {
    const card = currentCard();
    if (!card) return;
    const t = val("#split-true");
    const f = val("#split-false");
    if (!t || !f) { setStatus("Enter the values meaning true and the values meaning false.", "err"); return; }
    const row = baseRow(card);
    row.slot_fix = "veracity_split";
    row.source_file = val("#split-file");
    row.evidence = JSON.stringify({ pid_col: val("#split-pid") || "pid", true_values: t, false_values: f });
    row.note = "split into a true and a false column by item list";
    stage(card, [row], `split: ${t} vs ${f}`);
  }

  function paintRolesNote() {
    const note = state.host && state.host.querySelector("#gw-roles-note");
    if (!note) return;
    const roles = Array.from(state.host.querySelectorAll("[data-role-code]")).map((s) => s.value);
    const missing = roles.every(Boolean) &&
      !(roles.includes("intervention") && roles.some((r) => r === "control" || r === "active_control"));
    note.textContent = missing
      ? "Without both an intervention and a control group the analysis cannot compare this study." : "";
  }

  // ------------------------------------------------------------- online lock
  /* The workspace writes the study's shared files, so an online project holds
     an edit lock while it is open.  Local projects have no lock layer. */
  const LOCK_OFF = "#assign-save-all";
  const lockHost = () => state.host && state.host.querySelector("#assign-ws");

  function paintLock() {
    const C = window.CSOnline;
    const host = lockHost();
    if (!host) return;
    if (!C || !C.active() || !state.locked) {
      if (C) C.locks.clearNotice(host, LOCK_OFF);
      return;
    }
    C.locks.notice(host, state.key || "", state.locked.holder || {}, LOCK_OFF);
    const btn = host.querySelector("#assign-save-all");
    if (btn) btn.disabled = true;
  }

  async function holdStudyLock(key) {
    const C = window.CSOnline;
    if (!C || !C.active() || !key) { state.lockKey = ""; state.locked = null; return; }
    if (state.lockKey === key) return;
    if (state.lockKey) C.locks.end(state.lockKey, {});
    state.lockKey = key;
    const r = await C.locks.begin(key, { task: "harmonize", host: lockHost(), disable: LOCK_OFF });
    state.locked = r.ok ? null : r;
    paintLock();
  }

  function releaseStudyLock() {
    const C = window.CSOnline;
    if (C && state.lockKey) C.locks.end(state.lockKey, { host: lockHost(), disable: LOCK_OFF });
    state.lockKey = "";
    state.locked = null;
  }

  function lockedNow() {
    if (!state.locked) return false;
    toast("This study is locked", "err",
      `Locked by ${state.locked.who || "another coder"}: answers cannot be saved until the lock is released.`);
    return true;
  }

  // ------------------------------------------------------------- save
  async function post(path, body) {
    const resp = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    let r = null;
    try { r = await resp.json(); } catch { r = null; }
    if (!resp.ok || !r || r.ok === false) {
      const errs = (r && r.errors && r.errors.length) ? r.errors : [(r && r.error) || `HTTP ${resp.status}`];
      throw new Error(errs.join(" · "));
    }
    return r;
  }

  async function reloadAfterWrite() {
    state.session = {};
    await loadStudy(state.key, "");
    renderHost();
    fetchContext();
    window.CSCoverage?.reload();
  }

  async function saveAll() {
    const rows = stagedRows();
    if (!rows.length || state.busy || lockedNow()) return false;
    const coder = await ensureCoder();
    if (!coder) { setStatus("Not saved: a coder name is needed.", "err"); return false; }
    state.busy = true;
    rerender();
    setStatus("Saving…");
    const token = state.token;
    try {
      const n = stagedCount();
      const r = await post("api/assignments/" + enc(state.key), { coder, assignments: rows });
      state.busy = false;
      if (token !== state.token) return false;
      const warns = r.warnings || [];
      state.undo = r.undo_token ? { token: r.undo_token } : null;
      await reloadAfterWrite();
      setStatus(`Saved ${n} ${n === 1 ? "answer" : "answers"} as ${coder}; ${r.changes} ${r.changes === 1 ? "change" : "changes"} to the study's data.` +
        (r.conflicts ? ` ${r.conflicts} disagreed with an existing label and were not applied.` : "") +
        (warns.length ? ` Note: ${warns.join(" · ")}` : ""),
        warns.length || r.conflicts ? "err" : "ok");
      return true;
    } catch (e) {
      state.busy = false;
      if (token !== state.token) return false;
      rerender();
      setStatus("Save failed: " + String(e.message || e), "err");
      toast("Save failed", "err", String(e.message || e));
      return false;
    }
  }

  async function undoSave() {
    if (!state.undo || state.busy || lockedNow()) return;
    if (!(await settleStaged())) return;
    state.busy = true;
    try {
      await post(`api/assignments/${enc(state.key)}/undo`, { token: state.undo.token, coder: readCoder() });
      state.undo = null;
      await reloadAfterWrite();
      setStatus("Last save undone: the files are as they were before.", "ok");
    } catch (e) {
      setStatus("Undo failed: " + String(e.message || e), "err");
      toast("Undo failed", "err", String(e.message || e));
    }
    state.busy = false;
    rerender();
  }

  // ------------------------------------------------------------- context
  function paintPreview() {
    const el = state.host && state.host.querySelector("#gw-preview");
    if (el) el.innerHTML = previewHtml();
  }

  function fetchContext(highlight) {
    const key = state.key;
    if (!key || !state.data) return;
    const card = currentCard();
    state.contextLoading = !state.context;
    paintPreview();
    const qs = new URLSearchParams({
      var: highlight || (card && card.original_variable) || "",
      uniform: (card && card.uniform_variable) || "", artifact: (card && card.artifact) || "",
    });
    const token = state.token;
    api(`api/rawvar/${enc(key)}?${qs}`)
      .then((d) => { if (token === state.token) state.context = d; })
      .catch(() => { if (token === state.token) state.context = {}; })
      .finally(() => {
        if (token !== state.token) return;
        state.contextLoading = false;
        paintPreview();
      });
  }

  let decodeTimer = null;
  function decodePreview(name) {
    const card = currentCard();
    clearTimeout(decodeTimer);
    const token = state.token;
    decodeTimer = setTimeout(() => {
      const qs = new URLSearchParams({ name, original: (card && card.original_variable) || "" });
      api("api/harmonizer/decode?" + qs)
        .then((d) => { if (token === state.token) state.decode = name ? d : null; })
        .catch(() => { if (token === state.token) state.decode = null; })
        .finally(() => {
          const box = state.host && state.host.querySelector("#gw-decode");
          if (box) box.innerHTML = decodeHtml();
        });
    }, 200);
  }

  function decodeHtml() {
    const d = state.decode;
    if (!d) return "";
    const parts = [["measures", d.domain], ["stories", d.veracity], ["when", d.timepoint], ["direction", d.polarity]]
      .filter(([, v]) => v).map(([k, v]) => `${k}: <b>${esc(words(v))}</b>`);
    return parts.length ? `<span class="gw-dim">The name implies</span> ${parts.join(" · ")}` : "";
  }

  // --------------------------------------------------------- pdf viewer
  function openPdfAtQuote(quoteText) {
    const key = state.key;
    // the coding view owns the rendered PDF: switch there, then find the page
    document.querySelector('.viewtab[data-view="coding"]')?.click();
    const go = (page) => window.dispatchEvent(new CustomEvent("cs:open-paper", {
      detail: { key, pdf: true, page: page || 1 },
    }));
    // a long phrase often spans a PDF line break: try shorter ones too
    const w = (quoteText || "").replace(/[^\w\s']/g, " ").split(/\s+/).filter((x) => x.length > 3);
    const phrases = [w.slice(0, 5).join(" "), w.slice(0, 3).join(" "), w.slice(-3).join(" ")].filter(Boolean);
    const tryAt = (i) => {
      if (i >= phrases.length) { go(1); return; }
      api(`api/pdfsearch/${enc(key)}?q=${enc(phrases[i])}`)
        .then((d) => { if (d && d.hits && d.hits.length) go(d.hits[0].page); else tryAt(i + 1); })
        .catch(() => tryAt(i + 1));
    };
    tryAt(0);
  }

  // ------------------------------------------------------------- wiring
  const CLICKS = {
    "assign-close": close,
    "assign-save-all": saveAll,
    "assign-undo": undoSave,
    "gw-head-next": nextStudy,
    "gw-next-study": nextStudy,
    "gw-confirm": confirmCard,
    "gw-na": () => openNaForm(),
    "gw-na-go": recordNa,
    "gw-na-cancel": () => { state.host.querySelector("#gw-naform").hidden = true; },
    "gw-confirm-na": () => openNaForm("This study has no true/false split. Why? (one line)"),
    "gw-skip": () => {
      if (pendingCards().length < 2) { nextStudy(); return; }
      move(1);
    },
    "gw-prev": () => move(-1),
    "gw-next": () => move(1),
    "gw-split": () => { const f = state.host.querySelector("#gw-splitform"); f.hidden = !f.hidden; },
    "split-add": addSplit,
    "gw-open-pdf": () => window.dispatchEvent(new CustomEvent("cs:open-paper", { detail: { key: state.key, pdf: true } })),
    "gw-open-coding": () => {
      document.querySelector('.viewtab[data-view="coding"]')?.click();
      window.dispatchEvent(new CustomEvent("cs:open-paper", { detail: { key: state.key } }));
    },
  };

  function onClick(e) {
    const b = e.target.closest("button");
    if (!b) return;
    if (CLICKS[b.id]) { CLICKS[b.id](); return; }
    if (b.dataset.unstage) { unstage(b.dataset.unstage); return; }
    if (b.dataset.choice) { choose(b.dataset.choice); return; }
    if (b.dataset.use && state.host.querySelector("[data-choice]")) { choose(b.dataset.use); return; }
    if (b.dataset.use) {
      const el = state.host.querySelector("#gw-select, #gw-answer-input");
      if (el) {
        el.value = b.dataset.use;
        state.touched = true;
        el.focus();
        if (el.id === "gw-answer-input") fetchContext(b.dataset.use);
      }
      return;
    }
    if (b.dataset.cand) {
      const inp = state.host.querySelector("#gw-answer-input");
      if (inp) { inp.value = b.dataset.cand; state.touched = true; fetchContext(b.dataset.cand); }
      return;
    }
    if (b.dataset.quote) { openPdfAtQuote(b.dataset.quote); return; }
    if (b.dataset.checkSlot) {
      const i = indexOfSlot(b.dataset.checkSlot);
      if (i < 0) { toast("No open question for this slot", "ok"); return; }
      state.idx = i;
      rerender();
      fetchContext();
      return;
    }
    if (b.dataset.rawidx != null) {
      const [card] = state.rawCards.splice(Number(b.dataset.rawidx), 1);
      if (card) {
        state.queue.push(card);
        state.idx = pendingCards().length - 1;
        rerender();
        fetchContext();
      }
    }
  }

  function onKey(e) {
    const view = document.getElementById("view-coverage");
    if (!state.open || !view || view.hidden || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    if (document.querySelector("dialog[open]")) return;
    const t = e.target;
    const inHost = state.host.contains(t);
    if (!inHost && t !== document.body) return;
    const tag = t.tagName;
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    if (e.key === "Enter") {
      // on the chosen answer button Enter confirms; on any other button it presses it
      const chosen = t.dataset.choice !== undefined && t.classList.contains("active");
      if ((tag === "BUTTON" && !chosen) || tag === "SUMMARY" || tag === "A" || (tag === "TEXTAREA" && e.shiftKey)) return;
      e.preventDefault();
      if (t.id === "gw-na-reason") recordNa();
      else if (t.id && t.id.startsWith("split-")) addSplit();
      else if (state.touched) confirmCard();
      else if (currentCard()) setStatus("Enter confirms only an answer you chose yourself. Choose one, or press Confirm.", "err");
    } else if (!typing && (e.key === "n" || e.key === "N")) {
      const card = currentCard();
      if (card && card.kind !== "raw") { e.preventDefault(); openNaForm(); }
    } else if (!typing && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      e.preventDefault();
      move(e.key === "ArrowLeft" ? -1 : 1);
    } else if (e.key === "Escape") {
      const form = state.host.querySelector("#gw-naform");
      if (form && !form.hidden) { e.preventDefault(); form.hidden = true; }
    }
  }

  function attachHost() {
    const host = state.host;
    if (!host || host.__csAssignWired) return;
    host.__csAssignWired = true;
    host.addEventListener("click", onClick);
    host.addEventListener("change", (e) => {
      const s = e.target;
      if (!s || s.tagName !== "SELECT") return;
      state.touched = true;
      if (s.dataset.roleCode !== undefined) {
        s.classList.remove("suggested");
        paintRolesNote();
      }
    });
    let ctxTimer = null;
    host.addEventListener("input", (e) => {
      const t = e.target;
      if (!t || !t.id) return;
      state.touched = true;
      if (t.id === "gw-answer-input" || t.id === "gw-raw-uv") {
        clearTimeout(ctxTimer);
        ctxTimer = setTimeout(() => fetchContext(t.value.trim()), 400);
        decodePreview(t.value.trim());
      }
    });
  }

  function mount(el) {
    if (!el) return;
    if (!state.host) {
      document.addEventListener("keydown", onKey);
      window.addEventListener("beforeunload", (e) => {
        if (stagedCount()) { e.preventDefault(); e.returnValue = ""; }
      });
    }
    state.host = el;
    attachHost();
  }

  // The tab owns the workspace's lifetime: the study's edit lock is held only
  // while the tab is on screen.
  function onView(on) {
    if (!on) { releaseStudyLock(); return; }
    if (state.open && state.key) holdStudyLock(state.key);
  }

  window.CSAssign = { open, close, mount, onView };
})();
