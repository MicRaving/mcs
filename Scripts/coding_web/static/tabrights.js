/* Which top-bar tabs a member of an ONLINE project sees (UI only).

   The server stays authoritative: it refuses every write and hides every file
   the member may not read, whatever this file does.  Hiding a tab only spares
   a member a view that cannot work for them.

   Rules
   - a project on this computer, or no status yet, or a status without a
     membership record (an old server): every tab is visible;
   - the owner sees every tab;
   - every other member sees a tab when they hold ANY of the tasks the tab
     needs (TAB_TASKS); tabs that are not in the table stay visible: Home (the
     way to open and leave projects), Scheme (read by everybody, only the owner
     can save it - the server says no) and Settings (the app's own settings and
     "what applies to me" - it is also where a member learns why a tab is gone);
   - a viewer holds no write task, yet keeps the read-only views of shared
     data (VIEWER_VIEWS: coding, agreement, harmonization, reproduction); the
     Screening tab (the viewer's own screening verdicts) and the Analysis tab
     (a run needs the analysis right) need their task like everybody else;
   - an author (role "author", a paper's author in a separate workspace) sees
     AUTHOR_VIEWS only: Coding, Harmonization and Settings (no Home, owner
     decision 2026-12-20);
   - when the tab in use disappears (the admin took a right away, the last
     opened view is stored in localStorage, a link opened it) the app moves to
     the first visible content tab, Home only when there is none.

   The pure functions are exported for the tests (node) as module.exports. */
(function (root) {
  "use strict";

  /* tab -> the tasks of which holding one is enough.
       screening     abstract | fulltext     (the two screening stages)
       coding        coding | settle         (the form also edits the settled Extraction/)
       agreement     settle | coding | abstract | fulltext
                     (conflicts, reliability and the unblinded comparison of finished
                     work; the server decides what is readable)
       coverage      harmonize               (Harmonization: variable assignments)
       reproduction  reproduce               (Datasets/ products and Reproduction/)
       analysis      analysis                (the right to run the analyses here) */
  const TAB_TASKS = {
    screening: ["abstract", "fulltext"],
    coding: ["coding", "settle"],
    agreement: ["settle", "coding", "abstract", "fulltext"],
    coverage: ["harmonize"],
    reproduction: ["reproduce"],
    analysis: ["analysis"],
  };

  /* views a viewer keeps without any task: read-only shared data */
  const VIEWER_VIEWS = ["coding", "agreement", "coverage", "reproduction"];

  /* an AUTHOR (a paper's author, invited into a separate workspace that holds only
     their papers) sees the Coding and Harmonization tabs and Settings - whatever
     tasks the row carries.  Every other tab, Home (owner decision 2026-12-20) and
     Scheme included, is hidden; an unknown view is hidden too. */
  const AUTHOR_VIEWS = ["coding", "coverage", "settings"];

  let last = null;   // the last online status payload

  /* Does this status describe a membership we can filter by? */
  function gated(status) {
    if (!status || !status.active) return false;
    const me = status.me;
    return !!(me && typeof me === "object" && me.role);
  }

  function canSee(view, status) {
    if (!gated(status)) return true;
    if (status.me.role === "author") return AUTHOR_VIEWS.indexOf(view) >= 0;
    const need = TAB_TASKS[view];
    if (!need) return true;                       // Home, Scheme, Settings, unknown views
    const me = status.me;
    if (me.role === "owner") return true;
    // viewers and contributors (read-only co-authors) see the work read-only
    if ((me.role === "viewer" || me.role === "contributor") && VIEWER_VIEWS.indexOf(view) >= 0) return true;
    const tasks = Array.isArray(me.tasks) ? me.tasks : [];
    return need.some((t) => tasks.indexOf(t) >= 0);
  }

  /* the views of `order` (tab order of the strip) this member sees */
  function visibleViews(status, order) {
    return order.filter((v) => canSee(v, status));
  }

  /* where to go instead of a hidden view: the first visible content tab */
  function fallbackView(status, order) {
    const vis = visibleViews(status, order);
    return vis.find((v) => v !== "home") || vis[0] || "home";
  }

  /* the view to really show when `view` is asked for */
  function resolve(view, status, order) {
    return canSee(view, status) ? view : fallbackView(status, order);
  }

  /* ------------------------------------------------------------ the DOM */
  function tabs() {
    return Array.from(document.querySelectorAll(".toptabs .viewtab"));
  }

  function order() {
    return tabs().map((b) => b.dataset.view);
  }

  function currentView() {
    const active = document.querySelector(".toptabs .viewtab.active");
    return active ? active.dataset.view : "coding";
  }

  function apply(status) {
    last = status || null;
    let hid = false;
    let changed = false;
    tabs().forEach((b) => {
      const hide = !canSee(b.dataset.view, last);
      if (b.hidden !== hide) { b.hidden = hide; changed = true; }
      hid = hid || hide;
    });
    document.body.classList.toggle("cs-tabs-limited", hid);
    const cur = currentView();
    if (!canSee(cur, last)) {
      const to = fallbackView(last, order());
      const sv = root.CS && root.CS.showView;
      if (typeof sv === "function") sv(to);
    }
    // the strip is measured again only when a tab appeared or disappeared
    if (changed && root.CS && typeof root.CS.fitTopbar === "function") root.CS.fitTopbar();
  }

  /* showView asks this first, so a deep link or a click on a stale tab cannot
     open a hidden view */
  function guard(view) {
    return resolve(view, last, order());
  }

  const api = { TAB_TASKS, VIEWER_VIEWS, AUTHOR_VIEWS, canSee, visibleViews, fallbackView, resolve, apply, guard,
    status: () => last };

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root && typeof document !== "undefined") {
    root.CS = root.CS || {};
    root.CS.tabRights = api;
    // every status poll (5 s) re-evaluates: a granted or withdrawn right shows up
    document.addEventListener("cs:online-status", (e) => apply(e.detail));
  }
})(typeof window !== "undefined" ? window : this);
