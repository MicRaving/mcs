"""Owner decision Q-OWN-1222-D1: one outcome feeds a question once - the change row in the change
question, the posttest row in the level questions - also when the two rows have different names."""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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
        pair = row(name, True, key, sid), row(post, False, key, sid, g1, g2)
        assert left_out(*pair) == [False, True]
        assert left_out(*pair, change=False) == [True, False]
