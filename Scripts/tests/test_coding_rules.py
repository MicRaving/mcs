"""The rule checks: each rule on a small project, and that nothing is edited."""
import csv
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "Scripts", "check_coding_rules.py")


def row(name, **fields):
    base = {"dv_name": name, "dv_domain": "credibility", "dv_polarity": 1, "eligible_primary": 1,
            "contrast_type": 1, "timepoint_1": "post", "group1_label": "Inoculation",
            "group2_label": "Control", "effect_size_type_reported": "means",
            "effect_favors": "group1", "n1i": 50, "n2i": 50, "m1i": 5.0, "m2i": 4.0,
            "sd1i": 1.5, "sd2i": 1.5, "scale_min": 1, "scale_max": 7,
            "comparison_label": "Inoculation vs Control", "score_types": ["continuous_accuracy"]}
    base.update(fields)
    return base


def study(key, rows, **record):
    base = {"Study_ID": key.replace(" ", "") + "_1", "Title": key, "N_Analyzed": 100, "n_arms": 2,
            "within_between": 1, "control_group_type": 1, "DV_Metrics": rows}
    base.update(record)
    return [base]


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("rules")
    os.makedirs(root / "Extraction")
    os.makedirs(root / "Results")
    studies = {
        "Clean (2020)": [row("Belief in claims")],
        "Wrong number (2020)": [row("Belief in claims", yi=1.4, vi=0.05, effect_size_type_reported="d")],
        "Wrong sign (2020)": [row("Belief in claims", yi=-0.66, vi=0.04, effect_size_type_reported="d",
                                  effect_favors="group1")],
        "Too many (2020)": [row("Belief in claims", n1i=400, n2i=400)],
        "Subgroup (2020)": [row("Belief in claims"),
                            row("Belief in claims (female)", m1i=5.2, n1i=30, n2i=30)],
        "Standard error (2020)": [row("Belief in claims", sd1i=0.1, sd2i=0.1, m1i=4.2)],
        "Disagree (2020)": [row("Belief in claims")],
        # the other route's values belong to a sibling row / the other arm: no disagreement
        "Misaligned (2020)": [row("Belief in claims", m1i=5.0, m2i=4.0, comparison_label="A vs control"),
                              row("Belief in claims", m1i=5.5, m2i=4.0, comparison_label="B vs control")],
        # paired t: the effect is d_z = t / sqrt(pairs), a change-score effect
        "Paired (2020)": [row("Belief in claims", t_val=8.0, df_den=99, n1i=100, n2i=100, m1i=None,
                              m2i=None, sd1i=None, sd2i=None, yi=0.8, vi=0.012,
                              effect_size_type_reported="d")],
        "Paired marked (2020)": [row("Belief in claims", t_val=8.0, df_den=99, n1i=100, n2i=100,
                                     m1i=None, m2i=None, sd1i=None, sd2i=None, yi=0.8, vi=0.012,
                                     effect_size_type_reported="d",
                                     effect_standardiser="change_score")],
        # true and false rows no score type marks, and three sets for two sides
        "Unmarked (2020)": [row("True headline accuracy", score_types=["dichotomous_accuracy"]),
                            row("False headline accuracy", score_types=["dichotomous_accuracy"],
                                dv_polarity=0)],
        # a one-sided set standing in for the combined index; two immediate measurements
        "Standin (2020)": [row("Belief in false claims", score_types=["separate_false"], dv_polarity=0)],
        "Second (2020)": [row("Belief in claims", timepoint_1="post"),
                          row("Belief in claims", timepoint_1="post_training", m1i=5.3)],
        "Unpaired (2020)": [row("Belief in true claims", score_types=["separate_true"]),
                            row("Belief in false claims A", score_types=["separate_false"],
                                dv_polarity=0),
                            row("Belief in false claims B", score_types=["separate_false"],
                                dv_polarity=0, m1i=5.5)],
    }
    for key, rows in studies.items():
        (root / "Extraction" / f"{key}.json").write_text(json.dumps(study(key, rows)), encoding="utf-8")
    with open(root / "Results" / "dv_route_alignment_conflicts.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["study_key", "route_a", "route_b", "dv_name_a", "dv_name_b", "field", "value_a", "value_b"])
        w.writerow(["Disagree (2020)", "canonical", "SB", "Belief in claims", "x", "m1i", "5.0", "6.0"])
        w.writerow(["Disagree (2020)", "canonical", "MM", "Belief in claims", "x", "m1i", "5.0", "6.0"])
        # corrected since the file was written: no flag
        w.writerow(["Clean (2020)", "canonical", "SB", "Belief in claims", "x", "m1i", "9.0", "6.0"])
        # the route put row 2's mean into row 1 (or arm 1's into arm 2)
        w.writerow(["Misaligned (2020)", "canonical", "MM", "Belief in claims", "x", "m1i", "5.0", "5.5"])
        w.writerow(["Misaligned (2020)", "canonical", "MM", "Belief in claims", "x", "m2i", "4.0", "5.0"])
    return root


def run(*args):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-B", SCRIPT, *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=ROOT)


@pytest.fixture(scope="module")
def flags(project, tmp_path_factory):
    before = {p.name: p.read_bytes() for p in (project / "Extraction").iterdir()}
    out = tmp_path_factory.mktemp("out")
    done = run("--root", str(project), "--out", str(out))
    assert done.returncode == 0, done.stderr
    assert {p.name: p.read_bytes() for p in (project / "Extraction").iterdir()} == before
    with open(out / "coding_rule_flags.csv", encoding="utf-8-sig", newline="") as fh:
        listed = list(csv.DictReader(fh))
    return out, listed


def rules(flags, key):
    return {f["rule"] for f in flags[1] if f["key"] == key}


def test_a_consistent_row_is_not_flagged(flags):
    assert rules(flags, "Clean (2020)") == set()


@pytest.mark.parametrize("key, rule", [
    ("Wrong number (2020)", "effect_not_reproduced"),
    ("Wrong sign (2020)", "sign_vs_means"),
    ("Wrong sign (2020)", "sign_vs_favors"),
    ("Too many (2020)", "n_above_study"),
    ("Subgroup (2020)", "subgroup_beside_total"),
    ("Standard error (2020)", "sd_looks_like_se"),
    ("Disagree (2020)", "route_two_against"),
])
def test_each_error_is_flagged(flags, key, rule):
    assert rule in rules(flags, key)


def test_route_values_that_belong_to_another_row_or_arm_are_no_disagreement(flags):
    assert not rules(flags, "Misaligned (2020)") & {"route_one_against", "route_two_against"}


def test_a_paired_d_is_flagged_as_unmarked_not_as_wrong(flags):
    assert "paired_d_unmarked" in rules(flags, "Paired (2020)")
    assert "effect_not_reproduced" not in rules(flags, "Paired (2020)")
    assert not rules(flags, "Paired marked (2020)") & {"paired_d_unmarked", "effect_not_reproduced"}


def test_true_and_false_rows_without_a_component_score_type(flags):
    assert "components_not_marked" in rules(flags, "Unmarked (2020)")
    assert "components_not_marked" not in rules(flags, "Unpaired (2020)")


def test_a_stand_in_is_flagged_for_the_lane(flags):
    assert "one_sided_stand_in" in rules(flags, "Standin (2020)")
    assert "one_sided_stand_in" not in rules(flags, "Unpaired (2020)")


def test_two_immediate_measurements_of_one_comparison(flags):
    mine = [f for f in flags[1] if f["key"] == "Second (2020)" and f["rule"] == "second_immediate"]
    assert sorted(f["row"] for f in mine) == ["0", "1"] and mine[0]["check"] == "h"
    assert "second_immediate" not in rules(flags, "Clean (2020)")


def test_a_set_the_composite_does_not_use_is_flagged(flags):
    mine = [f for f in flags[1] if f["key"] == "Unpaired (2020)" and f["rule"] == "component_unpaired"]
    assert len(mine) == 1 and mine[0]["severity"] == "low"
    assert "1 true and 2 false" in mine[0]["detail"]


def test_a_flag_names_the_row_and_says_what_to_do(flags):
    flag = next(f for f in flags[1] if f["key"] == "Subgroup (2020)" and f["rule"] == "subgroup_beside_total")
    assert (flag["record"], flag["row"], flag["severity"], flag["check"]) == ("0", "1", "high", "d")
    assert flag["experiment"] == "Subgroup(2020)_1"
    assert flag["pooled_in"] == "posttest"
    assert flag["suggested_action"]


def test_the_flags_of_one_study_can_be_read(flags):
    done = run("--out", str(flags[0]), "--key", "Too many (2020)")
    assert done.returncode == 0
    assert "n_above_study" in done.stdout and "Wrong" not in done.stdout


def test_precision_and_recall_against_audit_labels(project, tmp_path):
    audit = tmp_path / "audit"
    os.makedirs(audit)
    with open(audit / "batch1_result.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "record", "row", "stratum", "verdict", "classes", "severity"])
        w.writerow(["Too many (2020)", 0, 0, "R", "error", "E3", "S3"])
        w.writerow(["Clean (2020)", 0, 0, "R", "correct", "", "S0"])
    done = run("--root", str(project), "--out", str(tmp_path), "--audit", str(audit))
    assert done.returncode == 0, done.stderr
    with open(tmp_path / "coding_rule_calibration.csv", encoding="utf-8-sig", newline="") as fh:
        table = {line["rule"]: line for line in csv.DictReader(fh)}
    assert table["n_above_study"]["precision"] == "1.0"
    assert table["n_above_study"]["recall_target"] == "1.0"
    shutil.rmtree(audit)


def test_it_is_a_report_only_step_of_the_audit():
    with open(os.path.join(ROOT, "run_analysis.py"), encoding="utf-8") as fh:
        source = fh.read()
    audit = source[source.index("_AUDIT_SCRIPTS = ["):source.index('STEPS["audit"]')]
    assert "check_coding_rules.py" in audit
