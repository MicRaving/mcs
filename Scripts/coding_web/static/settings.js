/* ============================================================
   CodingStudio — Settings

   Three sections: the online project (admin_online.js), the project notes
   (AGENTS.md) and the application's updates.
   The page is a list plus one panel so later sections need no redesign.

   Contract with the back end (routes_settings.py):

     GET  /api/settings/project   -> { root, path, exists, text, template }
     POST /api/settings/project   { text }        -> { ok, path, bytes }
     POST /api/settings/project/reset              -> { ok, path, text }

     GET  /api/update/state       -> { current, latest, available, ... }
     POST /api/update/check       -> the same state, freshly checked
     POST /api/update/download    -> { ok, started }
     POST /api/update/apply       -> { ok, restarting, message }
      POST /api/update/settings    -> { auto: bool }  "Install updates automatically"
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, api, toast } = window.CS;
  const confirmDialog = (...args) => window.CS.confirmDialog(...args);

  const state = {
    section: "project",   // project | updates
    doc: "",              // the AGENTS.md on screen
    savedDoc: "",         // the last saved copy, for the dirty marker
    stamp: "",            // the file version the editor holds (409 on a change)
    docRoot: "",          // the project the editor's text belongs to
    update: null,         // the last /api/update/state answer
    poll: 0,              // the download poll timer
    busy: false,
  };

  /* ------------------------------------------------------------ sections */

  function showSection(id) {
    state.section = ["updates", "admin"].includes(id) ? id : "project";
    $$("#st-nav .st-nav-item").forEach((b) => {
      const on = b.dataset.section === state.section;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const project = $("#st-panel-project");
    const updates = $("#st-panel-updates");
    const admin = $("#st-panel-admin");
    if (project) project.hidden = state.section !== "project";
    if (updates) updates.hidden = state.section !== "updates";
    if (admin) admin.hidden = state.section !== "admin";
    if (state.section === "updates") loadUpdateState();
    if (state.section === "admin") loadAdmin();
    else if (window.csOnlineAdmin) window.csOnlineAdmin.close();
  }

  /* The project settings (admin_online.js) are one page inside Settings.  An
     owner edits them; a coder sees what applies to them; a project on this
     computer only says how it becomes a shared one. */
  async function loadAdmin() {
    const body = $("#st-admin-body");
    if (!body) return;
    let st = null;
    try { st = await api("api/online/status"); } catch (_) { st = null; }
    if (state.section !== "admin") return;
    const online = !!(st && st.active);
    const me = (st && st.me) || {};
    const title = $("#st-admin-title");
    if (title) title.textContent = (online && st.project_name) || "Project";
    if (!online) {
      const open = h("button", { class: "btn", text: "Open online project…" });
      open.type = "button";
      open.addEventListener("click", () => window.CSOnline && window.CSOnline.openConnectDialog());
      body.replaceChildren(
        h("p", { class: "st-text", text: "This project is on this computer only, so there is nobody to manage. "
          + "To work with others, open a project on a studio server, in Nextcloud or in Sync+Share; "
          + "its collaborators and assignments then appear here." }),
        h("div", { class: "st-actions" }, open));
      return;
    }
    if (me.role !== "owner" || me.login === "link") {
      renderMyAccess(body, st, me);
      return;
    }
    if (!window.csOnlineAdmin) {
      body.replaceChildren(h("p", { class: "st-status err", text: "The project settings could not be loaded." }));
      return;
    }
    await window.csOnlineAdmin.render(body);
  }

  function renderMyAccess(body, st, me) {
    const bl = (st.settings || {}).blinding || {};
    const line = (label, value) => [h("dt", { text: label }), h("dd", { text: value })];
    const see = (v) => (v === "visible" ? "visible" : "hidden");
    body.replaceChildren(
      h("dl", { class: "st-facts" },
        ...line("Signed in as", st.user || "-"),
        ...line("Your role", st.readonly ? "read-only" : me.role === "viewer" ? "viewer" : me.role === "contributor" ? "contributor (read-only)" : me.role === "author" ? "author (your papers only; suggestions go to the project owner)" : "coder"),
        ...line("Your files end in", (me.tags || []).filter((t) => t !== "*").join(", ") || "-"),
        ...line("Run analyses", (me.tasks || []).includes("analysis")
          ? "allowed" : "not allowed (the Analysis tab is hidden) - ask the project admin to grant the analysis right"),
        ...line("Others' screening", see(bl.abstract)),
        ...line("Others' full-text decisions", see(bl.fulltext)),
        ...line("Others' codings", bl.coding === "visible" ? "visible" : "hidden until you finish the paper")),
      h("p", { class: "st-text", text: "Only the project owner can change this." }));
  }

  function h(tag, attrs = {}, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
    }
    node.append(...kids);
    return node;
  }

  /* ------------------------------------------------------------ the AGENTS.md */

  function setDocStatus(text, kind = "") {
    const el = $("#st-doc-status");
    if (!el) return;
    el.textContent = text || "";
    el.className = "st-status" + (kind ? " " + kind : "");
  }

  function renderDocMeta(info) {
    const path = $("#st-doc-path");
    if (!path) return;
    if (!info || !info.root) {
      path.textContent = "No project is open.";
      return;
    }
    path.textContent = (info.exists ? "" : "(not created yet) ") + info.path;
  }

  // in an online project the notes belong to the owner; a coder's edit would be refused
  function coderOnline() {
    const o = window.CSOnline;
    return !!(o && o.active() && (o.me() || {}).role !== "owner");
  }

  function docDirty() {
    const area = $("#st-doc");
    return !!area && area.value !== state.savedDoc;
  }

  async function loadProjectDoc(force = false) {
    let info = null;
    try {
      info = await api("api/settings/project");
    } catch (err) {
      setDocStatus("The file could not be read: " + (err.message || err), "err");
      return;
    }
    // Coming back to the tab must not throw away unsaved edits of the same
    // project (the view reloads on every visit).
    if (!force && docDirty() && info.root === state.docRoot) {
      renderDocMeta(info);
      if (info.stamp !== state.stamp) {
        setDocStatus("Unsaved changes — and the file was changed on disk meanwhile", "err");
      }
      return;
    }
    state.stamp = info.stamp || "";
    state.docRoot = info.root || "";
    state.doc = info.text || "";
    state.savedDoc = state.doc;
    const area = $("#st-doc");
    if (area) {
      area.value = state.doc;
      area.disabled = !info.root;
      const coder = coderOnline();
      area.readOnly = coder;
      ["#st-doc-save", "#st-doc-reset"].forEach((id) => { const b = $(id); if (b) b.hidden = coder; });
    }
    renderDocMeta(info);
    setDocStatus(coderOnline() ? "Only the project owner can edit the notes."
      : info.exists ? "" : "This project has no notes yet. Save creates them.");
  }

  async function saveDoc() {
    const area = $("#st-doc");
    if (!area || state.busy) return;
    state.busy = true;
    setDocStatus("Saving…");
    try {
      const r = await fetch("api/settings/project", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: area.value, stamp: state.stamp }),
      });
      const data = await r.json().catch(() => ({}));
      if (r.status === 409 && data.conflict) {
        state.busy = false;
        setDocStatus("Not saved: the file was changed on disk", "err");
        const reload = await confirmDialog(
          "The notes changed on disk",
          "Someone else (an agent, an editor) rewrote the file after you opened it. "
          + "Reload it from disk? Your edits in this editor are discarded.", "Reload from disk");
        if (reload) await loadProjectDoc(true);
        return;
      }
      if (!r.ok || !data.ok) throw new Error(data.error || `HTTP ${r.status}`);
      state.stamp = data.stamp || "";
      state.savedDoc = area.value;
      state.doc = area.value;
      renderDocMeta({ root: true, path: data.path, exists: true });
      setDocStatus("Saved", "ok");
      toast("Project notes saved", "ok");
    } catch (err) {
      setDocStatus("Not saved: " + (err.message || err), "err");
      toast("The notes could not be saved", "err", String(err.message || err));
    } finally {
      state.busy = false;
    }
  }

  async function resetDoc() {
    if (state.busy) return;
    const ok = await confirmDialog(
      "Restore the template?",
      "The notes are replaced by a fresh template for this project. "
      + "A copy of it is kept in the project's archive/ folder; unsaved edits "
      + "in the editor are lost.", "Restore template");
    if (!ok) return;
    state.busy = true;
    try {
      const r = await fetch("api/settings/project/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stamp: state.stamp }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.ok) throw new Error(data.error || `HTTP ${r.status}`);
      state.doc = data.text || "";
      state.savedDoc = state.doc;
      state.stamp = data.stamp || "";
      const area = $("#st-doc");
      if (area) area.value = state.doc;
      renderDocMeta({ root: true, path: data.path, exists: true });
      setDocStatus(data.backup ? `Template restored — the old copy is ${data.backup}`
        : "Template restored", "ok");
    } catch (err) {
      setDocStatus("Not restored: " + (err.message || err), "err");
    } finally {
      state.busy = false;
    }
  }

  /* ------------------------------------------------------------ updates */

  function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v >= 1024 * 1024) return (v / (1024 * 1024)).toFixed(1) + " MB";
    if (v >= 1024) return Math.round(v / 1024) + " KB";
    return v + " B";
  }

  /* "today 14:05" / "Wed 14:05" / "12 Dec 14:05" for an epoch-seconds value */
  function fmtWhen(sec) {
    const n = Number(sec) || 0;
    if (!n) return "";
    const d = new Date(n * 1000);
    const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const now = new Date();
    if (d.toDateString() === now.toDateString()) return "today " + time;
    return d.toLocaleDateString([], { day: "numeric", month: "short" }) + " " + time;
  }

  /* the line under the switch: last check, next automatic check, and why an
     install at start did not run (administrator approval, another window, the
     retry limit) */
  function renderWhen(s) {
    const el = $("#st-update-when");
    if (!el) return;
    const a = s.auto || {};
    const parts = [];
    const last = Number(s.last_ok_at) || Number(s.checked_at) || 0;
    parts.push(last ? `Last check: ${fmtWhen(last)}` : "Not checked yet");
    if (!a.enabled) parts.push("automatic updates are off");
    else if (a.rate_limited_until) parts.push(`GitHub is limiting requests until about ${fmtWhen(a.rate_limited_until)}`);
    else if (a.next_check_at) parts.push(`next automatic check about ${fmtWhen(a.next_check_at)}`);
    const si = a.start_install || {};
    if (a.ready && a.enabled) {
      if (si.reason === "admin") parts.push("installing needs administrator approval, so it is not done silently at start - use Restart now");
      else if (si.reason === "other_instance") parts.push("another Coding Studio window is open - the update is installed once it is the only one");
      else if (si.gave_up) parts.push(`installing at start was tried ${si.attempts} times - it is tried again when you close the app`);
    }
    el.textContent = parts.join(" · ");
  }

  function setUpdateStatus(text, kind = "") {
    const el = $("#st-update-status");
    if (!el) return;
    el.textContent = text || "";
    el.className = "st-status" + (kind ? " " + kind : "");
  }

  function renderUpdate(s) {
    if (!s) return;
    state.update = s;
    const current = $("#st-current");
    const latest = $("#st-latest");
    if (current) current.textContent = s.current || "-";
    if (latest) {
      latest.textContent = s.available ? s.latest
        : s.error ? "-"
        : (s.latest || "up to date");
    }

    // the note explains why the app cannot install an update itself; it only
    // matters when there is one to install
    const note = $("#st-update-note");
    if (note) {
      const text = s.available ? (s.note || "") : "";
      note.textContent = text;
      note.hidden = !text;
    }

    const auto = s.auto || {};
    const box = $("#st-auto");
    if (box) {
      box.checked = auto.enabled !== false;
      box.disabled = !s.can_self_update && !auto.flatpak;
    }
    const fail = $("#st-update-failure");
    if (fail) {
      const text = auto.failure ? auto.failure.message : "";
      fail.textContent = text;
      fail.hidden = !text;
    }
    renderNotice(s);

    const install = $("#st-install");
    if (install) {
      const dl = (s.download || {});
      const ready = dl.status === "ready";
      install.hidden = !(s.available && s.asset && s.can_self_update);
      install.disabled = !s.can_self_update || dl.status === "downloading";
      install.textContent = ready ? "Install and restart"
        : dl.status === "downloading" ? "Downloading…"
        : "Download and install";
    }

    const page = $("#st-release-page");
    if (page) {
      page.hidden = !s.available;
      if (s.page_url) page.href = s.page_url;
    }

    const notes = $("#st-notes");
    if (notes) {
      const text = s.available ? (s.notes || "") : "";
      notes.hidden = !text;
      if (text) notes.innerHTML = window.CS.markdown(text);
    }

    const bar = $("#st-progress");
    const fill = $("#st-progress-bar");
    const dl = (s.download || {});
    if (bar && fill) {
      const show = dl.status === "downloading" || dl.status === "ready";
      bar.hidden = !show;
      const total = Number(dl.total) || 0;
      const pct = dl.status === "ready" ? 100
        : total > 0 ? Math.min(100, Math.round((Number(dl.received) || 0) / total * 100)) : 0;
      fill.style.width = pct + "%";
    }

    renderWhen(s);
    if (dl.status === "downloading") {
      const total = Number(dl.total) || 0;
      const pct = total > 0 ? Math.min(100, Math.round((Number(dl.received) || 0) / total * 100)) : 0;
      setUpdateStatus(`Downloading ${pct}% (${fmtBytes(dl.received)} of ${fmtBytes(dl.total)})` +
        (dl.resumed ? " - continued after an interruption" : "") +
        (Number(dl.attempt) > 1 ? ` - attempt ${dl.attempt}` : ""));
    } else if (dl.status === "ready") {
      setUpdateStatus(auto.on_close
        ? "Downloaded — installs when you close the app (or at the next start), or restart now"
        : "Downloaded — install it to restart into the new version", "ok");
    } else if (dl.status === "error") {
      const again = auto.enabled && s.can_self_update && auto.next_check_at
        ? ` It continues automatically at the next check (about ${fmtWhen(auto.next_check_at)}).` : "";
      setUpdateStatus("The download did not finish: " + (dl.error || "") + again, "err");
    } else if (auto.in_flight) {
      setUpdateStatus("An update is being installed right now");
    } else if (s.checking) {
      setUpdateStatus("Checking…");
    } else if (s.available) {
      setUpdateStatus(`Version ${s.latest} is available`, "ok");
    } else if (!s.error) {
      setUpdateStatus("You are on the latest version");
    } else {
      setUpdateStatus(s.error);
    }
  }

  async function loadUpdateState() {
    try {
      renderUpdate(await api("api/update/state"));
    } catch (err) {
      setUpdateStatus("The update state could not be read: " + (err.message || err), "err");
    }
    schedulePoll();
  }

  function schedulePoll() {
    if (state.poll) clearTimeout(state.poll);
    const dl = (state.update && state.update.download) || {};
    if (dl.status !== "downloading" && !(state.update && state.update.checking)) return;
    state.poll = setTimeout(async () => {
      try {
        renderUpdate(await api("api/update/state"));
      } catch { /* keep the last state */ }
      schedulePoll();
    }, 700);
  }

  async function checkUpdates() {
    const btn = $("#st-check");
    if (btn) btn.disabled = true;
    setUpdateStatus("Checking…");
    try {
      renderUpdate(await api("api/update/check", { method: "POST" }));
    } catch (err) {
      setUpdateStatus("Could not check: " + (err.message || err), "err");
    } finally {
      if (btn) btn.disabled = false;
      schedulePoll();
    }
  }

  /* POST that keeps the server's own error text: core.js api() throws on a
     400 and would reduce "the release has no windows-x64 build" to "HTTP 400". */
  async function postJson(path, payload) {
    const opts = { method: "POST" };
    if (payload !== undefined) {
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(payload);
    }
    const r = await fetch(path, opts);
    let body = null;
    try { body = await r.json(); } catch { /* not JSON */ }
    if (!body) body = { ok: r.ok, error: `${path} → HTTP ${r.status}`, message: `${path} → HTTP ${r.status}` };
    return body;
  }

  async function installUpdate() {
    const s = state.update;
    if (!s) return;
    const dl = s.download || {};
    if (dl.status !== "ready") {
      setUpdateStatus("Downloading…");
      try {
        const r = await postJson("api/update/download");
        if (!r.ok) {
          setUpdateStatus(r.error || "The download could not start", "err");
          return;
        }
        // refresh first: the cached state still says "idle", and the poll
        // only runs while the state says "downloading"
        renderUpdate(await api("api/update/state"));
      } catch (err) {
        setUpdateStatus("The download could not start: " + (err.message || err), "err");
        return;
      }
      schedulePoll();
      return;
    }
    const ok = await confirmDialog(
      "Install and restart?",
      `CodingStudio ${s.latest} replaces this copy and starts again. The app closes ` +
      "for a moment; nothing in the project folder is touched.", "Install and restart");
    if (!ok) return;
    setUpdateStatus("Installing…");
    try {
      const r = await postJson("api/update/apply");
      if (!r.ok) {
        setUpdateStatus(r.message || "The update could not be installed", "err");
        return;
      }
      setUpdateStatus(r.message || "Restarting…", "ok");
    } catch (err) {
      setUpdateStatus("The update could not be installed: " + (err.message || err), "err");
    }
  }

  /* ------------------------------------------- automatic install, the notice */

  async function setAuto(on) {
    const box = $("#st-auto");
    try {
      const r = await postJson("api/update/settings", { auto: !!on });
      if (!r.ok) throw new Error(r.error || "not saved");
      renderUpdate(r);
    } catch (err) {
      if (box) box.checked = !on;
      setUpdateStatus("The setting was not saved: " + (err.message || err), "err");
    }
  }

  let noticeEl = null;
  let dismissed = "";

  const plain = (v) => String(v || "").replace(/^v/i, "");

  function noticeFor(s) {
    const a = s.auto || {};
    if (a.failure && a.failure.message) {
      return { key: "fail:" + a.failure.version, kind: "err",
               text: `Update ${plain(a.failure.version)} was not installed - you are still on ${s.current}. ` +
                     a.failure.message, action: "" };
    }
    if (a.ready && a.version) {
      if (a.on_close) {
        return { key: "ready:" + a.version, kind: "",
                 text: `Update ${plain(a.version)} ready - installs when you close the app`, action: "Restart now" };
      }
      return { key: "ready:" + a.version, kind: "",
               text: `Update ${plain(a.version)} downloaded` +
                     (a.needs_admin ? " - installing it needs administrator approval" : ""),
               action: s.can_self_update ? "Restart now" : "" };
    }
    if (a.flatpak && s.available) {
      return { key: "flatpak:" + s.latest, kind: "",
               text: `Update ${plain(s.latest)} is available - run "flatpak update" to install it`, action: "" };
    }
    if (a.installed) {
      return { key: "done:" + a.installed, kind: "", text: `Updated to ${plain(a.installed)}`, action: "" };
    }
    return null;
  }

  function renderNotice(s) {
    const n = noticeFor(s);
    if (!noticeEl) {
      noticeEl = document.createElement("div");
      noticeEl.className = "update-notice";
      noticeEl.setAttribute("role", "status");
      noticeEl.hidden = true;
      document.body.appendChild(noticeEl);
    }
    if (!n || n.key === dismissed) {
      noticeEl.hidden = true;
      return;
    }
    noticeEl.className = "update-notice" + (n.kind ? " " + n.kind : "");
    noticeEl.textContent = "";
    const span = document.createElement("span");
    span.textContent = n.text;
    noticeEl.appendChild(span);
    if (n.action) {
      const b = document.createElement("button");
      b.className = "btn";
      b.textContent = n.action;
      b.addEventListener("click", restartNow);
      noticeEl.appendChild(b);
    }
    const x = document.createElement("button");
    x.className = "un-close";
    x.title = "Dismiss";
    x.textContent = "\u00d7";
    x.addEventListener("click", () => { dismissed = n.key; noticeEl.hidden = true; });
    noticeEl.appendChild(x);
    noticeEl.hidden = false;
  }

  async function restartNow() {
    const s = state.update;
    const ok = await confirmDialog(
      "Install and restart?",
      `CodingStudio ${plain((s && s.auto && s.auto.version) || (s && s.latest))} replaces this copy and ` +
      "starts again. Nothing in the project folder is touched.", "Install and restart");
    if (!ok) return;
    try {
      const r = await postJson("api/update/apply");
      if (!r.ok) toast(r.message || "The update could not be installed", "err");
      else toast(r.message || "Restarting.", "ok");
    } catch (err) {
      toast("The update could not be installed: " + (err.message || err), "err");
    }
  }

  /* The start-up check runs a few seconds after the app opens and the download
     takes a while, so the notice looks a few times early and then rarely.  The
     endpoint is local; where it is refused (a browser on a server) the loop ends. */
  function watchNotice(delays) {
    const wait = delays.length ? delays[0] : 15 * 60 * 1000;
    setTimeout(async () => {
      try {
        const r = await fetch("api/update/state");
        if (!r.ok) return;
        const s = await r.json();
        state.update = s;
        renderNotice(s);
        if (state.section === "updates" && window.CS.currentView() === "settings") renderUpdate(s);
      } catch { /* offline or closing: try again later */ }
      watchNotice(delays.slice(1));
    }, wait);
  }

  /* ------------------------------------------------------------ wiring */

  function wire() {
    $("#st-nav")?.addEventListener("click", (e) => {
      const btn = e.target.closest(".st-nav-item");
      if (btn) { state.chosen = true; showSection(btn.dataset.section); }
    });
    $("#st-doc-save")?.addEventListener("click", saveDoc);
    $("#st-doc-reset")?.addEventListener("click", resetDoc);
    $("#st-doc")?.addEventListener("input", () => {
      const area = $("#st-doc");
      if (!area) return;
      setDocStatus(area.value === state.savedDoc ? "" : "Unsaved changes");
    });
    $("#st-check")?.addEventListener("click", checkUpdates);
    $("#st-install")?.addEventListener("click", installUpdate);
    $("#st-auto")?.addEventListener("change", (e) => setAuto(e.target.checked));

    document.addEventListener("cs:view", (e) => {
      if (String(e && e.detail) === "settings") {
        loadProjectDoc();
        const o = window.CSOnline;
        if (!state.chosen && o && o.active() && (o.me() || {}).role === "owner") showSection("admin");
        else if (state.section === "admin") loadAdmin();
        if (state.section === "updates") loadUpdateState();
      } else if (state.poll) {
        clearTimeout(state.poll);
        state.poll = 0;
      }
      if (String(e && e.detail) !== "settings" && window.csOnlineAdmin) window.csOnlineAdmin.close();
    });
  }

  function init() {
    wire();
    showSection("project");
    watchNotice([7000, 12000, 30000, 60000, 120000, 300000]);
    // the view may already be the one on screen (a reload that lands here)
    if (window.CS.currentView() === "settings") loadProjectDoc();
  }

  // Other views can land here on one section.
  window.CS.openSettings = function (section) {
    state.chosen = true;
    if (window.CS.showView) window.CS.showView("settings");
    showSection(section || "project");
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
