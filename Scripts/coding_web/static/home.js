/* ============================================================
   CodingStudio — Home tab
   "Project overview": the open project, the next paper to code, where
   each stage of the review stands and what is waiting for a person.
   The other projects are behind "Switch project", the instructions
   behind "Help".

   The back end is built in parallel; this file codes against exactly
   this contract:

     GET  /api/projects
          -> { "current": "<the active project root>",
               "projects": [ { "path": "<abs path>", "name": "<folder name>",
                               "scheme": "<scheme name or ''>",
                               "label": "<scheme label or ''>",
                               "papers": 0, "last_opened": "<ISO or ''>",
                               "exists": true } ] }

     GET  /api/overview
          -> { "ok": true, "project": { "name", "path", "scheme" } | null,
               "data": { stage numbers, "needs": [...] } | null,
               "computing": bool }      (cached; counted in the background)

     POST /api/project/recent   { "path": "<abs path>" }
          -> { "ok": true, "projects": [ ...same shape... ] }

     POST /api/project/new      { "name": "My study", "parent": "<folder>",
                                  "template": "blank" | "copy" | "scheme:<id>" }
          -> { "ok": true, "root": "<the new project root>",
               "project": { ...same shape as an entry... } }
          -> 400 { "ok": false, "error": "<why>" }

     GET  /static/docs/index.json   -> { "docs": [ { "id": "...",
                                       "title": "...", "summary": "..." } ] }
     GET  /static/docs/<id>.md      -> the markdown of that instruction

   Switching the open project uses POST /api/root (routes_core.py);
   the "choose a folder" dialog that already exists does the same.
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, api, toast, safeGet } = window.CS;
  const icon = window.CS.svg;

  function num(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "-";
    // the app speaks English: group thousands the same way everywhere
    return v.toLocaleString("en-US");
  }
  const plural = (n, one, many) => `${num(n)} ${Number(n) === 1 ? one : many}`;

  const state = {
    projects: [],   // the recent projects, as the back end reports them
    current: "",    // the active project root
    available: true, // false when the back end has no /api/projects yet
    loading: false,  // a request is in flight (the buttons wait)
    fetching: false, // the project list is being fetched
    dialogIsMine: false,  // the app opened no dialog, so this view owns it
    overviewTimer: null,
    nextTimer: null,
    nextKey: "",     // the paper "Continue" opens
    docs: [],        // the instruction index
    docsError: "",
    docId: "",       // the instruction on screen
    docText: {},     // id -> rendered markdown
  };

  /* ------------------------------------------------------------ helpers */

  /* CS.api throws on a non-2xx answer, but /api/project/new answers a 400
     with a readable reason, so the body has to be read either way. */
  async function postJson(path, body) {
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await r.json(); } catch { /* no body */ }
    return { ok: r.ok, status: r.status, data: data || {} };
  }

  /* the folder that holds <path> */
  function parentOf(path) {
    const p = String(path || "").replace(/[\\/]+$/, "");
    const i = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
    if (i < 0) return "";
    if (i === 2 && p[1] === ":") return p.slice(0, 3);   // C:\Users -> C:\
    return p.slice(0, i);
  }

  /* the last folder of a path */
  function nameOf(path) {
    const p = String(path || "").replace(/[\\/]+$/, "");
    const i = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
    return i >= 0 ? p.slice(i + 1) : p;
  }

  /* Windows paths are case-insensitive, and the back end may answer with a
     different spelling of the same folder. */
  function samePath(a, b) {
    const norm = (p) => String(p || "").replace(/[\\/]+$/, "").toLowerCase();
    return !!a && !!b && norm(a) === norm(b);
  }

  function formatWhen(iso) {
    const s = String(iso || "").trim();
    if (!s) return "";
    const d = new Date(s);
    if (Number.isNaN(d.getTime())) return s;
    return d.toLocaleString(undefined, {
      year: "numeric", month: "short", day: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  }

  function flash(text) {
    try { sessionStorage.setItem("cs.home.flash", String(text || "")); } catch { /* ignore */ }
  }

  function takeFlash() {
    try {
      const t = sessionStorage.getItem("cs.home.flash");
      if (t) sessionStorage.removeItem("cs.home.flash");
      return t || "";
    } catch {
      return "";
    }
  }

  function setError(text) {
    const el = $("#home-new-error");
    if (!el) return;
    el.textContent = String(text || "");
    el.hidden = !text;
    const ok = $("#home-new-ok");
    if (ok && text) ok.hidden = true;
  }

  function setOk(text) {
    const el = $("#home-new-ok");
    if (!el) return;
    el.textContent = String(text || "");
    el.hidden = !text;
  }

  function setBusy(on) {
    state.loading = !!on;
    const page = $(".home-page");
    if (page) page.classList.toggle("home-busy", !!on);
    ["#home-open-btn", "#home-new-toggle", "#home-new-create",
     "#home-new-name", "#home-new-parent", "#home-new-template"].forEach((sel) => {
      const el = $(sel);
      if (el) el.disabled = !!on;
    });
  }

  /* ------------------------------------------------------------ the view */

  function homeView() { return $("#view-home"); }

  function setHomeVisible(on) {
    const v = homeView();
    if (v) v.hidden = !on;
    document.body.classList.toggle("view-home", !!on);
    if (on) ensureStarted();
  }

  /* the app opens the last used view; the Home view only has to appear when
     the view switcher is not there at all. */
  function manualSwitchHome() {
    $$("main.workspace").forEach((m) => { m.hidden = m.id !== "view-home"; });
    const tab = $('.viewtab[data-view="home"]');
    if (tab) {
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
    }
    try { localStorage.setItem("cs.view", "home"); } catch { /* ignore */ }
  }

  function showHome() {
    const sv = window.CS && typeof window.CS.showView === "function" ? window.CS.showView : null;
    if (sv) sv("home");            // hides the other views and marks the tab
    else manualSwitchHome();
    setHomeVisible(true);
  }

  function syncVisibility() {
    const cur = window.CS && typeof window.CS.currentView === "function"
      ? window.CS.currentView() : "";
    setHomeVisible(cur === "home");
  }

  /* ------------------------------------------------------------ rendering */

  /* Several folders called "root": say which folder each one is in. */
  function displayName(p, all) {
    const name = p.name || nameOf(p.path || "");
    const twins = all.filter((x) => x.kind !== "online"
      && String(x.name || nameOf(x.path || "")).toLowerCase() === name.toLowerCase());
    if (p.kind === "online" || twins.length < 2) return name;
    const parent = parentOf(p.path || "");
    const sameParent = twins.filter((x) => nameOf(parentOf(x.path || "")).toLowerCase() === nameOf(parent).toLowerCase());
    const where = sameParent.length > 1 ? `${nameOf(parentOf(parent))}/${nameOf(parent)}` : nameOf(parent);
    return `${name} — in ${where || parent}`;
  }

  /* A saved online project (studio server or Nextcloud folder): a click
     reconnects silently with the stored password (online.js). */
  function onlineRow(p) {
    const isCurrent = !!p.current || samePath(p.path || "", state.current);
    const badge = String(p.login || "account") === "link" ? "Nextcloud link"
      : (p.backend === "nextcloud" ? "Nextcloud" : "Online");
    const meta = [p.host || ""];
    if (p.username) meta.push(p.username);
    if (p.last_opened) meta.push(formatWhen(p.last_opened));
    return `<button class="home-proj home-proj-online${isCurrent ? " current" : ""}"`
      + ` data-online="${esc(p.id || "")}" data-name="${esc(p.name || "")}"`
      + ` title="${esc(badge + " · " + (p.host || ""))}">`
      + `<span class="home-proj-line">`
      + `<span class="home-proj-name">${esc(p.name || "Online project")}</span>`
      + `<span class="home-proj-badge" data-kind="${esc(p.backend || "server")}">${esc(badge)}</span>`
      + (isCurrent ? `<span class="home-proj-open">open</span>` : "")
      + `</span>`
      + `<span class="home-proj-meta">${esc(meta.filter(Boolean).join(" · "))}</span>`
      + (p.folder ? `<span class="home-proj-path">${esc(p.folder)}</span>` : "")
      + `</button>`;
  }

  function projectRow(p) {
    if (p.kind === "online") return onlineRow(p);
    const path = p.path || "";
    const name = displayName(p, state.projects);
    const label = p.label || p.scheme || "";
    const papers = Number(p.papers || 0);
    const missing = p.exists === false;
    const isCurrent = samePath(path, state.current);
    const meta = [`${papers} paper${papers === 1 ? "" : "s"}`];
    if (label) meta.push(label);
    if (p.last_opened) meta.push(formatWhen(p.last_opened));
    if (missing) meta.push("folder missing");
    return `<button class="home-proj${isCurrent ? " current" : ""}${missing ? " missing" : ""}"`
      + ` data-path="${esc(path)}"${missing ? " disabled" : ""}`
      + ` title="${esc(path || name)}">`
      + `<span class="home-proj-line">`
      + `<span class="home-proj-name">${esc(name)}</span>`
      + (isCurrent ? `<span class="home-proj-open">open</span>` : "")
      + `</span>`
      + `<span class="home-proj-meta">${esc(meta.join(" · "))}</span>`
      + `<span class="home-proj-path">${esc(path)}</span>`
      + `</button>`;
  }
  function renderProjects() {
    const list = $("#home-projects");
    if (!list) return;
    if (!state.available) {
      list.innerHTML = `<p class="home-note">The project list is not available — `
        + `<code>GET /api/projects</code> did not answer. You can still open a folder.</p>`;
      return;
    }
    if (!state.projects.length) {
      list.innerHTML = `<p class="home-note">No project has been opened yet. `
        + `Open a folder, or create a project.</p>`;
      return;
    }
    list.innerHTML = state.projects.map(projectRow).join("");
  }

  /* ------------------------------------------------------------ next step */
  /* The paper this coder should open next: their unfinished assigned papers
     first, else the first one under "To code" on the Coding tab. */
  async function renderNext() {
    const box = $("#home-next");
    const app = window.CS.app;
    if (!box || !app || !homeShown()) return;
    clearTimeout(state.nextTimer);
    const title = $("#home-next-title");
    const sub = $("#home-next-sub");
    const button = $("#home-next-btn");
    const show = (t, s, label) => {
      box.hidden = false;
      title.textContent = t;
      sub.textContent = s;
      button.hidden = !label;
      button.textContent = label || "";
    };
    let now = app.state();
    const coder = (now.coder || "").trim();
    state.nextKey = "";
    if (!coder) {
      show("Choose your coder name", "Your queue and your progress belong to your name.", "Choose");
      return;
    }
    if (!now.papers.length) {
      box.hidden = true;                      // still reading, or no papers yet
      state.nextTimer = setTimeout(renderNext, 1000);
      return;
    }
    await app.refreshDone({ force: true });
    await app.refreshAssigned();
    now = app.state();
    const coded = (p) => (p.codings || []).some((c) => c.coder.toLowerCase() === coder.toLowerCase());
    const assigned = now.papers.filter((p) => now.assigned.has(p.key));
    let next;
    let line;
    if (assigned.length) {
      const open = assigned.filter((p) => !now.done.has(p.key));
      next = open.find(coded) || open[0];
      line = `${num(assigned.length - open.length)} of ${plural(assigned.length, "assigned paper", "assigned papers")} finished`;
    } else {
      const pool = now.papers.filter((p) => !p.fulltext_excluded);
      next = pool.find((p) => !coded(p) && !now.done.has(p.key));
      line = `${coder}: ${num(pool.filter(coded).length)} of ${plural(pool.length, "paper", "papers")} coded, ` +
        `${num(pool.filter((p) => now.done.has(p.key)).length)} marked finished`;
    }
    if (!next) {
      show("Nothing left to code", line, "");
      return;
    }
    state.nextKey = next.key;
    show(`Continue coding: ${next.key}`, line, "Continue");
  }

  function goTo(view) {
    document.querySelector(`.viewtab[data-view="${view}"]`)?.click();
  }

  function continueCoding() {
    if (!state.nextKey) { $("#coder-input")?.focus(); return; }
    goTo("coding");
    window.dispatchEvent(new CustomEvent("cs:open-paper", { detail: { key: state.nextKey } }));
  }

  /* ------------------------------------------------------------ the pipeline */
  function stages(d) {
    const a = d.abstracts || {};
    const f = d.fulltext || {};
    const c = d.coding || {};
    const s = d.second || {};
    const h = d.harmonization || {};
    const r = d.reproduction || {};
    const an = d.analysis || {};
    const people = Object.entries(s.coders || {}).map(([tag, n]) => `${tag} ${num(n)}`).join(", ");
    const rows = [
      ["Abstracts", a.screened, a.reports,
        a.records ? `${plural(a.records, "record", "records")}, ${plural(a.reports, "report", "reports")} · ${num(a.excluded)} excluded · ${num(a.human)} checked by a person`
          : "No records yet",
        a.records ? ["Screening", "screening"] : ["Import records", "import"]],
      ["Full text", f.assessed, f.expected,
        f.assessed ? `${num(f.included)} included · ${num(f.excluded)} excluded · ${num(f.human)} decided by a person`
          : "No full-text decisions yet", ["Coding", "coding"]],
      ["Coding", c.coded, c.papers,
        `${num(c.coded)} of ${plural(c.papers, "paper", "papers")} coded · ${plural(c.primary, "primary result row", "primary result rows")}`,
        ["Coding", "coding"]],
      ["Second human coder", s.double, s.papers,
        `${num(s.double)} of ${plural(s.papers, "coded paper", "coded papers")} coded by two people` +
        (people ? ` · ${people}` : " · no coding by a person yet"), ["Agreement", "agreement"]],
      ["Harmonization", h.mapped, h.datasets,
        `Variable maps for ${num(h.mapped)} of ${plural(h.datasets, "dataset", "datasets")}` +
        (h.open ? ` · ${num(h.open)} with open questions` : ""), ["Harmonization", "coverage"]],
      ["Reproduction", r.reports, r.datasets,
        `Reports for ${num(r.reports)} of ${plural(r.datasets, "harmonized dataset", "harmonized datasets")}`,
        ["Reproduction", "reproduction"]],
      ["Analysis", an.ran ? Math.max(0, (c.coded || 0) - (an.changed || 0)) : 0, c.coded,
        an.ran ? `Last run ${an.ran.replace("T", " ")}` + (an.outdated ? ` · ${plural(an.changed, "coding", "codings")} changed since` : " · up to date")
          : an.elsewhere ? "Results are not downloaded on this computer" : "Not run yet",
        ["Analysis", "analysis"], an.outdated ? "Out of date" : ""],
    ];
    // the abstract list is counted last: say so rather than "no records"
    if (!d.abstracts) {
      rows.slice(0, 2).forEach((row) => { row[3] = "Counting…"; row[4] = ["Screening", "screening"]; });
    }
    return rows;
  }

  function renderOverview(res) {
    const host = $("#home-pipeline");
    const note = $("#home-state");
    const needs = $("#home-needs");
    const p = res.project;
    $("#home-name").textContent = p ? p.name : "No project open";
    $("#home-scheme").textContent = p ? (p.scheme ? `Scheme: ${p.scheme}` : "No scheme") : "";
    $("#home-name").title = p ? p.path : "";
    const d = res.data;
    note.textContent = !p ? "Open a folder or create a project with Switch project."
      : res.error ? `The overview could not be counted: ${res.error}`
        : !d ? "Counting the project…"
          : res.computing ? "Updating…" : "";
    host.hidden = !d;
    needs.hidden = !(d && d.needs && d.needs.length);
    if (!d) return;
    host.innerHTML = stages(d).map(([label, done, total, line, [action, view], badge]) => {
      const share = total ? Math.min(100, (100 * (done || 0)) / total) : 0;
      return `<div class="home-stage">`
        + `<b class="home-stage-name">${esc(label)}</b>`
        + `<span class="home-stage-bar" role="progressbar" aria-label="${esc(label)}" aria-valuemin="0" `
        + `aria-valuemax="${Number(total) || 0}" aria-valuenow="${Number(done) || 0}">`
        + `<span style="width:${share.toFixed(1)}%"></span></span>`
        + `<span class="home-stage-line">${badge ? `<span class="home-badge">${esc(badge)}</span> ` : ""}${esc(line)}</span>`
        + `<button class="btn" type="button" data-go="${esc(view)}">${esc(action)}</button>`
        + `</div>`;
    }).join("");
    $("#home-needs-list").innerHTML = (d.needs || []).map((x) =>
      `<li><b>${num(x.n)}</b> ${esc(x.text)}<small>${esc(x.where || "")}</small></li>`).join("");
  }

  async function loadOverview(refresh = false) {
    clearTimeout(state.overviewTimer);
    let res;
    try {
      res = await api(`api/overview${refresh ? "?refresh=1" : ""}`);
    } catch (err) {
      $("#home-state").textContent = `The overview could not be loaded: ${err.message || err}`;
      return;
    }
    renderOverview(res);
    // the numbers are counted behind the page: ask again while that runs
    if (res.computing && homeShown()) state.overviewTimer = setTimeout(() => loadOverview(), 1500);
  }

  function homeShown() {
    const v = homeView();
    return !!v && !v.hidden;
  }

  /* The project menu opens under Home's "Switch project" or under the same button in
     Settings (owner 2026-12-20: an author does not see Home, but must be able to leave
     the project).  It is ONE menu with ONE set of handlers: it is moved to the place
     it is opened from.  The new-project form lives on Home, so Settings offers the
     folder dialog and the online projects only. */
  function showSwitch(on, where = "home") {
    const menu = $("#home-switch-menu");
    if (!menu) return;
    if (on) {
      const host = where === "settings" ? $("#st-switch-host") : $("#home-switch");
      if (host && menu.parentElement !== host) host.appendChild(menu);
      menu.dataset.where = where;
      const fresh = $("#home-new-toggle");
      if (fresh) fresh.hidden = where === "settings";
      if (where === "settings") loadProjects();      // Home may never have started
    }
    menu.hidden = !on;
    const at = on ? menu.dataset.where : "";
    $("#home-switch-btn")?.setAttribute("aria-expanded", String(at === "home"));
    $("#st-switch-btn")?.setAttribute("aria-expanded", String(at === "settings"));
  }

  function menuOpenIn(where) {
    const menu = $("#home-switch-menu");
    return !!menu && !menu.hidden && menu.dataset.where === where;
  }

  /* "Close online project" / "Log out" in Settings: only for an online project */
  function renderLeave() {
    const box = $("#st-leave");
    if (!box) return;
    const on = !!(window.CSOnline && window.CSOnline.active && window.CSOnline.active());
    box.hidden = !on;
  }

  /* ------------------------------------------------------------ instructions */

  function renderDocsNav() {
    const host = $("#home-docs-list");
    if (!host) return;
    if (state.docsError) {
      host.innerHTML = `<p class="home-note">${esc(state.docsError)}</p>`;
      return;
    }
    host.innerHTML = state.docs.map((d) => `
      <button class="home-doc${d.id === state.docId ? " active" : ""}"
              data-doc="${esc(d.id)}" aria-pressed="${d.id === state.docId}">
        <span class="home-doc-title">${esc(d.title)}</span>
        <span class="home-doc-sum">${esc(d.summary || "")}</span>
      </button>`).join("");
  }

  function renderDoc() {
    const host = $("#home-docs-text");
    if (!host) return;
    host.innerHTML = state.docText[state.docId] || "";
  }

  async function openDoc(id) {
    if (!id || id === state.docId) return;
    state.docId = id;
    try { localStorage.setItem("cs.home.doc", id); } catch { /* ignore */ }
    renderDocsNav();
    const host = $("#home-docs-text");
    if (!state.docText[id]) {
      if (host) host.innerHTML = `<p class="home-note">Loading…</p>`;
      try {
        const r = await fetch(`static/docs/${encodeURIComponent(id)}.md`);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        state.docText[id] = window.CS.markdown(await r.text());
      } catch (err) {
        state.docText[id] = `<p class="home-note">This instruction could not be `
          + `loaded (${esc(String(err && err.message || err))}).</p>`;
      }
    }
    renderDoc();
    const body = $(".home-docs-body");
    if (body) body.scrollTop = 0;
  }

  async function loadDocs() {
    if (state.docs.length) return;
    try {
      const r = await fetch("static/docs/index.json");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      state.docs = Array.isArray(data.docs) ? data.docs : [];
    } catch (err) {
      state.docsError = "The instructions could not be loaded.";
      renderDocsNav();
      return;
    }
    const wanted = (() => {
      try { return localStorage.getItem("cs.home.doc") || ""; } catch { return ""; }
    })();
    const id = state.docs.some((d) => d.id === wanted)
      ? wanted
      : (state.docs[0] ? state.docs[0].id : "");
    state.docId = "";
    renderDocsNav();
    if (id) openDoc(id);
  }

  /* ------------------------------------------------------------ loading */

  async function loadProjects() {
    if (state.fetching) return;
    state.fetching = true;
    try {
      const data = await api("api/projects");
      state.projects = Array.isArray(data.projects) ? data.projects : [];
      state.current = data.current || "";
      state.available = true;
    } catch (err) {
      // a back end without /api/projects must not break the view
      state.projects = [];
      state.available = false;
      // the active project is still known, even without the list
      try {
        const info = await api("api/root");
        state.current = (info && info.root) || "";
      } catch { /* ignore */ }
    } finally {
      state.fetching = false;
    }
    renderProjects();
  }

  /* the parent folder of the new project: the folder the current project
     sits in. */
  async function prefillParent() {
    const input = $("#home-new-parent");
    if (!input) return;
    if (input.value.trim()) return;          // the user typed one already
    let root = state.current || "";
    if (!root) {
      try {
        const info = await api("api/root");
        root = (info && info.root) || "";
      } catch { /* ignore */ }
    }
    const parent = parentOf(root);
    if (parent) input.value = parent;
  }

  function ensureStarted() {
    loadProjects();
    prefillParent();
    loadOverview();
    renderNext();
  }

  /* ------------------------------------------------------------ actions */

  /* The "Scheme" select of the new-project form: "blank" and "copy" (an
     independent copy of the open project's scheme) come from the page; the
     installed schemes of the app's library are added as "scheme:<id>" - the
     new project then shares that scheme with every project that uses it. */
  async function fillSchemeOptions() {
    const sel = $("#home-new-template");
    if (!sel) return;
    let info = null;
    try { info = await api("api/scheme/source"); } catch { return; }
    const list = (info && Array.isArray(info.schemes)) ? info.schemes : [];
    sel.querySelectorAll("option[data-installed]").forEach((o) => o.remove());
    for (const s of list) {
      const o = document.createElement("option");
      o.value = "scheme:" + s.id;
      o.dataset.installed = "1";
      o.textContent = "Use installed: " + (s.label || s.id) + " (" + s.id + ", shared)";
      sel.appendChild(o);
    }
  }

  function showNewProject(on) {
    const form = $("#home-new-form");
    const btn = $("#home-new-toggle");
    const open = !!on;
    if (form) form.hidden = !open;
    if (btn) {
      btn.setAttribute("aria-pressed", String(open));
      btn.classList.toggle("active", open);
    }
    if (open) {
      prefillParent();
      fillSchemeOptions();
      setTimeout(() => $("#home-new-name")?.focus({ preventScroll: true }), 0);
    } else {
      setError("");
      setOk("");
    }
  }

  /* Open the app's project dialog AT ONCE.

     It used to click the app's own button and wait for that handler, which
     only runs after the paper list has loaded - on a large project the dialog
     therefore seemed to appear when you switched tabs.  The dialog is filled
     from what this view already knows, and the app's answer is merged in
     afterwards if it arrives.  The save button belongs to this view while the
     dialog was opened from here; otherwise the app's own handler has it. */
  function openProjectDialog() {
    const dlg = $("#project-dialog");
    if (!dlg) { toast("The project dialog is not available", "err"); return; }
    if (dlg.open) return;
    const input = $("#project-input");
    const status = $("#project-status");
    if (input && !input.value.trim()) input.value = state.current || "";
    const cur = state.projects.find((p) => samePath(p.path, state.current));
    if (status) status.textContent = cur ? `${Number(cur.papers || 0)} papers found` : "";
    try {
      dlg.showModal();
    } catch {
      return;                    // already open
    }
    state.dialogIsMine = true;
    if (window.CSOnline && window.CSOnline.fillRecent) window.CSOnline.fillRecent();
    api("api/root").then((info) => {
      if (!dlg.open || !info) return;
      if (input && !input.value.trim()) input.value = info.root || "";
      if (status && info.papers != null) status.textContent = `${info.papers} papers found`;
      const browse = $("#project-browse");
      const desktop = !!(window.pywebview && window.pywebview.api && window.pywebview.api.choose_folder);
      if (browse) browse.hidden = !(info.can_pick || desktop);
    }).catch(() => { /* the dialog still works with a typed path */ });
  }
  /* open a project by path and start it as the active one */
  async function openProject(path) {
    if (!path) return;
    setBusy(true);
    try {
      const r = await postJson("api/root", { root: path });
      if (!r.ok) {
        const why = (r.data && r.data.error) || "Could not open that folder.";
        toast("Could not open that project", "err", why);
        setError(why);
        return;
      }
      // the back end keeps the recent list
      try { await postJson("api/project/recent", { path }); } catch { /* not fatal */ }
      const root = r.data.root || path;
      flash(`Project opened — ${root}`);
      // the paper list belongs to the project, so the app is reloaded
      location.reload();
    } catch (err) {
      const why = String((err && err.message) || err);
      toast("Could not open that project", "err", why);
      setError(why);
    } finally {
      setBusy(false);
    }
  }

  async function createProject(ev) {
    if (ev) ev.preventDefault();
    const nameEl = $("#home-new-name");
    const parentEl = $("#home-new-parent");
    const tmplEl = $("#home-new-template");
    const name = nameEl ? nameEl.value.trim() : "";
    const parent = parentEl ? parentEl.value.trim() : "";
    const template = tmplEl ? tmplEl.value : "blank";
    setError("");
    setOk("");
    if (!name) { setError("Give the project a name."); return; }
    if (!parent) { setError("Give the folder the new project is created in."); return; }
    setBusy(true);
    try {
      const r = await postJson("api/project/new", { name, parent, template });
      if (!r.ok) {
        setError((r.data && r.data.error) || "The project could not be created.");
        return;
      }
      const root = r.data.root || "";
      setOk(`Created ${root}`);
      // open it
      const o = await postJson("api/root", { root });
      if (!o.ok) {
        setError((o.data && o.data.error) || "The project was created but could not be opened.");
        return;
      }
      try { await postJson("api/project/recent", { path: root }); } catch { /* not fatal */ }
      // the page reloads on the new project; records.js opens the import then
      if ($("#home-new-import")?.checked) {
        try { sessionStorage.setItem("cs.importRecords", "1"); } catch { /* private mode */ }
      }
      flash(`Project created and opened — ${root}`);
      location.reload();
    } catch (err) {
      setError(String((err && err.message) || err));
    } finally {
      setBusy(false);
    }
  }

  /* the project dialog changes the project too: it is recorded here, so the
     recent list follows the app. */
  async function noteDialogSwitch() {
    let root = "";
    try {
      const info = await api("api/root");
      root = (info && info.root) || "";
    } catch { return; }
    if (!root || samePath(root, state.current)) return;
    // an online project's mirror is not a folder the user chose
    if (window.CSOnline && window.CSOnline.active && window.CSOnline.active()) {
      state.fetching = false;
      loadProjects();
      return;
    }
    try {
      const r = await postJson("api/project/recent", { path: root });
      if (r.ok && Array.isArray(r.data.projects)) {
        state.projects = r.data.projects;
        state.current = r.data.current || root;
      }
    } catch { /* not fatal */ }
    renderProjects();
    loadOverview();
    prefillParent();
  }

  /* ------------------------------------------------------------ wiring */

  function wireEvents() {
    $("#home-switch-btn")?.addEventListener("click", () => showSwitch(!menuOpenIn("home"), "home"));
    $("#st-switch-btn")?.addEventListener("click", () => showSwitch(!menuOpenIn("settings"), "settings"));
    document.addEventListener("mousedown", (e) => {
      if (!e.target.closest?.("#home-switch, #st-switch")) showSwitch(false);
    });
    $("#home-switch")?.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { showSwitch(false); $("#home-switch-btn").focus(); }
    });
    $("#st-switch")?.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { showSwitch(false); $("#st-switch-btn").focus(); }
    });
    $("#st-close-online")?.addEventListener("click", () => window.CSOnline?.closeOnlineProject?.());
    $("#st-logout")?.addEventListener("click", () => window.CSOnline?.logout?.());
    document.addEventListener("cs:online-status", renderLeave);
    renderLeave();
    $("#home-help-btn")?.addEventListener("click", () => { loadDocs(); $("#home-help").showModal(); });
    $("#home-help-close")?.addEventListener("click", () => $("#home-help").close());
    $("#home-next-btn")?.addEventListener("click", continueCoding);
    window.addEventListener("cs:coder", () => {
      clearTimeout(state.nextTimer);
      state.nextTimer = setTimeout(renderNext, 400);
    });
    window.addEventListener("cs:records-imported", () => loadOverview(true));
    $("#home-pipeline")?.addEventListener("click", (e) => {
      const go = e.target.closest("[data-go]")?.dataset.go;
      if (go === "import") window.CSRecords?.open();
      else if (go) goTo(go);
    });
    $("#home-online-btn")?.addEventListener("click", () => {
      showSwitch(false);
      window.CSOnline?.openConnectDialog();
    });
    $("#home-open-btn")?.addEventListener("click", () => { showSwitch(false); openProjectDialog(); });
    $("#home-new-toggle")?.addEventListener("click", () => {
      showSwitch(false);
      const form = $("#home-new-form");
      showNewProject(form ? form.hidden : true);
    });
    $("#home-new-cancel")?.addEventListener("click", () => showNewProject(false));
    $("#home-new-form")?.addEventListener("submit", createProject);

    const list = $("#home-projects");
    if (list) {
      list.addEventListener("click", async (e) => {
        const row = e.target.closest(".home-proj");
        if (!row || row.disabled) return;
        const online = row.getAttribute("data-online");
        if (online) {
          if (row.classList.contains("current")) return;
          if (window.CSOnline && window.CSOnline.reopenSaved) {
            setBusy(true);
            try {
              await window.CSOnline.reopenSaved(online, row.getAttribute("data-name") || "");
            } finally {
              setBusy(false);
            }
            state.fetching = false;
            loadProjects();
          }
          return;
        }
        openProject(row.getAttribute("data-path") || "");
      });
    }

    const docs = $("#home-docs-list");
    if (docs) {
      docs.addEventListener("click", (e) => {
        const btn = e.target.closest(".home-doc");
        if (!btn) return;
        openDoc(btn.dataset.doc || "");
      });
    }

    // the project dialog is the app's own: it switches the project too
    $("#project-dialog")?.addEventListener("close", () => {
      state.dialogIsMine = false;
      noteDialogSwitch();
    });

    // The dialog is opened from here, so the save is handled from here.  The
    // app has its own listener on the same button and registered it later,
    // which is why this one stops the event when it takes the click.
    $("#project-save")?.addEventListener("click", (e) => {
      if (!state.dialogIsMine) return;        // the app opened it: the app saves
      e.stopImmediatePropagation();
      state.dialogIsMine = false;
      const input = $("#project-input");
      const path = input ? input.value.trim() : "";
      if (!path) return;
      $("#project-dialog")?.close();
      openProject(path);
    });

    // the view switcher of the app knows the other views; the Home tab falls
    // back to its own handler when there is none.
    const tab = $('.viewtab[data-view="home"]');
    if (tab) {
      tab.addEventListener("click", () => {
        const v = homeView();
        if (v && !v.hidden) return;      // the app's own handler did it
        showHome();
      });
    }

    document.addEventListener("cs:view", (e) => {
      const v = e && e.detail ? String(e.detail) : "";
      setHomeVisible(v === "home");
    });
  }

  /* The app opens the last used view, and that must not change.  Only a
     start without a project lands on the Home view. */
  async function maybeLandOnHome() {
    if (safeGet("cs.view")) return;
    let info = null;
    try { info = await api("api/root"); } catch { return; }
    if (!info) return;
    if (info.has_papers || Number(info.papers || 0) > 0) return;
    showHome();
  }

  function init() {
    renderProjects();
    wireEvents();
    // the view switcher may have run before this file was ready
    syncVisibility();
    showFlash();
    maybeLandOnHome();
  }

  function showFlash() {
    const el = $("#home-flash");
    if (!el) return;
    const text = takeFlash();
    if (!text) return;
    el.textContent = text;
    el.hidden = false;
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
