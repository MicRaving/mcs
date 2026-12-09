"""Change effects are pooled on the raw-score scale."""
import json
import math

import numpy as np
import pandas as pd
import pytest

import analysis_multiverse_meta as AM
import contract as CT
import metaanalysis as MA
import specs_api
import suite_common as SC

R = CT.DEFAULT_PREPOST_R
ARMS = {"n1i": 50, "n2i": 50}
D = {"d_val": 0.5, **ARMS}
V = 100 / 2500 + 0.25 / 200


def test_the_default_is_one_constant():
    assert R == 0.6
    assert AM.R_PRIMARY == specs_api.PRIMARY_R == R
    assert AM.R_SENS == [0.3, 0.6, 0.7]


@pytest.mark.parametrize("kind, coded_r, factor", [
    ("change_score", None, 2 * (1 - 0.6)), ("change_score", 0.8, 2 * (1 - 0.8)),
    ("model_residual", None, 1 - 0.36), ("model_residual", 0.8, 1 - 0.64),
    ("change_score", 7, 2 * (1 - 0.6)),          # not a correlation: the default
    ("raw_pre", 0.8, 1), ("raw_post_pooled", None, 1), ("unknown", None, 1), ("", None, 1),
])
def test_the_stated_standardiser_decides_the_conversion(kind, coded_r, factor):
    dv = {**D, "effect_standardiser": kind, "prepost_r": coded_r}
    workbook = SC.meta_effect(dv)
    for y, v, how in (AM.reported_effect(dv), (workbook[0], workbook[1], workbook[3])):
        assert (y, v, how) == (pytest.approx(0.5 * math.sqrt(factor)),
                               pytest.approx(V * factor), "d")


def test_the_converted_variance_is_the_raw_score_one():
    y, v, _how = AM.reported_effect({**D, "effect_standardiser": "change_score"})
    assert v == pytest.approx(2 * (1 - R) * (1 / 50 + 1 / 50) + y * y / 200)


@pytest.mark.parametrize("stat", [{"t_val": 2.0}, {"yi": 0.5, "vi": 0.04,
                                                   "effect_size_type_reported": "d"}])
def test_every_coded_route_is_converted(stat):
    plain = AM.reported_effect({**stat, **ARMS}, change=True)
    marked = AM.reported_effect({**stat, **ARMS, "effect_standardiser": "change_score"},
                                change=True)
    assert marked[0] == pytest.approx(plain[0] * math.sqrt(2 * (1 - R)))


def test_descriptives_are_raw_scores_already():
    dv = {**ARMS, "m1i": 3.5, "sd1i": 1.0, "m2i": 3.0, "sd2i": 1.0,
          "effect_standardiser": "change_score"}
    assert AM.reported_effect(dv)[0] == pytest.approx(0.5 * (1 - 3 / 391))


def test_a_coded_correlation_sets_the_variance_of_a_derived_change():
    pre = {"m1i_pre": 3.0, "sd1i_pre": 1.0, "m2i_pre": 3.0, "sd2i_pre": 1.0,
           "m1i": 3.5, "sd1i": 1.0, "m2i": 3.0, "sd2i": 1.0, **ARMS}
    assert AM.did_effect(pre, 0.3)[1] == pytest.approx(2 * 0.7 * (2 / 50))
    for assumed in (0.3, 0.7):
        assert AM.did_effect({**pre, "prepost_r": 0.8}, assumed)[1] == pytest.approx(
            2 * 0.2 * (2 / 50))
    assert MA.did_effect(pre)[1] == pytest.approx(2 * (1 - R) * (2 / 50))


# ---------------------------------------------------------------- the pools
@pytest.fixture
def corpus(tmp_path, monkeypatch):
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    monkeypatch.setattr(AM, "EXTRACT", str(extraction))
    monkeypatch.setattr(AM.AL, "RESULTS", str(tmp_path / "Results"))
    monkeypatch.setattr(AM.AL, "LOG_PATH", str(tmp_path / "Results" / "analysis_log.jsonl"))
    monkeypatch.setattr(AM.SE, "is_fulltext_excluded", lambda key: False)

    def write(rows_by_study):
        for key, rows in rows_by_study.items():
            (extraction / f"{key}.json").write_text(
                json.dumps([{"Study_ID": key, "n_arms": 2, "DV_Metrics": rows}]), encoding="utf-8")
        return AM.load_contrasts(verbose=False, force=True)[0]

    return write


def change(**fields):
    base = {"dv_name": "accuracy", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "pre", "timepoint_2": "post", "posttest_type": 1,
            "group1_label": "treatment", "group2_label": "control", "d_val": 0.5, **ARMS}
    return {**base, **fields}


STUDIES = {"A (2020)": [change(effect_standardiser="change_score")],
           "B (2020)": [change(effect_standardiser="model_residual", prepost_r=0.8)],
           "C (2020)": [change(effect_standardiser="unknown")],
           "D (2020)": [change()]}


def test_converted_rows_are_logged_and_the_others_counted(corpus):
    coded = corpus(STUDIES)
    pool = AM.build_spec(coded, "did_all").set_index("study_key")["spec_yi"].to_dict()
    assert pool == pytest.approx({"A (2020)": 0.5 * math.sqrt(0.8), "B (2020)": 0.5 * 0.6,
                                  "C (2020)": 0.5, "D (2020)": 0.5})
    AM.log_refusals(AM.refusals(coded), "test")
    log = {x["kind"]: x for x in map(json.loads, open(AM.AL.LOG_PATH, encoding="utf-8"))}
    converted = {r["study_key"]: (r["r"], r["r_source"]) for r in
                 log["standardiser_converted"]["records"]}
    assert converted == {"A (2020)": (0.6, "project default"), "B (2020)": (0.8, "coded")}
    assert log["standardiser_converted"]["records"][0]["coded_value"] == pytest.approx(0.5)
    assert log["standardiser_unknown"]["count"] == 1
    assert log["standardiser_not_stated"]["count"] == 1


def test_the_sensitivity_pools_move_only_what_depends_on_r(corpus):
    coded = corpus(STUDIES)
    rows = {r["r_used"]: r for r in AM.r_sensitivity_results(coded) if r["spec"] == "did_all"}
    assert sorted(rows) == [0.3, 0.6, 0.7]
    assert all(r["k"] == 4 for r in rows.values())
    assert rows[0.3]["est"] > rows[0.6]["est"] > rows[0.7]["est"]
    d = AM.build_spec(coded, "did_all")
    assert rows[0.6]["est"] == pytest.approx(SC.dl_random(d.spec_yi, d.spec_vi)["est"])
    assert coded["prepost_yi_30"].notna().all()


def test_the_apa_text_names_the_default_and_the_conversion():
    import routes_apa

    text = routes_apa._timing_text("did_all")
    assert "r = .6" in text and "r = .5" not in text and "raw-score scale" in text


def test_a_table_built_with_the_old_default_still_selects_its_rows():
    old = pd.DataFrame({"r_used": [0.5, None, 0.5]})
    assert specs_api.primary_r_mask(old["r_used"]).all()
    new = pd.DataFrame({"r_used": [0.3, 0.6, 0.7, None]})
    assert list(specs_api.primary_r_mask(new["r_used"])) == [False, True, False, True]


# ---------------------------------------------------------------------------
# with the arms' pretest SDs the raw scale is the pretest SD
# ---------------------------------------------------------------------------
ARM_LABELS = {"group1_label": "Game", "group2_label": "Tetris", **ARMS}
CHANGE = {**ARM_LABELS, "d_val": -0.6, "effect_standardiser": "change_score", "prepost_r": 0.82,
          "timepoint_1": "post", "timepoint_2": "pre"}
PRE_SD = {"sd1i_pre": 0.84, "sd2i_pre": 0.84}


def cell(group, timepoint, mean=None, sd=None):
    return {"group": group, "timepoint": timepoint, "mean": mean, "sd": sd, "n": 50}


def converted(dv):
    return SC._sc.raw_scale_conversion(dv, dv["d_val"])


def test_without_a_pretest_sd_equal_sds_are_assumed():
    k, basis = converted(CHANGE)
    assert (k, basis) == (pytest.approx(math.sqrt(2 * 0.18)), "equal SDs assumed")


def test_the_change_sd_of_the_cells_is_exact():
    dv = {**CHANGE, **PRE_SD, "cell_descriptives": [cell("Game", "post-pre", -0.45, 0.6),
                                                    cell("Tetris", "post-pre", -0.09, 0.6)]}
    assert converted(dv) == (pytest.approx(0.6 / 0.84), "pretest SD, change SD")


def test_the_mean_change_over_the_pretest_sd():
    dv = {**CHANGE, **PRE_SD, "cell_descriptives": [cell("Tetris", "post-pre", -0.09),
                                                    cell("Game", "post-pre", -0.45)]}
    k, basis = converted(dv)
    assert basis == "pretest SD, mean change"
    assert dv["d_val"] * k == pytest.approx(-0.36 / 0.84)
    y, v, _how = AM.reported_effect(dv, change=True)
    assert y == pytest.approx(-0.36 / 0.84)
    assert v == pytest.approx((100 / 2500 + 0.36 / 200) * k * k)


@pytest.mark.parametrize("means", [(-0.09, -0.45), (-3.0, -0.09)])   # wrong sign; far off
def test_means_that_do_not_fit_the_coded_effect_are_not_used(means):
    dv = {**CHANGE, **PRE_SD, "cell_descriptives": [cell("Game", "change", means[0]),
                                                    cell("Tetris", "change", means[1])]}
    assert converted(dv)[1] == "equal SDs assumed"


def test_pretest_and_posttest_sds_give_the_change_sd():
    dv = {**CHANGE, **PRE_SD, "sd1i_post": 1.04, "sd2i_post": 1.04}
    sd_change = math.sqrt(0.84 ** 2 + 1.04 ** 2 - 2 * 0.82 * 0.84 * 1.04)
    assert converted(dv) == (pytest.approx(sd_change / 0.84), "pretest SD, posttest SD")
    residual = {**dv, "effect_standardiser": "model_residual"}
    assert converted(residual) == (pytest.approx(1.04 * math.sqrt(1 - 0.82 ** 2) / 0.84),
                                   "pretest SD, posttest SD")


def test_a_plain_sd_is_not_taken_for_a_posttest_sd():
    assert converted({**CHANGE, **PRE_SD, "sd1i": 0.6, "sd2i": 0.6})[1] == "equal SDs assumed"


def test_mean_changes_are_never_read_as_posttest_means():
    """Coding the pretest SDs on such a row must not derive a difference from them."""
    dv = {**ARM_LABELS, **PRE_SD, "m1i": -0.45, "m2i": -0.09, "sd1i": 0.6, "sd2i": 0.6,
          "m1i_pre": 3.14, "m2i_pre": 3.32, "n1i_pre": 50, "n2i_pre": 50,
          "cell_descriptives": [cell("Game", "post-pre", -0.45), cell("Tetris", "post-pre", -0.09)]}
    assert np.isnan(AM.did_effect(dv, R)[0])
    assert SC._meta_did(dv) is None


def test_the_log_names_the_branch(tmp_path, monkeypatch):
    rows = {"A (2020)": {**CHANGE},
            "B (2020)": {**CHANGE, **PRE_SD, "sd1i_post": 1.0, "sd2i_post": 1.0}}
    for key, row in rows.items():
        dv = {"dv_name": "Belief", "dv_domain": "credibility", "dv_polarity": 1,
              "eligible_primary": 1, "contrast_type": 1, "effect_size_type_reported": "d", **row}
        (tmp_path / f"{key}.json").write_text(
            json.dumps([{"Study_ID": key, "DV_Metrics": [dv]}]), encoding="utf-8")
    monkeypatch.setattr(AM, "EXTRACT", str(tmp_path))
    monkeypatch.setattr(AM.SE, "_EXTRACTION_DIR", str(tmp_path))
    AM.load_contrasts(verbose=False, force=True)
    assert {r["study_key"]: r["basis"] for r in AM.CONVERTED} == {
        "A (2020)": "equal SDs assumed", "B (2020)": "pretest SD, posttest SD"}
