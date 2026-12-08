"""The Agreement tab's backend: who is a rater, what is a rating, coder selection.

Every test works in a temporary project; the real data is never opened.
"""

from __future__ import annotations

import json
import os

import pytest

import agreement_lib as A
import app as app_module
from studio_state import S

KEY = "Doe (2020)"

CONSENSUS = [{"Study_ID": "Doe2020_Exp1"}]
CODINGS = {
    "AA": [{"Study_ID": "Doe2020_Exp1", "Age_Group": 1, "Setting": 1}],
    "BB": [{"Study_ID": "Doe2020_Exp1", "Age_Group": 1, "Setting": 2}],
    "CC": [{"Study_ID": "Doe2020_Exp1", "Age_Group": 2, "Setting": 2}],
}


def _dump(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    original = S.ROOT
    root = tmp_path / "project"
    for sub in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "Text" / f"{KEY}.txt").write_text("text\n", encoding="utf-8")
    _dump(root / "Extraction" / f"{KEY}.json", CONSENSUS)
    for tag, recs in CODINGS.items():
        _dump(root / "Codings" / f"{KEY} - {tag}.json", recs)
    # artefacts that sit in Codings/ but are not codings
    for kind in ("assignments", "harmonizer"):
        _dump(root / "Codings" / f"{KEY} - {kind} - selftest.json",
              {"key": KEY, "coder": "selftest", "assignments": []})
    S.configure(str(root))
    A._invalidate_agreement()
    yield root
    if original and os.path.isdir(original):
        S.configure(original)
    A._invalidate_agreement()


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def _get(client, url):
    resp = client.get(url)
    assert resp.status_code == 200, resp.get_data(as_text=True)[:400]
    return resp.get_json()


def _post(client, url, body):
    resp = client.post(url, json=body)
    assert resp.status_code == 200, resp.get_data(as_text=True)[:400]
    return resp.get_json()


def _consensus(root):
    return json.loads((root / "Extraction" / f"{KEY}.json").read_text(encoding="utf-8"))[0]


def _open(client, extra=""):
    data = _get(client, "/api/agreement/conflicts?status=open&study=" + KEY + extra)
    return data, {r["field"]: r for r in data["rows"]}


# ------------------------------------------------------------------ raters
def test_only_coder_tags_are_raters(project, client):
    data = _get(client, "/api/agreement/raters?scope=fulltext")
    assert [(r["rater"], r["papers"]) for r in data["raters"]] == [
        ("AA", 1), ("BB", 1), ("CC", 1)]
    assert _get(client, "/api/agreement/reliability")["raters"] == ["AA", "BB", "CC"]


@pytest.mark.parametrize("tag, ok", [
    ("MF", True), ("SB", True), ("Jane Roe", True),
    ("assignments - harmred-selftest", False), ("harmonizer - SB", False),
    ("MF - 2026-01-01", False), ("_settlements", False), ("", False),
])
def test_rater_tags(tag, ok):
    assert A.is_rater_coder(tag) is ok


def test_fulltext_decision_files_are_not_abstract_raters(project, client):
    for name in ("MF", "fulltext - MF", "fulltext_agreed"):
        _dump(project / "Screening" / f"{name}.json",
              {"1": {"criteria": {"C1": {"verdict": "Yes"}}}})
    data = _get(client, "/api/agreement/raters?scope=abstract")
    assert [r["rater"] for r in data["raters"]] == ["MF"]


# ------------------------------------------------------------------ unscreened
def _screening(project, **by_coder):
    for coder, verdicts in by_coder.items():
        _dump(project / "Screening" / f"{coder}.json",
              {uid: {"criteria": {"C1": {"verdict": v}}} for uid, v in verdicts.items()})


def test_unscreened_is_missing_data_not_a_rating(project, client):
    _screening(project,
               AA={"u1": "Yes", "u2": "Yes", "u3": "No"},
               BB={"u1": "Unscreened", "u2": "Yes", "u3": "Yes"},
               CC={"u1": "Unscreened", "u2": "Unscreened", "u3": ""})
    data = _get(client, "/api/agreement/abstract/conflicts?status=open")
    assert [r["key"] for r in data["rows"]] == ["u3"]
    assert data["totals"] == {"open": 1, "settled": 0, "rater_only": 0}
    assert data["rows"][0]["majority"] is None
    rel = _get(client, "/api/agreement/abstract/reliability")
    c1 = next(f for f in rel["fields"] if f["name"] == "C1")
    # u1 has one rating only, so just u2 and u3 are compared
    assert (c1["n_multi"], c1["n_disagree"]) == (2, 1)


def test_majority_ignores_unscreened():
    assert A.majority_value({"a": "Yes", "b": "Unscreened", "c": "Unscreened"}) == ""
    assert A.majority_value({"a": "Yes", "b": "Yes", "c": "Unscreened"}) == "Yes"


def test_identical_raters_are_reported():
    same = {"C1": {str(i): {"AA": "Yes", "BB": "Yes", "CC": "Yes" if i else "No"}
                   for i in range(300)}}
    assert A.identical_raters(same) == [{"a": "AA", "b": "BB", "n": 300}]
    assert A.identical_raters(same, exclude={"BB"}) == []


# ------------------------------------------------------------------ selection
def test_conflicts_and_coefficients_follow_the_selected_coders(project, client):
    data, rows = _open(client)
    assert set(rows) == {"Age_Group", "Setting"}
    assert data["totals"]["open"] == 2 and data["majority_available"] == 2
    assert rows["Setting"]["majority"] == "2"

    data, rows = _open(client, "&exclude=CC")
    assert set(rows) == {"Setting"}
    assert rows["Setting"]["values"] == {"AA": "1", "BB": "2"}
    assert data["totals"]["open"] == 1 and data["majority_available"] == 0

    rel = _get(client, "/api/agreement/reliability?exclude=CC")
    age = next(f for f in rel["fields"] if f["name"] == "Age_Group")
    assert (age["n_raters"], age["n_disagree"]) == (2, 0)


def test_the_project_names_the_coders_that_start_switched_off(project, client):
    _screening(project, AA={"u1": "Yes"}, OG={"u1": "Yes"})
    url = "/api/agreement/raters?scope=abstract"
    assert _get(client, url)["default_off"] == []          # no manifest entry
    (project / "Project").mkdir()
    _dump(project / "Project" / "project.json",
          {"agreement": {"default_off": {"abstract": ["og", "nobody"]},
                         "default_off_why": {"og": "identical to the AI screen"}}})
    data = _get(client, url)
    assert data["default_off"] == [{"rater": "OG", "why": "identical to the AI screen"}]
    assert "OG" in [r["rater"] for r in data["raters"]]    # still listed, to switch on
    assert _get(client, "/api/agreement/raters?scope=fulltext")["default_off"] == []


def test_this_project_starts_without_og_in_abstract_reliability():
    path = os.path.join(os.path.dirname(__file__), "..", "..", "Project", "project.json")
    with open(path, encoding="utf-8") as fh:
        block = json.load(fh)["agreement"]
    assert block["default_off"] == {"abstract": ["OG"]}
    assert block["default_off_why"]["OG"]
    assert block["anchor_rater"] == "DS" and block["span_raters"] == ["MM", "SB"]


def test_bulk_majority_uses_the_selection_and_can_be_undone(project, client):
    body = {"master": "UXA", "key": KEY, "mode": "majority"}
    nothing = _post(client, "/api/agreement/settle-bulk", dict(body, exclude=["CC"]))
    assert nothing["settled"] == 0 and "Setting" not in _consensus(project)

    done = _post(client, "/api/agreement/settle-bulk", body)
    assert done["settled"] == 2
    assert (_consensus(project)["Age_Group"], _consensus(project)["Setting"]) == (1, 2)
    for entry in done["entries"]:
        _post(client, "/api/agreement/resolve", dict(entry, master="UXA", value=None))
    assert _consensus(project).get("Setting") is None
    assert _open(client)[0]["totals"]["open"] == 2


def test_a_settlement_stays_visible_when_its_coders_are_switched_off(project, client):
    _data, rows = _open(client)
    row = rows["Setting"]
    _post(client, "/api/agreement/resolve",
          {"master": "UXA", "key": KEY, "case_id": row["case_id"], "field": "Setting",
           "value": "1"})
    data = _get(client, f"/api/agreement/conflicts?status=settled&study={KEY}&exclude=AA")
    assert [r["field"] for r in data["rows"]] == ["Setting"]
    assert data["rows"][0]["settled_by"] == "UXA"


def test_progress_is_readable(project, client):
    assert set(_get(client, "/api/agreement/progress")) == {"stage", "done", "total"}
