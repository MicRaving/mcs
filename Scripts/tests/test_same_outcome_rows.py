"""Owner decision Q-OWN-1222-D1: one outcome feeds a question once - the change row in the change
question, the posttest row in the level questions - also when the two rows have different names."""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import analysis_multiverse_meta as AM  # noqa: E402
import study_exclusions as SE  # noqa: E402
import suite_common as SC  # noqa: E402


def row(name, spans, key="A (2020)", sid="A_Exp1", g1="T", g2="C"):
    return {"study_key": key, "Study_ID": sid, "Intervention_ID": "I1", "dv_name": name,
            "group1_label": g1, "group2_label": g2, "timepoint_1": "pre" if spans else "post",
            "timepoint_2": "post" if spans else None, "spans": spans}


def left_out(*rows, change=True):
    d = pd.DataFrame(rows)
    return SC.borrowed_duplicates(d, d["spans"] if change else ~d["spans"]).tolist()


def test_the_change_row_wins_the_change_question_and_the_posttest_row_the_level_question():
    assert left_out(row("x", True), row("x", False)) == [False, True]
    assert left_out(row("x", True), row("x", False), change=False) == [True, False]


def test_an_unlisted_pair_with_different_names_is_two_outcomes():
    assert left_out(row("x", True), row("y", False)) == [False, False]


def test_every_listed_pair_is_one_cell():
    for (key, sid, name), (post, g1, g2) in SE.SAME_OUTCOME_ROWS.items():
        pair = row(name, True, key, sid), row(post, False, key, sid, g1 or "T", g2 or "C")
        assert left_out(*pair) == [False, True]
        assert left_out(*pair, change=False) == [True, False]


def test_a_change_up_to_the_follow_up_gives_way_to_the_follow_up_row():
    """``spans_pre_post`` is False for both rows; the pretest as first timepoint marks the change row."""
    change = dict(row("x", False), timepoint_1="pre", timepoint_2="followup_1w")
    level = dict(row("x", False), timepoint_1="followup_1w", timepoint_2=None)
    d = pd.DataFrame([change, level])
    assert SC.starts_at_pretest(d).tolist() == [True, False]
    assert SC.borrowed_duplicates(d, ~(d["spans"] | SC.starts_at_pretest(d))).tolist() == [True, False]
    alone = pd.DataFrame([change])
    assert SC.borrowed_duplicates(alone, ~SC.starts_at_pretest(alone)).tolist() == [False]


def test_a_pair_without_arm_labels_covers_every_arm_but_never_joins_two_arms():
    name = "Belief change in false science claims (post-pre change)"
    post = "Belief in false science claims at posttest (1-7)"
    key, sid = "Whitehead et al. (2025)", "Whitehead2025_Exp3"
    assert left_out(row(name, True, key, sid, "A"), row(post, False, key, sid, "A"),
                    row(post, False, key, sid, "B")) == [False, True, False]


def cells(*timepoints):
    return {"group1_label": "T", "group2_label": "C", "dv_polarity": 1, "cell_descriptives": [
        {"group": g, "timepoint": t, "n": 50, "mean": m, "sd": 1.0}
        for t in timepoints for g, m in (("T", 1.0), ("C", 0.5))]}


def test_a_change_cell_is_never_a_posttest_value():
    for label in ("post-pre change", "change (pre-post)", "change_post_minus_pre"):
        assert AM.cells_post(cells(label))[2] == ""
    for label in ("post", "post_t4", "immediate posttest"):
        assert AM.cells_post(cells("pre", label))[2] == "cells:post"
