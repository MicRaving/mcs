/* ============================================================
   Coding Studio — online projects (desktop client UI)

   Everything here is inert for a local folder project: the badge stays hidden,
   no polling happens, the coder field is the app's own picker and the shared
   editors take no locks.  What the layer adds in an online project:

     - the header badge + sync panel (GET /api/online/status every 5 s;
       GET /api/online/presence is the 15 s heartbeat),
     - "Open online project…" in the project dialog
       (POST /api/online/connect | /open | /close),
     - edit locks for the shared files of one study key
       (POST|DELETE /api/online/locks/<key>), renewed every 10 min,
     - the conflict list and its side-by-side resolve view
       (GET /api/online/conflicts, POST …/<id>/resolve),
     - the cache panel and "take papers offline"
       (GET|POST /api/online/cache, /cache/{pin,unpin,clear,preload}).

   Route shapes are those of Results/INTERFACES_online_projects.md §4.  The
   admin panel is a separate module (admin_online.js) that mounts into
   the Settings view (settings.js mounts it).
   ============================================================ */
(() => {
  "use strict";

  const { $, $$, esc, toast } = window.CS;

  const STATUS_MS = 5000;        // badge + mode poll
  const PRESENCE_MS = 15000;     // heartbeat (the route itself is presence)
  const RENEW_MS = 10 * 60 * 1000;

  const S = {
    status: null,          // last GET /api/online/status payload
    active: false,
    mode: "local",
    others: [],            // presence rows of other members
    locks: [],             // GET /api/online/locks
    conflicts: [],         // GET /api/online/conflicts
    conflictCount: 0,
    conflictsLoaded: false,
    conflictsError: "",
    cache: null,           // GET /api/online/cache
    projects: [],          // connect result
    held: new Map(),       // key -> {task, timer, lock}
    blocked: new Map(),    // key -> holder object (someone else holds it)
    statusTimer: null,
    presenceTimer: null,
    lockPollTimer: null,
    lastPresence: "",
    routeMissing: false,
    booted: false,
    dialog: null,
  };

  /* ---------------------------------------------------------------- helpers */
  // A WebDAV-folder project lives either on a Nextcloud or on LRZ Sync+Share
  // (PowerFolder); the backend is the same, only the name shown differs.
  function isSyncAndShare(url) { return /(^|[/.])syncandshare\.lrz\.de/i.test(String(url || "")); }
  function davLabel(url) { return isSyncAndShare(url) ? "Sync+Share" : "Nextcloud"; }

  // Share-link projects (D11): the coder joined with an invitation, so the
  // sign-in is a folder-scoped link instead of a Nextcloud account.
  function isLinkMode() {
    return String((S.status && S.status.login) || (me() && me().login) || "") === "link";
  }
  function isReadonly() { return !!(S.status && S.status.readonly); }
  const READONLY_FALLBACK = "Your invitation was withdrawn or replaced by the project owner. Ask them for a new one.";

  function h(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (v === null || v === undefined || v === false) return;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "html") node.innerHTML = v;
      else if (k === "dataset") Object.entries(v).forEach(([d, dv]) => { node.dataset[d] = dv; });
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : String(v));
    });
    (kids.flat ? kids.flat(Infinity) : kids).forEach((kid) => {
      if (kid === null || kid === undefined || kid === false) return;
      node.appendChild(typeof kid === "string" || typeof kid === "number"
        ? document.createTextNode(String(kid)) : kid);
    });
    return node;
  }

  const SVGNS = "http://www.w3.org/2000/svg";
  function icon(id, size = 14) {
    const s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("width", size);
    s.setAttribute("height", size);
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "1.7");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("stroke-linejoin", "round");
    const u = document.createElementNS(SVGNS, "use");
    u.setAttribute("href", "#" + id);
    s.appendChild(u);
    return s;
  }

  function when(iso) {
    if (!iso) return "never";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const secs = Math.round((Date.now() - d.getTime()) / 1000);
    if (secs >= 0 && secs < 60) return "just now";
    if (secs >= 60 && secs < 3600) return `${Math.round(secs / 60)} min ago`;
    return d.toLocaleString();
  }

  const mb = (n) => `${Math.round(Number(n) || 0)} MB`;

  /* ---------------------------------------------------------------- transport */
  /* core.js's api() drops the response body, but this layer needs the error
     codes (locked + holder, offline, forbidden), so it has its own wrapper. */
  async function call(path, opts) {
    let res;
    try {
      res = await fetch(path, opts);
    } catch (err) {
      const e = new Error("The studio server cannot be reached");
      e.status = 0; e.code = "offline"; e.cause = err;
      throw e;
    }
    let data = null;
    try { data = await res.json(); } catch { data = null; }
    if (!res.ok) {
      const e = new Error((data && (data.message || data.error || data.detail))
        || `HTTP ${res.status}`);
      e.status = res.status;
      e.code = (data && (data.error || data.detail)) || "";
      e.holder = (data && data.holder) || null;
      e.data = data;
      throw e;
    }
    return data || {};
  }

  const GET = (p) => call(p);
  const POST = (p, body) => call(p, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const DELETE = (p) => call(p, { method: "DELETE" });

  /* ---------------------------------------------------------------- state read */
  function active() { return !!S.active; }
  function status() { return S.status; }
  function me() { return (S.status && S.status.me) || {}; }
  function isOwner() { return String(me().role || "") === "owner"; }
  function settings() { return (S.status && S.status.settings) || {}; }
  function myTags() { return Array.isArray(me().tags) ? me().tags : []; }
  // the tags my assignments are filed under: an owner's "*" means the coder
  // they currently code as
  function myAssignedTags() {
    const tags = myTags().filter((t) => t !== "*");
    if (tags.length && !isOwner()) return tags;
    const coder = window.CS.app ? String(window.CS.app.state().coder || "").trim() : "";
    return coder ? [...tags, coder] : tags;
  }

  /* ---------------------------------------------------------------- status */
  function applyStatus(st) {
    const wasActive = S.active;
    const prevRev = S.listingRev;
    const prevRoot = S.root;
    S.listingRev = st ? st.listing_rev : undefined;
    S.root = st ? st.root : undefined;
    // The back end switched the root on its own (the last online project was
    // reopened at start-up): follow it like an explicit open.
    if (prevRoot !== undefined && S.root && prevRoot !== S.root && !S.switching
        && st && st.active && !wasActive
        && window.CS.app && window.CS.app.applyRootSwitch) {
      window.CS.app.applyRootSwitch({ root: S.root }).catch(() => {});
    } else if (st && st.active && prevRev !== undefined && st.listing_rev !== prevRev
               && window.CS.app && window.CS.app.reloadPapers) {
      // the project's listing changed (a first sync just listed the share, a
      // paper appeared): the paper list follows without a manual sync
      window.CS.app.reloadPapers().catch(() => {});
    }
    // the background download finished: the paper summaries can now read the
    // files that were still missing (coded/uncoded marks, counts)
    const phase = st && st.download ? st.download.phase : "idle";
    if (S.dlPhase && S.dlPhase !== "idle" && phase === "idle" && st && st.active
        && window.CS.app && window.CS.app.reloadPapers) {
      window.CS.app.reloadPapers().catch(() => {});
    }
    S.dlPhase = phase;
    if (st && !st.active && st.reopen_failed && !S.reopenPrompted) {
      S.reopenPrompted = true;
      if (st.reopen_failed.error === "already_synced") {
        settleSynced(st.reopen_failed).catch((err) =>
          toast("Could not open the online project", "err", String(err.message || err)));
      } else promptReconnect(st.reopen_failed);
    }
    S.status = st || null;
    S.active = !!(st && st.active);
    S.mode = (st && st.mode) || (S.active ? "online" : "local");
    S.conflictCount = Number(st && st.conflicts) || 0;
    renderBadge();
    renderReadonlyBanner();
    renderCoderField();
    if (S.active && !wasActive) {
      startPresence();
      startLockPoll();
      if (window.CS.app) {
        window.CS.app.refreshDone({ force: true })
          .then(() => window.CS.app.renderPaperList())
          .catch(() => {});
      }
    }
    if (!S.active && wasActive) {
      stopPresence();
      stopLockPoll();
      releaseAll();
    }
    document.body.classList.toggle("cs-online-active", S.active);
    document.dispatchEvent(new CustomEvent("cs:online-status", { detail: S.status }));
  }

  async function refreshStatus() {
    if (S.routeMissing) return;
    try {
      const st = await GET("api/online/status");
      applyStatus(st);
    } catch (err) {
      if (err.status === 404) {
        // this build has no online layer: stay a local app, stop asking
        S.routeMissing = true;
        stopTimers();
        applyStatus({ active: false, mode: "local" });
        return;
      }
      // an unreachable server is the offline mode, not a UI error
      if (S.status && S.active) {
        applyStatus(Object.assign({}, S.status, { mode: "offline" }));
      }
    }
  }

  function startStatus() {
    refreshStatus();
    if (!S.statusTimer) S.statusTimer = setInterval(refreshStatus, STATUS_MS);
  }

  function stopTimers() {
    if (S.statusTimer) { clearInterval(S.statusTimer); S.statusTimer = null; }
    stopPresence();
    stopLockPoll();
  }

  /* ---------------------------------------------------------------- badge */
  function renderBadge() {
    const badge = $("#online-badge");
    if (!badge) return;
    const text = $("#online-badge-text");
    const flag = $("#online-badge-flag");
    const st = S.status || {};
    if (!S.active) {
      badge.hidden = true;
      document.title = document.title.replace(/^\(\d+\+?\) /, "");
      return;
    }
    badge.hidden = false;
    badge.dataset.mode = S.mode;
    const dav = st.backend === "nextcloud";
    let label = dav ? davLabel(st.server) : "Online";
    const dl = downloadInfo(st);
    if (isReadonly()) label = "read-only — ask the owner";
    else if (dl) label = (dav ? `${davLabel(st.server)} — ` : "") + dl.short;
    else if (S.mode === "syncing") label = dav ? `${davLabel(st.server)} — syncing…` : "Syncing…";
    if (S.mode === "offline") label = `offline — ${Number(st.pending) || 0} pending`;
    else if (S.mode === "error") label = dav ? `${davLabel(st.server)} — sync error` : "Sync error";
    if (text) text.textContent = label;
    if (flag) {
      const n = S.conflictCount;
      const pending = Number(st.pending) || 0;
      // the top bar drops the labels on a narrow window, so the count that
      // matters has to survive in the flag: conflicts first, then pending
      // changes while offline
      const showPending = !n && S.mode === "offline" && pending > 0;
      flag.hidden = !n && !showPending;
      flag.textContent = n ? String(n) : (showPending ? String(pending) : "");
      flag.dataset.kind = n ? "conflict" : "pending";
      flag.title = n ? `${n} conflict${n === 1 ? "" : "s"}`
        : (showPending ? `${pending} change${pending === 1 ? "" : "s"} pending` : "");
    }
    const bits = [];
    if (isReadonly()) bits.push(READONLY_FALLBACK);
    if (isLinkMode()) bits.push("Signed in with a share-link invitation (one folder only)");
    if (st.link_error) bits.push(st.link_error);
    if (dl) bits.push(dl.long);
    if (st.project_name) bits.push(st.project_name);
    if (st.server) bits.push(st.server);
    if (st.user) bits.push(st.user);
    bits.push(`last sync ${when(st.last_sync)}`);
    if (st.pending) bits.push(`${st.pending} change${st.pending === 1 ? "" : "s"} pending`);
    if (S.conflictCount) bits.push(`${S.conflictCount} conflict${S.conflictCount === 1 ? "" : "s"}`);
    if (st.last_error) bits.push(`last error: ${st.last_error}`);
    badge.title = bits.join(" · ") + "\nClick for sync, conflicts, presence, locks and cache.";
    document.title = (S.conflictCount || st.pending)
      ? `(${S.conflictCount || st.pending}${S.conflictCount ? "!" : ""}) ${document.title.replace(/^\(\d+\+?!?\) /, "")}`
      : document.title.replace(/^\(\d+\+?!?\) /, "");
  }

  /* A withdrawn / replaced invitation, or a share link that no longer works:
     the project is read-only (local edits stay queued) and the reason must be
     impossible to miss - it is not a network problem and waiting will not fix
     it.  The banner never blocks the app; it explains what to do. */
  function renderReadonlyBanner() {
    let banner = document.getElementById("online-banner");
    if (!banner) {
      banner = h("div", { id: "online-banner", class: "cs-online-banner", role: "status" });
      document.body.appendChild(banner);
    }
    const st = S.status || {};
    const message = st.readonly
      ? (st.readonly_message || READONLY_FALLBACK)
      : (st.link_error || "");
    const show = !!(S.active && message);
    banner.hidden = !show;
    if (!show) return;
    banner.dataset.kind = st.readonly ? "readonly" : "link";
    banner.innerHTML = "";
    banner.append(
      h("b", { text: st.readonly ? "Read-only: " : "The share link no longer works: " }),
      h("span", { text: message }),
      h("span", { class: "cs-online-banner-note",
        text: st.readonly
          ? " Your edits and papers are kept on this computer and will sync once a new invitation is accepted."
          : " Your files stay on this computer." }));
  }

  /* The background download of the project files (the first sync of a large
     project): files, MB and an ETA for the badge and the sync panel.  Null
     when nothing is downloading. */
  function fmtSecs(s) {
    s = Math.max(0, Math.round(Number(s) || 0));
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.round(s / 60)} min`;
    return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  }
  function downloadInfo(st) {
    const d = st && st.download;
    if (!d || !d.files_total || (d.phase !== "downloading" && d.phase !== "paused")) return null;
    if (d.files_done >= d.files_total) return null;
    const n = (x) => Number(x || 0).toLocaleString();
    const mbDone = Math.round((Number(d.bytes_done) || 0) / 1e6);
    const mbTotal = Math.round((Number(d.bytes_total) || 0) / 1e6);
    const eta = d.eta_s != null ? ` · about ${fmtSecs(d.eta_s)} left` : "";
    const pct = Math.floor(100 * (Number(d.files_done) || 0) / Math.max(1, Number(d.files_total)));
    return {
      pct,
      short: `downloading ${pct}%`,
      long: `Downloading project files: ${n(d.files_done)} of ${n(d.files_total)} files, `
        + `${mbDone} of ${mbTotal} MB${eta}. Papers open at once - their files are fetched first.`,
      rows: [
        ["Files", `${n(d.files_done)} / ${n(d.files_total)}`],
        ["Data", `${mbDone} / ${mbTotal} MB`],
        ["Time left", d.eta_s != null ? fmtSecs(d.eta_s) : "—"],
        ["Rate", d.rate_bps ? `${(Number(d.rate_bps) / 1e6).toFixed(1)} MB/s` : "—"],
      ],
    };
  }

  /* ---------------------------------------------------------------- saved connections */
  async function loadSaved() {
    try {
      const r = await GET("api/online/connections");
      S.saved = (r && r.connections) || [];
    } catch { S.saved = []; }
    return S.saved;
  }

  /* 409 already_synced: the Nextcloud program on this computer keeps this
     project's folder in sync.  Resolves "synced", "own" or null (cancelled). */
  async function askAlreadySynced(data) {
    const path = data.local_root || "";
    const n = Number(data.unsent) || 0;
    const openSynced = "Open the synced folder";
    const ownCopy = "Use a separate copy";
    const text = `The Nextcloud program already keeps this project in ${path}. `
      + "Opening that folder uses no extra space, and Nextcloud sends your changes. "
      + "A separate copy takes extra space. It is only needed for the team features: seeing who else "
      + "is working on a paper, locking a paper while you edit it, assignments, the team's finished "
      + "marks, and managing members and invitations."
      + (data.paused ? " Syncing is paused in the Nextcloud program at the moment: "
        + "your changes are only sent after you resume it there." : "")
      + (n ? ` The earlier separate copy still holds ${n} change${n === 1 ? "" : "s"} that `
        + `${n === 1 ? "was" : "were"} not sent. ${n === 1 ? "It is" : "They are"} only sent `
        + "when you open the separate copy." : "");
    const cd = window.CS && window.CS.confirmDialog;
    if (!cd) return window.confirm(`${text}\n\nOK: ${openSynced}`) ? "synced" : null;
    // unsent changes: the copy that still holds them is the main button
    const [main, other] = n ? ["own", "synced"] : ["synced", "own"];
    const label = { synced: openSynced, own: ownCopy };
    const choice = await cd("This project is already on this computer", text,
      label[main], false, label[other]);
    return choice === true ? main : (choice === "alt" ? other : null);
  }

  /* Open the folder the Nextcloud program syncs, like "Use this folder" in the
     project dialog.  False when the user stayed or it failed (already said). */
  async function openSyncedFolder(path) {
    const app = window.CS.app;
    let left = null;            // the folder the app fell back to when an online project closed
    S.switching = true;
    try {
      if (!(await app.mayLeaveProject())) return false;
      if (S.active) {
        const go = await askBeforeLeaving("close");
        if (!go) return false;
        left = await POST("api/online/close", go.discard ? { discard: true } : {});
        if (left.discard_error) toast("The unsent changes could not be discarded", "err", left.discard_error);
        releaseAll();
      }
      const r = await POST("api/root", { root: path });
      left = null;
      await refreshStatus();
      await app.applyRootSwitch(r);
      return true;
    } catch (err) {
      toast("Could not open the synced folder", "err", String(err.message || err));
      if (left) {
        await refreshStatus();
        await app.applyRootSwitch({ root: left.root || "local project" }).catch(() => {});
      }
      return false;
    } finally {
      S.switching = false;
    }
  }

  /* The same question for a saved connection (a click, or the app start). */
  async function settleSynced(data, label, opts) {
    const choice = await askAlreadySynced(data);
    if (choice === "synced") return openSyncedFolder(data.local_root);
    const conn = data.connection || {};
    if (choice === "own") {
      return reopenSaved(conn.id, label || conn.project_name || conn.host,
        Object.assign({}, opts, { own_copy: true }));
    }
    return false;
  }

  /* Reconnect a saved connection silently; a refused secret opens the dialog
     prefilled (password empty).  *opts* are the answers already given
     (discard_foreign, own_copy). */
  async function reopenSaved(id, label, opts = {}) {
    S.switching = true;
    try {
      toast("Opening online project…", "ok", label || "");
      let r;
      try {
        r = await POST("api/online/reopen", Object.assign({ id }, opts));
      } catch (err) {
        if (err.status === 409 && err.code === "already_synced" && !opts.own_copy) {
          S.switching = false;
          return await settleSynced(err.data, label, opts);
        }
        if (err.status !== 409 || err.code !== "foreign_changes" || opts.discard_foreign) throw err;
        S.switching = false;
        if (await askDiscardForeign(err.data)) {
          return await reopenSaved(id, label, Object.assign({}, opts, { discard_foreign: true }));
        }
        toast("The online project was not opened", "err", String(err.message || err));
        return false;
      }
      await refreshStatus();
      if (window.CS.app && window.CS.app.applyRootSwitch) {
        await window.CS.app.applyRootSwitch({ root: (r && r.root) || label || "online project" });
      }
      toast("Online project opened", "ok", label || "");
      return true;
    } catch (err) {
      const conn = err.data && err.data.connection;
      if (err.status === 401 || err.status === 503 || conn) {
        promptReconnect(Object.assign({}, err.data || {}, { connection: conn }));
      } else {
        toast("Could not open the online project", "err", String(err.message || err));
      }
      return false;
    } finally {
      S.switching = false;
    }
  }

  function promptReconnect(failed) {
    const conn = (failed && failed.connection) || {};
    openConnectDialog(conn);
    const st = $("#online-connect-status");
    if (st) {
      const offline = failed && failed.error === "offline";
      st.textContent = offline
        ? `${conn.host || "The server"} cannot be reached right now.`
        : ((failed && failed.message)
          || (`Sign in again to ${conn.project_name || conn.host || "the online project"}`
            + " - the stored password was not accepted or is missing."));
      st.className = "online-status err";
    }
  }

  async function forgetSaved(id) {
    try {
      await DELETE("api/online/connections/" + encodeURIComponent(id));
      toast("Connection forgotten", "ok", "The stored password was removed.");
    } catch (err) {
      toast("Could not forget the connection", "err", String(err.message || err));
    }
    await loadSaved();
    renderSavedList();
  }

  function renderSavedList() {
    const host = $("#online-saved");
    if (!host) return;
    host.innerHTML = "";
    const list = S.saved || [];
    host.hidden = !list.length;
    if (!list.length) return;
    host.appendChild(h("h4", { text: "Saved connections" }));
    list.forEach((c) => {
      const link = String(c.login || "account") === "link";
      const badge = link ? "Nextcloud link"
        : (c.backend === "nextcloud" ? davLabel(c.url || c.server) : "Online");
      host.appendChild(h("div", { class: "online-project-row" },
        h("div", { class: "online-project-name" },
          h("b", { text: c.project_name || c.folder || c.project_id || "Online project" }),
          h("span", { class: "online-role", text: `${badge} · ${c.host || ""} · ${c.username || ""}` })),
        h("button", { class: "btn ghost", type: "button", text: "Forget",
          title: "Remove this connection and its stored password",
          onclick: () => forgetSaved(c.id) }),
        h("button", { class: "btn primary", type: "button", text: "Open",
          onclick: () => { const d = $("#online-connect-dialog"); if (d && d.open) d.close();
            reopenSaved(c.id, c.project_name || c.host); } })));
    });
  }

  /* The project dialog's recent list: the folders and the saved online
     projects (badge Online / Nextcloud + host).  Filled by app.js / home.js
     when they open the dialog. */
  async function fillRecent() {
    const host = $("#project-recent");
    if (!host) return;
    let data = null;
    try { data = await GET("api/projects"); } catch { host.hidden = true; return; }
    const rows = (data && data.projects) || [];
    host.innerHTML = "";
    host.hidden = !rows.length;
    if (!rows.length) return;
    host.appendChild(h("p", { class: "proj-recent-head", text: "Recent projects" }));
    rows.slice(0, 8).forEach((p) => {
      const online = p.kind === "online";
      const btn = h("button", { class: "proj-recent-row", type: "button",
        title: online ? `${p.host || ""} · ${p.username || ""}` : (p.path || "") });
      btn.append(h("span", { class: "proj-recent-name", text: p.name || p.path || "" }));
      if (online) {
        const link = String(p.login || "account") === "link";
        btn.append(h("span", { class: "proj-recent-badge", "data-kind": p.backend || "server",
          text: link ? "Nextcloud link" : (p.backend === "nextcloud" ? davLabel(p.host) : "Online") }));
        btn.append(h("span", { class: "proj-recent-path", text: p.host || "" }));
      } else {
        btn.append(h("span", { class: "proj-recent-path", text: p.path || "" }));
      }
      btn.addEventListener("click", () => {
        const pd = $("#project-dialog");
        if (online) {
          if (pd && pd.open) pd.close();
          reopenSaved(p.id, p.name);
        } else {
          const input = $("#project-input");
          if (input) input.value = p.path || "";
        }
      });
      host.appendChild(btn);
    });
  }

  /* ---------------------------------------------------------------- coder tags */
  /* In an online project the coder is not free text: it is one of the member's
     tags (INTERFACES §4, "coder identity").  The owner keeps the free field —
     they may code under any tag.  The visible control is a <select> next to the
     app's own (hidden) input, so every place that reads
     $("#coder-input").value keeps working. */
  function renderCoderField() {
    const inp = $("#coder-input");
    const pick = $("#coder-pick");
    if (!inp || !pick) return;
    const tags = myTags();
    const free = !S.active || isOwner() || !tags.length;
    let sel = $("#online-coder-select");
    if (free) {
      pick.classList.remove("online-tags");
      if (sel) sel.remove();
      return;
    }
    if (!sel) {
      sel = h("select", { class: "input select online-coder", id: "online-coder-select",
        title: "Your coder tag in this project (one of your member tags)" });
      sel.addEventListener("change", () => {
        const v = sel.value;
        inp.value = v;
        if (window.CS.app && window.CS.app.setCoder) window.CS.app.setCoder(v);
      });
      pick.insertBefore(sel, inp);
    }
    pick.classList.add("online-tags");
    const cur = String(inp.value || "").trim();
    const value = tags.includes(cur) ? cur : tags[0];
    sel.innerHTML = tags.map((t) =>
      `<option value="${esc(t)}"${t === value ? " selected" : ""}>${esc(t)}</option>`).join("");
    const appState = window.CS.app ? window.CS.app.state() : {};
    if (cur !== value && !appState.dirty) {
      inp.value = value;
      if (window.CS.app && window.CS.app.setCoder) window.CS.app.setCoder(value);
    }
  }

  /* ---------------------------------------------------------------- presence */
  function sendPresence() {
    if (!S.active) return;
    const st = window.CS.app ? window.CS.app.state() : { key: "", view: "coding" };
    const key = st.key || "";
    const tab = (window.CS.currentView ? window.CS.currentView() : "coding");
    const sig = `${key}|${tab}`;
    if (sig === S.lastPresence) return;   // still inside the TTL window
    S.lastPresence = sig;
    GET(`api/online/presence?key=${encodeURIComponent(key)}&tab=${encodeURIComponent(tab)}`)
      .then((d) => { S.others = (d && d.others) || []; renderPresenceIfOpen(); })
      .catch(() => { /* heartbeat failures are the offline mode's business */ });
  }

  function startPresence() {
    if (S.presenceTimer) return;
    S.lastPresence = "";
    sendPresence();
    S.presenceTimer = setInterval(() => { S.lastPresence = ""; sendPresence(); }, PRESENCE_MS);
  }

  function stopPresence() {
    if (S.presenceTimer) { clearInterval(S.presenceTimer); S.presenceTimer = null; }
  }

  /* ---------------------------------------------------------------- locks */
  async function fetchLocks() {
    if (!S.active) { S.locks = []; return S.locks; }
    try {
      const d = await GET("api/online/locks");
      S.locks = (d && d.locks) || [];
    } catch { S.locks = S.locks || []; }
    return S.locks;
  }

  function startLockPoll() {
    if (S.lockPollTimer) return;
    fetchLocks().then(() => window.CS.app && window.CS.app.renderPaperList());
    S.lockPollTimer = setInterval(() => {
      fetchLocks().then(() => {
        if (window.CS.app) window.CS.app.renderPaperList();
        renderLocksIfOpen();
      });
    }, PRESENCE_MS);
  }

  function stopLockPoll() {
    if (S.lockPollTimer) { clearInterval(S.lockPollTimer); S.lockPollTimer = null; }
  }

  /* A lock held by somebody else, unexpired, on this key.
     Identity comes from the server: `GET /api/online/locks` adds `mine`
     (computed against the logged-in username / user_id), because a display
     name is not an identity - two members can share one. */
  function holderFor(key) {
    if (!key || !S.active) return null;
    if (S.held.has(key)) return null;            // ours: never shown as foreign
    const row = (S.locks || []).find((l) => l && l.key === key && !l.expired);
    if (!row) return null;
    if (row.mine === true) return null;
    if (typeof row.mine !== "boolean") {
      // an older route without `mine`: the username is the lock identity
      const mine = String((S.status && S.status.user) || "");
      if (row.user && mine && String(row.user) === mine) return null;
    }
    return row;
  }

  /* Acquire (or renew) the edit lock of one study key.
     Returns {ok, held, holder, error}.  Never throws: an editor must still open
     when the lock cannot be taken — it opens read-only instead. */
  async function acquire(key, task, extra) {
    if (!S.active || !key) return { ok: true, held: false };
    if (S.held.has(key)) { renew(key); return { ok: true, held: true, lock: S.held.get(key).lock }; }
    try {
      const body = { task: task || "", key };
      Object.assign(body, extra || {});
      const d = await POST(`api/online/locks/${encodeURIComponent(key)}`, body);
      const lock = d && d.lock;
      const timer = setInterval(() => renew(key), RENEW_MS);
      S.held.set(key, { task, timer, lock });
      S.blocked.delete(key);
      return { ok: true, held: true, lock };
    } catch (err) {
      if (err.status === 409) {
        const holder = err.holder || (err.data && err.data.holder) || {};
        S.blocked.set(key, holder);
        return { ok: false, held: false, holder, error: err };
      }
      // 403/404/503: no lock layer for this key (or offline) — do not block
      return { ok: true, held: false, error: err };
    }
  }

  async function renew(key) {
    if (!S.active || !S.held.has(key)) return;
    try {
      await POST(`api/online/locks/${encodeURIComponent(key)}`, { task: S.held.get(key).task || "" });
    } catch (err) {
      if (err.status === 409) {
        // someone force-released it and took it: stop renewing silently
        const entry = S.held.get(key);
        if (entry && entry.timer) clearInterval(entry.timer);
        S.held.delete(key);
        S.blocked.set(key, err.holder || {});
      }
    }
  }

  async function release(key) {
    const entry = S.held.get(key);
    if (entry && entry.timer) clearInterval(entry.timer);
    S.held.delete(key);
    S.blocked.delete(key);
    if (!S.active || !key) return;
    try { await DELETE(`api/online/locks/${encodeURIComponent(key)}`); } catch { /* TTL covers it */ }
  }

  function releaseAll() {
    Array.from(S.held.keys()).forEach((k) => release(k));
    S.blocked.clear();
  }

  /* Read-only presentation of a lock held by someone else, inside an editor.
     `host` is where the note goes; `disable` is a selector of the editor's save
     controls.  Returns {ok, holder}; the caller keeps its own guard so a
     keyboard path cannot bypass the disabled buttons. */
  function notice(host, key, holder, disable) {
    const who = (holder && (holder.display_name || holder.user)) || "another coder";
    const until = holder && holder.expires
      ? String(holder.expires).replace("T", " ").slice(0, 16) : "";
    const text = `Locked by ${who}${until ? ` until ${until}` : ""} — this study is read-only for you.`;
    let note = host ? host.querySelector(":scope > .cs-lock-note") : null;
    if (!note && host) {
      note = h("p", { class: "cs-lock-note" }, icon("i-lock", 13), h("span", { text }));
      host.insertBefore(note, host.firstChild);
    } else if (note) {
      note.querySelector("span").textContent = text;
    }
    if (disable) $$(disable).forEach((n) => { n.disabled = true; });
    return { ok: false, holder: holder || {}, who };
  }

  function clearNotice(host, disable) {
    if (host) Array.from(host.querySelectorAll(":scope > .cs-lock-note")).forEach((n) => n.remove());
    if (disable) $$(disable).forEach((n) => { n.disabled = false; });
  }

  /* Begin an edit session of a shared-file key: acquire, and if somebody else
     holds it show the note and disable the save controls. */
  async function begin(key, { task, host, disable } = {}) {
    if (!S.active || !key) return { ok: true, held: false };
    const r = await acquire(key, task);
    if (!r.ok) return notice(host, key, r.holder, disable);
    clearNotice(host, disable);
    if (r.error) return { ok: true, held: false, error: r.error };
    return { ok: true, held: true, lock: r.lock };
  }

  function end(key, { host, disable } = {}) {
    clearNotice(host, disable);
    if (S.active && key) release(key);
  }

  const locks = {
    acquire, renew, release, releaseAll, begin, end, notice, clearNotice,
    holderFor, isHeld: (k) => S.held.has(k), list: () => S.locks, refresh: fetchLocks,
  };

  /* ---------------------------------------------------------------- dialogs */
  function ensureDialog(id, cls) {
    let d = document.getElementById(id);
    if (d) return d;
    d = h("dialog", { class: `sheet online-sheet ${cls || ""}`.trim(), id });
    document.body.appendChild(d);
    return d;
  }

  function openDialog(d) {
    if (!d) return;
    if (d.open) return;
    d.showModal();
  }

  /* ---------------------------------------------------------------- connect */
  function buildConnectDialog() {
    const d = ensureDialog("online-connect-dialog", "wide");
    d.innerHTML = "";
    const body = h("div", { class: "sheet-body" });
    const head = h("h3", { text: "Open online project" });
    const sub = h("p", { class: "online-sub" });
    body.append(head, sub);

    const current = h("div", { class: "online-current", id: "online-current" });
    body.appendChild(current);

    const form = h("form", { class: "online-form", id: "online-form", autocomplete: "off" });
    const field = (label, input) => h("label", { class: "online-field" }, h("span", { text: label }), input);
    // Two backends, one client (PLAN §13): the studio server 
    // or a shared Nextcloud folder over WebDAV.
    const kind = h("select", { class: "input select", id: "online-kind" });
    // "LRZ Sync+Share" is the same WebDAV backend (PowerFolder serves plain
    // WebDAV at /webdav/<folder>); only the defaults and the labels differ.
    kind.innerHTML = '<option value="server">Studio server</option>'
      + '<option value="nextcloud">Nextcloud folder</option>'
      + '<option value="syncandshare">LRZ Sync+Share folder (WebDAV)</option>';
    const server = h("input", { class: "input", id: "online-server", placeholder: "https://studio.example.org", spellcheck: "false" });
    const user = h("input", { class: "input", id: "online-username", placeholder: "username", autocomplete: "username", spellcheck: "false" });
    const pass = h("input", { class: "input", id: "online-password", type: "password", placeholder: "password", autocomplete: "current-password" });
    const folder = h("input", { class: "input", id: "online-folder", placeholder: "Coding/meta-analysis (folder in your Nextcloud)", spellcheck: "false" });
    const folderField = field("Folder", folder);
    const serverField = field("Server", server);
    form.append(
      field("Kind", kind),
      serverField,
      h("div", { class: "online-row" }, field("Username", user), field("Password", pass)),
      folderField,
    );
    const SAS_URL = "https://syncandshare.lrz.de/webdav";
    const syncKind = () => {
      const sas = kind.value === "syncandshare";
      const nc = kind.value === "nextcloud" || sas;
      folderField.hidden = !nc;
      serverField.querySelector("span").textContent = sas ? "WebDAV URL" : nc ? "Nextcloud URL" : "Server";
      server.placeholder = sas ? SAS_URL : nc ? "https://cloud.example.org" : "https://studio.example.org";
      if (sas && !server.value.trim()) server.value = SAS_URL;
      if (!sas && server.value.trim() === SAS_URL) server.value = "";
      user.placeholder = sas ? "LRZ / campus ID (e.g. ab12cde@campus.lmu.de)" : "username";
      pass.placeholder = sas ? "WebDAV token" : nc ? "app password" : "password";
      folder.placeholder = sas ? "name of the shared folder in Sync+Share"
        : "Coding/meta-analysis (folder in your Nextcloud)";
    };
    kind.addEventListener("change", syncKind);
    syncKind();
    const status = h("p", { class: "online-status", id: "online-connect-status" });
    const list = h("div", { class: "online-projects", id: "online-projects" });
    form.append(status, list);
    body.appendChild(form);
    // saved connections: one click reconnects (the password is in the OS keyring)
    body.appendChild(h("div", { class: "online-projects online-saved", id: "online-saved", hidden: true }));
    // share-link projects: a coder with no Nextcloud account joins with the
    // invitation the owner sent (paste it, open the .csinvite file, or drop it)
    body.appendChild(buildJoinBlock());

    const foot = h("div", { class: "sheet-foot" });
    const closeBtn = h("button", { class: "btn ghost", id: "online-connect-close", type: "button", text: "Close" });
    const offBtn = h("button", { class: "btn ghost danger", id: "online-close-project", type: "button", hidden: true, text: "Close online project" });
    const connectBtn = h("button", { class: "btn primary", id: "online-connect-btn", type: "submit", form: "online-form", text: "Connect" });
    foot.append(offBtn, h("span", { style: "flex:1" }), closeBtn, connectBtn);
    d.append(body, foot);

    closeBtn.addEventListener("click", () => d.close());
    offBtn.addEventListener("click", closeOnlineProject);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      await connect();
    });
    return d;
  }

  function renderConnectDialog() {
    const d = buildConnectDialog();
    const cur = $("#online-current", d);
    const form = $("#online-form", d);
    const offBtn = $("#online-close-project", d);
    const connectBtn = $("#online-connect-btn", d);
    const joinBlock = $("#online-join", d);
    const sub = d.querySelector(".online-sub");
    const st = S.status || {};
    if (S.active) {
      sub.textContent = "You are in an online project. Opening another one or closing this one switches the app's root.";
      form.hidden = true;
      if (joinBlock) joinBlock.hidden = true;
      offBtn.hidden = false;
      if (connectBtn) connectBtn.hidden = true;
      cur.hidden = false;
      cur.innerHTML = "";
      cur.append(
        h("div", { class: "online-card" },
          h("b", { text: st.project_name || "Online project" }),
          h("div", { class: "online-kv" },
            h("span", { text: st.backend === "nextcloud" ? davLabel(st.server) : "Server" }),
            h("b", { text: st.server || "—" }),
            h("span", { text: "User" }), h("b", { text: st.user || "—" }),
            h("span", { text: "Role" }), h("b", { text: (me().role || "—") }),
            h("span", { text: "State" }), h("b", { text: MODE_TEXT[S.mode] || S.mode })),
        ),
      );
      return d;
    }
    sub.textContent = "Sign in to a studio server or to a shared Nextcloud or LRZ Sync+Share folder. Your password is kept in the computer's own password store and removed with “Forget” or “Log out”.";
    form.hidden = false;
    if (joinBlock) joinBlock.hidden = false;
    offBtn.hidden = true;
    if (connectBtn) connectBtn.hidden = false;
    cur.hidden = true;
    return d;
  }

  async function connect() {
    const d = $("#online-connect-dialog");
    const st = $("#online-connect-status", d);
    const kindEl = $("#online-kind", d);
    const nc = !!kindEl && (kindEl.value === "nextcloud" || kindEl.value === "syncandshare");
    const server = ($("#online-server", d).value || "").trim();
    const username = ($("#online-username", d).value || "").trim();
    const password = $("#online-password", d).value || "";
    const folder = nc ? (($("#online-folder", d).value || "").trim()) : "";
    if (!server || !username || !password || (nc && !folder)) {
      if (st) {
        st.textContent = nc
          ? "URL, username, app password / WebDAV token and folder are all needed."
          : "Server, username and password are all needed.";
        st.className = "online-status err";
      }
      return;
    }
    if (st) { st.textContent = "Connecting…"; st.className = "online-status"; }
    try {
      const body = nc
        ? { kind: "nextcloud", url: server, username, app_password: password, folder }
        : { kind: "server", server, username, password };
      const r = await POST("api/online/connect", body);
      $("#online-password", d).value = "";        // never kept, not even in the DOM
      S.projects = (r && r.projects) || [];
      renderProjectList();
      if (st) {
        st.textContent = S.projects.length
          ? `${S.projects.length} project${S.projects.length === 1 ? "" : "s"} available.`
          : "This account is not a member of any project.";
        st.className = "online-status";
      }
    } catch (err) {
      if (st) {
        st.textContent = err.status === 401 ? (nc ? "Wrong username or app password / WebDAV token." : "Wrong username or password.")
          : err.status === 0 ? "The server cannot be reached."
          : err.status === 404 ? `${String(err.message || err)} — check the folder name.`
          : String(err.message || err);
        st.className = "online-status err";
      }
    }
  }

  function renderProjectList() {
    const host = $("#online-projects");
    if (!host) return;
    host.innerHTML = "";
    if (!S.projects.length) return;
    S.projects.forEach((p) => {
      const row = h("div", { class: "online-project-row" },
        h("div", { class: "online-project-name" },
          h("b", { text: p.name || p.id }),
          h("span", { class: "online-role", text: p.role || "" })),
        h("button", {
          class: "btn primary", type: "button", text: "Open",
          onclick: () => openProject(p.id, p.name),
        }));
      host.appendChild(row);
    });
  }

  /* 409 foreign_changes: this computer's copy holds changes another account
     made and never sent.  Resolves true when the user chose to discard them. */
  async function askDiscardForeign(data) {
    const who = (data && data.username) || "another account";
    const n = Number((data && data.n_files) || 0) + Number((data && data.done) || 0);
    const text = `This computer's copy of the project holds ${n} change${n === 1 ? "" : "s"} by "${who}" `
      + "that never reached the server. To keep them, cancel and open the project as "
      + `${who}: they are sent then. Discard drops them and uses the server version; `
      + "a backup copy stays in the project's .studio/discarded folder.";
    const cd = window.CS && window.CS.confirmDialog;
    if (!cd) return window.confirm(text);
    return (await cd(`Unsent changes of ${who}`, text, "Discard and open", true)) === true;
  }

  /* Before the project is closed (or the user logs out): unsent changes would
     otherwise stay in this computer's copy, and only the same account can send
     them later.  Resolves {discard: bool} to go on, or null to stay. */
  async function askBeforeLeaving(verb) {
    let st = S.status || {};
    const pending = Number(st.pending || 0);
    if (!pending) return { discard: false };
    const cd = window.CS && window.CS.confirmDialog;
    const offline = st.mode === "offline";
    const text = `${pending} change${pending === 1 ? " has" : "s have"} not reached the server yet. `
      + (offline
        ? `You are offline: ${verb} keeps them on this computer, and they are sent the next time `
          + `you open the project as ${st.user || "this account"}. `
        : "Send them now before you go, or discard them. ")
      + "Discarded changes are moved to the project's .studio/discarded folder, not deleted.";
    const okLabel = offline ? `Keep them and ${verb}` : `Send and ${verb}`;
    const choice = cd ? await cd("Unsent changes", text, okLabel, false, `Discard and ${verb}`)
      : (window.confirm(text) ? true : false);
    if (choice === "alt") return { discard: true };
    if (choice !== true) return null;
    if (offline) return { discard: false };
    try {
      toast("Sending changes…", "ok", "");
      st = await POST("api/online/sync", {});
    } catch (err) {
      toast("Could not send the changes", "err", String(err.message || err));
      return null;
    }
    await refreshStatus();
    const left = Number((st && st.pending) || 0);
    if (left) {
      toast("Some changes were not sent", "err",
        `${left} change${left === 1 ? " is" : "s are"} still waiting (${(st && st.last_error) || "see the sync panel"}). `
        + "The project stays open.");
      return null;
    }
    return { discard: false };
  }

  async function openProject(projectId, name, opts = {}) {
    const d = $("#online-connect-dialog");
    const st = $("#online-connect-status", d);
    if (st) { st.textContent = `Opening ${name || projectId}…`; st.className = "online-status"; }
    S.switching = true;
    try {
      let r;
      try {
        r = await POST("api/online/open", Object.assign({ project_id: projectId }, opts));
      } catch (err) {
        if (err.status === 409 && err.code === "already_synced" && !opts.own_copy) {
          S.switching = false;
          const choice = await askAlreadySynced(err.data);
          if (choice === "own") {
            return await openProject(projectId, name, Object.assign({}, opts, { own_copy: true }));
          }
          const opened = choice === "synced" && await openSyncedFolder(err.data.local_root);
          if (opened) d.close();
          else if (st) { st.textContent = "The project was not opened."; st.className = "online-status"; }
          return;
        }
        if (err.status !== 409 || err.code !== "foreign_changes" || opts.discard_foreign) throw err;
        S.switching = false;
        if (await askDiscardForeign(err.data)) {
          return await openProject(projectId, name, Object.assign({}, opts, { discard_foreign: true }));
        }
        if (st) { st.textContent = String(err.message || err); st.className = "online-status err"; }
        return;
      }
      d.close();
      await refreshStatus();
      if (window.CS.app && window.CS.app.applyRootSwitch) {
        await window.CS.app.applyRootSwitch({ root: (r && r.root) || name || "online project" });
      }
      toast("Online project opened", "ok", `${name || projectId} · ${(r && r.root) || ""}`);
    } catch (err) {
      if (st) {
        st.textContent = err.status === 503 ? "The project is not available offline yet — connect once while online."
          : String(err.message || err);
        st.className = "online-status err";
      }
    } finally {
      S.switching = false;
    }
  }

  async function logout() {
    const go = S.active ? await askBeforeLeaving("log out") : { discard: false };
    if (!go) return;
    S.switching = true;
    try {
      const r = await POST("api/online/logout", go.discard ? { discard: true } : {});
      const d = $("#online-sync-dialog");
      if (d && d.open) d.close();
      releaseAll();
      await refreshStatus();
      if (window.CS.app && window.CS.app.applyRootSwitch) {
        await window.CS.app.applyRootSwitch({ root: (r && r.root) || "local project" });
      }
      toast("Logged out", "ok", "The stored password of this connection was removed.");
    } catch (err) {
      toast("Could not log out", "err", String(err.message || err));
    } finally {
      S.switching = false;
    }
  }

  async function closeOnlineProject() {
    const go = await askBeforeLeaving("close");
    if (!go) return;
    S.switching = true;
    try {
      const r = await POST("api/online/close", go.discard ? { discard: true } : {});
      if (r && r.discard_error) toast("The unsent changes could not be discarded", "err", r.discard_error);
      const d = $("#online-connect-dialog");
      if (d) d.close();
      releaseAll();
      await refreshStatus();
      if (window.CS.app && window.CS.app.applyRootSwitch) {
        await window.CS.app.applyRootSwitch({ root: (r && r.root) || "local project" });
      }
      toast("Back to the local project", "ok", (r && r.root) || "");
    } catch (err) {
      toast("Could not close the online project", "err", String(err.message || err));
    } finally {
      S.switching = false;
    }
  }

  function openConnectDialog(prefill) {
    renderConnectDialog();
    const d = $("#online-connect-dialog");
    const c = prefill && typeof prefill === "object" && !(prefill instanceof Event) ? prefill : null;
    if (c && !S.active) {
      const kind = $("#online-kind", d);
      if (kind) {
        kind.value = c.backend === "nextcloud" || c.kind === "nextcloud"
          ? (isSyncAndShare(c.url || c.server) ? "syncandshare" : "nextcloud") : "server";
        kind.dispatchEvent(new Event("change"));
      }
      const set = (id, v) => { const el = $(id, d); if (el && v) el.value = v; };
      set("#online-server", c.url || c.server);
      set("#online-username", c.username);
      set("#online-folder", c.folder);
      const pw = $("#online-password", d);
      if (pw) pw.value = "";                       // never prefilled
    }
    openDialog(d);
    if (!S.active) loadSaved().then(renderSavedList);
    const focus = c ? $("#online-password", d) : $("#online-server", d);
    if (focus) setTimeout(() => focus.focus(), 30);
  }

  /* ---------------------------------------------------------------- invite / join */

  function buildJoinBlock() {
    const block = h("div", { class: "online-join", id: "online-join" });
    const text = h("textarea", {
      class: "input online-invite-text", id: "online-invite-text", rows: "3",
      spellcheck: "false", placeholder: "Paste the invitation link or the invitation here",
    });
    const file = h("input", { class: "input", id: "online-invite-file", type: "file",
      accept: ".csinvite,text/plain" });
    const pass = h("input", { class: "input", id: "online-invite-passphrase", type: "password",
      autocomplete: "off", placeholder: "the passphrase you were given" });
    const passField = h("label", { class: "online-field", id: "online-invite-pass-field", hidden: true },
      h("span", { text: "Passphrase" }), pass);
    // a server's one-time link: the person chooses their password right here
    const pw = (id, label) => h("label", { class: "online-field" }, h("span", { text: label }),
      h("input", { class: "input", id, type: "password", autocomplete: "new-password", minlength: "8" }));
    const newPass = h("div", { class: "online-row", id: "online-invite-newpass", hidden: true },
      pw("online-invite-pw1", "Choose a password (at least 8 characters)"),
      pw("online-invite-pw2", "Repeat the password"));
    let typing = 0;
    text.addEventListener("input", () => {
      clearTimeout(typing);
      typing = setTimeout(() => { describeInvite(); }, 400);
    });
    const status = h("p", { class: "online-status", id: "online-invite-status" });
    const btn = h("button", { class: "btn primary", id: "online-join-btn", type: "button",
      text: "Join" });
    const diagBtn = h("button", { class: "btn ghost", id: "online-invite-diagnose", type: "button",
      text: "Test connection" });
    diagBtn.addEventListener("click", () => diagnoseInvite());
    const fileBtn = h("button", { class: "btn ghost", id: "online-invite-open", type: "button",
      text: "Open file…" });

    block.append(
      h("h4", { text: "Join with an invitation" }),
      h("p", { class: "online-muted",
        text: "Paste the link or text the project owner sent you, or open the .csinvite file "
          + "(you can also drop it here)." }),
      text,
      passField,
      newPass,
      status,
      h("div", { class: "online-actions" }, btn, fileBtn, diagBtn),
    );
    file.hidden = true;
    fileBtn.addEventListener("click", () => file.click());
    file.addEventListener("change", async () => {
      const picked = file.files && file.files[0];
      if (!picked) return;
      await loadInviteFile(picked);
    });
    btn.addEventListener("click", () => joinWithInvitation());
    // drop a .csinvite straight onto the dialog
    block.addEventListener("dragover", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
        e.preventDefault();
        block.classList.add("is-drop");
      }
    });
    block.addEventListener("dragleave", () => block.classList.remove("is-drop"));
    block.addEventListener("drop", async (e) => {
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault();
      block.classList.remove("is-drop");
      await loadInviteFile(e.dataTransfer.files[0]);
    });
    return block;
  }

  async function loadInviteFile(file) {
    const text = document.getElementById("online-invite-text");
    const status = document.getElementById("online-invite-status");
    try {
      const raw = await file.text();
      if (text) text.value = raw;
      if (status) {
        status.textContent = `Read ${file.name} — now press “Join”.`;
        status.className = "online-status";
      }
      await describeInvite();
    } catch (err) {
      if (status) {
        status.textContent = `Could not read ${file.name}: ${String(err.message || err)}`;
        status.className = "online-status err";
      }
    }
  }

  /* Ask the app what this invitation needs (only the passphrase field hides or
     shows); the invitation itself is never decoded in the browser. */
  async function describeInvite() {
    const text = (($("#online-invite-text") || {}).value || "").trim();
    const passField = $("#online-invite-pass-field");
    const newPass = $("#online-invite-newpass");
    const st = $("#online-invite-status");
    S.inviteError = null;
    if (!text) {
      if (passField) passField.hidden = true;
      if (newPass) newPass.hidden = true;
      return null;
    }
    try {
      const info = await POST("api/online/invite", { text });
      if (passField) passField.hidden = !info.needs_passphrase;
      if (newPass) newPass.hidden = !info.needs_password;
      if (st) {
        st.className = "online-status";
        st.textContent = `Invitation for ${info.display_name || info.username || "you"}`
          + (info.project ? ` to “${info.project}”` : "")
          + (info.needs_password ? `. Your username will be ${info.username}.` : ".");
      }
      return info;
    } catch (err) {
      S.inviteError = err;
      if (passField) passField.hidden = true;
      if (newPass) newPass.hidden = true;
      return null;
    }
  }

  async function joinWithInvitation() {
    const d = $("#online-connect-dialog");
    const textEl = $("#online-invite-text", d);
    const passEl = $("#online-invite-passphrase", d);
    const st = $("#online-invite-status", d);
    const btn = $("#online-join-btn", d);
    const text = (textEl.value || "").trim();
    const passphrase = (passEl.value || "") || null;
    const say = (msg, kind) => {
      if (!st) return;
      st.textContent = msg;
      st.className = "online-status" + (kind === "err" ? " err" : "");
    };
    if (!text) {
      say("Paste the invitation the project owner sent you, or open the .csinvite file.", "err");
      return;
    }
    say("Checking the invitation…");
    const info = await describeInvite();
    if (!info) {
      const known = S.inviteError && S.inviteError.code !== "not_invitation";
      say(known ? inviteErrorText(S.inviteError)
        : "This is not a CodingStudio invitation. Paste the whole link or text you received.", "err");
      return;
    }
    let password = null;
    if (info.needs_password) {
      password = ($("#online-invite-pw1", d) || {}).value || "";
      if (password.length < 8) { say("Choose a password with at least 8 characters.", "err"); return; }
      if (password !== (($("#online-invite-pw2", d) || {}).value || "")) {
        say("The two passwords are not the same.", "err");
        return;
      }
    }
    if (info.needs_passphrase && !passphrase) {
      say(`${info.display_name || "This invitation"} is protected with a passphrase — type it above.`, "err");
      const pf = $("#online-invite-pass-field", d);
      if (pf) pf.hidden = false;
      return;
    }
    if (btn) { btn.disabled = true; btn.textContent = "Joining…"; }
    S.switching = true;
    try {
      const r = await POST("api/online/join", { text, passphrase, password });
      ["#online-invite-pw1", "#online-invite-pw2"].forEach((id) => { const f = $(id, d); if (f) f.value = ""; });
      if (textEl) textEl.value = "";
      if (passEl) passEl.value = "";
      d.close();
      await refreshStatus();
      if (window.CS.app && window.CS.app.applyRootSwitch) {
        await window.CS.app.applyRootSwitch({ root: (r && r.root) || "online project" });
      }
      const who = (r && r.project && r.project.display_name) || "you";
      toast("Joined the project", "ok", `${(r && r.project && r.project.name) || ""} · ${who}`);
    } catch (err) {
      say(inviteErrorText(err), "err");
    } finally {
      S.switching = false;
      if (btn) { btn.disabled = false; btn.textContent = "Join"; }
    }
  }

  function invitationDiagnostics(result) {
    const box = h("div", { class: "online-diag", id: "online-invite-diag" });
    box.append(h("h5", { text: result && result.ok ? "The project is reachable" : "Connection test" }));
    const rows = ((result && result.steps) || []).map((s) => h("div", { class: "online-diag-row" },
      h("span", { class: "online-diag-step", text: s.step }),
      h("span", { class: "online-diag-ok" + (s.ok ? "" : " bad"), text: s.ok ? "ok" : "failed" }),
      h("span", { class: "online-diag-detail", text: s.error || s.detail || s.protocol ||
        (s.address && s.address.join ? s.address.join(", ") : "") ||
        (s.ms !== undefined ? `${s.ms} ms` : "") ||
        (s.entries !== undefined ? `${s.entries} entries` : "") })));
    if (rows.length) box.append(...rows);
    if (result && result.hint) box.append(h("p", { class: "online-status err", text: result.hint }));
    if (result && result.tls) {
      box.append(h("p", { class: "online-muted", text:
        `Certificates: ${result.tls.ca_count || 0} trusted (${result.tls.ca_file || "system"})` }));
    }
    return box;
  }

  async function diagnoseInvite() {
    const st = $("#online-invite-status");
    const old = $("#online-invite-diag");
    if (old) old.remove();
    const text = (($("#online-invite-text") || {}).value || "").trim();
    const passphrase = (($("#online-invite-passphrase") || {}).value || "");
    const say = (msg, kind) => {
      if (!st) return;
      st.textContent = msg;
      st.className = "online-status" + (kind === "err" ? " err" : "");
    };
    if (!text) { say("Paste the invitation first, then test the connection.", "err"); return; }
    say("Testing name resolution, encrypted connection and access…");
    try {
      const r = await POST("api/online/diagnose", { text, passphrase });
      say(r && r.ok ? "Reachable." : "See the steps below.", r && r.ok ? "" : "err");
      const block = $("#online-join");
      if (block) block.append(invitationDiagnostics(r));
    } catch (err) {
      say(String((err && err.message) || err), "err");
    }
  }

  function inviteErrorText(err) {
    const code = err && err.code;
    const msg = String((err && err.message) || err || "");
    if (code === "needs_passphrase") return "This invitation is protected with a passphrase — type it above.";
    if (code === "wrong_passphrase") return "Wrong passphrase for this invitation.";
    if (code === "newer_version") return "This invitation was made by a newer version of CodingStudio. Update the app and try again.";
    if (code === "not_invitation") return "This is not an invitation. Paste the whole text the owner sent you.";
    if (code === "damaged") return "This invitation is damaged — it may have been cut off by an e-mail program. Ask for a new one.";
    if (err && err.status === 401) return msg || "The share link no longer works — ask the owner for a new invitation.";
    if (err && err.status === 503) {
      const detail = msg && msg !== "offline" ? ` (${msg})` : "";
      return "The project cannot be reached right now" + detail + ". Press “Test connection” "
        + "below to see which step fails.";
    }
    return msg || "The invitation could not be used.";
  }

  /* ---------------------------------------------------------------- sync panel */
  function buildSyncDialog() {
    const d = ensureDialog("online-sync-dialog", "wide online-sync");
    d.innerHTML = "";
    const body = h("div", { class: "sheet-body" });
    const head = h("header", { class: "online-head" },
      h("div", {},
        h("h3", { text: "Online project" }),
        h("p", { id: "online-sync-sub", class: "online-sub", text: "" })),
      h("span", { class: "online-grow" }),
      h("button", { class: "btn primary", id: "online-sync-now", type: "button", text: "Sync now" }),
    );
    body.appendChild(head);

    const grid = h("div", { class: "online-grid" });
    grid.append(
      h("section", { class: "online-card", id: "online-card-state" }),
      h("section", { class: "online-card" },
        h("div", { id: "online-card-cache" }),
        h("div", { class: "online-sub-block", id: "online-card-offline" })),
    );
    body.append(grid,
      h("section", { class: "online-card", id: "online-card-conflicts" }),
      h("section", { class: "online-card", id: "online-card-presence" }),
      h("section", { class: "online-card", id: "online-card-locks" }),
    );

    const foot = h("div", { class: "sheet-foot" },
      h("button", { class: "btn ghost", id: "online-sync-close", type: "button", text: "Close" }));
    d.append(body, foot);

    $("#online-sync-close", d).addEventListener("click", () => d.close());
    $("#online-sync-now", d).addEventListener("click", syncNow);
    return d;
  }

  async function syncNow() {
    const btn = $("#online-sync-now");
    if (btn) { btn.disabled = true; btn.textContent = "Syncing…"; }
    try {
      const r = await POST("api/online/sync", {});
      await refreshStatus();
      await loadPanelData();
      const mode = S.mode;
      if (mode === "offline") toast("Still offline", "err", "The server cannot be reached; changes stay queued.");
      else toast("Synced", "ok", r && r.pushed != null ? `${r.pushed} pushed` : "");
    } catch (err) {
      toast("Sync failed", "err", String(err.message || err));
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Sync now"; }
    }
  }

  async function loadPanelData() {
    if (!S.active) return;
    S.lastPresence = "";        // the panel always asks for a fresh heartbeat
    const jobs = [
      GET("api/online/conflicts").then((d) => {
        S.conflicts = (d && d.conflicts) || [];
        S.conflictsLoaded = true;
        S.conflictsError = "";
      }).catch((err) => {
        S.conflictsLoaded = false;
        S.conflictsError = String(err.message || err);
      }),
      GET("api/online/locks").then((d) => { S.locks = (d && d.locks) || []; }).catch(() => {}),
      GET("api/online/cache").then((d) => { S.cache = d || null; }).catch(() => {}),
      Promise.resolve(sendPresence()),
    ];
    await Promise.all(jobs);
    renderStateCard();
    renderCacheCard();
    renderConflictsCard();
    renderPresenceIfOpen();
    renderLocksIfOpen();
    renderOfflineCard();
  }

  function card(id, title, ...kids) {
    const host = $("#" + id);
    if (!host) return null;
    host.innerHTML = "";
    host.appendChild(h("h4", { text: title }));
    kids.forEach((k) => k && host.appendChild(k));
    return host;
  }

  function kv(pairs) {
    const box = h("div", { class: "online-kv" });
    pairs.forEach(([k, v]) => {
      box.append(h("span", { text: k }), h("b", { text: v === null || v === undefined || v === "" ? "—" : String(v) }));
    });
    return box;
  }

  const MODE_TEXT = { online: "connected", syncing: "sending and receiving changes", offline: "offline",
    error: "sync problem", connecting: "connecting" };

  function renderStateCard() {
    const st = S.status || {};
    const box = card("online-card-state", "Connection",
      kv([
        ["Project", st.project_name],
        [st.backend === "nextcloud" ? davLabel(st.server) : "Server", st.server],
        ["User", st.user],
        ["Role", me().role],
        ["Signed in", isLinkMode() ? "share link (invitation)" : "account"],
        ["Access", isReadonly() ? "read-only" : "read & write"],
        ["State", MODE_TEXT[S.mode] || S.mode],
        ["Last sync", when(st.last_sync)],
        ["Changes not sent yet", st.pending || 0],
        ["Conflicts", S.conflictCount],
        ...(st.next_retry_in != null ? [["Next try in", `${Math.round(Number(st.next_retry_in))} s`]] : []),
      ]));
    if (!box) return;
    const dl = downloadInfo(st);
    if (dl) {
      box.appendChild(h("p", { class: "online-sub", text: dl.long }));
      box.appendChild(h("div", { class: "oc-progress" },
        h("div", { class: "oc-progress-bar", style: `width:${dl.pct}%` })));
      box.appendChild(kv(dl.rows));
    }
    if (st.last_error) {
      box.appendChild(h("p", { class: "online-warn", text: String(st.last_error) }));
    }
    box.appendChild(h("div", { class: "online-actions" },
      h("button", { class: "btn", type: "button", text: "Open online project…",
        onclick: () => { const d = $("#online-sync-dialog"); if (d && d.open) d.close(); openConnectDialog(); } }),
      h("button", { class: "btn ghost danger", type: "button", text: "Close online project",
        onclick: () => { const d = $("#online-sync-dialog"); if (d && d.open) d.close(); closeOnlineProject(); } }),
      h("button", { class: "btn ghost danger", type: "button", text: "Log out",
        title: "Close the project and remove the stored password of this connection",
        onclick: () => logout() })));
  }

  function renderCacheCard() {
    const c = S.cache || {};
    const limit = Number(c.limit_mb) || 1000;
    const used = Number(c.used_mb) || 0;
    const pinned = Array.isArray(c.pinned) ? c.pinned : [];
    const save = async (patch) => {
      try {
        S.cache = await POST("api/online/cache", patch);
        renderCacheCard();
      } catch (err) { toast("Cache setting not saved", "err", String(err.message || err)); }
    };
    const range = h("input", { type: "range", min: "200", max: "20000", step: "100", value: String(limit), class: "online-range" });
    const num = h("input", { type: "number", min: "200", max: "20000", step: "100", value: String(limit), class: "input online-num" });
    range.addEventListener("input", () => { num.value = range.value; });
    range.addEventListener("change", () => save({ limit_mb: Number(range.value) }));
    num.addEventListener("change", () => save({ limit_mb: Number(num.value) || 1000 }));
    const supp = h("input", { type: "checkbox", class: "online-check", checked: !!c.supplements });
    supp.addEventListener("change", () => save({ supplements: supp.checked }));

    const bar = h("div", { class: "online-bar" },
      h("i", { style: `width:${limit ? Math.min(100, Math.round(used / limit * 100)) : 0}%` }));

    const box = card("online-card-cache", "Cache and offline papers",
      kv([["Used", mb(used)], ["Papers kept offline", pinned.length]]),
      bar,
      h("label", { class: "online-field inline" }, h("span", { text: "Limit" }), range, num, h("span", { class: "online-muted", text: "MB" })),
      h("label", { class: "online-field inline" }, h("span", { text: "Supplements" }), supp,
        h("span", { class: "online-muted", text: "download supplements too" })),
      h("div", { class: "online-actions" },
        h("button", { class: "btn", type: "button", text: "Pre-load my assignments", onclick: preloadMine }),
        h("button", { class: "btn ghost danger", type: "button", text: "Clear cache", onclick: clearCache })));
    if (!box) return;
    if (pinned.length) {
      const chips = h("div", { class: "online-chips" });
      pinned.forEach((k) => {
        const chip = h("span", { class: "online-chip" }, h("span", { text: k }));
        chip.appendChild(h("button", {
          class: "online-chip-x", type: "button", title: `Stop keeping ${k} offline`, text: "×",
          onclick: () => unpin([k]),
        }));
        chips.appendChild(chip);
      });
      box.appendChild(chips);
    } else {
      box.appendChild(h("p", { class: "online-muted", text: "No paper is kept offline yet." }));
    }
  }

  async function myAssignmentKeys() {
    try {
      const d = await GET("api/online/assignments?stage=coding");
      const my = new Set(myAssignedTags().map((t) => String(t).toLowerCase()));
      const rows = (d && d.assignments) || [];
      const keys = rows
        .filter((r) => r && r.key && (!my.size || !r.tag || my.has(String(r.tag).toLowerCase())))
        .map((r) => r.key);
      return Array.from(new Set(keys));
    } catch { return []; }
  }

  async function preloadMine() {
    try {
      const keys = await myAssignmentKeys();
      await POST("api/online/cache/preload", { keys });
      S.cache = await GET("api/online/cache").catch(() => S.cache);
      renderCacheCard();
      toast("Pre-loading your assignments", "ok", keys.length ? `${keys.length} papers` : "nothing assigned");
    } catch (err) {
      toast("Pre-load failed", "err", String(err.message || err));
    }
  }

  async function unpin(keys) {
    try {
      await POST("api/online/cache/unpin", { keys });
      S.cache = await GET("api/online/cache").catch(() => S.cache);
      renderCacheCard();
    } catch (err) { toast("Unpin failed", "err", String(err.message || err)); }
  }

  async function clearCache() {
    try {
      await POST("api/online/cache/clear", {});
      S.cache = await GET("api/online/cache").catch(() => S.cache);
      renderCacheCard();
      toast("Cache cleared", "ok", "Papers kept offline and your own files stay.");
    } catch (err) { toast("Could not clear the cache", "err", String(err.message || err)); }
  }

  function renderConflictsCard() {
    const rows = S.conflicts || [];
    const total = S.conflictCount || (S.conflictsLoaded ? rows.length : 0);
    const box = card("online-card-conflicts", `Conflicts (${total})`);
    if (!box) return;
    if (!S.conflictsLoaded) {
      box.appendChild(h("p", { class: "online-muted",
        text: S.conflictsError ? `The conflict list could not be loaded: ${S.conflictsError}`
          : "Loading conflicts…" }));
      return;
    }
    if (!rows.length) {
      box.appendChild(h("p", { class: "online-muted", text: "No conflicts — your edits merged cleanly." }));
      return;
    }
    // mass resolution first (a local analysis run can leave dozens): all, or the ticked ones
    const picked = S.conflictPick || (S.conflictPick = new Set());
    for (const id of Array.from(picked)) if (!rows.some((c) => String(c.id) === id)) picked.delete(id);
    const bulk = async (resolution, ids) => {
      const n = ids ? ids.length : rows.length;
      const cd = window.CS && window.CS.confirmDialog;
      const what = ids ? `the ${n} ticked file${n === 1 ? "" : "s"}` : `every file in the list (${n})`;
      const text = resolution === "mine"
        ? `Your version of ${what} replaces the server copy.`
        : `The server copy of ${what} is kept and your version is dropped (a copy of yours stays in the project's .studio/conflicts folder).`;
      const label = resolution === "mine" ? "Keep mine" : "Keep theirs";
      const ok = cd ? await cd(`${label} for ${n} conflict${n === 1 ? "" : "s"}?`, text, label, resolution === "mine")
        : window.confirm(text);
      if (ok !== true) return;
      bar.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try {
        const r = await POST("api/online/conflicts/resolve-all", ids ? { resolution, ids } : { resolution });
        await POST("api/online/sync", {}).catch(() => {});
        await refreshStatus();
        const failed = (r && r.failed) || [];
        toast(failed.length ? "Some conflicts are still open" : "Conflicts resolved",
          failed.length ? "err" : "ok",
          `${(r && r.resolved) || 0} resolved` + (failed.length ? `, ${failed.length} failed: ${failed[0].error}` : ""));
        picked.clear();
      } catch (err) {
        toast("Could not resolve the conflicts", "err", String(err.message || err));
      }
      await loadPanelData();
    };
    const selCount = h("span", { class: "online-muted" });
    const mineSel = h("button", { class: "btn", type: "button", text: "Keep mine for ticked" });
    const theirsSel = h("button", { class: "btn", type: "button", text: "Keep theirs for ticked" });
    const mineAll = h("button", { class: "btn", type: "button", text: `Keep mine for all ${rows.length}` });
    const theirsAll = h("button", { class: "btn", type: "button", text: `Keep theirs for all ${rows.length}` });
    const syncSel = () => {
      const n = picked.size;
      selCount.textContent = n ? `${n} ticked` : "";
      mineSel.hidden = theirsSel.hidden = !n;
      allBox.checked = n > 0 && n === rows.length;
      allBox.indeterminate = n > 0 && n < rows.length;
    };
    mineSel.onclick = () => bulk("mine", Array.from(picked));
    theirsSel.onclick = () => bulk("theirs", Array.from(picked));
    mineAll.onclick = () => bulk("mine", null);
    theirsAll.onclick = () => bulk("theirs", null);
    const allBox = h("input", { type: "checkbox", "aria-label": "Tick all conflicts" });
    allBox.onchange = () => {
      if (allBox.checked) rows.forEach((c) => picked.add(String(c.id))); else picked.clear();
      list.querySelectorAll("input[type=checkbox]").forEach((b) => { b.checked = allBox.checked; });
      syncSel();
    };
    const bar = h("div", { class: "online-actions" },
      h("label", { class: "online-muted" }, allBox, " all"), selCount, mineSel, theirsSel, mineAll, theirsAll);
    box.appendChild(bar);
    const list = h("div", { class: "online-list" });
    rows.forEach((c) => {
      const id = String(c.id);
      const tick = h("input", { type: "checkbox", "aria-label": `Tick ${c.path || id}` });
      tick.checked = picked.has(id);
      tick.onchange = () => { if (tick.checked) picked.add(id); else picked.delete(id); syncSel(); };
      list.appendChild(h("div", { class: "online-row-item", style: "display:flex;align-items:center;gap:6px" },
        tick,
        h("button", {
          class: "online-row-item", type: "button", style: "flex:1;border:0;background:none;padding:0",
          onclick: () => openConflict(c.id),
        },
          icon("i-alert", 13),
          h("span", { class: "online-grow", text: c.path || `conflict ${c.id}` }),
          h("span", { class: "online-muted", text: when(c.ts) }),
        )));
    });
    box.appendChild(list);
    syncSel();
  }

  function renderPresenceIfOpen() {
    if (!document.getElementById("online-card-presence")) return;
    const others = S.others || [];
    const box = $("#online-card-presence");
    if (!box || !S.active) return;
    box.innerHTML = "";
    box.appendChild(h("h4", { text: `Who is working on what (${others.length})` }));
    const copies = others.filter((o) => o && o.same_identity);
    if (copies.length) {
      // not a block - a second device of the same person is legitimate - but
      // the accidental forward is exactly what this sentence is for
      box.appendChild(h("p", { class: "online-warn", id: "online-presence-warn",
        text: `Your invitation is also in use on another computer (${when(copies[0].ts)}). `
          + "If that is not you, ask the owner for your own invitation." }));
      if (!S.warnedSameIdentity) {
        S.warnedSameIdentity = true;
        toast("Your invitation is in use on another computer",
          "err",
          "If that is not you, ask the project owner for your own invitation.");
      }
    }
    if (!others.length) {
      box.appendChild(h("p", { class: "online-muted", text: "Nobody else is in this project right now." }));
      return;
    }
    const list = h("div", { class: "online-list" });
    others.forEach((o) => {
      list.appendChild(h("div", { class: "online-row-item static" },
        h("span", { class: "online-dot-sm" }),
        h("span", { class: "online-grow" },
          h("b", { text: o.display_name || o.user || "?" }),
          o.same_identity ? h("span", { class: "online-muted", text: " · also your invitation" }) : null,
          h("span", { class: "online-muted", text: o.key ? ` · ${o.key}` : "" }),
          h("span", { class: "online-muted", text: o.tab ? ` · ${o.tab}` : "" })),
        h("span", { class: "online-muted", text: when(o.ts) }),
      ));
    });
    box.appendChild(list);
  }

  function renderLocksIfOpen() {
    if (!document.getElementById("online-card-locks")) return;
    if (!S.active) return;
    const rows = S.locks || [];
    const box = $("#online-card-locks");
    box.innerHTML = "";
    box.appendChild(h("h4", { text: `Locks (${rows.length})` }));
    if (!rows.length) {
      box.appendChild(h("p", { class: "online-muted", text: "No study is locked." }));
      return;
    }
    const list = h("div", { class: "online-list" });
    rows.forEach((l) => {
      const who = l.display_name || l.user || "?";
      const mine = l.mine === true;
      const until = l.expires ? String(l.expires).replace("T", " ").slice(0, 16) : "";
      const row = h("div", { class: "online-row-item static" },
        icon("i-lock", 13),
        h("span", { class: "online-grow" },
          h("b", { text: l.key }),
          h("span", { class: "online-muted", text: ` · ${who}${mine ? " (you)" : ""}` }),
          h("span", { class: "online-muted", text: until ? ` · until ${until}` : "" }),
          h("span", { class: "online-muted", text: l.offline ? " · offline lease" : "" }),
          h("span", { class: "online-muted", text: l.expired ? " · expired" : "" })),
      );
      if (isOwner()) {
        row.appendChild(h("button", {
          class: "btn ghost danger", type: "button", text: "Force release",
          onclick: () => forceRelease(l.key),
        }));
      }
      list.appendChild(row);
    });
    box.appendChild(list);
  }

  async function forceRelease(key) {
    try {
      await DELETE(`api/online/locks/${encodeURIComponent(key)}?force=1`);
      await fetchLocks();
      renderLocksIfOpen();
      if (window.CS.app) window.CS.app.renderPaperList();
      toast("Lock released", "ok", key);
    } catch (err) {
      toast("Could not release the lock", "err", String(err.message || err));
    }
  }

  function renderOfflineCard() {
    const box = $("#online-card-offline");
    if (!box) return;
    box.innerHTML = "";
    box.appendChild(h("h5", { text: "Take papers offline" }));
    box.appendChild(h("p", { class: "online-muted",
      text: "Downloads your assigned papers and reserves them for you, so you can code without a connection." }));

    const maxH = Number(settings().max_offline_lease_h) || 72;
    const hours = h("input", { class: "input online-num", id: "online-offline-hours", type: "number", min: "1", max: String(maxH), value: "72" });
    const list = h("div", { class: "online-list online-scroll", id: "online-offline-list" }, h("p", { class: "online-muted", text: "Loading your assignments…" }));
    const go = h("button", { class: "btn primary", type: "button", text: "Take offline" });
    box.append(
      h("label", { class: "online-field inline" }, h("span", { text: "Reserve for" }), hours,
        h("span", { class: "online-muted", text: `hours (max ${maxH})` })),
      list,
      h("div", { class: "online-actions" }, go));

    go.addEventListener("click", () => takeOffline(list, hours));

    // Fill the key list from the coder's assignments.
    GET("api/online/assignments?stage=coding").then((d) => {
      const my = new Set(myAssignedTags().map((t) => String(t).toLowerCase()));
      const rows = ((d && d.assignments) || [])
        .filter((r) => r && r.key && (!my.size || !r.tag || my.has(String(r.tag).toLowerCase())));
      const keys = Array.from(new Set(rows.map((r) => r.key)));
      list.innerHTML = "";
      if (!keys.length) {
        list.appendChild(h("p", { class: "online-muted", text: "No papers are assigned to you yet." }));
        return;
      }
      keys.forEach((k) => {
        const cb = h("input", { type: "checkbox", class: "online-check", value: k });
        list.appendChild(h("label", { class: "online-check-row" }, cb, h("span", { text: k })));
      });
    }).catch(() => {
      list.innerHTML = "";
      list.appendChild(h("p", { class: "online-muted", text: "Assignments are not available." }));
    });
  }

  async function takeOffline(list, hoursEl) {
    const keys = $$("input[type=checkbox]:checked", list).map((c) => c.value);
    if (!keys.length) { toast("Pick at least one paper", "err"); return; }
    const maxH = Number(settings().max_offline_lease_h) || 72;
    const hours = Math.min(maxH, Math.max(1, Number(hoursEl && hoursEl.value) || 72));
    let leased = 0;
    for (const key of keys) {
      try {
        await POST(`api/online/locks/${encodeURIComponent(key)}`, { offline_hours: hours });
        leased += 1;
      } catch (err) {
        // 409: somebody else holds it — the pin below is still worth doing
        if (err.status !== 409) continue;
      }
    }
    try {
      await POST("api/online/cache/pin", { keys });
      S.cache = await GET("api/online/cache").catch(() => S.cache);
      renderCacheCard();
    } catch (err) {
      toast("Pinning failed", "err", String(err.message || err));
    }
    await fetchLocks();
    renderLocksIfOpen();
    toast("Taken offline", "ok", `${keys.length} downloaded, ${leased} reserved for ${hours} hours`);
  }

  function openSyncPanel() {
    if (!S.active) { openConnectDialog(); return; }
    buildSyncDialog();
    const sub = $("#online-sync-sub");
    if (sub) {
      sub.textContent = [S.status && S.status.project_name, S.status && S.status.server,
        S.status && S.status.user].filter(Boolean).join(" · ");
    }
    renderStateCard();
    renderCacheCard();
    renderOfflineCard();
    loadPanelData();
    openDialog($("#online-sync-dialog"));
  }

  /* ---------------------------------------------------------------- conflicts */
  function buildConflictDialog() {
    const d = ensureDialog("online-conflict-dialog", "wide online-conflict");
    d.innerHTML = "";
    const body = h("div", { class: "sheet-body" });
    body.appendChild(h("header", { class: "online-head" },
      h("div", {},
        h("h3", { text: "Conflict" }),
        h("p", { class: "online-sub", id: "online-conflict-path", text: "" })),
      h("span", { class: "online-grow" })));
    body.appendChild(h("div", { class: "online-compare", id: "online-compare" }));
    body.appendChild(h("div", { class: "online-merged", id: "online-merged", hidden: true },
      h("label", { class: "online-field" },
        h("span", { text: "Merged text (starts from yours)" }),
        h("textarea", { class: "textarea online-merge-text", id: "online-merge-text", spellcheck: "false" }))));
    const foot = h("div", { class: "sheet-foot" },
      h("button", { class: "btn ghost", id: "online-conflict-close", type: "button", text: "Close" }),
      h("span", { style: "flex:1" }),
      h("button", { class: "btn", id: "online-keep-theirs", type: "button", text: "Keep theirs" }),
      h("button", { class: "btn", id: "online-keep-mine", type: "button", text: "Keep mine" }),
      h("button", { class: "btn primary", id: "online-edit-merged", type: "button", text: "Edit merged" }),
      h("button", { class: "btn primary", id: "online-save-merged", type: "button", text: "Save merged", hidden: true }));
    d.append(body, foot);
    $("#online-conflict-close", d).addEventListener("click", () => d.close());
    return d;
  }

  async function openConflict(id, preloaded) {
    const d = buildConflictDialog();
    const cmp = $("#online-compare", d);
    const pathEl = $("#online-conflict-path", d);
    cmp.innerHTML = "";
    cmp.appendChild(h("p", { class: "online-muted", text: "Loading…" }));
    openDialog(d);
    let c = preloaded || null;
    if (!c) {
      try {
        c = await GET(`api/online/conflicts/${encodeURIComponent(id)}`);
      } catch (err) {
        cmp.innerHTML = "";
        cmp.appendChild(h("p", { class: "online-warn", text: String(err.message || err) }));
        return;
      }
    }
    if (pathEl) pathEl.textContent = c.path || "";
    cmp.innerHTML = "";
    const merged = $("#online-merged", d);
    const area = $("#online-merge-text", d);
    const mine = $("#online-keep-mine", d);
    const theirs = $("#online-keep-theirs", d);
    const editBtn = $("#online-edit-merged", d);
    const saveBtn = $("#online-save-merged", d);
    const kb = (n) => `${Math.max(1, Math.round(Number(n || 0) / 1024)).toLocaleString()} KB`;
    if (c.binary || c.too_large) {
      // a PDF, an image, a workbook ... (or a huge text): no text view, no merge
      cmp.append(h("p", { class: "online-muted",
        text: (c.binary ? "This file is not text (a PDF, an image, a workbook …), so the two versions cannot be shown side by side or merged. "
          : "This file is too large to show here. ")
          + `Yours: ${kb(c.mine_size)} · on the server: ${kb(c.theirs_size)}. `
          + "Keep yours to replace the server copy, or keep theirs to drop your version." }));
      if (merged) merged.hidden = true;
      editBtn.hidden = true;
      saveBtn.hidden = true;
    } else {
      editBtn.hidden = false;
      saveBtn.hidden = true;
      if (merged) merged.hidden = true;
      cmp.append(
        h("div", { class: "online-pane" },
          h("h5", { text: "Mine" }),
          h("pre", { class: "online-pre", text: c.mine_text || "(empty)" })),
        h("div", { class: "online-pane" },
          h("h5", { text: "Theirs" }),
          h("pre", { class: "online-pre", text: c.theirs_text || "(empty)" })),
      );
    }
    [mine, theirs, editBtn, saveBtn].forEach((b) => { if (b) b.disabled = false; });

    const resolve = async (resolution, text) => {
      [mine, theirs, editBtn, saveBtn].forEach((b) => { if (b) b.disabled = true; });
      if (c.__preview) {
        d.close();
        toast("Conflict resolved", "ok", "preview only — nothing was sent");
        return;
      }
      try {
        await POST(`api/online/conflicts/${encodeURIComponent(id)}/resolve`,
          { resolution, merged_text: text });
        await POST("api/online/sync", {}).catch(() => {});
        await refreshStatus();
        d.close();
        toast("Conflict resolved", "ok", resolution === "merged" ? "your merged version was kept" : `kept ${resolution === "mine" ? "yours" : "theirs"}`);
        await loadPanelData();
      } catch (err) {
        toast("Could not resolve the conflict", "err", String(err.message || err));
        [mine, theirs, editBtn, saveBtn].forEach((b) => { if (b) b.disabled = false; });
      }
    };
    mine.onclick = () => resolve("mine", null);
    theirs.onclick = () => resolve("theirs", null);
    editBtn.onclick = () => {
      merged.hidden = false;
      area.value = c.mine_text || "";
      editBtn.hidden = true;
      saveBtn.hidden = false;
      setTimeout(() => area.focus(), 30);
    };
    saveBtn.onclick = () => resolve("merged", area.value);
  }

  /* ---------------------------------------------------------------- offline errors */
  function offlineNotice(err) {
    if (!S.active || !err) return false;
    const offline = err.status === 503 || err.code === "offline"
      || /offline/i.test(String(err.code || ""));
    if (!offline) return false;
    toast("Not available offline", "err",
      "This paper has not been downloaded. Use “Take papers offline” (click the online badge) and it opens without a connection.");
    return true;
  }

  /* ---------------------------------------------------------------- boot */
  /* The project settings page is a module of its own (admin_online.js/.css)
     that settings.js mounts; it is pulled in here, once. */
  function ensureAdminAssets() {
    if (!document.getElementById("online-admin-root")) return;
    if (!document.querySelector('script[src="static/admin_online.js"]')) {
      const s = document.createElement("script");
      s.src = "static/admin_online.js";
      s.defer = true;
      document.body.appendChild(s);
    }
    if (!document.querySelector('link[href="static/admin_online.css"]')) {
      const l = document.createElement("link");
      l.rel = "stylesheet";
      l.href = "static/admin_online.css";
      document.head.appendChild(l);
    }
  }

  function boot() {
    if (S.booted) return;
    S.booted = true;

    ensureAdminAssets();
    const badge = $("#online-badge");
    if (badge) badge.addEventListener("click", () => openSyncPanel());
    const projectOnline = $("#project-online");
    if (projectOnline) {
      projectOnline.addEventListener("click", () => {
        const pd = $("#project-dialog");
        if (pd && pd.open) pd.close();
        openConnectDialog();
      });
    }

    // the heartbeat follows the open paper and the active tab
    document.addEventListener("cs:view", () => { S.lastPresence = ""; sendPresence(); });
    window.addEventListener("cs:paper", () => { S.lastPresence = ""; sendPresence(); });
    window.addEventListener("beforeunload", () => { releaseAll(); });

    /* Design review without a studio server: ?online=preview paints the badge
       and the sync panel from a synthetic status and starts no polling.  It is
       the only way the online chrome can be looked at on a local folder. */
    try {
      const q = new URLSearchParams(location.search);
      if (q.get("online") === "preview") {
        window.CSOnline._preview({
          active: true,
          mode: q.get("mode") || "online",
          pending: Number(q.get("pending") || 2),
          conflicts: Number(q.get("conflicts") || 1),
          last_sync: new Date(Date.now() - 4 * 60 * 1000).toISOString(),
          server: "https://studio.example.org",
          user: "anna",
          project_name: "Misinformation interventions (preview)",
          seq: 1421,
          me: { role: q.get("role") || "coder", tags: ["AN", "AN2"], tasks: ["coding", "settle", "harmonize"] },
          settings: { blinding: { coding: "blinded" }, lock_ttl_h: 24, max_offline_lease_h: 72 },
        });
        if (q.get("conflict") === "1") {
          openConflict("preview", {
            __preview: true,
            id: "preview",
            path: "Extraction/Abascal (2023).json",
            mine_text: '{\n  "Study_ID": "ABASCAL2023",\n  "N_Analyzed": 412,\n  "Setting": "online",\n  "Intervention_Type": ["accuracy prompt"],\n  "DV_Metrics": [\n    { "dv_name": "sharing_intention_false", "n1i": 205, "m1i": 2.31 }\n  ]\n}',
            theirs_text: '{\n  "Study_ID": "ABASCAL2023",\n  "N_Analyzed": 402,\n  "Setting": "online",\n  "Intervention_Type": ["accuracy prompt", "warning label"],\n  "DV_Metrics": [\n    { "dv_name": "sharing_intention_false", "n1i": 205, "m1i": 2.28 }\n  ]\n}',
            base_text: '{\n  "Study_ID": "ABASCAL2023",\n  "N_Analyzed": 402,\n  "Setting": "online",\n  "Intervention_Type": ["accuracy prompt"],\n  "DV_Metrics": [\n    { "dv_name": "sharing_intention_false", "n1i": 205, "m1i": 2.28 }\n  ]\n}',
          });
        }
        return;
      }
    } catch { /* ignore */ }

    startStatus();
  }

  /* ---------------------------------------------------------------- public API */
  window.CSOnline = {
    active,
    status,
    mode: () => S.mode,
    me,
    settings,
    locks,
    offlineNotice,
    openSyncPanel,
    openConnectDialog,
    // Settings' "Close online project" / "Log out" (owner 2026-12-20: an author has no Home)
    closeOnlineProject,
    logout,
    fillRecent,
    reopenSaved,
    conflicts: () => S.conflicts.slice(),
    presence: () => S.others.slice(),
    /* design/QA hook: paint the badge from a synthetic status object without a
       server (window.CSOnline._preview({...})) */
    _preview: (st) => applyStatus(st || { active: true, mode: "online", project_name: "Preview", server: "https://preview", user: "anna", me: { role: "coder", tags: ["AN"], tasks: ["coding", "settle"] }, settings: { lock_ttl_h: 24, max_offline_lease_h: 72 } }),
    _state: S,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
