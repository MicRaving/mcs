"""Tabs the member has no right for are hidden (static/tabrights.js).

UI only - the server stays authoritative.  The rules are pure functions, so
they are run under node when it is installed; the source-level checks always run.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "static"
JS = (STATIC / "tabrights.js").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
ANALYSIS_JS = (STATIC / "analysis.js").read_text(encoding="utf-8")
CSS = (STATIC / "assignment.css").read_text(encoding="utf-8")

NODE = shutil.which("node")

#: the tabs that have no single right (kept visible for everybody) - a new tab
#: must be added here or to TAB_TASKS, so nobody forgets to decide
ALWAYS_VISIBLE = {"home", "scheme", "settings"}


def _eval(expr, **ctx):
    """Evaluate a JS expression with tabrights.js loaded (node)."""
    script = ("const R = require(process.argv[1]);"
              f"const ctx = {json.dumps(ctx)};"
              f"console.log(JSON.stringify({expr}));")
    out = subprocess.run([NODE, "-e", script, str(STATIC / "tabrights.js")],
                         capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


def _status(role="coder", tasks=(), active=True):
    return {"active": active, "me": {"role": role, "tags": ["A"], "tasks": list(tasks)}}


ORDER = ["home", "screening", "coding", "agreement", "coverage", "reproduction",
         "analysis", "scheme", "settings"]


def test_every_top_tab_is_decided():
    tabs = re.findall(r'class="viewtab[^"]*" data-view="(\w+)"', HTML)
    assert tabs == ORDER
    mapped = set(re.findall(r'^\s{4}(\w+): \[', JS[JS.index("const TAB_TASKS"):], re.M))
    assert set(tabs) == mapped | ALWAYS_VISIBLE
    assert not (mapped & ALWAYS_VISIBLE)


def test_the_module_is_loaded_before_the_view_switcher_and_guards_it():
    assert HTML.index("static/tabrights.js") < HTML.index("static/analysis.js")
    assert HTML.index("static/core.js") < HTML.index("static/tabrights.js")
    start = ANALYSIS_JS.index("function showView(")
    body = ANALYSIS_JS[start:ANALYSIS_JS.index("\n  }\n", start)]
    assert body.index("tabRights") < body.index("const views")
    assert "rights.guard(view)" in body


def test_a_hidden_tab_is_really_hidden_and_the_poll_re_evaluates():
    assert ".viewtab[hidden] { display: none !important; }" in CSS
    assert 'addEventListener("cs:online-status"' in JS      # every status poll (5 s)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
class TestRules:
    def can(self, view, status):
        return _eval("R.canSee(ctx.view, ctx.status)", view=view, status=status)

    def test_a_local_project_and_no_status_show_everything(self):
        for view in ORDER:
            assert self.can(view, _status(active=False))
            assert self.can(view, None)
            assert self.can(view, {"active": True})            # no membership record: fail open

    def test_the_owner_sees_every_tab(self):
        for view in ORDER:
            assert self.can(view, _status("owner", []))

    @pytest.mark.parametrize("task,shown", [
        ("abstract", {"screening", "agreement"}),
        ("fulltext", {"screening", "agreement"}),
        ("coding", {"coding", "agreement"}),
        ("settle", {"coding", "agreement"}),
        ("harmonize", {"coverage"}),
        ("reproduce", {"reproduction"}),
        ("analysis", {"analysis"}),
    ])
    def test_a_task_opens_exactly_its_tabs(self, task, shown):
        status = _status("coder", [task])
        visible = {v for v in ORDER if self.can(v, status)}
        assert visible == shown | ALWAYS_VISIBLE

    def test_a_coder_without_the_analysis_right_has_no_analysis_tab(self):
        status = _status("coder", ["abstract", "fulltext", "coding", "settle", "harmonize", "reproduce"])
        assert not self.can("analysis", status)
        assert all(self.can(v, status) for v in ORDER if v != "analysis")
        assert self.can("analysis", _status("coder", ["coding", "analysis"]))

    def test_a_viewer_keeps_the_read_only_views_only(self):
        status = _status("viewer", [])
        assert {v for v in ORDER if self.can(v, status)} == (
            {"coding", "agreement", "coverage", "reproduction"} | ALWAYS_VISIBLE)
        assert self.can("analysis", _status("viewer", ["analysis"]))
        assert self.can("screening", _status("viewer", ["abstract"]))

    def test_an_author_sees_coding_and_harmonization_only(self):
        # whatever tasks the row carries (a wide grant must not open more tabs)
        for tasks in (["coding", "harmonize"], [], ["analysis", "settle", "reproduce",
                                                     "abstract", "fulltext", "coding", "harmonize"]):
            status = _status("author", tasks)
            assert {v for v in ORDER if self.can(v, status)} == {
                "coding", "coverage", "settings"}
            # owner 2026-12-20: an author does not see the Home tab
            for hidden in ("home", "screening", "agreement", "reproduction", "analysis", "scheme"):
                assert not self.can(hidden, status)
        status = _status("author", ["coding", "harmonize"])
        assert _eval("R.resolve('analysis', ctx.status, ctx.order)", status=status, order=ORDER) == "coding"
        # a stored or linked Home view sends an author to the Coding tab
        assert _eval("R.resolve('home', ctx.status, ctx.order)", status=status, order=ORDER) == "coding"
        assert _eval("R.canSee('something_new', ctx.status)", status=status) is False

    def test_a_hidden_view_falls_back_to_the_first_visible_content_tab(self):
        status = _status("coder", ["harmonize"])
        got = _eval("R.resolve('analysis', ctx.status, ctx.order)", status=status, order=ORDER)
        assert got == "coverage"
        # a visible view is kept, Home and Settings are never redirected
        assert _eval("R.resolve('coverage', ctx.status, ctx.order)", status=status, order=ORDER) == "coverage"
        assert _eval("R.resolve('home', ctx.status, ctx.order)", status=status, order=ORDER) == "home"

    def test_with_nothing_visible_the_fallback_is_home(self):
        # a role-less record cannot happen; a member whose tabs are all gated away
        # still has Scheme/Settings, so the first content tab is the scheme
        status = _status("coder", [])
        assert _eval("R.fallbackView(ctx.status, ctx.order)", status=status, order=ORDER) == "scheme"
        assert _eval("R.fallbackView(ctx.status, ['home'])", status=status) == "home"
