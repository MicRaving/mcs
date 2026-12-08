"""A blank value means "not given", and every refused row is counted with a reason."""
import json

import numpy as np
import pytest

import stat_core as SC


@pytest.fixture
def AM(tmp_path, monkeypatch):
    """The pooled-analysis builder pointed at a synthetic Extraction folder."""
    import analysis_multiverse_meta as am
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    monkeypatch.setattr(am, "EXTRACT", str(extraction))
    monkeypatch.setattr(am.AL, "RESULTS", str(tmp_path / "Results"))
    monkeypatch.setattr(am.AL, "LOG_PATH", str(tmp_path / "Results" / "analysis_log.jsonl"))
    monkeypatch.setattr(am.SE, "is_fulltext_excluded", lambda key: key == "Out (2020)")
    am.extraction = extraction
    return am


def write(AM, key, rows, **record):
    record = {"Study_ID": key.split()[0] + "_Exp1", "DV_Metrics": rows, **record}
    (AM.extraction / f"{key}.json").write_text(json.dumps([record]), encoding="utf-8")


def row(**fields):
    base = {"dv_name": "accuracy", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "posttest", "group1_label": "treatment",
            "group2_label": "control"}
    return {**base, **fields}


DESC = {"m1i": 4.0, "m2i": 3.0, "sd1i": 2.0, "sd2i": 2.0, "n1i": 50, "n2i": 50}
G = SC.hedges_g(4.0, 2.0, 50, 3.0, 2.0, 50)


@pytest.mark.parametrize("empty", ["", "  ", None, "absent"])
@pytest.mark.parametrize("twin", ["m1i", "m2i", "sd1i", "sd2i", "n1i", "n2i"])
def test_a_blank_posttest_twin_falls_back_to_the_plain_field(AM, twin, empty):
    dv = row(**DESC)
    if empty != "absent":
        dv[twin + "_post"] = empty
    assert AM.reported_effect(dv)[:2] == (pytest.approx(G[0]), pytest.approx(G[1]))
    assert SC.meta_effect(dv)[:2] == (pytest.approx(G[0]), pytest.approx(G[1]))


@pytest.mark.parametrize("empty", ["", None])
@pytest.mark.parametrize("twin", ["m1i", "m2i", "sd1i", "sd2i", "n1i", "n2i"])
def test_a_blank_plain_field_falls_back_to_the_posttest_twin(AM, twin, empty):
    dv = row(**DESC)
    dv[twin + "_post"], dv[twin] = dv[twin], empty
    assert AM.reported_effect(dv)[:2] == (pytest.approx(G[0]), pytest.approx(G[1]))
    assert SC.meta_effect(dv)[:2] == (pytest.approx(G[0]), pytest.approx(G[1]))


@pytest.mark.parametrize("stat", [{"d_val": 0.5}, {"g_val": 0.5}, {"t_val": 2.5}])
def test_arm_sizes_come_from_the_posttest_twin(AM, stat):
    plain = row(n1i=50, n2i=50, **stat)
    twin = row(n1i="", n2i=None, n1i_post=50, n2i_post=50, **stat)
    assert AM.reported_effect(twin)[:2] == pytest.approx(AM.reported_effect(plain)[:2])
    assert np.isfinite(AM.reported_effect(twin)[0])


def test_blank_post_fields_do_not_lose_the_pre_post_effect(AM):
    pre = dict(m1i_pre=3.0, m2i_pre=3.0, sd1i_pre=2.0, sd2i_pre=2.0)
    absent = row(**DESC, **pre)
    blank = row(**DESC, **pre, m1i_post="", m2i_post=None, sd1i_post="", sd2i_post="",
                n1i_post="", n2i_post="", n1i_pre="", n2i_pre=None)
    want = AM.did_effect(absent, 0.5)[:2]
    assert AM.did_effect(blank, 0.5)[:2] == pytest.approx(want)
    assert want[0] == pytest.approx(0.5)
    assert SC.meta_did(blank)["effect"] == pytest.approx(0.5)
    assert SC.meta_did(blank)["var"] == pytest.approx(want[1])


def test_every_eligible_row_is_pooled_or_counted_with_a_reason(AM):
    write(AM, "In (2020)", [
        row(**DESC, m1i_post="", sd1i_post="", m2i_post=None, sd2i_post=""),  # pooled
        row(),                                                  # nothing coded
        row(m1i=4.0, m2i=3.0, n1i=50, n2i=50),                  # no SDs
        row(yi=0.4, vi=0.02, effect_size_type_reported="odds_ratio"),
        row(d_val=0.3, n_total=100),
        row(**DESC, timepoint_1="change"),                      # no question
        row(yi=0.4, vi=0.02, missing_metrics_reason="see text"),
        row(d_val=0.3, n1i=40, n2i=40, contrast_type=11),
        row(**DESC, eligible_primary=0),                        # not eligible: no entry
        row(**DESC, timepoint_1="follow-up"),                   # pooled at follow-up
    ])
    write(AM, "Out (2020)", [row(**DESC), row(**DESC, eligible_primary=0)])
    coded, _skipped, _did, _missing = AM.load_contrasts(verbose=False, force=True)
    refused = AM.refusals(coded)
    by_row = {(r["study_key"], r["contrast"], r["question"]): r for r in refused}

    pooled = {(q, c) for q, spec in AM.QUESTION_SPECS
              for c in AM.build_spec(coded, spec)["contrast"]}
    assert pooled == {("posttest", 1), ("persistence", 10)}
    expected = {
        (2, "posttest"): ("no effect statistic", "no effect statistic"),
        (3, "posttest"): ("incomplete descriptives", "missing sd1i, sd2i"),
        (4, "posttest"): ("non-standardised effect type", "odds_ratio"),
        (5, "posttest"): ("statistic without arm sizes", "d_val without arm sizes"),
        (6, "none"): ("timepoint maps to no question", "change"),
        (7, "all"): ("yi/vi coded but missing_metrics_reason set", "see text"),
        (8, "all"): ("multi-df omnibus", ""),
    }
    for (contrast, question), (reason, detail) in expected.items():
        got = by_row[("In (2020)", contrast, question)]
        assert got["reason"].startswith(reason), got
        assert detail in got["detail"], got
    assert by_row[("Out (2020)", 1, "all")]["reason"] == "study excluded at full text"
    assert len(refused) == len(expected) + 1

    counts = AM.log_refusals(refused, "test")
    assert sum(counts.values()) == len(refused)
    logged = [json.loads(line) for line in
              open(AM.AL.LOG_PATH, encoding="utf-8").read().splitlines()]
    logged = [x for x in logged if x["kind"] == "rows_refused"]
    assert sum(x["count"] for x in logged) == len(refused)
    assert all(x["reason"] and len(x["records"]) == x["count"] for x in logged)


def test_pre_post_refusals_name_the_missing_fields(AM):
    write(AM, "Pre (2021)", [
        row(**DESC, m1i_pre=3.0, m2i_pre=3.0),                  # pre SDs missing
        row(**DESC, m1i_pre=3.0, m2i_pre=3.0, sd1i_pre=0.02, sd2i_pre=0.02),
    ])
    coded, *_ = AM.load_contrasts(verbose=False, force=True)
    refused = {(r["contrast"], r["question"]): r for r in AM.refusals(coded)}
    assert "missing sd1i_pre, sd2i_pre" in refused[(1, "pre->post")]["detail"]
    assert refused[(2, "pre->post")]["reason"].startswith("pre->post guard")


def test_the_canonical_workbook_lists_and_logs_the_refused_rows(AM, tmp_path, monkeypatch):
    import openpyxl

    import metaanalysis as MA
    pre = dict(m1i_pre=3.0, m2i_pre=3.0, sd1i_pre=2.0, sd2i_pre=2.0)
    write(AM, "In (2020)", [row(**DESC), row(), row(**DESC, **pre)])
    write(AM, "Two (2021)", [row(**DESC), row(**DESC, timepoint_1="follow-up"),
                             row(**DESC, **pre)])
    out = tmp_path / "metaanalysis.xlsx"
    monkeypatch.setattr(MA, "EXTRACT", str(AM.extraction))
    monkeypatch.setattr(MA, "OUT", str(out))
    monkeypatch.setattr(MA.SC, "write_nonredundancy_log", lambda *a, **k: None)
    monkeypatch.setattr(AM, "SKIP_SECONDS", 0)
    monkeypatch.setattr(AM.fresh, "__defaults__", (0,))
    monkeypatch.setattr("sys.argv", ["metaanalysis"])
    MA.main()
    sheet = openpyxl.load_workbook(out, read_only=True)["Refused_Rows"]
    header, *rows = sheet.iter_rows(values_only=True)
    table = [dict(zip(header, r)) for r in rows]
    assert [(r["study_key"], r["question"], r["reason"]) for r in table] == [
        ("In (2020)", "posttest", "no effect statistic or descriptives coded")]
    logged = [json.loads(line) for line in
              open(AM.AL.LOG_PATH, encoding="utf-8").read().splitlines()]
    assert sum(x["count"] for x in logged if x["kind"] == "rows_refused") == len(table)
