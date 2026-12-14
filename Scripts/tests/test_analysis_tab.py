"""The Analysis tab's backend: headline estimates, freshness, rounding, runs.

Everything runs against a tiny throw-away project; no pipeline script is started.
"""

from __future__ import annotations

import csv
import os

import pytest
from flask import Flask

import analysis_lib as AL
import routes_analysis
from studio_state import S, configure, refresh_keys

PUBLISHED = {"k": 3000, "n_studies": 391, "three_est": 0.2212, "three_lo": 0.21,
             "three_hi": 0.232, "dl_est": 0.2078, "dl_lo": 0.2004, "dl_hi": 0.2153,
             "dl_i2": 94.85, "rve_est": 0.0681, "rve_lo": 0.0046, "rve_hi": 0.1315}


def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    temp = root / "temp"
    specs = []
    for spec in ("post_all", "persistence_all", "did_all"):
        for i, effect in enumerate((0.1, 0.2, 0.3, 0.4, 0.5, 0.6)):
            specs.append({"layer": "meta", "spec": spec, "exclusions": "on",
                          "study_key": f"Study {i // 2}", "experiment_id": f"E{i}",
                          "contrast_id": f"c{i}", "cluster_id": f"Study {i // 2}|E{i}",
                          "dv_domain": "credibility", "dv_name": f"d{i}",
                          "effect": effect, "var": 0.01, "r_used": 0.5})
    _write(temp / "meta_specs.csv", specs)
    _write(temp / "pb_pooled.csv",
           [{"layer": "meta", "spec": "post_all", "exclusions": "on", **PUBLISHED}])
    (temp / "meta_specs.csv.fullywithin").write_text("0", encoding="utf-8")
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    AL._invalidate_analysis_caches()
    AL._HEADLINE_CACHE.clear()
    yield root
    AL._invalidate_analysis_caches()
    if previous:
        configure(previous)
        refresh_keys()


@pytest.fixture
def client(project):
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    return app.test_client()


def _headline(client, spec, **extra):
    q = {"name": "headline", "layer": "meta", "spec": spec, "exclusions": "on", **extra}
    res = client.get("/api/analysis/table", query_string=q)
    assert res.status_code == 200
    return {r["spec"]: r for r in res.get_json()["rows"]}


def test_headline_reads_the_published_table_with_all_three_estimators(client):
    row = _headline(client, "post_all")["post_all"]
    assert row["source"] == "published"
    assert (row["k"], row["n_studies"]) == (3000, 391)
    assert row["three_est"] == pytest.approx(0.2212)
    assert row["dl_est"] == pytest.approx(0.2078)
    assert row["rve_est"] == pytest.approx(0.0681)


def test_headline_pools_what_the_table_does_not_carry(client):
    rows = _headline(client, "post_all,persistence_all,did_all")
    assert rows["persistence_all"]["source"] == "live"
    assert (rows["persistence_all"]["k"], rows["persistence_all"]["n_studies"]) == (6, 3)
    for field in ("three_est", "dl_est", "rve_est", "three_lo", "rve_hi"):
        assert rows["did_all"][field] is not None


def test_headline_under_a_filter_never_reuses_the_published_numbers(client, monkeypatch):
    monkeypatch.setattr(AL, "_apply_study_filter",
                        lambda rows, name, value: [r for r in rows if r["study_key"] == "Study 0"]
                        if name else rows)
    row = _headline(client, "post_all", filter_name="Age_Group", filter_value="x")["post_all"]
    assert row["source"] == "live"
    assert (row["k"], row["n_studies"]) == (2, 1)


def test_headline_of_an_unknown_specification_is_empty(client):
    row = _headline(client, "nothing_all")["nothing_all"]
    assert row["k"] == 0 and row["three_est"] is None


def test_overview_reports_how_the_tables_were_built(client, project):
    body = client.get("/api/analysis/overview").get_json()
    assert body["built_fully_within"] is False
    assert body["data_newer"] is False
    assert body["built_at"]
    extraction = project / "Extraction" / "Study 0.json"
    extraction.write_text("[]", encoding="utf-8")
    later = os.path.getmtime(project / "temp" / "pb_pooled.csv") + 60
    os.utime(extraction, (later, later))
    AL._invalidate_analysis_caches()
    assert client.get("/api/analysis/overview").get_json()["data_newer"] is True


def test_reading_the_tab_starts_no_run(client, monkeypatch):
    started = []
    monkeypatch.setattr(routes_analysis, "start_background_run",
                        lambda *a, **k: started.append(a))
    client.get("/api/analysis/overview")
    _headline(client, "post_all")
    client.get("/api/analysis/table?name=pooled&layer=meta&spec=post_all&exclusions=on")
    assert started == []


def test_a_disabled_run_is_not_reported_as_running(client, monkeypatch):
    monkeypatch.setattr(routes_analysis, "start_background_run", lambda *a, **k: "disabled")
    body = client.post("/api/analysis/run", json={"kind": "full"}).get_json()
    assert body["ok"] is False and not body.get("running")


def test_robustness_numbers_are_rounded(client, project):
    _write(project / "temp" / "pb_publication_bias.csv", [{
        "layer": "meta", "spec": "post_all", "exclusions": "on", "k": 3000,
        "egger_intercept": 0.019885824705738183, "egger_t": 5.816725872333906,
        "egger_p": 6.634226056160373e-09, "pet": 0.0198858, "pet_p": 0.0123456,
        "peese": 0.04707, "peese_p": 2e-49, "tf_k0": 65, "tf_adj_est": 0.22925,
        "tf_adj_lo": 0.2215259, "tf_adj_hi": 0.2369825, "pet_peese_prefer": "PEESE",
        "pc_n_sig": 1620, "pcurve_status": "ok"}])
    rows = client.get("/api/analysis/table?name=robustness&layer=meta&spec=post_all"
                      "&exclusions=on").get_json()["rows"]
    egger = rows[0]
    assert egger["Statistic"] == "t = 5.82"
    assert egger["p"] == "< .001"
    assert egger["Estimate"] == "0.020"
    assert rows[1]["p"] == ".012"
    assert rows[3]["95% CI"] == "[0.22, 0.24]"


def test_p_and_number_formatting():
    assert AL._fmt_p(0.0004) == "< .001"
    assert AL._fmt_p(0.04999) == ".050"
    assert AL._fmt_p("ok") == "ok"
    assert AL._fmt_num(-0.0001) == "0.000"
    assert AL._fmt_num("") == "–"


def test_subgroup_rows_carry_multilevel_and_rve(client, monkeypatch):
    monkeypatch.setattr(routes_analysis, "_moderator_catalog",
                        lambda: {"kinds": {"dv_domain": "categorical"},
                                 "moderators": [{"name": "dv_domain", "label": "Domain"}]})
    rows = client.get("/api/analysis/subgroup?by=dv_domain&layer=meta&spec=post_all"
                      "&exclusions=on").get_json()["rows"]
    assert len(rows) == 1
    for field in ("est", "three_est", "three_lo", "rve_est", "rve_hi"):
        assert rows[0][field] is not None


def test_a_zero_bayes_factor_is_not_shown_as_missing():
    shown = AL.bf_presentation(0.0)
    assert shown["display"] == "< 1/1,000,000" and shown["capped"] is True


def test_the_tab_never_upper_cases_text():
    """CSS upper-casing turns τ into Τ and μ into Μ in headers and labels."""
    css = os.path.join(os.path.dirname(AL.__file__), "static", "analysis.css")
    with open(css, encoding="utf-8") as fh:
        assert "uppercase" not in fh.read()


# ---------------------------------------------------------------- transfer outcomes
def test_the_transfer_table_is_served_as_the_last_run_wrote_it(client, project):
    assert client.get("/api/analysis/transfer").get_json() == {"built": False, "rows": []}
    _write(project / "temp" / "pb_transfer.csv", [{
        "question": "posttest", "group": "attitude_policy", "dl_k": 4, "n_studies": 2,
        "three_est": 0.1, "dl_est": 0.12, "rve_est": ""}])
    body = client.get("/api/analysis/transfer").get_json()
    assert body["built"] is True
    assert (body["rows"][0]["group"], body["rows"][0]["dl_k"]) == ("attitude_policy", 4)
    assert body["rows"][0]["rve_est"] is None


def test_the_transfer_table_does_not_change_the_headline(client, project):
    before = _headline(client, "post_all")
    _write(project / "temp" / "pb_transfer.csv", [{"question": "posttest", "group": "x"}])
    assert _headline(client, "post_all") == before


@pytest.mark.parametrize("sent", [True, False])
def test_the_run_gets_the_transfer_switch(client, monkeypatch, sent):
    got = []
    monkeypatch.setattr(routes_analysis, "start_background_run",
                        lambda *a, **k: got.append(a) or "started")
    client.post("/api/analysis/run", json={"kind": "full", "transfer": sent})
    assert got[0][3] is sent


@pytest.mark.parametrize("had, wants, rerun", [(False, True, ["publication_bias.py"]),
                                              (True, False, ["publication_bias.py"]),
                                              (True, True, [])])
def test_changing_only_the_switch_reruns_only_the_script_that_writes_the_pool(
        project, monkeypatch, had, wants, rerun):
    scripts = project / "Scripts"
    scripts.mkdir()
    for name in AL.ANALYSIS_RUN_KINDS["full"]:
        (scripts / name).write_text("", encoding="utf-8")
    cache = {"fingerprint": "f", "fully_within": False, "transfer": had,
             "scripts": {name: True for name in AL.ANALYSIS_RUN_KINDS["full"]}}
    started = []

    class Child:
        stdout = []

        def __init__(self, cmd, **kwargs):
            started.append((os.path.basename(cmd[-1]), kwargs["env"].get("INCLUDE_TRANSFER")))

        def wait(self):
            return 0

    monkeypatch.setattr(AL, "_analysis_fingerprint", lambda: "f")
    monkeypatch.setattr(AL, "_load_analysis_cache", lambda: cache)
    monkeypatch.setattr(AL, "_save_analysis_cache", lambda value: None)
    monkeypatch.setattr(AL, "_python_interpreter", lambda: "python")
    monkeypatch.setattr(AL.subprocess, "Popen", Child)
    AL._analysis_worker("full", include_transfer=wants)
    assert started == [(name, "1" if wants else None) for name in rerun]


@pytest.mark.parametrize("had, wants", [(False, True), (True, False), (True, True), (False, False)])
def test_the_prefer_parts_switch_reaches_the_run_and_a_change_reruns_every_script(
        project, monkeypatch, had, wants):
    scripts = project / "Scripts"
    scripts.mkdir(exist_ok=True)
    names = AL.ANALYSIS_RUN_KINDS["full"]
    for name in names:
        (scripts / name).write_text("", encoding="utf-8")
    cache = {"fingerprint": "f", "fully_within": False, "prefer_parts": had,
             "scripts": {name: True for name in names}}
    started = []

    class Child:
        stdout = []

        def __init__(self, cmd, **kwargs):
            started.append((os.path.basename(cmd[-1]), kwargs["env"].get("PREFER_PARTS")))

        def wait(self):
            return 0

    monkeypatch.setattr(AL, "_analysis_fingerprint", lambda: "f")
    monkeypatch.setattr(AL, "_load_analysis_cache", lambda: cache)
    monkeypatch.setattr(AL, "_save_analysis_cache", lambda value: None)
    monkeypatch.setattr(AL, "_python_interpreter", lambda: "python")
    monkeypatch.setattr(AL.subprocess, "Popen", Child)
    monkeypatch.delenv("PREFER_PARTS", raising=False)
    AL._analysis_worker("full", prefer_parts=wants)
    if had == wants:
        assert started == []
    else:
        assert started == [(name, "1" if wants else None) for name in names]


def test_the_run_route_passes_the_prefer_parts_flag(client, monkeypatch):
    got = []
    monkeypatch.setattr(routes_analysis, "start_background_run",
                        lambda *args, **kw: got.append(args) or "started")
    client.post("/api/analysis/run", json={"kind": "full", "prefer_parts": True})
    assert got[0][4] is True


# ---------------------------------------------------------------- data_available is derived, never coded
def test_a_coded_data_available_never_overrides_the_derived_flag():
    """The inbox lane's coders wrote data_available at intake (0 for Erceg / Pretus 2023, whose dataset
    arrived later); the Analysis tab read that value instead of the dataset presence the suite uses, so
    the two products put 4 contrasts on different sides of the moderator (parity gate)."""
    merged, _ = AL._raw_moderator_fields([{"data_available": 0, "Setting": 4, "DV_Metrics": []},
                                          {"data_available": 1, "Setting": 4}])
    assert "data_available" not in merged and merged["Setting"] == 4
    mods = AL._finalize_moderators({"data_available": 1}, merged, None)
    assert mods["data_available"] == 1
    assert "2026-12-15" in AL._MOD_DERIVATION_VERSION        # a cache written with the coded value is not reused
