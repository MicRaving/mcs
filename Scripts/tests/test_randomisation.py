"""Randomisation: how participants were assigned - a record field, a moderator and a sensitivity."""
import csv
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

import analysis_multiverse_meta as AM
import contract as CT
import scheme_lib
import suite_common as SC

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "Scripts"))
import propose_randomisation as PR  # noqa: E402
import publication_bias as PB  # noqa: E402


# ---------------------------------------------------------------- the contract
@pytest.mark.parametrize("value, expect", [
    ("individual", "individual"), ("Cluster", "cluster"), (" quasi_experimental ", "quasi_experimental"),
    ("self_selected", "self_selected"), ("not_reported", "not_reported"),
    ("", ""), (None, ""), ("randomised", ""), (3, ""),
])
def test_only_a_known_value_counts(value, expect):
    assert CT.randomisation({"randomisation": value}) == expect


def test_the_non_randomised_designs_are_quasi_experimental_and_self_selected():
    assert CT.NON_RANDOMISED == ("quasi_experimental", "self_selected")
    for v in CT.RANDOMISATION_VALUES:
        assert CT.is_non_randomised({"randomisation": v}) == (v in CT.NON_RANDOMISED)
    assert not CT.is_non_randomised({}) and not CT.is_non_randomised(None)


# ---------------------------------------------------------------- the scheme field
def test_the_field_is_in_the_schema_and_the_scheme_with_its_five_values():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    field = next(f for f in schema["common_fields"] if f["name"] == "randomisation")
    assert [o["value"] for o in field["options"]] == list(CT.RANDOMISATION_VALUES)
    assert field["group"] == "Open Science & Design" and not field["required"]
    with open(os.path.join(ROOT, "Scripts", "coding_web", "Schemes", "misinformation", "scheme.json"),
              encoding="utf-8") as fh:
        scheme = json.load(fh)
    fields = [f for f in (scheme.get("fields") or []) if f["name"] == "randomisation"]
    assert len(fields) == 1
    assert fields[0]["role"] == "randomisation" and fields[0]["moderator"] is True
    assert fields[0]["scope"] == "study" and fields[0]["nullable"]
    assert "randomisation" in scheme_lib.STUDY_ROLES and "randomisation" in scheme_lib.ALL_ROLES


def test_the_field_sits_next_to_within_between():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        names = [f["name"] for f in json.load(fh)["common_fields"]]
    assert names.index("randomisation") == names.index("within_between") + 1


def test_a_coding_without_the_field_stays_valid():
    import B_validate as BV
    rec = {"Study_ID": "X", "DV_Metrics": []}
    assert "randomisation" not in rec and BV is not None            # the field is optional


# ---------------------------------------------------------------- the pipeline
ARMS = {"n1i": 100, "n2i": 100, "dv_domain": "credibility", "eligible_primary": 1, "contrast_type": 1,
        "timepoint_1": "post", "posttest_type": 1, "group1_label": "Inoculation",
        "group2_label": "Control", "effect_size_type_reported": "d", "dv_polarity": 1}


def project(tmp_path, monkeypatch, studies):
    """``studies``: {key: (randomisation or None, [dv overrides])}."""
    for key, (rand, rows) in studies.items():
        rec = {"Study_ID": key, "Title": key, "N_Analyzed": 200, "n_arms": 2,
               "DV_Metrics": [{**ARMS, **dv} for dv in rows]}
        if rand is not None:
            rec["randomisation"] = rand
        (tmp_path / f"{key}.json").write_text(json.dumps([rec]), encoding="utf-8")
    monkeypatch.setattr(AM, "EXTRACT", str(tmp_path))
    monkeypatch.setattr(AM.SE, "_EXTRACTION_DIR", str(tmp_path))
    AM.SE._FIELD_MEMO.clear()
    monkeypatch.setattr(AM.AL, "log", lambda *a, **k: None)
    return AM.load_contrasts(verbose=False, force=True)[0]


def one(name, yi):
    return [{"dv_name": name, "yi": yi, "vi": 0.02, "score_types": ["continuous_accuracy"]}]


STUDIES = {
    "A (2020)": ("individual", one("Accuracy", 0.4)),
    "B (2020)": ("cluster", one("Accuracy", 0.5)),
    "C (2020)": ("quasi_experimental", one("Accuracy", 0.9)),
    "D (2020)": ("self_selected", one("Accuracy", 1.1)),
    "E (2020)": ("not_reported", one("Accuracy", 0.3)),
    "F (2020)": (None, one("Accuracy", 0.35)),
}


def test_the_coded_value_travels_with_every_row(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    assert dict(zip(coded["study_key"], coded["randomisation"])) == {
        "A (2020)": "individual", "B (2020)": "cluster", "C (2020)": "quasi_experimental",
        "D (2020)": "self_selected", "E (2020)": "not_reported", "F (2020)": ""}


def test_the_sensitivity_leaves_out_exactly_the_non_randomised_designs(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    rows = [r for r in AM.non_randomised_sensitivity_results(coded) if r["spec"] == "post_all"]
    by = {r["scenario"]: r for r in rows}
    assert by[AM.DESIGN_ALL]["k"] == 6 and by[AM.DESIGN_ALL]["n_non_randomised"] == 2
    assert by[AM.DESIGN_ALL]["n_non_randomised_studies"] == 2
    assert by[AM.DESIGN_RANDOMISED]["k"] == 4 and by[AM.DESIGN_RANDOMISED]["n_non_randomised"] == 0
    assert by[AM.DESIGN_RANDOMISED]["est"] < by[AM.DESIGN_ALL]["est"]     # the two big effects are gone


def test_the_sensitivity_covers_all_three_questions(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, STUDIES)
    specs = {r["spec"] for r in AM.non_randomised_sensitivity_results(coded)}
    assert "post_all" in specs                      # the others appear when their rows exist
    assert {q for q in AM.QUESTION_SPECS} and all(s in AM.SPECS for s in specs)
    for question, spec in AM.QUESTION_SPECS:
        assert spec in AM.SPECS                     # each question is a spec the table loops over


def test_with_no_coded_value_the_two_readings_are_identical(tmp_path, monkeypatch):
    coded = project(tmp_path, monkeypatch, {k: (None, v[1]) for k, v in STUDIES.items()})
    rows = [r for r in AM.non_randomised_sensitivity_results(coded) if r["spec"] == "post_all"]
    by = {r["scenario"]: r for r in rows}
    assert by[AM.DESIGN_ALL]["k"] == by[AM.DESIGN_RANDOMISED]["k"] == 6
    assert by[AM.DESIGN_ALL]["est"] == by[AM.DESIGN_RANDOMISED]["est"]
    assert by[AM.DESIGN_ALL]["n_non_randomised"] == 0


def test_the_default_pools_do_not_move_when_the_field_is_coded(tmp_path, monkeypatch):
    """Non-randomised designs are kept: the primary pool is the same with and without the codes."""
    plain = project(tmp_path, monkeypatch, {k: (None, v[1]) for k, v in STUDIES.items()})
    pooled = []
    for coded in (plain, project(tmp_path, monkeypatch, STUDIES)):
        d = AM.build_spec(coded, "post_all")
        d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
        p = AM.primary_composite_frames(d)[0]
        pooled.append((sorted(p["study_key"]), np.round(sorted(p["spec_yi"]), 12).tolist()))
    assert pooled[0] == pooled[1]


def test_the_spec_table_carries_the_value_and_an_old_table_reads_as_not_coded(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, STUDIES)
    tidy = AM.write_meta_spec_table(out=str(tmp_path / "specs.csv"))
    assert set(tidy["randomisation"]) >= {"individual", "quasi_experimental", ""}
    old = tidy.drop(columns="randomisation")
    assert (SC._normalize_specs(old, "meta")["randomisation"] == "").all()
    again = SC._normalize_specs(pd.read_csv(tmp_path / "specs.csv", encoding="utf-8-sig"), "meta")
    assert sorted(again["randomisation"].unique()) == sorted(set(tidy["randomisation"]))


def test_a_spec_table_without_the_column_is_rebuilt(tmp_path):
    path = tmp_path / "meta_specs.csv"
    cols = ["r_used", "one_sided", "x"] + ["pad" + str(i) for i in range(40)]
    pd.DataFrame([dict.fromkeys(cols, 1)]).to_csv(path, index=False)
    assert not SC._specs_has_cols(str(path), ("r_used", "one_sided", "randomisation"))


def specs_of(tmp_path, monkeypatch, studies):
    project(tmp_path, monkeypatch, studies)
    tidy = AM.write_meta_spec_table(out=str(tmp_path / "specs.csv"))
    return SC._normalize_specs(tidy, "meta")


def test_the_suite_moderator_pools_each_level_and_contrasts_the_two_designs(tmp_path, monkeypatch):
    specs = specs_of(tmp_path, monkeypatch, STUDIES)
    rows = PB.randomisation_rows(specs, "meta", "post_all", "on")
    levels = {r["level_label"]: r for r in rows if isinstance(r["level"], str)}
    assert set(levels) == {"individual", "cluster", "quasi_experimental", "self_selected",
                           "not_reported", "(not coded)"}
    assert levels["quasi_experimental"]["k"] == 1 and levels["individual"]["est"] == pytest.approx(0.4, abs=1e-6)
    diff = [r for r in rows if str(r["level_label"]).startswith("Difference")]
    assert len(diff) == 1 and diff[0]["est"] > 0.4          # non-randomised minus randomised
    assert diff[0]["k"] == 4 and "p" in diff[0]


def test_the_suite_moderator_is_silent_while_nothing_is_coded(tmp_path, monkeypatch):
    specs = specs_of(tmp_path, monkeypatch, {k: (None, v[1]) for k, v in STUDIES.items()})
    assert PB.randomisation_rows(specs, "meta", "post_all", "on") == []


def test_the_suite_moderator_needs_both_designs_for_a_contrast(tmp_path, monkeypatch):
    only = {k: v for k, v in STUDIES.items() if k in ("A (2020)", "B (2020)")}
    rows = PB.randomisation_rows(specs_of(tmp_path, monkeypatch, only), "meta", "post_all", "on")
    assert rows and not [r for r in rows if str(r["level_label"]).startswith("Difference")]


def test_a_general_accurate_information_row_is_pooled_like_any_other(tmp_path, monkeypatch):
    """Owner ruling: general accurate information against a control is eligible - no rule drops it."""
    studies = {"G (2020)": ("individual", [{
        "dv_name": "Credibility judgement", "yi": 0.3, "vi": 0.02, "score_types": ["continuous_accuracy"],
        "group1_label": "General accurate information", "group2_label": "Control",
        "comparison_label": "General accurate information vs Control (post)"}])}
    coded = project(tmp_path, monkeypatch, studies)
    d = AM.build_spec(coded, "post_all")
    d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
    pool = AM.primary_composite_frames(d)[0]
    assert len(pool) == 1 and pool["spec_yi"].iloc[0] == pytest.approx(0.3)
    assert not [r for r in AM.REFUSED if "G (2020)" in str(r)]


# ---------------------------------------------------------------- the Analysis tab
def test_the_moderator_is_in_the_featured_list():
    import analysis_lib as AL
    assert ("randomisation", "Randomisation") in AL.FEATURED_MODERATORS
    assert any(t[0] == "non_randomised_sensitivity" and t[1] == "pb_non_randomised_sensitivity.csv"
               for t in AL.ANALYSIS_TABLES)


def test_the_apa_report_and_the_tab_offer_the_sensitivity_and_the_descriptive():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "static", "analysis.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert '"non_randomised"' in js and '["randomisation", "Randomisation"]' in js
    with open(os.path.join(ROOT, "Scripts", "coding_web", "routes_apa.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert "Sensitivity to Non-Randomised Designs" in src and '"non_randomised"' in src


# ---------------------------------------------------------------- the proposal script
def rec(**extra):
    return {"Study_ID": "X_Exp1", **extra}


@pytest.mark.parametrize("level, value, conf", [
    (1, "individual", "high"), (2, "cluster", "high"),
    (3, "quasi_experimental", "medium"), (4, "quasi_experimental", "medium")])
def test_the_module_field_is_read_first(level, value, conf):
    out = PR.propose_record(rec(Assignment_Level=level), "participants were randomly assigned", 1)
    assert out[:3] == (value, "assignment_level", conf)


@pytest.mark.parametrize("text, value, rule", [
    ("This quasi-experimental study compared two classes.", "quasi_experimental", "text_explicit"),
    ("Participants were not randomly assigned to the arms.", "quasi_experimental", "text_explicit"),
    ("Respondents self-selected into the training.", "self_selected", "text_explicit"),
    ("Schools were randomly assigned to the programme (cluster randomised).", "cluster", "text_explicit"),
    ("Participants were randomly assigned to one of three conditions.", "individual", "text_random"),
    ("A survey about news habits.", "not_reported", "no_statement"),
])
def test_the_paper_text_is_read(text, value, rule):
    proposed, why, conf, matched, evidence = PR.propose_record(rec(), text, 1)
    assert (proposed, why) == (value, rule) and (evidence or why == "no_statement")


def test_a_non_random_design_beats_a_mention_of_randomisation():
    text = "Quasi-experimental design; the order of the items was randomised."
    assert PR.propose_record(rec(), text, 1)[0] == "quasi_experimental"


def test_a_paper_that_names_two_designs_is_low_confidence_and_lists_both():
    text = "Experiment 1 was a randomised trial; Experiment 2 was quasi-experimental."
    proposed, rule, conf, matched, _ = PR.propose_record(rec(), text, 2)
    assert conf == "low" and "quasi_experimental" in matched and "individual" in matched


def test_without_any_text_there_is_no_proposal():
    assert PR.propose_record(rec(), "", 1)[:2] == ("", "no_text")
    assert PR.propose_record(rec(Study_Description="Participants were randomly assigned."), "", 1)[:3] \
        == ("individual", "description", "low")


def test_the_script_writes_a_csv_and_never_a_coding(tmp_path):
    root = tmp_path / "p"
    (root / "Extraction").mkdir(parents=True)
    (root / "Text").mkdir()
    body = json.dumps([{"Study_ID": "Q_Exp1", "randomisation": "individual", "DV_Metrics": []},
                       {"Study_ID": "Q_Exp2", "DV_Metrics": []}])
    (root / "Extraction" / "Q (2020).json").write_text(body, encoding="utf-8")
    (root / "Text" / "Q (2020).txt").write_text("Experiment 2 was quasi-experimental.", encoding="utf-8")
    rows = PR.run(str(root), str(root / "Results"))
    assert [(r["experiment"], r["current"], r["proposed"]) for r in rows] == [
        ("Q_Exp1", "individual", "quasi_experimental"), ("Q_Exp2", "", "quasi_experimental")]
    assert rows[0]["agrees"] == 0 and rows[1]["agrees"] == ""
    assert (root / "Extraction" / "Q (2020).json").read_text(encoding="utf-8") == body       # untouched
    with open(root / "Results" / PR.OUT_NAME, encoding="utf-8-sig") as fh:
        assert [r["proposed"] for r in csv.DictReader(fh)] == ["quasi_experimental"] * 2
    assert (root / "Results" / "randomisation_proposal_summary.csv").is_file()

