"""An author can leave the project without the Home tab (owner 2026-12-20, follow-up to D).

The author role does not see Home (tabrights.js AUTHOR_VIEWS), so "Switch project" (and,
for an online project, "Close online project" / "Log out") is offered in Settings too, on
a part of the page every role sees, and reuses Home's own menu and online.js's handlers.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
HOME_JS = (STATIC / "home.js").read_text(encoding="utf-8")
ONLINE_JS = (STATIC / "online.js").read_text(encoding="utf-8")
SETTINGS_CSS = (STATIC / "settings.css").read_text(encoding="utf-8")
NODE = shutil.which("node")


def _block(start_marker, tag="main"):
    a = HTML.index(start_marker)
    return HTML[a:HTML.index(f"</{tag}>", a)]


SETTINGS = _block('<main class="workspace settings" id="view-settings"')
HOME = _block('<main class="workspace home" id="view-home"')


def test_the_actions_are_in_settings_outside_every_section_panel():
    for el in ('id="st-switch-btn"', 'id="st-switch-host"', 'id="st-close-online"', 'id="st-logout"'):
        assert el in SETTINGS, el
        assert el not in HOME, el
    aside = SETTINGS[SETTINGS.index('<aside class="st-nav">'):SETTINGS.index("</aside>")]
    assert 'id="st-switch-btn"' in aside                      # not inside a .st-panel
    nav_list = aside[aside.index('id="st-nav"'):aside.index('id="st-switch"')]
    assert nav_list.count("<div") == nav_list.count("</div>")  # the list is closed before it
    # the button itself is never hidden by markup
    btn = re.search(r'<button[^>]*id="st-switch-btn"[^>]*>', SETTINGS).group(0)
    assert "hidden" not in btn


def test_the_settings_button_opens_homes_own_menu_and_handlers():
    assert '$("#st-switch-btn")?.addEventListener("click", () => showSwitch(!menuOpenIn("settings"), "settings"))' in HOME_JS
    body = HOME_JS[HOME_JS.index("function showSwitch("):HOME_JS.index("function menuOpenIn(")]
    assert '$("#st-switch-host")' in body and "host.appendChild(menu)" in body
    assert "loadProjects()" in body                           # Home may never have started
    assert 'closest?.("#home-switch, #st-switch")' in HOME_JS  # an outside click closes it
    # one project list, one click handler: the rows open projects through openProject
    assert HOME_JS.count('$("#home-projects")') >= 1
    assert ".st-switch .home-menu { position: static;" in SETTINGS_CSS


def test_close_and_log_out_reuse_online_js():
    exports = ONLINE_JS[ONLINE_JS.index("window.CSOnline = {"):]
    assert re.search(r"\n\s+closeOnlineProject,", exports) and re.search(r"\n\s+logout,", exports)
    assert 'window.CSOnline?.closeOnlineProject?.()' in HOME_JS
    assert 'window.CSOnline?.logout?.()' in HOME_JS
    assert 'document.addEventListener("cs:online-status", renderLeave)' in HOME_JS


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_an_author_sees_settings_but_not_home_whatever_the_tasks():
    order = ["home", "screening", "coding", "agreement", "coverage", "reproduction",
             "analysis", "scheme", "settings"]
    for tasks in ([], ["coding", "harmonize"], ["analysis", "settle", "reproduce", "abstract"]):
        status = {"active": True, "me": {"role": "author", "tags": ["A"], "tasks": tasks}}
        script = ("const R = require(process.argv[1]);"
                  f"const s = {json.dumps(status)}; const o = {json.dumps(order)};"
                  "console.log(JSON.stringify({settings: R.canSee('settings', s),"
                  " home: R.canSee('home', s), visible: R.visibleViews(s, o)}));")
        out = subprocess.run([NODE, "-e", script, str(STATIC / "tabrights.js")],
                             capture_output=True, text=True, timeout=30, check=True)
        got = json.loads(out.stdout)
        assert got["settings"] is True and got["home"] is False
        assert "settings" in got["visible"]
