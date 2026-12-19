/* Project settings of an online project (Settings -> "Project").
 *
 * Owners only.  One page, top to bottom: General, Collaborators, Overlap, Run,
 * Audit.  The page asks for names and percentages; usernames, coding tags, run
 * ids and share links are derived, and only shown where somebody needs them.
 *
 * How people join depends on the project (overview.kind):
 *   server        a one-time link; the person chooses the password
 *   nextcloud     an invitation that carries the folder's share link
 *   syncandshare  an LRZ account of their own (the platform has no invitations)
 *
 * Plain DOM; every server string is written with textContent, never innerHTML.
 * Data: GET api/online/admin/overview.  settings.js mounts the page with
 * window.csOnlineAdmin.render(container).
 */
(function () {
  "use strict";

  const API = "api/online/admin";
  const STAGE = "coding"; // the one stage the app hands out paper by paper
  const VISIBILITY = [
    ["abstract", "Title and abstract screening"],
    ["fulltext", "Full-text screening"],
    ["coding", "Coding"],
  ];
  const TASKS = [
    ["abstract", "Screen titles and abstracts"],
    ["fulltext", "Screen full texts"],
    ["coding", "Code papers"],
    ["settle", "Settle disagreements"],
    ["harmonize", "Harmonize datasets"],
    ["reproduce", "Reproduce results"],
    // not a write task: lets the person run the analyses on their own computer
    // (the run downloads the files it reads); owners always may
    ["analysis", "Run analyses"],
  ];
  const ROLE_HINT = "Coders code and screen. Contributors (co-authors) see everything read-only "
    + "and may run the analyses. Owners can change these settings and see everyone's work.";
  const POLL_MS = 2000;
  const enc = encodeURIComponent;

  let state = null; // { container, data, token, pollTimer } while the page is open

  /* ------------------------------------------------------------ DOM helpers */

  // el("tag", {attr, text, onclick, ...}, child, [children], ...)
  function el(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") n.className = String(v);
      else if (k === "text") n.textContent = String(v);
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (k === "checked" || k === "disabled" || k === "value") n[k] = v;
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of kids.flat()) {
      if (c === null || c === undefined || c === false) continue;
      n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return n;
  }

  const muted = (text) => el("p", { class: "oa-muted", text });
  const badge = (text, tone) => el("span", { class: "oa-badge", "data-tone": tone || null, text });
  const button = (text, cls, onclick) => el("button", { class: `btn ${cls || ""}`.trim(), type: "button", text, onclick });

  function card(id, title, sub, head, ...kids) {
    return el("section", { class: "oa-card", "data-card": id },
      el("header", { class: "oa-card-head" },
        el("div", null, el("h3", { text: title }), sub ? muted(sub) : null),
        head || null),
      ...kids);
  }

  function field(label, control, hint) {
    return el("label", { class: "oa-field" },
      el("span", { class: "oa-label", text: label }), control,
      hint ? el("span", { class: "oa-hint", text: hint }) : null);
  }

  function table(headers, rows) {
    return el("div", { class: "oa-table" },
      el("table", null,
        el("thead", null, el("tr", null, headers.map((h) => el("th", { scope: "col", text: h })))),
        el("tbody", null, rows)));
  }

  function segmented(label, options, value, onpick) {
    const group = el("div", { class: "seg", role: "group", "aria-label": label });
    const draw = (cur) => group.replaceChildren(...options.map(([v, text]) =>
      el("button", { type: "button", class: v === cur ? "active" : null,
        "aria-pressed": v === cur ? "true" : "false", text,
        onclick: async () => {
          if (v === cur) return;
          draw(v);
          if ((await onpick(v)) === false) draw(cur);
          else cur = v;
        } })));
    draw(value);
    return group;
  }

  /* ------------------------------------------------------------ dialogs */

  function dialog(title, opts) {
    const o = opts || {};
    const body = el("div", { class: "sheet-body oa-sheet" }, el("h3", { text: title }));
    const foot = el("div", { class: "sheet-foot" });
    const d = el("dialog", { class: `sheet ${o.wide ? "wide" : ""}`.trim(), "aria-label": title }, body, foot);
    d.addEventListener("close", () => d.remove());
    document.body.append(d);
    d.showModal();
    return { d, body, foot, close: () => { if (d.open) d.close(); } };
  }

  async function confirmed(title, text, ok, danger) {
    if (window.CS && window.CS.confirmDialog) return window.CS.confirmDialog(title, text, ok, danger);
    return window.confirm(text);
  }

  /* ------------------------------------------------------------ API + feedback */

  class AdminError extends Error {
    constructor(code, message, status) {
      super(message);
      this.code = code;
      this.status = status || 0;
    }
  }

  async function api(path, opts) {
    const o = opts || {};
    const init = { method: o.method || "GET", headers: { Accept: "application/json" }, credentials: "same-origin" };
    if (o.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(o.body);
    }
    let r;
    try {
      r = await fetch(path, init);
    } catch (e) {
      throw new AdminError("network", "The app does not answer.", 0);
    }
    const text = await r.text();
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (_) { data = { message: text.slice(0, 300) }; }
    }
    if (!r.ok) {
      const code = (data && (data.error || data.detail)) || `http_${r.status}`;
      throw new AdminError(String(code), String((data && data.message) || `HTTP ${r.status}`), r.status);
    }
    return data;
  }

  function explain(e) {
    if (!e) return "Something went wrong.";
    if (e.status === 503) return "You are offline. Project settings need a connection.";
    if (/unknown task/i.test(e.message || "") && /analysis/.test(e.message || ""))
      return "This studio server is older than the “Run analyses” right: ask its operator to update the server.";
    return e.message || String(e);
  }

  function notify(msg, kind) {
    const toast = window.CS && window.CS.toast;
    if (toast) toast(msg, kind === "err" ? "err" : "ok");
  }

  // Runs fn with the button disabled; reports the outcome; undefined on failure.
  async function run(btn, fn, okMsg) {
    if (btn) btn.disabled = true;
    try {
      const r = await fn();
      if (okMsg) notify(okMsg);
      return r === undefined ? true : r;
    } catch (e) {
      notify(explain(e), "err");
      return undefined;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function copyText(text, okMsg) {
    const done = () => notify(okMsg || "Copied");
    const fallback = () => {
      const ta = el("textarea", { style: "position:fixed;left:-9999px" });
      ta.value = text;
      (document.querySelector("dialog[open]") || document.body).append(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
      ta.remove();
      if (ok) done(); else notify("Copy failed: select the text and copy it", "err");
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(fallback);
    } else fallback();
  }

  const fmtTime = (v) => {
    if (!v) return "";
    const d = new Date(typeof v === "number" && v < 1e12 ? v * 1000 : v);
    return Number.isNaN(d.getTime()) ? String(v)
      : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  };
  const fmtDay = (v) => {
    const d = new Date(v);
    return Number.isNaN(d.getTime()) ? String(v || "") : d.toLocaleDateString([], { dateStyle: "long" });
  };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || `${one}s`}`;

  /* ------------------------------------------------------------ model helpers */

  const nameOf = (m) => m.display_name || m.username || "?";
  const tagOf = (m) => (m.tags && m.tags[0]) || "";
  const isGone = (m) => m.status === "withdrawn" || m.status === "disabled" || m.role === "viewer";
  // not in the coding plan: withdrawn people, viewers and contributors (no coding)
  const noCoding = (m) => isGone(m) || m.role === "contributor";
  const coders = () => state.data.members.filter((m) => !noCoding(m));
  const appState = () => (window.CS && window.CS.app ? window.CS.app.state() : {});

  // A member without a tag gets one the moment papers are handed out; my own
  // is the coder name I already code under, so my files stay mine.
  function plannedTag(m) {
    if (tagOf(m)) return tagOf(m);
    const mine = m.me ? String(appState().coder || "").trim() : "";
    const ai = ["SB", "MM", "DS"].includes(mine.toUpperCase());
    const taken = state.data.members.some((x) => x !== m && (x.tags || [])
      .some((t) => t.toUpperCase() === mine.toUpperCase()));
    return mine && !ai && !taken ? mine : m.suggested_tag || "";
  }

  async function ensureTag(m) {
    if (tagOf(m)) return tagOf(m);
    const tag = plannedTag(m);
    await api(`${API}/members/${m.user_id}`, { method: "PUT",
      body: { role: m.role, tags: [tag], tasks: m.tasks || [], username: m.username } });
    m.tags = [tag];
    return tag;
  }

  function plan() {
    const saved = (state.data.settings && state.data.settings.assignment) || {};
    const list = coders();
    const shares = {};
    const known = saved.shares || {};
    const onlyCoders = list.filter((m) => m.role !== "owner");
    const basis = onlyCoders.length ? onlyCoders : list;
    list.forEach((m) => {
      const v = known[plannedTag(m)];
      shares[m.username] = Number.isFinite(Number(v)) && v !== undefined && v !== null ? Number(v)
        : Object.keys(known).length ? 0
        : basis.includes(m) ? Math.round(1000 / basis.length) / 10 : 0;
    });
    return { shares, overlap_pct: Number(saved.overlap_pct) || 0,
      overlap_mode: saved.overlap_mode === "all" ? "all" : "pairs" };
  }

  async function savePlan() {
    const p = state.plan;
    const shares = {};
    coders().forEach((m) => { shares[plannedTag(m)] = p.shares[m.username] || 0; });
    await api(`${API}/settings`, { method: "PATCH",
      body: { assignment: { shares, overlap_pct: p.overlap_pct, overlap_mode: p.overlap_mode } } });
  }

  async function paperKeys() {
    if (!state.keys) {
      const d = await api("api/papers");
      state.keys = ((d && d.papers) || []).map((p) => p.key).filter(Boolean);
    }
    return state.keys;
  }

  const assignedKeys = () => new Set(Object.values(state.data.assigned || {}).flat());

  /* ------------------------------------------------------------ page */

  async function render(container) {
    if (!container) return;
    state = { container, data: null, plan: null, keys: null, token: {}, pollTimer: null };
    container.replaceChildren(muted("Loading…"));
    await reload();
  }

  function close() {
    if (!state) return;
    clearTimeout(state.pollTimer);
    state = null;
  }

  async function reload() {
    if (!state) return;
    const s = state;
    const token = (s.token = {});
    let data;
    let keys;
    try {
      data = await api(`${API}/overview`);
      keys = await paperKeys().catch(() => []);
    } catch (e) {
      if (state !== s || s.token !== token) return;
      const again = button("Try again", "", () => reload());
      s.container.replaceChildren(el("p", { class: "oa-error", role: "alert", text: explain(e) }), again);
      return;
    }
    if (state !== s || s.token !== token) return;
    s.data = data;
    s.keys = keys;
    s.plan = plan();
    const scroller = s.container.closest(".st-body");
    const top = scroller ? scroller.scrollTop : 0;
    clearTimeout(s.pollTimer);
    s.authorPapers = null;
    s.container.replaceChildren(
      generalCard(), collaboratorsCard(), ...(data.kind === "nextcloud" ? [authorsCard()] : []),
      overlapCard(), runCard(), auditCard());
    if (scroller) scroller.scrollTop = top;
  }

  /* ------------------------------------------------------------ General */

  function generalCard() {
    const s = state.data.settings || {};
    const bl = s.blinding || {};
    const rows = VISIBILITY.map(([id, label]) => el("div", { class: "oa-row" },
      el("span", { class: "oa-row-label", text: label }),
      segmented(`${label}: what coders see of each other`,
        [["blinded", "Hidden"], ["visible", "Visible"]], bl[id] || "blinded",
        async (v) => {
          const ok = await run(null, () => api(`${API}/settings`, { method: "PATCH",
            body: { blinding: { [id]: v } } }),
          v === "visible" ? `${label}: coders now see each other's work` : `${label}: hidden between coders`);
          return ok !== undefined;
        })));
    return card("general", "General", null, null,
      el("h4", { text: "Can coders see each other's work?" }),
      rows,
      muted("Hidden keeps coders independent. In coding, a paper's other codings appear once the "
        + "coder has finished that paper. Owners always see everything."),
      publishBlock(),
      limitsBlock(s));
  }

  function limitsBlock(s) {
    const num = (key, value, label, hint) => {
      const inp = el("input", { class: "input oa-num", type: "number", min: "1", step: "1", value: String(value) });
      inp.addEventListener("change", () => {
        const n = Math.round(Number(inp.value));
        if (!(n >= 1)) { inp.value = String(value); notify("Enter a whole number of hours, at least 1", "err"); return; }
        inp.value = String(n);
        run(null, () => api(`${API}/settings`, { method: "PATCH", body: { [key]: n } }), "Saved");
      });
      return field(label, inp, hint);
    };
    return el("details", { class: "oa-more" },
      el("summary", { text: "Time limits" }),
      el("div", { class: "oa-form-row" },
        num("lock_ttl_h", Math.round(s.lock_ttl_h || 24), "A paper stays reserved (hours)",
          "While someone works on a paper, others cannot edit it. The reservation ends after this time."),
        num("max_offline_lease_h", Math.round(s.max_offline_lease_h || 72), "Longest time offline (hours)",
          "How long a paper can be taken along without a connection.")));
  }

  /* publishing: the folder on this computer goes into the online project */
  function publishBlock() {
    const status = (window.CSOnline && window.CSOnline.status && window.CSOnline.status()) || {};
    if (status.browser) return null; // the folder is on somebody's computer, not on the server
    const path = el("input", { class: "input", type: "text", autocomplete: "off", spellcheck: "false",
      placeholder: "Project folder on this computer", "aria-label": "Project folder to publish" });
    const pick = button("Choose…", "");
    pick.addEventListener("click", async () => {
      const r = await run(pick, () => api("api/pick-root", { method: "POST", body: {} })
        .catch(() => ({ ok: false, error: "Type the folder path instead." })));
      if (r && r.ok && r.path) path.value = r.path;
      else if (r && r.error && r.error !== "cancelled") notify(r.error, "err");
    });
    const go = button("Publish", "");
    const bar = el("progress", { max: "1", value: "0", "aria-label": "Publishing" });
    const line = el("p", { class: "oa-muted" });
    const errs = el("ul", { class: "oa-errlist", hidden: true });
    const progress = el("div", { class: "oa-progress", hidden: true, "aria-live": "polite" }, bar, line, errs);
    const s = state;
    let watching = false;

    const draw = (p) => {
      const running = !!(p && p.running);
      const idle = !p || p.state === "idle";
      const list = (p && Array.isArray(p.errors)) ? p.errors : [];
      progress.hidden = idle;
      bar.hidden = !running;
      bar.max = (p && p.total) || 1;
      bar.value = Math.min((p && p.done) || 0, bar.max);
      line.textContent = idle ? "" : running
        ? `${p.done || 0} of ${p.total || "?"} files checked, ${p.pushed || 0} sent`
        : list.length ? `Finished with ${plural(list.length, "problem")}`
        : `Published: ${p.pushed || 0} files sent, ${p.skipped || 0} already up to date`;
      errs.hidden = !list.length;
      errs.replaceChildren(...list.slice(0, 100).map((x) => el("li", { text: String(x) })));
      go.disabled = running;
      return running;
    };
    const poll = async () => {
      if (state !== s || !progress.isConnected) return;
      const p = await api(`${API}/publish`).catch(() => null);
      if (draw(p)) { watching = true; s.pollTimer = setTimeout(poll, POLL_MS); }
      else if (watching) {
        watching = false;
        notify((p && p.errors && p.errors.length) ? "Publishing finished with problems" : "Publishing finished",
          (p && p.errors && p.errors.length) ? "err" : "ok");
      }
    };
    go.addEventListener("click", async () => {
      const src = path.value.trim();
      if (!src) { notify("Choose the project folder first", "err"); path.focus(); return; }
      if (!await confirmed("Publish this folder?",
        `Every project file in ${src} that differs replaces the copy in the online project `
        + `“${state.data.name}”. Files that exist only online stay.`, "Publish")) return;
      if (await run(go, () => api(`${API}/publish`, { method: "POST", body: { source_root: src } }), "Publishing started")) {
        watching = true;
        poll();
      }
    });
    setTimeout(poll, 0);
    return el("div", { class: "oa-block" },
      el("h4", { text: "Publish a folder" }),
      muted("Copies a project folder from this computer into this online project, for example to set it up "
        + "or to bring in new papers. It can be repeated; unchanged files are skipped."),
      el("div", { class: "oa-inline-form" }, path, pick, go),
      progress);
  }

  /* ------------------------------------------------------------ Collaborators */

  const STATUS = {
    invited: ["not joined yet", "warn"],
    expired: ["invitation expired", "danger"],
    withdrawn: ["access withdrawn", "danger"],
    disabled: ["account disabled", "danger"],
  };

  function collaboratorsCard() {
    const data = state.data;
    const sas = data.kind === "syncandshare";
    const add = button(sas ? "Add person" : "Invite", "primary", () => inviteDialog());
    add.disabled = data.invites_supported === false;
    const total = (state.keys || []).length;
    const sum = el("p", { class: "oa-muted", "aria-live": "polite" });
    const estimates = [];
    const refresh = () => {
      const t = shareTotal();
      estimates.forEach(([m, node]) => { node.textContent = t && total ? `≈ ${expected(m, total)} papers` : ""; });
      sum.textContent = !t ? "Give at least one person a share to distribute papers."
        : Math.abs(t - 100) < 1 ? "" : `The shares add up to ${Math.round(t * 10) / 10} %; they are scaled to 100 % when papers are assigned.`;
    };
    const rows = data.members.map((m) => {
      const est = el("span", { class: "oa-hint" });
      const row = memberRow(m, est, refresh);
      if (!noCoding(m)) estimates.push([m, est]);
      return row;
    });
    const even = button("Split evenly", "ghost", async () => {
      // every coder, also one invited a minute ago; an owner only if they code
      const list = coders().filter((m) => m.role !== "owner" || (state.plan.shares[m.username] || 0) > 0);
      const who = list.length ? list : coders();
      coders().forEach((m) => { state.plan.shares[m.username] = 0; });
      who.forEach((m) => { state.plan.shares[m.username] = Math.round(1000 / who.length) / 10; });
      if (await run(even, savePlan)) reload();
    });
    state.onPlan = refresh;
    const box = card("collaborators", "Collaborators",
      sas ? "Share the folder with each person in Sync+Share, then add them here." : null, add,
      data.invites_supported === false
        ? el("p", { class: "oa-note", text: "This server is older than the app and cannot create invitation links yet. Update the server." }) : null,
      el("div", { class: "oa-people" }, table(["Name", "Role", "Share of papers", "Assigned papers", ""], rows)),
      el("div", { class: "oa-actions-row" }, even, sum),
      data.kind === "nextcloud" ? shareLinkBlock() : null);
    refresh();
    return box;
  }

  const shareTotal = () => coders().reduce((a, m) => a + (state.plan.shares[m.username] || 0), 0);

  // expected number of codings of one person, overlap included
  function expected(m, total) {
    const p = state.plan;
    const n = coders().filter((x) => (p.shares[x.username] || 0) > 0).length;
    const each = p.overlap_mode === "all" ? n : Math.min(2, n);
    const double = n > 1 ? Math.round(total * p.overlap_pct / 100) : 0;
    const t = shareTotal();
    return t ? Math.round((total + double * (each - 1)) * (p.shares[m.username] || 0) / t) : 0;
  }

  function memberRow(m, est, refresh) {
    const who = nameOf(m);
    const [text, tone] = STATUS[m.status] || [];
    const role = el("select", { class: "select", "aria-label": `Role of ${who}` },
      [["coder", "Coder"], ["contributor", "Contributor"], ["owner", "Owner"], ...(m.role === "viewer" ? [["viewer", "Viewer"]] : [])]
        .map(([v, t]) => el("option", { value: v, text: t, selected: v === m.role })));
    const locked = !m.user_id || m.status === "invitation" || m.status === "withdrawn";
    if (locked) {
      role.disabled = true;
      role.title = m.status === "invitation" || m.status === "withdrawn"
        ? "An owner needs a Nextcloud account of their own" : "You own this folder";
    }
    role.title = role.title || ROLE_HINT;
    role.addEventListener("change", async () => {
      const promote = role.value === "owner";
      const ok = (!m.me || await confirmed("Give up ownership?",
        "You will not be able to open these settings any more.", "Change my role", true))
        && (!promote || await confirmed(`Make ${who} an owner?`,
          "Owners see all work, even where it is hidden between coders, and can change these settings.", "Make owner"));
      // a contributor starts read-only with the analysis right (the tasks can be changed in Edit)
      const patch = role.value === "contributor" ? { role: "contributor", tasks: ["analysis"] }
        : role.value === "coder" && m.role === "contributor" ? { role: "coder", tasks: TASKS.map(([t]) => t) }
          : { role: role.value };
      const label = { owner: "an owner", contributor: "a contributor", coder: "a coder" }[role.value] || role.value;
      if (ok && await run(role, () => putMember(m, patch), `${who} is now ${label}`)) reload();
      else role.value = m.role;
    });

    const share = el("input", { class: "input oa-num", type: "number", min: "0", max: "100", step: "any",
      value: String(state.plan.shares[m.username] || 0), "aria-label": `Share of papers for ${who}, in percent` });
    share.addEventListener("change", async () => {
      const v = Math.min(100, Math.max(0, Number(share.value) || 0));
      share.value = String(v);
      state.plan.shares[m.username] = v;
      refresh();
      if (state.drawEstimate) state.drawEstimate();
      await run(null, savePlan);
    });

    const papers = button("Assign papers…", "", () => papersDialog(m));
    const inviteBtn = m.can_invite && ["invited", "expired", "invitation", "withdrawn"].includes(m.status)
      ? button("Invitation link", "", () => showInvitation(m)) : null;
    const edit = button("Edit", "ghost", () => editDialog(m));
    edit.setAttribute("aria-label", `Edit ${who}`);
    const pct = m.assigned ? Math.round((m.done / m.assigned) * 100) : 0;
    return el("tr", { "data-member": m.username },
      el("td", null, el("b", { text: who }), m.me ? " (you)" : "",
        el("div", { class: "oa-hint" }, m.username && m.username !== who ? m.username : "",
          text ? [" ", badge(text, tone)] : null)),
      el("td", null, role),
      el("td", null, noCoding(m) ? "" : el("div", { class: "oa-share" }, share, "%", est)),
      el("td", null, m.assigned
        ? el("div", null, `${m.done} of ${m.assigned} finished`,
          el("div", { class: "oa-bar", role: "img", "aria-label": `${pct} % finished` }, el("i", { style: `width:${pct}%` })))
        : el("span", { class: "oa-hint", text: "none yet" })),
      el("td", { class: "oa-actions" }, el("div", null, noCoding(m) ? null : papers, inviteBtn, edit)));
  }

  function putMember(m, patch) {
    return api(`${API}/members/${m.user_id}`, { method: "PUT",
      body: { role: m.role, tags: m.tags || [], tasks: m.tasks || [], ...patch } });
  }

  /* -- invite */

  function inviteDialog() {
    const { kind, accounts } = state.data;
    const box = dialog(kind === "syncandshare" ? "Add a person" : "Invite a person");
    const name = el("input", { class: "input", type: "text", autocomplete: "off", placeholder: "Anna Berger", maxlength: "80" });
    const account = el("input", { class: "input", type: "text", autocomplete: "off", spellcheck: "false",
      placeholder: kind === "syncandshare" ? "ab12cde@campus.lmu.de" : "Nextcloud username" });
    const accountField = field(kind === "syncandshare" ? "LRZ account" : "Nextcloud username", account);
    const role = el("select", { class: "select" },
      el("option", { value: "coder", text: "Coder" }),
      el("option", { value: "contributor", text: "Contributor (read-only, runs analyses)" }),
      el("option", { value: "owner", text: "Owner" }));
    const roleField = field("Role", role, ROLE_HINT);
    const hint = muted("");
    const err = el("p", { class: "oa-error", role: "alert", hidden: true });
    const go = button("", "primary");
    let mode = kind === "syncandshare" ? "account" : "invite";

    const sync = () => {
      accountField.hidden = mode !== "account";
      // a share-link invitation can never be an owner
      const ownerOpt = role.querySelector('option[value="owner"]');
      if (ownerOpt) ownerOpt.hidden = ownerOpt.disabled = kind === "nextcloud" && mode === "invite";
      if (ownerOpt && ownerOpt.disabled && role.value === "owner") role.value = "coder";
      hint.textContent = mode === "account"
        ? (kind === "syncandshare"
          ? "Share the folder with this person in Sync+Share as well: adding them here does not share it."
          : "Share the folder with this person in Nextcloud as well: adding them here does not share it.")
        : kind === "server" ? "You get a link to send. It works once; the person chooses a password with it."
        : "You get an invitation to send. No Nextcloud account is needed.";
      go.textContent = mode === "account" ? "Add" : "Create invitation";
    };
    const toggle = kind === "nextcloud" ? segmented("How the person joins",
      [["invite", "With an invitation"], ["account", "With their own account"]], mode,
      async (v) => { mode = v; sync(); }) : null;

    const submit = async () => {
      err.hidden = true;
      const body = { display_name: name.value.trim(), role: role.value };
      if (!body.display_name) { name.focus(); err.textContent = "Type the person's name."; err.hidden = false; return; }
      if (mode === "account") {
        body.account = account.value.trim();
        if (!body.account) { account.focus(); err.textContent = "The account's username is needed."; err.hidden = false; return; }
      }
      go.disabled = true;
      try {
        const made = await api(`${API}/invite`, { method: "POST", body });
        box.close();
        reload();
        if (made.kind === "account") notify(`${body.display_name} was added`);
        else invitationDialog(made);
      } catch (e) {
        err.textContent = explain(e);
        err.hidden = false;
        if (e.code === "ocs_unavailable") {
          box.body.append(attachLinkForm(() => { box.close(); reload(); inviteDialog(); }));
        }
      } finally {
        go.disabled = false;
      }
    };
    go.addEventListener("click", submit);
    [name, account].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); }));

    box.body.append(...[toggle, field("Name", name), accountField, roleField, hint, err].filter(Boolean));
    if (accounts && accounts.length) {
      const pick = el("select", { class: "select", "aria-label": "Existing account" },
        accounts.map((a) => el("option", { value: String(a.id), text: a.display_name || a.username })));
      const addBtn = button("Add", "");
      addBtn.addEventListener("click", async () => {
        const a = accounts.find((x) => String(x.id) === pick.value);
        if (!a) return;
        const ok = await run(addBtn, () => api(`${API}/members/${a.id}`, { method: "PUT",
          body: { role: role.value, tags: [], tasks: role.value === "contributor" ? ["analysis"] : TASKS.map(([t]) => t) } }), `${a.display_name || a.username} was added`);
        if (ok) { box.close(); reload(); }
      });
      box.body.append(el("details", { class: "oa-more" },
        el("summary", { text: "The person already has an account on this server" }),
        el("div", { class: "oa-inline-form" }, pick, addBtn)));
    }
    box.foot.append(button("Cancel", "ghost", box.close), go);
    sync();
    name.focus();
  }

  function inviteUrl(inv) {
    const st = (window.CSOnline && window.CSOnline.status && window.CSOnline.status()) || {};
    const base = st.browser ? location.origin : String(inv.server || st.server || "");
    return base.replace(/\/+$/, "") + inv.path;
  }

  function invitationDialog(inv) {
    const who = nameOf(inv.member || {});
    const box = dialog(`Invitation for ${who}`);
    if (inv.kind === "server") {
      const url = inviteUrl(inv);
      const out = el("input", { class: "input oa-mono", type: "text", readonly: true, value: url, "aria-label": "Invitation link" });
      out.addEventListener("focus", () => out.select());
      box.body.append(
        muted(`Send this link to ${who}. Opening it lets them choose a password; it can also be pasted into the app under “Open online project”.`),
        el("div", { class: "oa-inline-form" }, out, button("Copy link", "primary", () => copyText(url, "Link copied"))),
        muted(`Username: ${inv.member.username}. The link works once and expires on ${fmtDay(inv.expires)}.`));
    } else {
      const out = el("textarea", { class: "textarea oa-mono", rows: "5", readonly: true, spellcheck: "false", "aria-label": "Invitation" });
      out.value = inv.code;
      out.addEventListener("focus", () => out.select());
      box.body.append(
        muted(`Send this to ${who}. They paste it in the app under “Open online project”, “Join with an invitation”.`),
        out,
        el("div", { class: "oa-actions-row" },
          button("Copy invitation", "primary", () => copyText(inv.code, "Invitation copied")),
          button("Save as file…", "", () => {
            const url = URL.createObjectURL(new Blob([inv.code], { type: "text/plain;charset=utf-8" }));
            const a = el("a", { href: url, download: inv.filename || "invitation.csinvite" });
            document.body.append(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 5000);
          })),
        muted("It opens the project like a password does, so send it to this person only."),
        inv.note ? muted(inv.note) : null);
    }
    box.foot.append(button("Close", "ghost", box.close));
  }

  async function showInvitation(m) {
    if (m.status === "expired" || m.status === "withdrawn") { await newInvitation(m); return; }
    const inv = await run(null, () => api(`${API}/invite/${m.user_id}`).catch((e) => {
      if (e.status === 404 && state.data.kind === "server") return null; // none open: make one
      throw e;
    }).then((r) => r || { missing: true }));
    if (!inv) return;
    if (inv.missing) await newInvitation(m);
    else invitationDialog(inv);
  }

  async function newInvitation(m) {
    const inv = await run(null, () => api(`${API}/invite/${m.user_id}`, { method: "POST", body: {} }));
    if (inv) { reload(); invitationDialog(inv); }
  }

  /* -- edit one person */

  function editDialog(m) {
    const who = nameOf(m);
    const server = state.data.kind === "server";
    const box = dialog(who);
    const boxes = TASKS.map(([id, label]) => {
      const cb = el("input", { type: "checkbox", checked: m.role === "owner" || (m.tasks || []).includes(id), disabled: m.role === "owner" });
      return [id, cb, el("label", { class: "oa-check" }, cb, label)];
    });
    const tag = el("input", { class: "input oa-tag", type: "text", value: tagOf(m) || plannedTag(m), maxlength: "24", spellcheck: "false" });
    const save = button("Save", "primary");
    save.addEventListener("click", async () => {
      const t = tag.value.trim();
      const clash = state.data.members.find((x) => x !== m && (x.tags || []).some((y) => y.toUpperCase() === t.toUpperCase()));
      if (!t || /[\\/:*?"<>|]/.test(t) || t.startsWith("_")) { notify("The file tag must be a short name without special characters", "err"); return; }
      if (clash) { notify(`The file tag ${t} already belongs to ${nameOf(clash)}`, "err"); return; }
      if (tagOf(m) && t !== tagOf(m) && (m.assigned || m.done) && !await confirmed("Change the file tag?",
        `${who}'s earlier codings and assigned papers stay under ${tagOf(m)}; new work is saved under ${t}.`, "Change", true)) return;
      const patch = { tags: [t, ...(m.tags || []).slice(1)], username: m.username };
      if (m.role !== "owner") patch.tasks = boxes.filter(([, cb]) => cb.checked).map(([id]) => id);
      if (await run(save, () => putMember(m, patch), "Saved")) { box.close(); reload(); }
    });
    const danger = [];
    if (m.can_invite && !m.me) {
      const label = server ? (m.status === "active" ? "New password link" : "New invitation link") : "New invitation";
      danger.push(button(label, "", async () => {
        const text = server && m.status === "active"
          ? `${who} chooses a new password with the link. The old password works until then.`
          : `The invitation ${who} has now stops working.`;
        if (!await confirmed(`${label}?`, text, "Create")) return;
        box.close();
        await newInvitation(m);
      }));
    }
    if (!m.me && m.user_id) {
      if (state.data.kind === "nextcloud" && m.status === "invitation") {
        danger.push(button("Withdraw access", "danger", async () => {
          if (!await confirmed(`Withdraw ${who}'s access?`, "Their app becomes read-only. Nothing they coded is deleted.", "Withdraw", true)) return;
          if (await run(null, () => api(`${API}/invite/${m.user_id}`, { method: "DELETE" }), `${who}'s access was withdrawn`)) { box.close(); reload(); }
        }));
      }
      danger.push(button("Remove from project", "danger", async () => {
        if (!await confirmed(`Remove ${who}?`, "They lose access. Everything they coded stays in the project.", "Remove", true)) return;
        if (await run(null, () => api(`${API}/members/${m.user_id}`, { method: "DELETE" }), `${who} was removed`)) { box.close(); reload(); }
      }));
    }
    box.body.append(
      m.username !== who ? muted(`Username: ${m.username}`) : "",
      el("h4", { text: "May do" }),
      el("div", { class: "oa-checks" }, boxes.map(([, , n]) => n)),
      m.role === "owner" ? muted("Owners may do everything.") : "",
      m.role === "owner" ? "" : muted("“Run analyses” lets this person recompute the analyses on their own computer; the run downloads the datasets it needs. Results stay on their computer."),
      el("details", { class: "oa-more" },
        el("summary", { text: `File tag: ${tag.value}` }),
        field("File tag", tag, "Names this person's files, for example “Smith (2020) - AB”. It is chosen automatically; change it only to continue codings that already exist under another tag.")),
      danger.length ? el("div", { class: "oa-actions-row oa-danger" }, danger) : "");
    box.foot.append(button("Cancel", "ghost", box.close), save);
  }

  /* -- one person's papers */

  async function papersDialog(m) {
    const who = nameOf(m);
    const keys = await paperKeys().catch((e) => { notify(explain(e), "err"); return null; });
    if (!keys) return;
    const mine = new Set((m.tags || []).flatMap((t) => state.data.assigned[t] || []));
    const owners = new Map();
    state.data.members.forEach((x) => {
      if (x === m) return;
      (x.tags || []).forEach((t) => (state.data.assigned[t] || []).forEach((k) => {
        owners.set(k, [...(owners.get(k) || []), nameOf(x)]);
      }));
    });
    const picked = new Set(mine);
    const all = [...new Set([...keys, ...mine])].sort((a, b) => a.localeCompare(b));
    const box = dialog(`Papers for ${who}`, { wide: true });
    const search = el("input", { class: "input", type: "search", placeholder: "Search author or year…", "aria-label": "Search papers" });
    const show = el("select", { class: "select", "aria-label": "Show" },
      [["all", "All papers"], ["mine", `${who}'s papers`], ["free", "Assigned to nobody"], ["other", "Assigned to others"]]
        .map(([v, t]) => el("option", { value: v, text: t })));
    const count = el("span", { class: "oa-muted", "aria-live": "polite" });
    const list = el("div", { class: "oa-picker", role: "group", "aria-label": "Papers" });
    let shown = [];

    const tell = () => { count.textContent = `${plural(picked.size, "paper")} selected, ${shown.length} shown`; };
    const draw = () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      shown = all.filter((k) => words.every((w) => k.toLowerCase().includes(w))
        && (show.value === "all"
          || (show.value === "mine" && picked.has(k))
          || (show.value === "free" && !owners.has(k) && !picked.has(k))
          || (show.value === "other" && owners.has(k))));
      list.replaceChildren(...(shown.length ? shown.map((k) => {
        const cb = el("input", { type: "checkbox", checked: picked.has(k) });
        cb.addEventListener("change", () => { if (cb.checked) picked.add(k); else picked.delete(k); tell(); });
        return el("label", { class: "oa-pick" }, cb, el("span", { text: k }),
          owners.has(k) ? el("span", { class: "oa-hint", text: owners.get(k).join(", ") }) : null);
      }) : [muted("No paper matches.")]));
      tell();
    };
    search.addEventListener("input", draw);
    show.addEventListener("change", draw);
    const save = button("Save", "primary");
    save.addEventListener("click", async () => {
      const r = await run(save, async () => {
        const tag = await ensureTag(m);
        return api(`${API}/assignments/set`, { method: "POST", body: { stage: STAGE, tag, keys: [...picked] } });
      });
      if (!r) return;
      notify(`${who}: ${r.added || 0} added, ${r.removed || 0} removed`);
      box.close();
      reload();
    });
    box.body.append(
      el("div", { class: "oa-inline-form" }, search, show),
      el("div", { class: "oa-actions-row" },
        button("Select all shown", "ghost", () => { shown.forEach((k) => picked.add(k)); draw(); }),
        button("Clear all shown", "ghost", () => { shown.forEach((k) => picked.delete(k)); draw(); }),
        count),
      list);
    box.foot.append(button("Cancel", "ghost", box.close), save);
    draw();
    search.focus();
  }

  /* ------------------------------------------------------------ Authors */

  // The authors of included papers (Nextcloud projects).  Each author gets a
  // SEPARATE folder beside the project with only their papers and a share link of
  // its own, so they can neither see other papers nor reach the project.  They
  // see the Coding and Harmonization tabs and suggest corrections in their own
  // files; "Fetch suggestions" brings those into the project (Agreement tab).
  const AUTHOR_STATUS = {
    active: ["active", null],
    incomplete: ["not finished: use Update papers", "warn"],
    withdrawn: ["access withdrawn", "danger"],
  };
  const AUTHOR_NOTE = "This invitation opens a folder with only this author's papers, in the Coding and "
    + "Harmonization tabs. Their corrections reach you when you choose “Fetch suggestions”.";

  async function authorPapers() {
    if (!state.authorPapers) {
      const [allowed, all] = await Promise.all([
        api(`${API}/authors/papers`),
        api("api/papers").catch(() => ({ papers: [] })),
      ]);
      const info = new Map(((all && all.papers) || []).map((p) => [p.key, p]));
      state.authorPapers = ((allowed && allowed.papers) || []).map((k) => {
        const p = info.get(k) || {};
        return { key: k, title: p.name && p.name !== k ? String(p.name) : "", included: !p.fulltext_excluded };
      });
    }
    return state.authorPapers;
  }

  // A searchable multi-select of papers; `initial` are the keys that start selected.
  function paperPicker(papers, initial) {
    const picked = new Set(initial || []);
    const search = el("input", { class: "input", type: "search", placeholder: "Search papers…", "aria-label": "Search papers" });
    const only = el("input", { type: "checkbox", checked: true });
    const count = el("span", { class: "oa-muted", "aria-live": "polite" });
    const list = el("div", { class: "oa-picker", role: "group", "aria-label": "Papers" });
    let shown = [];
    const tell = () => { count.textContent = `${plural(picked.size, "paper")} selected, ${shown.length} shown`; };
    const draw = () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      shown = papers.filter((p) => words.every((w) => `${p.key} ${p.title}`.toLowerCase().includes(w))
        && (!only.checked || p.included || picked.has(p.key)));
      list.replaceChildren(...(shown.length ? shown.map((p) => {
        const cb = el("input", { type: "checkbox", checked: picked.has(p.key) });
        cb.addEventListener("change", () => { if (cb.checked) picked.add(p.key); else picked.delete(p.key); tell(); });
        return el("label", { class: "oa-pick" }, cb, el("span", { text: p.key }),
          p.title ? el("span", { class: "oa-hint", text: p.title }) : null,
          p.included ? null : el("span", { class: "oa-hint", text: "excluded at full text" }));
      }) : [muted("No paper matches.")]));
      tell();
    };
    search.addEventListener("input", draw);
    only.addEventListener("change", draw);
    const node = el("div", null,
      el("div", { class: "oa-inline-form" }, search, el("label", { class: "oa-check" }, only, "Included papers only")),
      el("div", { class: "oa-actions-row" },
        button("Select all shown", "ghost", () => { shown.forEach((p) => picked.add(p.key)); draw(); }),
        button("Clear all shown", "ghost", () => { shown.forEach((p) => picked.delete(p.key)); draw(); }),
        count),
      list);
    draw();
    return { node, keys: () => [...picked], focus: () => search.focus() };
  }

  async function authorInviteDialog() {
    const papers = await run(null, authorPapers);
    if (!papers) return;
    const box = dialog("Invite an author", { wide: true });
    const name = el("input", { class: "input", type: "text", autocomplete: "off", placeholder: "Anna Berger", maxlength: "80" });
    const pick = paperPicker(papers, []);
    const err = el("p", { class: "oa-error", role: "alert", hidden: true });
    const go = button("Create workspace and invitation", "primary");
    go.addEventListener("click", async () => {
      err.hidden = true;
      const keys = pick.keys();
      const fail = (m, n) => { err.textContent = m; err.hidden = false; if (n) n.focus(); };
      if (!name.value.trim()) return fail("Type the author's name.", name);
      if (!keys.length) return fail("Choose the papers this author contributed to.");
      go.disabled = true;
      go.textContent = "Creating…";
      try {
        const made = await api(`${API}/authors`, { method: "POST", body: { name: name.value.trim(), keys } });
        box.close();
        reload();
        invitationDialog({ kind: "nextcloud", member: made.member, code: made.invitation,
          filename: made.filename, note: AUTHOR_NOTE });
      } catch (e) {
        fail(explain(e));
        go.disabled = false;
        go.textContent = "Create workspace and invitation";
      }
    });
    box.body.append(
      muted("The author gets a separate folder with only these papers, their settled coding as a starting point, "
        + "and their own share link. They see the Coding and Harmonization tabs, cannot run analyses and cannot see other papers."),
      field("Author's name", name), el("h4", { text: "Their papers" }), pick.node, err);
    box.foot.append(button("Cancel", "ghost", box.close), go);
    name.focus();
  }

  async function authorUpdateDialog(a) {
    const papers = await run(null, authorPapers);
    if (!papers) return;
    const box = dialog(`Papers of ${a.name}`, { wide: true });
    const known = new Set(papers.map((p) => p.key));
    const all = papers.concat((a.keys || []).filter((k) => !known.has(k)).map((k) => ({ key: k, title: "", included: true })));
    const pick = paperPicker(all, a.keys || []);
    const err = el("p", { class: "oa-error", role: "alert", hidden: true });
    const go = button("Update", "primary");
    go.addEventListener("click", async () => {
      const keys = pick.keys();
      if (!keys.length) { err.textContent = "Keep at least one paper."; err.hidden = false; return; }
      const gone = (a.keys || []).filter((k) => !keys.includes(k));
      if (gone.length && !await confirmed(`Take ${plural(gone.length, "paper")} away from ${a.name}?`,
        "They move to a “_removed” folder in the workspace and disappear from the author's app. Nothing is deleted.",
        "Update", true)) return;
      const r = await run(go, () => api(`${API}/authors/${enc(a.id)}/update`, { method: "POST", body: { keys } }));
      if (!r) return;
      box.close();
      reload();
      notify(`${a.name}: ${plural((r.added || []).length, "paper")} added, ${plural((r.removed || []).length, "paper")} removed, `
        + `${plural(r.copied || 0, "file")} refreshed`);
    });
    box.body.append(
      muted("Choose the papers this author keeps. Files are refreshed from the project; the author's own coding files are never overwritten."),
      pick.node, err);
    box.foot.append(button("Cancel", "ghost", box.close), go);
    pick.focus();
  }

  async function authorFetch(a, btn) {
    const r = await run(btn, () => api(`${API}/authors/${enc(a.id)}/fetch`, { method: "POST", body: {} }));
    if (!r) return;
    const skipped = (r.skipped || []).length;
    notify(r.changed
      ? `${plural(r.changed, "file")} from ${a.name} added to the project: compare them in the Agreement tab`
        + (skipped ? ` (${plural(skipped, "file")} skipped)` : "")
      : `Nothing new from ${a.name}` + (skipped ? ` (${plural(skipped, "file")} skipped)` : ""));
    reload();
  }

  async function authorInvitation(a) {
    const inv = await run(null, () => api(`${API}/authors/${enc(a.id)}/invitation`));
    if (inv) invitationDialog({ kind: "nextcloud", member: inv.member, code: inv.invitation,
      filename: inv.filename, note: AUTHOR_NOTE });
  }

  function authorRow(a) {
    const [text, tone] = AUTHOR_STATUS[a.status] || [String(a.status || ""), null];
    const withdrawn = a.status === "withdrawn";
    const fetchBtn = button("Fetch suggestions", "", () => authorFetch(a, fetchBtn));
    const update = button("Update papers…", "", () => authorUpdateDialog(a));
    const invite = withdrawn ? null : button("Invitation", "", () => authorInvitation(a));
    const withdraw = withdrawn ? null : button("Withdraw", "danger", async () => {
      if (!await confirmed(`Withdraw ${a.name}'s access?`,
        "The share link is deleted, so the author can no longer open the workspace. The folder and everything the "
        + "author wrote stay; you can still fetch their suggestions.", "Withdraw", true)) return;
      if (await run(withdraw, () => api(`${API}/authors/${enc(a.id)}`, { method: "DELETE" }), `${a.name}'s access was withdrawn`)) reload();
    });
    const when = a.last_author_change
      ? fmtTime(a.last_author_change) : a.error ? "" : "no changes yet";
    return el("tr", { "data-author": a.id },
      el("td", null, el("b", { text: a.name }),
        el("div", { class: "oa-hint" }, `file tag ${a.tag} `, text ? badge(text, tone) : null)),
      el("td", null, el("span", { title: (a.keys || []).join("\n"), text: plural((a.keys || []).length, "paper") })),
      el("td", null, when, a.error ? el("div", { class: "oa-error", text: a.error }) : null,
        a.last_fetch ? el("div", { class: "oa-hint", text: `fetched ${fmtTime(a.last_fetch)}` }) : null),
      el("td", { class: "oa-actions" }, el("div", null, fetchBtn, update, invite, withdraw)));
  }

  function authorsCard() {
    const body = el("div", { "aria-live": "polite" }, muted("Loading…"));
    const add = button("Invite an author…", "primary", () => authorInviteDialog());
    const s = state;
    api(`${API}/authors`).then((d) => {
      if (state !== s || !body.isConnected) return;
      if (d.supported === false) { body.replaceChildren(muted(d.reason || "Not available for this project.")); add.disabled = true; return; }
      const rows = d.authors || [];
      body.replaceChildren(rows.length
        ? table(["Author", "Papers", "Last change by the author", ""], rows.map(authorRow))
        : muted("No author has been invited yet."));
    }).catch((e) => { if (body.isConnected) body.replaceChildren(el("p", { class: "oa-error", role: "alert", text: explain(e) })); });
    return card("authors", "Authors",
      "Authors of included papers see only their own papers and suggest corrections.", add, body);
  }

  /* -- the Nextcloud share link behind the invitations */

  function attachLinkForm(onDone) {
    const url = el("input", { class: "input", type: "text", spellcheck: "false", placeholder: "https://cloud.example.org/s/…" });
    const pw = el("input", { class: "input", type: "password", autocomplete: "off" });
    const go = button("Use this link", "");
    go.addEventListener("click", async () => {
      const ok = await run(go, () => api("api/online/link", { method: "POST",
        body: { action: "attach", url: url.value.trim(), password: pw.value } }), "The share link is saved");
      if (ok) onDone();
    });
    return el("div", { class: "oa-block" },
      muted("In Nextcloud: open the project folder, Share, “Share link”; set a password and allow editing."),
      el("div", { class: "oa-form-row" }, field("Share link", url), field("Its password", pw)),
      el("div", { class: "oa-actions-row" }, go));
  }

  function shareLinkBlock() {
    const info = state.data.link || {};
    const link = info.link;
    const body = [];
    if (!link) {
      const make = button("Create share link", "");
      make.addEventListener("click", async () => {
        const ok = await run(make, () => api("api/online/link", { method: "POST", body: { action: "create" } }), "Share link created");
        if (ok) reload();
      });
      body.push(muted("Invitations use a password-protected Nextcloud share link to this folder. It is created "
        + "automatically with the first invitation; you can also create it now."),
      el("div", { class: "oa-actions-row" }, make),
      el("details", { class: "oa-more" }, el("summary", { text: "Use a link I made in Nextcloud" }), attachLinkForm(reload)));
    } else {
      const url = el("input", { class: "input oa-mono", type: "text", readonly: true, value: info.share_url || "", "aria-label": "Share link" });
      if (!info.password_stored) {
        const pw = el("input", { class: "input", type: "password", autocomplete: "off" });
        const keep = button("Save", "primary");
        keep.addEventListener("click", async () => {
          const ok = await run(keep, () => api("api/online/link", { method: "POST", body: { action: "save_password", password: pw.value } }), "Saved");
          if (ok) reload();
        });
        body.push(el("p", { class: "oa-note", text: "This computer does not know the link's password, so invitations cannot be shown. Type it once (Nextcloud, the share, password)." }),
          el("div", { class: "oa-inline-form" }, pw, keep));
      }
      const renew = button("New link password", "");
      renew.addEventListener("click", async () => {
        if (!await confirmed("Set a new link password?",
          "Everyone who joined with an invitation needs a new one. Their unsent edits stay on their computer.", "Set new password", true)) return;
        if (await run(renew, () => api("api/online/link/renew", { method: "POST", body: {} }),
          "New password set: send each person their invitation again")) reload();
      });
      const del = button("Delete link", "danger");
      del.addEventListener("click", async () => {
        if (!await confirmed("Delete the share link?", "Everyone who joined with an invitation loses access at once.", "Delete link", true)) return;
        if (await run(del, () => api("api/online/link", { method: "DELETE" }), "Share link deleted")) reload();
      });
      body.push(el("div", { class: "oa-inline-form" }, url, button("Copy", "", () => copyText(url.value, "Link copied"))),
        muted("Invitations already contain this link. The link alone does not add a coder."),
        el("div", { class: "oa-actions-row" }, renew, del));
    }
    return el("details", { class: "oa-more", open: !link || !info.password_stored },
      el("summary", { text: link ? "Share link: active" : "Share link: not created yet" }), body);
  }

  /* ------------------------------------------------------------ Overlap */

  function overlapCard() {
    const p = state.plan;
    const total = (state.keys || []).length;
    const pct = el("input", { class: "input oa-num", type: "number", min: "0", max: "100", step: "1", value: String(p.overlap_pct), "aria-label": "Overlap in percent" });
    const range = el("input", { type: "range", min: "0", max: "100", step: "1", value: String(p.overlap_pct), "aria-label": "Overlap in percent" });
    const est = el("p", { class: "oa-muted", "aria-live": "polite" });
    const people = () => coders().filter((m) => (p.shares[m.username] || 0) > 0).length;
    const draw = () => {
      const n = people();
      const k = Math.round(total * p.overlap_pct / 100);
      const by = p.overlap_mode === "all" ? `all ${n}` : "two";
      est.textContent = n < 2 ? "Overlap needs at least two people with a share."
        : k ? `${plural(k, "paper")} of ${total} coded by ${by} people, ${total - k} by one.`
        : "Every paper is coded by one person.";
      if (state.onPlan) state.onPlan();
    };
    state.drawEstimate = draw;
    const set = (v, save) => {
      p.overlap_pct = Math.min(100, Math.max(0, Math.round(Number(v) || 0)));
      pct.value = range.value = String(p.overlap_pct);
      draw();
      if (save) run(null, savePlan);
    };
    range.addEventListener("input", () => set(range.value, false));
    range.addEventListener("change", () => set(range.value, true));
    pct.addEventListener("change", () => set(pct.value, true));
    const mode = segmented("Overlapping papers are coded by", [["pairs", "Two people"], ["all", "Everyone"]], p.overlap_mode,
      async (v) => { p.overlap_mode = v; draw(); return run(null, savePlan).then((r) => r !== undefined); });
    const box = card("overlap", "Overlap", "Papers coded more than once, to measure agreement between coders.", null,
      el("div", { class: "oa-row" }, el("span", { class: "oa-row-label", text: "Share of papers" }),
        el("div", { class: "oa-share oa-grow" }, range, pct, "%")),
      el("div", { class: "oa-row" }, el("span", { class: "oa-row-label", text: "Coded by" }), mode,
        el("span", { class: "oa-hint", text: "Two people: the pairs change, so all coders are compared with each other." })),
      est);
    draw();
    return box;
  }

  /* ------------------------------------------------------------ Run */

  function runCard() {
    const keys = state.keys || [];
    const taken = assignedKeys();
    const free = keys.filter((k) => !taken.has(k));
    const some = taken.size > 0;
    let scope = "free";
    const out = el("div", { "aria-live": "polite" });
    const preview = button("Preview", "primary");
    const pickScope = some ? el("div", { class: "oa-radio", role: "radiogroup", "aria-label": "Which papers" },
      [["free", `Only papers nobody has yet (${free.length})`],
        ["all", `Start over with all ${keys.length} papers (replaces every current assignment)`]].map(([v, t]) => {
        const r = el("input", { type: "radio", name: "oa-scope", value: v, checked: v === scope });
        r.addEventListener("change", () => { scope = v; out.replaceChildren(); preview.disabled = v === "free" && !free.length; });
        return el("label", { class: "oa-check" }, r, t);
      })) : null;
    preview.disabled = !keys.length || (some && !free.length);

    preview.addEventListener("click", () => run(preview, async () => {
      const who = coders().filter((m) => (state.plan.shares[m.username] || 0) > 0);
      if (!who.length) throw new AdminError("bad_request", "Give at least one person a share first.");
      const replace = scope === "all";
      const list = replace ? keys : free;
      const body = { stage: STAGE, keys: list, replace,
        coders: who.map((m) => ({ tag: plannedTag(m), share: state.plan.shares[m.username] })),
        overlap_pct: who.length > 1 ? state.plan.overlap_pct : 0,
        overlap_mode: who.length > 1 ? state.plan.overlap_mode : "all" };
      if (!replace) {
        body.existing = {};
        who.forEach((m) => { body.existing[plannedTag(m)] = m.assigned || 0; });
      }
      const result = await api(`${API}/assignments/preview`, { method: "POST", body });
      body.seed = result.params.seed;
      drawPreview(out, who, result, body, list.length);
    }));

    const runs = el("div");
    const history = el("details", { class: "oa-more" }, el("summary", { text: "Earlier runs" }), runs);
    history.addEventListener("toggle", () => { if (history.open) drawRuns(runs); });
    return card("run", "Run", "Assigns papers to people by the shares and the overlap above.", null,
      !keys.length ? muted("This project has no papers yet.") : null,
      pickScope,
      some && !free.length ? muted("Every paper is assigned.") : null,
      el("div", { class: "oa-actions-row" }, preview),
      out, history);
  }

  function drawPreview(out, who, result, body, n) {
    const go = button(`Assign ${plural(n, "paper")}`, "primary");
    go.addEventListener("click", async () => {
      if (body.replace && !await confirmed("Replace all assignments?",
        "Every current assignment is dropped and the papers are distributed again. Codings are not touched.", "Replace", true)) return;
      const ok = await run(go, async () => {
        for (const m of who) await ensureTag(m);
        return api(`${API}/assignments/commit`, { method: "POST", body });
      }, `${plural(n, "paper")} assigned`);
      if (ok) reload();
    });
    const doubles = Object.values(result.assignments || {}).filter((t) => t.length > 1).length;
    out.replaceChildren(
      el("h4", { text: "Preview" }),
      table(["Person", "New papers", "Then in total"], who.map((m) => {
        const add = (result.per_coder || {})[plannedTag(m)] || 0;
        return el("tr", null, el("td", { text: nameOf(m) }),
          el("td", { class: "oa-numcell", text: String(add) }),
          el("td", { class: "oa-numcell", text: String(add + (body.replace ? 0 : m.assigned || 0)) }));
      })),
      muted(`${plural(n, "paper")}, ${doubles} of them coded more than once. Seed ${body.seed}.`),
      el("div", { class: "oa-actions-row" }, go, button("Discard", "ghost", () => out.replaceChildren())));
  }

  async function drawRuns(host) {
    host.replaceChildren(muted("Loading…"));
    try {
      const d = await api(`${API}/assignments/runs`);
      const rows = ((d && d.runs) || []).filter((r) => (r.stage || STAGE) === STAGE).map((r) => {
        const id = r.run_id ?? r.id;
        const par = r.params || {};
        const manual = (r.mode || par.mode) === "manual";
        const n = r.n_keys ?? par.n_keys ?? par.keys ?? "";
        const names = (par.tags || []).map((t) => {
          const m = state.data.members.find((x) => (x.tags || []).includes(t));
          return m ? nameOf(m) : t;
        });
        const undo = button("Undo", "danger", async () => {
          if (!await confirmed("Undo this run?", "Its assignments are removed. Codings are not touched.", "Undo", true)) return;
          if (await run(undo, () => api(`${API}/assignments/runs/${enc(id)}`, { method: "DELETE" }), "Run undone")) reload();
        });
        return el("tr", null,
          el("td", { text: fmtTime(r.ts) }),
          el("td", { text: manual ? `By hand${names.length ? `: ${names.join(", ")}` : ""}` : "Automatic" }),
          el("td", { text: `${n} papers${!manual && par.overlap_pct ? `, ${par.overlap_pct} % overlap` : ""}` }),
          el("td", { class: "oa-actions" }, r.undone ? badge("undone") : undo));
      });
      host.replaceChildren(rows.length ? table(["When", "How", "What", ""], rows) : muted("No papers have been assigned yet."));
    } catch (e) {
      host.replaceChildren(el("p", { class: "oa-error", role: "alert", text: explain(e) }));
    }
  }

  /* ------------------------------------------------------------ Audit */

  const ACTIONS = {
    "project.create": "Project created",
    "settings.update": "Settings changed",
    "member.invite": "Person invited",
    "member.invite_link": "New invitation or password link",
    "member.invite_withdraw": "Invitation withdrawn",
    "member.join": "Person joined",
    "member.set": "Role or tasks changed",
    "member.remove": "Person removed",
    "assignments.commit": "Papers assigned automatically",
    "assignments.manual": "Papers assigned by hand",
    "assignments.set": "Papers assigned by hand",
    "assignments.undo": "Assignment undone",
    "done.mark": "Paper finished",
    "done.reopen": "Paper reopened",
    "lock.acquire": "Paper reserved",
    "lock.renew": "Reservation extended",
    "lock.release": "Reservation ended",
    "lock.force_release": "Reservation ended by an owner",
    "conflict.resolve": "Conflict resolved",
    "link.create": "Share link created",
  };

  function auditText(detail) {
    if (!detail) return "";
    if (typeof detail === "string") return detail;
    const person = (id) => {
      const m = state.data.members.find((x) => x.user_id === id);
      return m ? nameOf(m) : null;
    };
    const byTag = (t) => {
      const m = state.data.members.find((x) => (x.tags || []).includes(t));
      return m ? nameOf(m) : t;
    };
    const bits = [];
    const who = detail.display_name || person(detail.user_id) || detail.username;
    if (who) bits.push(who);
    if (detail.key) bits.push(detail.key);
    if (detail.path) bits.push(detail.path);
    if (detail.role) bits.push(detail.role);
    if (detail.tag && !who) bits.push(byTag(detail.tag));
    if (Array.isArray(detail.tags)) bits.push(detail.tags.map(byTag).join(", "));
    if (Array.isArray(detail.changed)) {
      const words = { blinding: "visibility", lock_ttl_h: "time limits", max_offline_lease_h: "time limits", assignment: "shares and overlap" };
      bits.push([...new Set(detail.changed.map((c) => words[c] || c))].join(", "));
    }
    if (detail.rows) bits.push(`${detail.rows} assignments`);
    if (detail.added) bits.push(`${detail.added} added`);
    if (detail.removed) bits.push(`${detail.removed} removed`);
    return bits.join(", ");
  }

  function auditCard() {
    const host = el("div");
    const filter = el("input", { class: "input", type: "search", placeholder: "Search…", "aria-label": "Search the audit" });
    let rows = [];
    const draw = () => {
      const q = filter.value.trim().toLowerCase();
      const hit = rows.filter((r) => !q || r.join(" ").toLowerCase().includes(q));
      host.replaceChildren(hit.length
        ? el("div", { class: "oa-scroll" }, table(["When", "Who", "What", "Details"], hit.map((r) => el("tr", null, r.map((c) => el("td", { text: c }))))))
        : muted(rows.length ? "Nothing matches." : "Nothing has been recorded yet."));
    };
    filter.addEventListener("input", draw);
    const more = el("details", { class: "oa-more" }, el("summary", { text: "Show" }), filter, host);
    more.addEventListener("toggle", async () => {
      if (!more.open) return;
      host.replaceChildren(muted("Loading…"));
      try {
        const d = await api(`${API}/audit?limit=300`);
        rows = ((d && d.audit) || []).map((e) => [fmtTime(e.ts), e.username || "",
          ACTIONS[e.action] || String(e.action || "").replace(/[._]/g, " "), auditText(e.detail)]);
        draw();
      } catch (e) {
        host.replaceChildren(el("p", { class: "oa-error", role: "alert", text: explain(e) }));
      }
    });
    return card("audit", "Audit", state.data.kind === "server" ? "Who changed what." : "Invitations and assignments. The folder itself keeps no other log.", null, more);
  }

  window.csOnlineAdmin = { render, close };
})();
