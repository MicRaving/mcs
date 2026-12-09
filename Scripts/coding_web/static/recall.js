/* ============================================================
   Coding Studio - Screening tab: "Recall check"

   A blind check of what the abstract screener excluded.  Three modes sit in
   the Screening tab's left pane:

     Abstracts       the normal queue (screening.js)
     Recall check    records the screener excluded, in this person's own
                     random order; no rank, score, stratum or screener
                     verdict is ever sent here.  Answer include / unsure /
                     exclude (Y / U / N), optionally with a reason.
     Results         owner only: the miss rate per stratum, overall, the
                     recall, and the records a person would let through.

   Answers are the coder's own, kept apart from their normal screening
   (Screening/recall - <Tag>.json); the AI verdict is never touched.
   Routes: routes_recall.py.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, toast } = window.CS;

  const S = {
    mode: "abstracts", status: null, rows: [], filter: "all", pos: -1, cur: null,
    coder: "", seq: 0, results: null, loaded: false,
  };
  const OPT = { include: ["Include", "yes", "Y"], unsure: ["Unsure", "unsure", "U"], exclude: ["Exclude", "no", "N"] };
  const STRATUM = { top: "Top-ranked exclusions", high: "Random sample, upper score band",
    middle: "Random sample, middle score band", low: "Random sample, lower score band" };
  const stratumName = (s) => STRATUM[s] || (s.startsWith("only_") ? `Excluded only on ${s.slice(5)}` : s);
  const pct = (v, d = 2) => (v == null ? "-" : `${(100 * v).toFixed(d)} %`);
  const n = (v) => Number(v || 0).toLocaleString("en-US");
  const coderName = () => (($("#coder-input") || {}).value || window.localStorage.getItem("cs.coder") || "").trim();
  const onScreening = () => window.CS.currentView && window.CS.currentView() === "screening";

  async function get(url) {
    const r = await fetch(url);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || d.message || `HTTP ${r.status}`);
    return d;
  }

  /* ------------------------------------------------------------ modes */
  function applyMode() {
    const screening = $("#view-screening");
    const recall = $("#view-recall");
    if (!screening || !recall) return;
    const on = onScreening();
    const checking = on && S.mode !== "abstracts";
    screening.hidden = !on || checking;
    recall.hidden = !checking;
    document.body.classList.toggle("recall-mode", checking);
    recall.classList.toggle("showing-results", checking && S.mode === "results");
    $$(".recall-mode-btn").forEach((b) => {
      const active = b.dataset.rmode === S.mode;
      b.classList.toggle("active", active);
      b.setAttribute("aria-pressed", String(active));
    });
    if (checking) refresh();
  }

  function setMode(mode) {
    S.mode = mode;
    try { localStorage.setItem("cs.recallMode", mode); } catch { /* ignore */ }
    applyMode();
  }

  /* ------------------------------------------------------------ loading */
  async function refresh() {
    const coder = coderName();
    const seq = ++S.seq;
    S.coder = coder;
    let status;
    try {
      status = await get(`api/recall/status?coder=${encodeURIComponent(coder)}`);
    } catch (err) {
      return showMessage(`The Recall check could not be loaded: ${err.message || err}`);
    }
    if (seq !== S.seq) return;
    S.status = status;
    $$(".recall-mode-btn[data-rmode='results']").forEach((b) => { b.hidden = !status.owner; });
    if (S.mode === "results" && !status.owner) { S.mode = "check"; applyMode(); return; }
    if (!status.available) return showMessage(status.why);
    if (S.mode === "results") return loadResults();
    if (status.problem) showProblem(status.problem);
    let list;
    try {
      list = await get(`api/recall/list?coder=${encodeURIComponent(coder)}`);
    } catch (err) {
      return showMessage(String(err.message || err));
    }
    if (seq !== S.seq) return;
    S.rows = list.rows;
    S.loaded = true;
    renderList();
    if (S.pos < 0 || !S.rows[S.pos]) S.pos = Math.max(0, S.rows.findIndex((r) => !r.d));
    if (S.rows.length) await open(S.pos);
  }

  function showMessage(text) {
    $("#recall-list").innerHTML = "";
    $("#recall-progress").textContent = "";
    $("#recall-form").innerHTML = `<div class="screen-blind-note">${esc(text)}</div>`;
    $("#recall-viewer").innerHTML = "";
    $("#recall-pos").textContent = "-";
  }

  function showProblem(text) {
    $("#recall-form").innerHTML = `<div class="screen-warn">${esc(text)}</div>`;
  }

  const visible = () => S.rows.map((r, i) => [r, i]).filter(([r]) =>
    S.filter === "all" || (S.filter === "todo" ? !r.d : !!r.d));

  function progress() {
    const done = S.rows.filter((r) => r.d).length;
    $("#recall-progress").innerHTML = `<b>${n(done)}</b> of ${n(S.rows.length)} checked` +
      `<div class="screen-bar"><i style="width:${S.rows.length ? (100 * done / S.rows.length) : 0}%"></i></div>`;
    $("#recall-pos").textContent = `${n(done)} / ${n(S.rows.length)} checked`;
  }

  function renderList() {
    progress();
    const host = $("#recall-list");
    const rows = visible();
    if (!rows.length) {
      host.innerHTML = `<div class="empty"><b>${S.filter === "todo" ? "Everything is checked" : "Nothing to show"}</b></div>`;
      return;
    }
    const around = rows.findIndex(([, i]) => i === S.pos);
    const start = Math.max(0, around - 60);
    host.innerHTML = rows.slice(start, start + 200).map(([r, i]) =>
      `<button type="button" class="paper-item screen-item${i === S.pos ? " active" : ""}" data-i="${i}">` +
      `<span class="dot${r.d ? " coded" : ""}"></span><div class="meta">` +
      `<div class="k">${esc(r.t || r.i)}</div>` +
      `<div class="m"><span class="idx">${i + 1}</span><span>${esc([r.a, r.y].filter(Boolean).join(" · "))}</span></div>` +
      (r.d ? `<div class="s-badges"><span class="s-badge human ${r.d === "include" ? "inc" : r.d === "exclude" ? "exc" : "unsure"}">you: ${esc(r.d)}</span></div>` : "") +
      `</div></button>`).join("");
    host.querySelector(".screen-item.active")?.scrollIntoView({ block: "nearest" });
  }

  /* ------------------------------------------------------------ one record */
  async function open(i) {
    const row = S.rows[i];
    if (!row) return;
    S.pos = i;
    renderList();
    const seq = ++S.seq;
    let d;
    try {
      d = await get(`api/recall/record/${encodeURIComponent(row.i)}?coder=${encodeURIComponent(S.coder)}`);
    } catch (err) {
      return showMessage(String(err.message || err));
    }
    if (seq !== S.seq) return;
    S.cur = d.record;
    renderRecord(d.record, d.decision);
  }

  function renderRecord(rec, dec) {
    const sub = [rec.authors, rec.year, rec.doi].filter(Boolean).join(" · ");
    const opts = Object.entries(OPT).map(([v, [label, cls, key]]) =>
      `<button type="button" class="crit-opt${dec.verdict === v ? ` active v-${cls}` : ""}" data-v="${v}">${label} <span class="kbd">${key}</span></button>`).join("");
    $("#recall-form").innerHTML =
      `<div class="screen-head"><div class="screen-title">${esc(rec.title)}</div><div class="screen-sub">${esc(sub)}</div></div>` +
      `<p class="screen-ai-note">The abstract screener excluded every record in this check. You do not see its verdict, ` +
      `its reasons or any ranking. Judge title and abstract against the abstract criteria.</p>` +
      `<div class="screen-crit focus"><div class="crit-head"><span class="crit-title">Should this record go on to full text?</span></div>` +
      `<div class="crit-inst">Include or Unsure sends it on; Exclude would also have excluded it. Open the full text only where the abstract cannot decide.</div>` +
      `<div class="crit-opts">${opts}</div>` +
      `<div class="crit-fields"><input class="input crit-ratio" id="recall-reason" maxlength="1000" placeholder="Reason (optional)" value="${esc(dec.reason || "")}"></div></div>` +
      `<p class="screen-keys"><span class="kbd">Y</span> include · <span class="kbd">U</span> unsure · <span class="kbd">N</span> exclude · ` +
      `<span class="kbd">Alt+↓</span> / <span class="kbd">Alt+↑</span> next / previous · <span class="kbd">Ctrl+J</span> next unchecked</p>`;
    $("#recall-viewer").innerHTML =
      `<div class="screen-abstract"><span class="screen-abs-label">Abstract</span>${rec.abstract ? esc(rec.abstract) : "(no abstract)"}</div>`;
  }

  async function answer(verdict) {
    const row = S.rows[S.pos];
    if (!row || !S.cur) return;
    const coder = coderName();
    if (!coder) { toast("Enter your coder name first", "err"); $("#coder-input")?.focus(); return; }
    const reason = ($("#recall-reason") || {}).value || "";
    try {
      const r = await fetch("api/recall/decision", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ coder, id: row.i, verdict, reason }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || d.ok === false) throw new Error(d.error || `HTTP ${r.status}`);
    } catch (err) {
      toast("Could not save the answer", "err", String(err.message || err));
      return;
    }
    row.d = verdict;
    renderList();
    if (verdict) next({ unchecked: true });
    else renderRecord(S.cur, { verdict: "", reason });
  }

  function next({ unchecked = false, step = 1 } = {}) {
    const total = S.rows.length;
    for (let k = 1; k <= total; k += 1) {
      const i = (S.pos + step * k + total * 2) % total;
      if (!unchecked || !S.rows[i].d) return open(i);
    }
    if (unchecked) toast("Everything is checked", "ok");
  }

  /* ------------------------------------------------------------ results (owner) */
  async function loadResults() {
    const host = $("#recall-results");
    host.innerHTML = `<p class="records-muted"><span class="spinner"></span> Counting…</p>`;
    let d;
    try {
      d = await get("api/recall/results");
    } catch (err) {
      host.innerHTML = `<p class="records-error">${esc(err.message || err)}</p>`;
      return;
    }
    S.results = d;
    renderResults();
  }

  function estimateTable(e, strata) {
    const rows = Object.entries(e.strata).filter(([, s]) => s.size).map(([name, s]) =>
      `<tr><td>${esc(stratumName(name))}</td><td class="num">${n(s.size)}</td><td class="num">${n(s.checked)}</td>` +
      `<td class="num">${n(s.misses)}</td><td class="num">${pct(s.miss_rate)}</td><td class="num">${pct(s.upper_95)}</td></tr>`).join("");
    const a = e.all_exclusions;
    const total = a
      ? `<tr class="total"><td>All exclusions</td><td class="num">${n(a.size)}</td><td class="num">${n(e.checked)}</td>` +
        `<td class="num">${n(e.misses_found)}</td><td class="num">${pct(a.miss_rate)}</td><td class="num">${pct(a.upper_95)}</td></tr>`
      : "";
    return `<div class="records-table"><table><thead><tr><th>Group</th><th class="num">Records</th><th class="num">Checked</th>` +
      `<th class="num">Should have gone on</th><th class="num">Miss rate</th><th class="num">Upper 95 %</th></tr></thead><tbody>${rows}${total}</tbody></table></div>`;
  }

  function renderResults() {
    const host = $("#recall-results");
    const d = S.results;
    if (!d.available) { host.innerHTML = `<p class="records-muted">${esc(d.why || "No Recall check yet.")}</p>`; return; }
    if (!d.raters.length) {
      host.innerHTML = `<h2>Results</h2><p class="records-muted">Nobody has checked a record yet. ` +
        `Screeners find the check under Screening, Recall check. ${n(d.total)} records are listed.</p>`;
      return;
    }
    const mine = S.rater && d.raters.find((r) => r.rater === S.rater) ? S.rater : d.raters[0].rater;
    S.rater = mine;
    const r = d.raters.find((x) => x.rater === mine);
    const a = r.estimate.all_exclusions;
    const pick = d.raters.length > 1
      ? `<label class="recall-rater">Checked by <select class="select" id="recall-rater">${d.raters.map((x) =>
        `<option value="${esc(x.rater)}"${x.rater === mine ? " selected" : ""}>${esc(x.rater)} (${n(x.checked)} of ${n(d.total)})</option>`).join("")}</select></label>`
      : `<p class="records-muted">Checked by ${esc(mine)}: ${n(r.checked)} of ${n(d.total)} records. The estimate rests on this one person.</p>`;
    const head = a
      ? `<div class="recall-kpis"><div><b>${pct(a.miss_rate)}</b><span>estimated miss rate of the exclusions (upper 95 % bound ${pct(a.upper_95)})</span></div>` +
        `<div><b>${pct(a.recall, 1)}</b><span>screening recall (lower 95 % bound ${pct(a.recall_lower_95, 1)})</span></div>` +
        `<div><b>${n(Math.round(a.missed_records))}</b><span>records probably missed (at most ${n(Math.round(a.missed_records_upper_95))})</span></div></div>`
      : `<p class="records-warn">No overall estimate yet: ${mine} has to check some records of every group first.</p>`;
    const list = r.candidates.map((c) =>
      `<tr><td><b>${esc(c.title)}</b><small>${esc([c.authors, c.year, c.doi].filter(Boolean).join(" · "))}</small></td>` +
      `<td>${esc(c.verdict)}</td><td>${esc(stratumName(c.stratum))}</td><td>${esc(c.reason)}</td></tr>`).join("");
    host.innerHTML = `<h2>Recall check: results</h2>${pick}${head}${estimateTable(r.estimate)}` +
      `<p class="records-muted">Upper bounds are one-sided 95 % Clopper-Pearson bounds. Groups checked in full have no bound beyond their count. ` +
      `${esc(d.screener)} is the screener being checked${d.auc != null ? `; the ranking classifier's cross-validated AUC is ${d.auc}` : ""}.</p>` +
      `<h3>Records ${esc(mine)} would let through (${n(r.candidates.length)})</h3>` +
      (r.candidates.length
        ? `<div class="records-table"><table><thead><tr><th>Record</th><th>Answer</th><th>Group</th><th>Reason</th></tr></thead><tbody>${list}</tbody></table></div>` +
          `<p><button class="btn" type="button" id="recall-csv">Download as CSV</button> ` +
          `<span class="records-muted">These are candidates for full-text screening.</span></p>`
        : `<p class="records-muted">None so far.</p>`);
  }

  function downloadCandidates() {
    const r = S.results.raters.find((x) => x.rater === S.rater);
    if (!r) return;
    const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = ["record_id,title,authors,year,doi,answer,group,reason"].concat(r.candidates.map((c) =>
      [c.id, c.title, c.authors, c.year, c.doi, c.verdict, c.stratum, c.reason].map(cell).join(","))).join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" }));
    a.download = `recall_check_candidates_${S.rater}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  /* ------------------------------------------------------------ wiring */
  function init() {
    try { S.mode = localStorage.getItem("cs.recallMode") || "abstracts"; } catch { /* ignore */ }
    $$(".recall-mode-btn").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.rmode)));
    $("#recall-list")?.addEventListener("click", (e) => {
      const item = e.target.closest(".screen-item");
      if (item) open(Number(item.dataset.i));
    });
    $("#recall-filters")?.addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      S.filter = chip.dataset.rfilter;
      $$("#recall-filters .chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderList();
    });
    $("#recall-form")?.addEventListener("click", (e) => {
      const b = e.target.closest(".crit-opt");
      if (b) answer(b.dataset.v === (S.rows[S.pos] || {}).d ? "" : b.dataset.v);
    });
    $("#recall-form")?.addEventListener("change", (e) => {
      // a reason typed after the answer is saved with it
      if (e.target.id === "recall-reason" && (S.rows[S.pos] || {}).d) {
        const v = S.rows[S.pos].d;
        const pos = S.pos;
        answer(v).then(() => { if (S.pos !== pos) open(pos); });
      }
    });
    $("#recall-results")?.addEventListener("click", (e) => { if (e.target.id === "recall-csv") downloadCandidates(); });
    $("#recall-results")?.addEventListener("change", (e) => {
      if (e.target.id === "recall-rater") { S.rater = e.target.value; renderResults(); }
    });
    window.addEventListener("cs:coder", () => { if (S.mode !== "abstracts" && onScreening()) refresh(); });
    document.addEventListener("cs:view", () => applyMode());
    window.addEventListener("keydown", (e) => {
      const view = $("#view-recall");
      if (!view || view.hidden || S.mode !== "check" || e.repeat) return;
      if (document.querySelector("dialog[open]")) return;
      const typing = e.target.matches && e.target.matches("input, textarea, select");
      if (e.altKey && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        e.preventDefault();
        next({ step: e.key === "ArrowDown" ? 1 : -1 });
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") {
        e.preventDefault();
        next({ unchecked: true });
      } else if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const v = { y: "include", u: "unsure", n: "exclude" }[e.key.toLowerCase()];
        if (v) { e.preventDefault(); answer(v); }
      }
    }, true);
    applyMode();
  }

  window.CSRecall = { setMode, refresh };
  if (document.readyState === "complete") init();
  else window.addEventListener("load", init);
})();
