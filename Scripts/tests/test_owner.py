"""Owner decisions of 2026-12-10: duplicates and the report-family sensitivity, the quality-concern flag."""
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

import analysis_multiverse_meta as AM
import contract as CT
import scheme_lib
import study_exclusions as SE
import suite_common as SC

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "Scripts"))
import apply_lane_proposals as AP  # noqa: E402


# ---------------------------------------------------------------- Q-A5: duplicates
def test_the_two_confirmed_duplicates_are_off_the_pools_with_a_decision_note():
    for key, exp, of in (("Basol (2022)", "Basol2022_Exp1", "Basol et al. (2020)"),
                         ("Orosz et al. (2024 a)", "Orosz2024a_Exp2", "Orosz et al. (2023)")):
        assert SE.is_excluded(key, exp)
        entry = SE.CONFIRMED_DUPLICATE_TRIALS[(key, exp)]
        assert entry["duplicate_of"] == of and entry["kept"] == of and "D-2026-12-10" in entry["reason"]


def test_the_other_experiments_of_those_papers_are_untouched():
    assert not SE.is_excluded("Basol (2022)", "Basol2022_Exp2")
    assert not SE.is_excluded("Basol (2022)", "Basol2022_Exp6")
    assert SE.is_excluded("Orosz et al. (2024 a)", "Orosz2024a_Exp1")              # C1, as before
    assert not SE.is_excluded("Orosz et al. (2024)", "Orosz2024_Exp1")


def test_the_apuke_family_is_one_listed_family():
    assert set(SE.SENSITIVITY_FAMILIES["Apuke family"]) == {
        "Apuke & Gever (2023)", "Apuke et al. (2023)", "Apuke et al. (2023 a)", "Apuke et al. (2023 b)",
        "Zhao et al. (2025)"}
    # one report is kept in the primary pools, the others are on the lists
    exp = {"Apuke & Gever (2023)": "ApukeGever2023_Exp1", "Apuke et al. (2023)": "Apuke2023_Exp1",
           "Apuke et al. (2023 a)": "Apuke2023a_Exp1", "Apuke et al. (2023 b)": "Apuke2023b_Exp1",
           "Zhao et al. (2025)": "Zhao2025_Exp1"}
    kept = [k for k in SE.SENSITIVITY_FAMILIES["Apuke family"] if not SE.is_excluded(k, exp[k])]
    assert kept == ["Apuke & Gever (2023)"]


# ---------------------------------------------------------------- the pools
ARMS = {"n1i": 100, "n2i": 100, "dv_domain": "credibility", "eligible_primary": 1, "contrast_type": 1,
        "timepoint_1": "post", "posttest_type": 1, "group1_label": "Inoculation",
        "group2_label": "Control", "effect_size_type_reported": "d", "dv_polarity": 1}


def project(tmp_path, monkeypatch, studies):
    """``studies``: {key: (record extras, yi)}."""
    for key, (extra, yi) in studies.items():
        rec = {"Study_ID": key, "Title": key, "N_Analyzed": 200, "n_arms": 2, **extra,
               "DV_Metrics": [{**ARMS, "dv_name": "Accuracy", "yi": yi, "vi": 0.02,
                               "score_types": ["continuous_accuracy"]}]}
        (tmp_path / f"{key}.json").write_text(json.dumps([rec]), encoding="utf-8")
    monkeypatch.setattr(AM, "EXTRACT", str(tmp_path))
    monkeypatch.setattr(AM.SE, "_EXTRACTION_DIR", str(tmp_path))
    AM.SE._FIELD_MEMO.clear()
    monkeypatch.setattr(AM.AL, "log", lambda *a, **k: None)
    return AM.load_contrasts(verbose=False, force=True)[0]


STUDIES = {
    "A (2020)": ({}, 0.3), "B (2020)": ({}, 0.4),
    "C (2020)": ({"quality_concern": "Expression of concern after publication"}, 1.2),
    "D (2020)": ({"quality_concern": "  "}, 0.35),                     # blank text is no concern
    "Apuke & Gever (2023)": ({}, 2.0),
}


def by_scenario(rows, spec="post_all"):
    return {r["scenario"]: r for r in rows if r["spec"] == spec}


# ---------------------------------------------------------------- Q-H2: quality concern
def test_any_text_is_a_concern_and_nothing_is_guessed():
    assert CT.quality_concern({"quality_concern": " retraction "}) == "retraction"
    assert CT.quality_concern({"quality_concern": "  "}) == "" and CT.quality_concern({}) == ""
    assert CT.quality_concern(None) == ""


def test_the_field_is_in_the_schema_and_the_scheme_as_free_text():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    names = [f["name"] for f in schema["common_fields"]]
    field = schema["common_fields"][names.index("quality_concern")]
    assert field["editor"] == "text" and field["type"] == "string|null" and not field.get("options")
    assert names.index("quality_concern") == names.index("randomisation") + 1
    with open(os.path.join(ROOT, "Scripts", "coding_web", "Schemes", "misinformation", "scheme.json"),
              encoding="utf-8") as fh:
        scheme = json.load(fh)
    f = next(x for x in scheme["fields"] if x["name"] == "quality_concern")
    assert f["role"] == "quality_concern" and f["scope"] == "study" and "quality_concern" in scheme_lib.ALL_ROLES


def test_the_flag_travels_with_the_rows_and_a_blank_is_no_concern(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    assert dict(zip(coded["study_key"], coded["quality_concern"])) == {
        "A (2020)": False, "B (2020)": False, "C (2020)": True, "D (2020)": False,
        "Apuke & Gever (2023)": False}


def test_the_quality_sensitivity_leaves_out_the_marked_study_only(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    by = by_scenario(AM.quality_sensitivity_results(coded))
    assert by[AM.QUALITY_ALL]["k"] == 5 and by[AM.QUALITY_ALL]["n_quality_concern"] == 1
    assert by[AM.QUALITY_ALL]["n_quality_concern_studies"] == 1
    assert by[AM.QUALITY_WITHOUT]["k"] == 4 and by[AM.QUALITY_WITHOUT]["n_quality_concern"] == 0
    assert by[AM.QUALITY_WITHOUT]["est"] < by[AM.QUALITY_ALL]["est"]


def test_the_quality_sensitivity_covers_every_question_spec(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    specs = {r["spec"] for r in AM.quality_sensitivity_results(coded)}
    assert "post_all" in specs and all(spec in AM.SPECS for _q, spec in AM.QUESTION_SPECS)


def test_with_no_study_marked_the_two_readings_are_identical_and_the_default_pool_does_not_move(tmp_path, monkeypatch):
    plain = {k: ({}, v[1]) for k, v in STUDIES.items()}
    coded = project(tmp_path, monkeypatch, plain)
    by = by_scenario(AM.quality_sensitivity_results(coded))
    assert by[AM.QUALITY_ALL]["est"] == by[AM.QUALITY_WITHOUT]["est"] and by[AM.QUALITY_ALL]["k"] == 5
    marked = project(tmp_path, monkeypatch, STUDIES)
    pools = []
    for c in (coded, marked):
        d = AM.build_spec(c, "post_all")
        d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
        pools.append(sorted(AM.primary_composite_frames(d)[0]["spec_yi"].round(9)))
    assert pools[0] == pools[1]


def test_the_spec_table_carries_the_flag_and_an_old_table_reads_as_no_concern(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, STUDIES)
    tidy = AM.write_meta_spec_table(out=str(tmp_path / "specs.csv"))
    assert tidy["quality_concern"].dtype == bool
    assert set(tidy.loc[tidy["quality_concern"], "study_key"]) == {"C (2020)"}
    assert not SC._normalize_specs(tidy.drop(columns="quality_concern"), "meta")["quality_concern"].any()
    again = SC._normalize_specs(pd.read_csv(tmp_path / "specs.csv", encoding="utf-8-sig"), "meta")
    assert again["quality_concern"].dtype == bool
    assert set(again.loc[again["quality_concern"], "study_key"]) == {"C (2020)"}


def test_an_old_spec_table_without_the_flag_is_rebuilt(tmp_path):
    path = tmp_path / "meta_specs.csv"
    cols = ["r_used", "one_sided", "randomisation", "x"] + ["pad" + str(i) for i in range(40)]
    pd.DataFrame([dict.fromkeys(cols, 1)]).to_csv(path, index=False)
    assert not SC._specs_has_cols(str(path), ("r_used", "one_sided", "randomisation", "quality_concern"))


def test_the_lane_flag_is_a_record_level_owner_change_the_apply_tool_takes():
    recs = [{"Study_ID": "H (2020)", "DV_Metrics": []}]
    change = {"record": 0, "row": None, "field": "quality_concern", "old": None, "kind": "owner",
              "decision": "Q-H2", "new": "Expression of concern (2026-11)"}
    study = AP.apply_study("H (2020)", recs, {"changes": [change]})
    assert recs[0]["quality_concern"] == "Expression of concern (2026-11)"
    assert study.log[0]["outcome"] == "applied" and study.log[0]["decision"] == "Q-H2"


# ---------------------------------------------------------------- Q-A5: the family sensitivity
def test_the_family_sensitivity_leaves_the_whole_family_out_and_names_it(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    rows = [r for r in AM.family_sensitivity_results(coded, {"Apuke family": ("Apuke & Gever (2023)",)})
            if r["spec"] == "post_all"]
    by = {r["scenario"]: r for r in rows}
    assert {r["family"] for r in rows} == {"Apuke family"}
    assert by["all studies (primary)"]["k"] == 5 and by["all studies (primary)"]["n_family"] == 1
    assert by["without the Apuke family"]["k"] == 4 and by["without the Apuke family"]["n_family"] == 0
    assert by["without the Apuke family"]["est"] < by["all studies (primary)"]["est"]


def test_the_family_sensitivity_takes_any_list_of_keys_one_pair_of_lines_per_family(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    rows = AM.family_sensitivity_results(coded, {"first": ("A (2020)", "B (2020)"), "other": ("C (2020)",)})
    post = [r for r in rows if r["spec"] == "post_all"]
    assert sorted((r["family"], r["scenario"], r["k"]) for r in post) == [
        ("first", "all studies (primary)", 5), ("first", "without the first", 3),
        ("other", "all studies (primary)", 5), ("other", "without the other", 4)]


def test_the_default_family_list_is_the_modules(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    rows = AM.family_sensitivity_results(coded)
    assert {r["family"] for r in rows} == set(SE.SENSITIVITY_FAMILIES) | set(SE.SENSITIVITY_STUDY_SETS)


def test_the_tab_and_the_report_offer_the_two_new_sensitivities():
    import analysis_lib as AL
    names = {t[0] for t in AL.ANALYSIS_TABLES}
    assert {"quality_sensitivity", "family_sensitivity"} <= names
    with open(os.path.join(ROOT, "Scripts", "coding_web", "static", "analysis.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert '"quality"' in js and '"family"' in js
    with open(os.path.join(ROOT, "Scripts", "coding_web", "routes_apa.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert "Sensitivity to Studies With a Quality Concern" in src and "Sensitivity Without the" in src


# ---------------------------------------------------------------- the research paradigm
import publication_bias as PB  # noqa: E402


@pytest.mark.parametrize("value, expect", [
    ("news_misinformation", "news_misinformation"), (" Eyewitness_Misinformation ", "eyewitness_misinformation"),
    ("health_misinformation", "health_misinformation"), ("other", "other"),
    ("", ""), (None, ""), ("news", ""), (1, ""),
])
def test_only_a_known_paradigm_counts_and_empty_is_its_own_level(value, expect):
    assert CT.paradigm({"paradigm": value}) == expect
    assert CT.PARADIGM_VALUES == ("news_misinformation", "eyewitness_misinformation", "health_misinformation", "other")


def test_the_paradigm_is_a_record_field_in_the_schema_and_the_scheme():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    names = [f["name"] for f in schema["common_fields"]]
    field = schema["common_fields"][names.index("paradigm")]
    assert [o["value"] for o in field["options"]] == list(CT.PARADIGM_VALUES)
    assert names.index("paradigm") == names.index("Stimuli_Topic") + 1 and field["group"] == "Stimuli"
    with open(os.path.join(ROOT, "Scripts", "coding_web", "Schemes", "misinformation", "scheme.json"),
              encoding="utf-8") as fh:
        scheme = json.load(fh)
    f = next(x for x in scheme["fields"] if x["name"] == "paradigm")
    assert f["role"] == "paradigm" and f["scope"] == "study" and f["moderator"] is True
    assert "paradigm" in scheme_lib.ALL_ROLES


def test_the_paradigm_travels_with_the_rows_and_the_default_pools_do_not_move(tmp_path, monkeypatch):
    plain = {k: ({}, v[1]) for k, v in STUDIES.items()}
    coded0 = project(tmp_path, monkeypatch, plain)
    typed = {"A (2020)": ({"paradigm": "news_misinformation"}, 0.3), "B (2020)": ({"paradigm": "eyewitness_misinformation"}, 0.4),
             "C (2020)": ({"paradigm": "health_misinformation"}, 1.2), "D (2020)": ({}, 0.35),
             "Apuke & Gever (2023)": ({"paradigm": "other"}, 2.0)}
    coded1 = project(tmp_path, monkeypatch, typed)
    assert dict(zip(coded1["study_key"], coded1["paradigm"])) == {
        "A (2020)": "news_misinformation", "B (2020)": "eyewitness_misinformation",
        "C (2020)": "health_misinformation", "D (2020)": "", "Apuke & Gever (2023)": "other"}
    pools = []
    for c in (coded0, coded1):
        d = AM.build_spec(c, "post_all")
        d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
        pools.append(sorted(AM.primary_composite_frames(d)[0]["spec_yi"].round(9)))
    assert pools[0] == pools[1]


def paradigm_specs(tmp_path, monkeypatch, typed):
    project(tmp_path, monkeypatch, typed)
    return SC._normalize_specs(AM.write_meta_spec_table(out=str(tmp_path / "specs.csv")), "meta")


TYPED = {"A (2020)": ({"paradigm": "news_misinformation"}, 0.3), "B (2020)": ({"paradigm": "news_misinformation"}, 0.35),
         "C (2020)": ({"paradigm": "eyewitness_misinformation"}, 0.8), "D (2020)": ({}, 0.4),
         "E (2020)": ({"paradigm": "eyewitness_misinformation"}, 0.7)}


def test_the_suite_moderator_pools_each_level_and_contrasts_with_news(tmp_path, monkeypatch):
    rows = PB.paradigm_rows(paradigm_specs(tmp_path, monkeypatch, TYPED), "meta", "post_all", "on")
    levels = {r["level_label"]: r for r in rows if isinstance(r["level"], str)}
    assert set(levels) == {"news_misinformation", "eyewitness_misinformation", "(not coded)"}
    assert levels["news_misinformation"]["k"] == 2 and levels["(not coded)"]["k"] == 1
    assert levels["eyewitness_misinformation"]["est"] == pytest.approx(0.75, abs=1e-6)
    diff = [r for r in rows if str(r["level_label"]).startswith("Difference")]
    assert len(diff) == 1 and "eyewitness_misinformation minus news_misinformation" in diff[0]["level_label"]
    assert diff[0]["est"] > 0.3 and diff[0]["k"] == 4


def test_the_paradigm_moderator_is_silent_while_nothing_is_coded(tmp_path, monkeypatch):
    plain = {k: ({}, v[1]) for k, v in TYPED.items()}
    assert PB.paradigm_rows(paradigm_specs(tmp_path, monkeypatch, plain), "meta", "post_all", "on") == []


def test_without_news_the_most_frequent_coded_level_is_the_reference(tmp_path, monkeypatch):
    typed = {"A (2020)": ({"paradigm": "eyewitness_misinformation"}, 0.8), "B (2020)": ({"paradigm": "eyewitness_misinformation"}, 0.7),
             "C (2020)": ({"paradigm": "health_misinformation"}, 0.3)}
    rows = PB.paradigm_rows(paradigm_specs(tmp_path, monkeypatch, typed), "meta", "post_all", "on")
    assert [r["level_label"] for r in rows if str(r["level_label"]).startswith("Difference")] == [
        "Difference: health_misinformation minus eyewitness_misinformation (meta-regression)"]


def test_the_paradigm_is_in_the_tab_the_report_and_the_old_spec_table_reads_as_not_coded(tmp_path, monkeypatch):
    import analysis_lib as AL
    assert ("paradigm", "Research paradigm") in AL.FEATURED_MODERATORS
    with open(os.path.join(ROOT, "Scripts", "coding_web", "static", "analysis.js"), encoding="utf-8") as fh:
        assert '["paradigm", "Research paradigm"]' in fh.read()
    with open(os.path.join(ROOT, "Scripts", "coding_web", "routes_apa.py"), encoding="utf-8") as fh:
        assert '"Research Paradigm"' in fh.read()
    project(tmp_path, monkeypatch, TYPED)
    tidy = AM.write_meta_spec_table(out=str(tmp_path / "s.csv"))
    assert set(tidy["paradigm"]) >= {"news_misinformation", "eyewitness_misinformation", ""}
    assert (SC._normalize_specs(tidy.drop(columns="paradigm"), "meta")["paradigm"] == "").all()
    cols = ("r_used", "one_sided", "randomisation", "quality_concern", "paradigm")
    path = tmp_path / "old.csv"
    pd.DataFrame([dict.fromkeys(["r_used", "one_sided", "randomisation", "quality_concern", "x"] + ["p%d" % i for i in range(40)], 1)]).to_csv(path, index=False)
    assert not SC._specs_has_cols(str(path), cols)


def test_the_lane_sets_the_paradigm_as_an_owner_change_and_nothing_else_does():
    recs = [{"Study_ID": "E (2017)", "DV_Metrics": []}]
    change = {"record": 0, "row": None, "field": "paradigm", "old": None, "new": "eyewitness_misinformation",
              "kind": "owner", "decision": "Q-T2-eyewitness", "policy": "P-design"}
    study = AP.apply_study("E (2017)", recs, {"changes": [change]})
    assert recs[0]["paradigm"] == "eyewitness_misinformation" and study.log[0]["decision"] == "Q-T2-eyewitness"


# ---------------------------------------------------------------- the approved policies of the lane's last passes
@pytest.mark.parametrize("policy", ["P-design", "P-informative", "P-scope", "P-data", "P-standardiser", "P-onesided"])
def test_the_owner_policies_are_approved(policy):
    assert policy in AP.APPROVED_POLICIES
    ok, _ = AP.classify({"kind": "policy", "policy": policy, "field": "x"})
    assert ok


def test_the_design_policy_applies_randomisation_and_a_judgement_with_a_policy_stays_held():
    recs = [{"Study_ID": "A", "DV_Metrics": [{"dv_name": "x", "eligible_primary": 1}]}]
    prop = {"changes": [
        {"record": 0, "row": None, "field": "randomisation", "old": None, "new": "quasi_experimental",
         "kind": "policy", "policy": "P-design", "pass": "r59-randomisation"},
        {"record": 0, "row": 0, "field": "outcome_scope", "old": None, "new": "core", "kind": "judgement",
         "policy": "P-scope", "pass": "r59-scope"},
        {"record": 0, "row": 0, "field": "outcome_scope", "old": None, "new": "transfer", "kind": "policy",
         "policy": "P-scope", "pass": "r59-scope"}]}
    study = AP.apply_study("A", recs, prop)
    assert recs[0]["randomisation"] == "quasi_experimental" and recs[0]["DV_Metrics"][0]["outcome_scope"] == "transfer"
    assert sorted(r["outcome"] for r in study.log) == ["applied", "applied", "held"]


