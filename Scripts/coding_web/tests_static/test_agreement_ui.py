"""The Agreement tab must not be able to save an answer nobody chose.

Source-level checks of ``static/agreement.js`` and its markup.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "static"
JS = (STATIC / "agreement.js").read_text(encoding="utf-8")
CSS = (STATIC / "agreement.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def _function(name):
    start = JS.index(f"function {name}(")
    return JS[start:JS.index("\n  }\n", start)]


def test_no_value_is_preselected():
    picker = _function("pickerHtml")
    assert '<option value="" selected>— choose —</option>' in picker
    assert picker.count("selected") == 1 and "consensus_value" not in picker
    assert 'data-act="set" disabled>Settle' in picker


def test_keys_settle_only_in_fast_resolve():
    keys = _function("fastKeydown")
    guard = keys.index("if (!S.fast ")
    assert guard < keys.index("resolveCard(")
    assert "e.repeat" in keys
    assert "sel && sel.value" in keys
    # choosing in the list (arrow keys included) never saves by itself
    assert not re.search(r'"change", \(e\) => \{[^}]*resolveCard', JS)


def test_writes_offer_undo_and_use_the_app_dialog():
    for name in ("resolveCard", "settleMajority", "toggleStudyComplete"):
        assert "undoToast(" in _function(name)
    assert "window.confirm(" not in JS
    assert "window.CS.confirmDialog(" in _function("settleMajority")


def test_resolve_is_the_default_tab_and_hidden_buttons_stay_hidden():
    assert '<button class="active" data-agtab="conflicts">Resolve</button>' in HTML
    assert '<section id="ag-panel-reliability" hidden>' in HTML
    assert "#view-agreement [hidden] { display: none !important; }" in CSS


def test_typing_the_master_name_does_not_drop_a_coder():
    assert "S.exclude" not in _function("setMaster")
    assert "S.exclude" not in _function("renderMaster")
