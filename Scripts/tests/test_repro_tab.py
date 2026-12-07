"""The Reproduction tab says what the files say (2026-12-07 review).

* without a built dossier the study detail comes from ``repro_facts.json``,
  ``exclusions.csv``, the folder and the coding, and agrees with the study list;
* every historical status word maps onto five, in one function;
* a run needs an explicit selection and a preview first; the subprocess layer is
  mocked here - nothing is executed.
"""

from __future__ import annotations

import csv
import json
import os
import time

import pytest

import repro_view as V
import routes_repro as R
from studio_state import S, configure, refresh_keys

KEY = "Cook et al. (2024)"
OTHER = "Pennycook et al. (2024)"
NODATA = "Nodata (2020)"
LONG = "Preventive intentions (two factor, factor one: handwashing and cough covering)"


def _dv(name, yi, domain="credibility", **extra):
    return dict(dv_name=name, dv_domain=[domain], eligible_primary=1, yi=yi, vi=0.01,
                comparison_label=extra.pop("label", "a vs b"), **extra)


def _facts(**extra):
    base = {
        "status": "partial", "machine_status": "reproduced", "documented_status": "partial",
        "documented_reason": "The main effect reproduces; the rest does not. "
                             "## Data & scripts - `Datasets/x/y.csv`",
        "has_data": True, "runtime": 2.5, "rc": 0, "n_rows": 100, "n_coded": 3,
        # the runner's own count is wrong when names contain commas
        "n_not_checkable": 20,
        "domains": [
            {"domain": "credibility", "contrast": "Belief", "coded_effect": "yi=0.2000",
             "recalc_twin": "0.21", "verdict": "REPRODUCED"},
            {"domain": "credibility", "contrast": "Belief", "coded_effect": "yi=-0.1000",
             "recalc_twin": "NA", "verdict": "NOT CHECKABLE", "note": "no mapping"},
            {"domain": "other", "contrast": LONG[:40] + "...", "coded_effect": "yi=0.0027",
             "recalc_twin": "0.004", "verdict": "reproduced in direction"},
        ],
    }
    base.update(extra)
    return base


def _study(root, key, facts, dvs=None, exclusions=None, scripts=True):
    folder = root / "Datasets" / key
    folder.mkdir(parents=True)
    (folder / (key + " - harmonized.csv")).write_text("a\n1\n", encoding="utf-8")
    (folder / "raw.sav").write_bytes(b"x")
    if scripts:
        (folder / "harmonizer.py").write_text("", encoding="utf-8")
        (folder / (key + " - reproduction.py")).write_text("", encoding="utf-8")
    (folder / (key + " - repro_facts.json")).write_text(json.dumps(facts), encoding="utf-8")
    if exclusions is not None:
        (folder / (key + " - exclusions.csv")).write_text(exclusions, encoding="utf-8")
    if dvs is not None:
        (root / "Extraction" / (key + ".json")).write_text(
            json.dumps([{"Study_ID": "S1", "DV_Metrics": dvs}]), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp", "Results",
                 "Reproduction", "Datasets", "Scripts/analysis"):
        (root / name).mkdir(parents=True, exist_ok=True)
    for script in ("analysis/run_reproducers.py", "analysis/run_harmonizers.py",
                   "build_repro_dossier.py", "validate_repro_dossier.py"):
        # the tab only hands a selection to runners that know "--keys-file"
        (root / "Scripts" / script).write_text('# "--keys-file"\n', encoding="utf-8")
    _study(root, KEY, _facts(), dvs=[
        _dv("Belief", 0.2, source_location="Table 2", source_quote="d = 0.2"),
        _dv("Belief", -0.1, label="c vs d"),
        _dv(LONG, 0.00272673, domain="other"),
        dict(dv_name="not primary", eligible_primary=0, yi=1.0),
    ], exclusions="flag,keep,applies_to,reason\nflag_a,==1,*,attention\n"
                  "flag_b,==0,domain:other,speeder\n")
    _study(root, OTHER, _facts(status="reproduced", machine_status="reproduced",
                               documented_status="reproduced", runtime=4.0))
    _study(root, NODATA, _facts(status="not reproducible", machine_status="not reproducible",
                                documented_status="not reproduced", has_data=False,
                                domains=[], documented_reason=""),
           dvs=[_dv("Belief", 0.3)], scripts=False)
    (root / "Reproduction" / (KEY + ".md")).write_text(
        "# Report\n\n| Effect | Reported | Match? |\n|---|---|---|\n"
        "| a | 1 | **yes** (~) |\n| b | 2 | no (n 433 vs 445) |\n| c | 3 | n/a |\n",
        encoding="utf-8")
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    try:
        yield root
    finally:
        configure(previous)
        refresh_keys()


@pytest.fixture
def client(project):
    from app import app as flask_app

    return flask_app.test_client()


def _rows(client):
    data = client.get("/api/repro/overview").get_json()
    return data, {r["study_key"]: r for r in data["studies"]}


def _detail(client, key=KEY):
    return client.get(f"/api/repro/study/{key}/dossier").get_json()


# ------------------------------------------------------------------ vocabulary
@pytest.mark.parametrize("raw, plain", [
    ("reproduced", "reproduced"), ("REPRODUCED", "reproduced"), ("yes", "reproduced"),
    ("**yes** (~)", "reproduced"), ("exact", "reproduced"),
    ("reproduced (sign-convention)", "reproduced"),
    ("partial", "partial"), ("PARTIAL", "partial"), ("reproduced in direction", "partial"),
    ("close", "partial"), ("≈", "partial"),
    ("not reproduced", "not_reproduced"), ("not_reproduced", "not_reproduced"),
    ("NOT REPRODUCED", "not_reproduced"), ("no", "not_reproduced"),
    ("no (n 433 vs 445)", "not_reproduced"), ("close (no)", "not_reproduced"),
    ("reported_only", "reported_only"), ("NOT CHECKABLE", "reported_only"),
    ("NOT COMPARABLE", "reported_only"), ("not run", "reported_only"),
    ("unknown", "reported_only"), ("crashed", "reported_only"), ("", "reported_only"),
    (None, "reported_only"),
    ("not reproducible", "no_data"), ("not_reproducible", "no_data"),
])
def test_one_function_maps_every_status_word(raw, plain):
    assert V.plain_status(raw) == plain


def test_needs_review_only_when_both_sides_claim_something_different():
    assert V.needs_review("reproduced", "not reproduced")[0]
    assert V.needs_review("partial", "reproduced")[0]
    assert V.needs_review("crashed", "")[0]
    assert not V.needs_review("reported_only", "reproduced")[0]
    assert not V.needs_review("not reproducible", "not reproduced")[0]
    assert not V.needs_review("reproduced", "")[0]


def test_the_reason_loses_headings_and_paths():
    assert V.plain_reason(_facts()["documented_reason"]) == \
        "The main effect reproduces; the rest does not."
    assert "Datasets" not in V.plain_reason("No data in `Datasets/A (2020)/` at all.")


# ------------------------------------------------------------------ fallback detail
def test_the_detail_without_a_dossier_is_built_from_the_files(client):
    d = _detail(client)
    assert d["synthesized"] is True
    assert d["verdict"]["status"] == "partial"
    assert d["verdict"]["why"] == "The main effect reproduces; the rest does not."
    assert d["verdict"]["needs_review"] is True          # check: reproduced, report: partial
    assert d["counts"]["total"] == 3 and d["counts"]["extra"] == 0
    assert [r["plain"] for r in d["results"]] == ["reproduced", "reported_only", "partial"]
    assert d["results"][0]["reproduced_value"] == 0.21
    assert d["results"][2]["reproduced_value"] == 0.004  # the truncated name still matches
    assert [r["flag"] for r in d["exclusion_rules"]] == ["flag_a", "flag_b"]
    gates = json.loads(d["results"][0]["exclusions_applied_json"])["rules"]
    assert [g["gates_this_domain"] for g in gates] == [True, False]
    assert len(d["file_inventory"]) == 6
    assert d["match_cells"] == {"yes (~)": "reproduced", "no (n 433 vs 445)": "not_reproduced"}
    assert d["can_edit"] is False
    assert d["run"]["runtime_s"] == 2.5 and d["run"]["n_rows"] == 100


def test_the_list_and_the_detail_agree(client):
    data, rows = _rows(client)
    for key in (KEY, OTHER, NODATA):
        row, d = rows[key], _detail(client, key)
        assert row["status"] == d["verdict"]["status"], key
        assert row["needs_review"] == d["verdict"]["needs_review"], key
        assert row["n_contrasts_dossier"] == d["counts"]["total"], key
        assert row["n_reproduced_dossier"] == d["counts"]["reproduced"], key
        assert row["n_gaps_dossier"] == d["counts"]["open"], key
        assert row["n_files"] == len(d["file_inventory"]), key
    row = rows[KEY]
    assert (row["n_files_raw"], row["n_files_scripts"], row["n_files_products"]) == (1, 2, 3)
    assert row["n_contrasts_dossier"] == 3 and row["n_gaps_dossier"] == 2
    assert data["counts"]["needs_review"] == 1
    assert data["counts"]["no_data"] == 1 and rows[NODATA]["status"] == "no_data"
    assert [r["plain"] for r in _detail(client, NODATA)["results"]] == ["no_data"]


def test_the_overview_cache_follows_the_input_files(client, project, monkeypatch):
    _rows(client)
    built = []
    real = R._repro_overview_row
    monkeypatch.setattr(R, "_repro_overview_row",
                        lambda key, *a, **k: built.append(key) or real(key, *a, **k))
    _rows(client)
    assert built == []
    R._OV.update(root=None, rows={})                     # an app restart
    _rows(client)
    assert built == []
    time.sleep(0.05)
    (project / "Datasets" / KEY / (KEY + " - repro_facts.json")).write_text(
        json.dumps(_facts(status="not reproduced", documented_status="not reproduced")),
        encoding="utf-8")
    _data, rows = _rows(client)
    assert built == [KEY]
    assert rows[KEY]["status"] == "not_reproduced"


# ------------------------------------------------------------------ edits
def test_an_edit_reports_the_plain_verdict_and_can_be_undone(client, project):
    cid = f"{KEY}|S1|Belief|a vs b"
    folder = project / "Results" / "repro_dossier"
    folder.mkdir()
    with open(folder / (KEY + " - results.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["contrast_id", "dv_name", "verdict"])
        w.writerow([cid, "Belief", "REPRODUCED"])
    body = {"key": KEY, "contrast_id": cid, "verdict_override": "NOT REPRODUCED"}
    out = client.post("/api/repro/dossier/edit", json=body).get_json()
    assert out["row"]["plain"] == "not_reproduced"
    assert _rows(client)[1][KEY]["n_not_reproduced"] == 1
    assert _detail(client)["can_edit"] is True
    old = {c["field"]: c["old"] for c in out["changes"]}["verdict_override"]
    out = client.post("/api/repro/dossier/edit",
                      json=dict(body, verdict_override=old)).get_json()
    assert out["row"]["plain"] == "reproduced"


# ------------------------------------------------------------------ runs (mocked)
@pytest.fixture
def commands(monkeypatch):
    """Replace the subprocess layer: record what would run, and the selection file."""
    seen = []

    def fake(cmd, *a):
        args = cmd[3:]
        picked = [open(x.split("=", 1)[1], encoding="utf-8").read().splitlines()
                  for x in args if x.startswith("--keys-file=")]
        seen.append({"script": os.path.basename(args[0]), "args": args[1:],
                     "keys": picked[0] if picked else None})
        return 0, False

    monkeypatch.setattr(R, "_run_step", fake)
    monkeypatch.setattr(R, "_interpreter", lambda: ("python", ""))
    return seen


def _finish(client):
    deadline = time.time() + 20
    while time.time() < deadline:
        s = client.get("/api/repro/run/status").get_json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("the run did not finish")


def _plan(client, kind, **extra):
    return client.post("/api/repro/run/plan", json=dict(extra, kind=kind))


def test_the_preview_counts_exactly_the_selection(client, commands):
    plan = _plan(client, "reproducers", keys=[KEY]).get_json()
    assert plan["studies"] == [KEY] and plan["n_studies"] == 1    # not "Pennycook"
    assert plan["seconds"] == 2.5 and plan["skipped"] == []
    plan = _plan(client, "reproducers", keys=[KEY, NODATA]).get_json()
    assert plan["studies"] == [KEY] and plan["skipped"] == [NODATA]
    every = _plan(client, "harmonizers").get_json()
    assert every["n_studies"] == 2 and every["seconds"] is None
    assert commands == []                                # a preview runs nothing


@pytest.mark.parametrize("kind, scripts", [
    ("reproducers", ["run_reproducers.py"]),
    ("harmonizers", ["run_harmonizers.py"]),
    ("dossier", ["build_repro_dossier.py", "validate_repro_dossier.py"]),
    ("study", ["run_reproducers.py", "build_repro_dossier.py", "validate_repro_dossier.py"]),
])
def test_a_selection_reaches_the_runners_as_exact_keys(client, commands, kind, scripts):
    assert client.post("/api/repro/run",
                       json={"kind": kind, "keys": [KEY]}).status_code == 200
    assert _finish(client)["ok"] is True
    assert [c["script"] for c in commands] == scripts
    for c in commands:
        if c["script"] != "validate_repro_dossier.py":
            assert c["keys"] == [KEY]
            assert not [a for a in c["args"] if a.startswith("--only")]


def test_a_study_named_by_only_is_exact_too(client, commands):
    assert client.post("/api/repro/run",
                       json={"kind": "study", "only": KEY}).status_code == 200
    _finish(client)
    assert commands[0]["keys"] == [KEY]


def test_an_old_runner_refuses_a_selection_instead_of_matching_substrings(client, project,
                                                                          commands):
    (project / "Scripts" / "analysis" / "run_reproducers.py").write_text(
        'ap.add_argument("--only")\n', encoding="utf-8")
    for path in ("/api/repro/run", "/api/repro/run/plan"):
        resp = client.post(path, json={"kind": "reproducers", "keys": [KEY]})
        assert resp.status_code == 400 and "too old" in resp.get_json()["error"]
    assert commands == []


@pytest.mark.parametrize("keys", [[], "Cook", ["Nobody (1999)"], ["..\\x"], ["a, b"]])
def test_a_bad_selection_starts_nothing(client, commands, keys):
    for path in ("/api/repro/run", "/api/repro/run/plan"):
        assert client.post(path, json={"kind": "reproducers", "keys": keys}).status_code == 400
    assert commands == []


def test_the_page_never_starts_a_run_without_the_confirmation():
    from pathlib import Path

    static = Path(R.__file__).resolve().parent / "static"
    js = (static / "repro.js").read_text(encoding="utf-8")
    assert "window.confirm" not in js
    assert js.count('"api/repro/run"') == 1              # only inside startRun
    start = js[js.index("async function startRun"):js.index("async function cancelRun")]
    assert start.index("confirmDialog") < start.index('"api/repro/run"')
    assert 'id="rp-only"' not in (static / "index.html").read_text(encoding="utf-8")
