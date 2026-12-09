"""Veracity basis, one-sided stand-ins and the second immediate measurement."""
import csv
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

import analysis_multiverse_meta as AM
import contract as CT
import scheme_legacy
import scheme_lib
import suite_common as SC

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "Scripts"))
import propose_veracity_basis as PV  # noqa: E402


# ---------------------------------------------------------------- the contract
@pytest.mark.parametrize("basis, family, side, veracity", [
    ("combined", "difference", "", ""),
    ("true_only", "separate_component", "true", "true"),
    ("false_only", "separate_component", "false", "false"),
    ("not_veracity", "other", "", ""),
])
def test_a_coded_basis_decides_the_family_whatever_the_score_types_say(basis, family, side, veracity):
    dv = {"dv_name": "Belief in fake news", "veracity_basis": basis,
          "score_types": ["separate_true", "composite", "discernment_difference"]}
    assert SC.dv_family(dv) == family
    assert SC.dv_component_side(dv) == side
    assert SC.dv_veracity(dv) == veracity


@pytest.mark.parametrize("dv, family, side", [
    ({"score_types": ["discernment_difference"]}, "difference", ""),
    ({"score_types": ["composite"]}, "difference", ""),
    ({"score_types": ["separate_true"]}, "separate_component", "true"),
    ({"score_types": ["separate_manipulative"]}, "separate_component", "false"),
    ({"score_types": ["count"]}, "other", ""),
    ({"score_types": ["separate_false"], "veracity_basis": ""}, "separate_component", "false"),
    ({"score_types": ["separate_false"], "veracity_basis": "unclear"}, "separate_component", "false"),
])
def test_without_a_basis_the_score_types_decide_as_before(dv, family, side):
    assert SC.dv_family({"dv_name": "x", **dv}) == family
    assert SC.dv_component_side({"dv_name": "x", **dv}) == side


# ---------------------------------------------------------------- stand-ins
def frame(*rows):
    out = []
    for i, (name, family, side, y) in enumerate(rows):
        out.append({"study_key": "S (2020)", "experiment_id": "E1", "dv_domain": "credibility",
                    "contrast_id": f"S|E1|{i}", "dv_name": name, "dv_family": family,
                    "component_side": side, "effect": y, "var": 0.02, "group1_label": "A",
                    "group2_label": "B", "timepoint_1": "post", "Intervention_ID": ""})
    return pd.DataFrame(out)


F, T, D, O = "separate_component", "separate_component", "difference", "other"


def build(df, **kw):
    return SC.build_primary_composite(df, **kw)


def test_a_one_sided_set_stands_in_and_is_marked():
    prim, sec, log, stats = build(frame(("Belief in false claims", F, "false", 0.3)))
    assert list(prim["one_sided"]) == [True] and len(sec) == 1
    assert (stats["stand_in_rows"], stats["stand_in_cells"]) == (1, 1)
    assert [(x["rule"], x["strand"]) for x in log] == [("one_sided_stand_in", "primary_stand_in")]


def test_several_sets_of_one_side_all_stand_in():
    prim, _sec, _log, stats = build(frame(("Belief in false claims A", F, "false", 0.3),
                                          ("Belief in false claims B", F, "false", 0.2)))
    assert prim["one_sided"].all() and len(prim) == 2 and stats["stand_in_cells"] == 1


def test_a_combined_index_wins_over_the_one_sided_set():
    prim, sec, _log, stats = build(frame(("Discernment", D, "", 0.4), ("False claims", F, "false", 0.3)))
    assert list(prim["dv_name"]) == ["Discernment"] and not prim["one_sided"].any()
    assert len(sec) == 1 and stats["stand_in_rows"] == 0


def test_a_true_false_pair_wins_over_a_third_set():
    prim, sec, _log, stats = build(frame(("True claims", T, "true", 0.2), ("False claims", F, "false", 0.3),
                                         ("More false claims", F, "false", 0.1)))
    assert len(prim) == 1 and str(prim["spec_src"].iloc[0] if "spec_src" in prim else "") == ""
    assert not prim["one_sided"].any() and stats["stand_in_rows"] == 0 and len(sec) == 3


def test_a_stand_in_beside_an_ordinary_outcome_of_the_comparison_is_kept_apart():
    prim, _sec, _log, _stats = build(frame(("Belief scale", O, "", 0.5), ("False claims", F, "false", 0.3)))
    assert sorted(prim["one_sided"]) == [False, True]


def test_without_stand_ins_the_one_sided_set_stays_secondary():
    prim, sec, log, stats = build(frame(("False claims", F, "false", 0.3)), stand_in=False)
    assert len(prim) == 0 and len(sec) == 1 and stats["stand_in_rows"] == 0
    assert [x["rule"] for x in log] == ["components_moved_to_secondary"]


def test_comparisons_are_not_mixed():
    df = frame(("False claims", F, "false", 0.3), ("True claims", T, "true", 0.2))
    df["group2_label"] = ["B", "C"]               # two different comparisons
    prim, _sec, _log, stats = build(df)
    assert prim["one_sided"].all() and stats["stand_in_cells"] == 2


# ---------------------------------------------------------------- the pooled products
ARMS = {"n1i": 100, "n2i": 100, "dv_domain": "credibility", "eligible_primary": 1,
        "contrast_type": 1, "timepoint_1": "post", "posttest_type": 1,
        "group1_label": "Inoculation", "group2_label": "Control",
        "effect_size_type_reported": "d"}


def project(tmp_path, monkeypatch, studies):
    for key, record in studies.items():
        rec = {"Study_ID": key, "Title": key, "N_Analyzed": 200, "n_arms": 2, "DV_Metrics": [
            {**ARMS, **dv} for dv in record]}
        (tmp_path / f"{key}.json").write_text(json.dumps([rec]), encoding="utf-8")
    monkeypatch.setattr(AM, "EXTRACT", str(tmp_path))
    monkeypatch.setattr(AM.SE, "_EXTRACTION_DIR", str(tmp_path))
    AM.SE._FIELD_MEMO.clear()
    monkeypatch.setattr(AM.AL, "log", lambda *a, **k: None)
    return AM.load_contrasts(verbose=False, force=True)[0]


STUDIES = {
    "A (2020)": [{"dv_name": "Belief in false claims", "dv_polarity": 0, "yi": -0.5, "vi": 0.02,
                  "score_types": ["separate_false"]}],
    "B (2020)": [{"dv_name": "Discernment", "dv_polarity": 1, "yi": 0.2, "vi": 0.02,
                  "score_types": ["discernment_difference"]},
                 {"dv_name": "Belief in false claims", "dv_polarity": 0, "yi": -0.4, "vi": 0.02,
                  "score_types": ["separate_false"]}],
    "C (2020)": [{"dv_name": "Belief in claims", "dv_polarity": 0, "yi": -0.1, "vi": 0.02,
                  "score_types": ["composite"], "veracity_basis": "false_only"}],
}


def test_the_primary_pool_with_and_without_stand_ins(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    d = AM.build_spec(coded, "post_all")
    d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
    with_ = AM.primary_composite_frames(d)[0]
    without = AM.primary_composite_frames(d, stand_in=False)[0]
    assert sorted(with_["study_key"]) == ["A (2020)", "B (2020)", "C (2020)"]
    assert sorted(without["study_key"]) == ["B (2020)"]
    assert set(with_.loc[with_["one_sided"], "study_key"]) == {"A (2020)", "C (2020)"}
    tidy = AM.tidy_long(with_, "post_all", "ON", "spec_yi", "spec_vi", "spec_src")
    assert tidy["one_sided"].dtype == bool and tidy["one_sided"].sum() == 2


def test_the_sensitivity_table_has_both_readings(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    rows = [r for r in AM.one_sided_sensitivity_results(coded) if r["spec"] == "post_all"]
    by = {r["scenario"]: r for r in rows}
    assert by[AM.STAND_IN_WITH]["k"] == 3 and by[AM.STAND_IN_WITH]["n_stand_in"] == 2
    assert by[AM.STAND_IN_WITHOUT]["k"] == 1 and by[AM.STAND_IN_WITHOUT]["n_stand_in"] == 0
    assert by[AM.STAND_IN_WITH]["n_stand_in_studies"] == 2


def test_the_spec_table_and_its_reader_carry_the_flag(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, STUDIES)
    tidy = AM.write_meta_spec_table(out=str(tmp_path / "specs.csv"))
    assert tidy["one_sided"].sum() > 0
    old = tidy.drop(columns="one_sided")
    assert not SC._normalize_specs(old, "meta")["one_sided"].any()
    again = SC._normalize_specs(pd.read_csv(tmp_path / "specs.csv", encoding="utf-8-sig"), "meta")
    assert again["one_sided"].dtype == bool and again["one_sided"].sum() == tidy["one_sided"].sum()


def test_no_estimate_changes_while_no_row_carries_a_basis_and_stand_ins_are_switched_off(tmp_path, monkeypatch):
    """Without veracity_basis the families are the score-type ones: only the stand-in rule moves."""
    coded = project(tmp_path, monkeypatch, {"B (2020)": STUDIES["B (2020)"]})
    d = AM.build_spec(coded, "post_all")
    d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
    a, b = AM.primary_composite_frames(d)[0], AM.primary_composite_frames(d, stand_in=False)[0]
    assert list(a["spec_yi"]) == list(b["spec_yi"])


# ---------------------------------------------------------------- the scheme
def fields():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        legacy = json.load(fh)
    return {f["name"]: f for f in scheme_lib.all_fields(scheme_legacy.convert_to_normalised(legacy))}


def test_the_basis_is_one_select_in_the_outcome_layer_after_the_score_types():
    f = fields()
    basis = f["veracity_basis"]
    assert basis["editor"] == "select" and basis["layer"] == "outcome"
    assert [o["value"] for o in basis["options"]] == list(CT.VERACITY_BASES)
    assert basis["role"] == "veracity_basis" and basis["scope"] == "metric"
    names = [x["name"] for x in scheme_lib.all_fields(scheme_legacy.convert_to_normalised(
        json.load(open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8"))))]
    assert names.index("veracity_basis") == names.index("score_types") + 1


def test_the_old_veracity_tokens_are_not_offered_but_stay_valid():
    st = fields()["score_types"]
    old = {"separate_true", "separate_false", "separate_manipulative", "separate_nonmanipulative",
           "discernment_difference", "composite"}
    offered = set(st["vocab"]) | {o["value"] for o in st["options"]}
    assert not old & offered
    assert old == {o["value"] for o in st["legacy_options"]}
    assert {"signal_detection_d_prime", "proportion", "count", "change_score"} <= offered


def test_the_stored_scheme_is_the_conversion_and_the_corpus_values_stay_accepted():
    from convert_legacy_schema import main as convert
    assert convert(["--check", "--quiet"]) == 0


# ---------------------------------------------------------------- the proposal
@pytest.mark.parametrize("dv, expect", [
    ({"dv_name": "x", "score_types": ["discernment_difference"]}, ("combined", "score_types", "high")),
    ({"dv_name": "x", "score_types": ["signal_detection_d_prime"]}, ("combined", "score_types", "high")),
    ({"dv_name": "x", "score_types": ["separate_true"]}, ("true_only", "score_types", "high")),
    ({"dv_name": "x", "score_types": ["separate_manipulative"]}, ("false_only", "score_types", "high")),
    ({"dv_name": "x", "score_types": ["composite"], "discernment_defined_as": "true minus false"},
     ("combined", "defined_as", "medium")),
    ({"dv_name": "Overall accuracy of real and fake headlines", "score_types": ["composite"]},
     ("combined", "name_both", "medium")),
    ({"dv_name": "Belief in misinformation (3 items)", "score_types": ["composite"]},
     ("false_only", "name_one_side", "medium")),
    ({"dv_name": "Vaccine acceptance (mean)", "score_types": ["composite"]},
     ("not_veracity", "scale", "low")),
    ({"dv_name": "Sharing of fake news", "score_types": []}, ("false_only", "name_one_side", "low")),
])
def test_the_proposal_reads_score_types_then_the_name(dv, expect):
    assert PV.propose(dv) == expect


def test_the_proposal_is_a_csv_and_writes_no_coding(tmp_path):
    ext = tmp_path / "Extraction"
    ext.mkdir()
    rec = [{"Study_ID": "E1", "DV_Metrics": [
        {"dv_name": "Belief in fake news", "score_types": ["separate_false"], "dv_domain": "credibility",
         "dv_polarity": 1, "eligible_primary": 1},
        {"dv_name": "Vaccine acceptance", "score_types": ["composite"], "eligible_primary": 0}]}]
    path = ext / "S (2020).json"
    path.write_text(json.dumps(rec), encoding="utf-8")
    before = path.read_bytes()
    assert PV.main(["--root", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert path.read_bytes() == before
    rows = list(csv.DictReader(open(tmp_path / "out" / PV.OUT_NAME, encoding="utf-8-sig")))
    assert [(r["proposed"], r["current"]) for r in rows] == [("false_only", ""), ("not_veracity", "")]
    assert rows[0]["polarity_hint"] == "false_only but dv_polarity 1"
    assert PV.main(["--root", str(tmp_path), "--out", str(tmp_path / "out"), "--eligible-only"]) == 0
    assert len(list(csv.DictReader(open(tmp_path / "out" / PV.OUT_NAME, encoding="utf-8-sig")))) == 1


# ---------------------------------------------------------------- the second immediate measurement
def immediate(name, delay, **extra):
    return {"dv_name": name, "timepoint_1": "post", "posttest_type": 1, "delay_weeks": delay,
            "group1_label": "A", "group2_label": "B", "contrast_type": 1, **extra}


def test_a_longer_delay_makes_the_later_measurement_follow_up():
    rec = {"DV_Metrics": [immediate("Belief", 0), immediate("Belief", 0.08), immediate("Other", 0.08)]}
    assert AM.later_immediate_rows(rec) == {1}
    later = AM.mark_later(rec["DV_Metrics"][1], 1, {1})
    assert AM.timing(later) == (False, True, False)
    assert AM.timing(rec["DV_Metrics"][0]) == (True, False, False)


@pytest.mark.parametrize("rows", [
    [immediate("Belief", None), immediate("Belief", 0.08)],            # one delay only: unknown
    [immediate("Belief", 0), immediate("Belief", 0)],                  # the same delay
    [immediate("Belief", 0), immediate("Belief", 0.1, group2_label="C")],   # another comparison
    [immediate("Belief", 0), immediate("Belief", 0.1, Intervention_ID="I2")],
])
def test_nothing_moves_that_the_coded_fields_cannot_settle(rows):
    assert AM.later_immediate_rows({"DV_Metrics": rows}) == set()


def test_a_follow_up_row_and_a_change_row_are_not_part_of_the_order():
    rows = [immediate("Belief", 0), immediate("Belief", 4, timepoint_1="followup_4w", posttest_type=2),
            immediate("Belief", 0.2, timepoint_1="pre", timepoint_2="post")]
    assert AM.later_immediate_rows({"DV_Metrics": rows}) == set()


def test_the_loader_routes_it_and_logs_it(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, {"A (2020)": [
        {"dv_name": "Belief", "dv_polarity": 1, "yi": 0.3, "vi": 0.02, "delay_weeks": 0},
        {"dv_name": "Belief", "dv_polarity": 1, "yi": 0.2, "vi": 0.02, "delay_weeks": 0.08}]})
    by = {int(r.contrast): (bool(r.is_post and not r.is_followup), bool(r.is_followup))
          for r in coded.itertuples()}
    assert by == {1: (True, False), 2: (False, True)}
    assert [r["contrast"] for r in AM.LATER_IMMEDIATE] == [2]


# ---------------------------------------------------------------- lane report Q-I1 (Linegar et al. 2025)
LINEGAR = {
    "L (2025)": [{"dv_name": "Confidence in assigned election rumor is true", "dv_polarity": 0, "yi": -0.23,
                  "vi": 0.02, "score_types": ["continuous_accuracy"], "veracity_basis": "false_only",
                  "outcome_scope": "core", "dv_domain": "credibility"},
                 {"dv_name": "Confidence that national ballots will be accurately counted", "dv_polarity": 1,
                  "yi": 0.11, "vi": 0.02, "score_types": ["continuous_accuracy"],
                  "veracity_basis": "not_veracity", "outcome_scope": "unrelated", "dv_domain": "trust"}],
}


def test_a_not_veracity_row_of_another_outcome_never_demotes_the_rumour_stand_in(tmp_path, monkeypatch):
    """The reported defect does not exist: the unrelated row never reaches the core pool, and even when
    it does (same comparison, same domain) an other-family row does not block a one-sided stand-in."""
    checked = 0
    for ballot_core in (False, True):
        studies = {k: [dict(r) for r in v] for k, v in LINEGAR.items()}
        if ballot_core:
            studies["L (2025)"][1].update(outcome_scope="core", dv_domain="credibility")
        coded = project(tmp_path, monkeypatch, studies)
        for spec in ("post_all", "post_cred"):
            d = AM.build_spec(coded, spec)
            d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
            prim, sec, _log, stats = AM.primary_composite_frames(d)[:4]
            if not len(prim):
                continue                        # post_cred holds only credibility rows of a credibility domain
            rumour = prim[prim["dv_name"].str.contains("rumor")]
            assert len(rumour) == 1 and bool(rumour["one_sided"].iloc[0]), (ballot_core, spec)
            assert stats["stand_in_rows"] == 1
            assert ("ballots" in " ".join(prim["dv_name"])) == ballot_core


