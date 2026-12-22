"""Owner decision Q-OWN-1222-D1: one outcome feeds the change question once, and the change computed
from separate pre and post values wins over a reported change row."""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import study_exclusions as SE  # noqa: E402
import suite_common as SC  # noqa: E402


def row(name, spans, separate, key="A (2020)", sid="A_Exp1", g1="T", g2="C"):
    return {"study_key": key, "Study_ID": sid, "Intervention_ID": "I1", "dv_name": name,
            "group1_label": g1, "group2_label": g2, "timepoint_1": "pre" if spans else "post",
            "timepoint_2": "post" if spans else None, "spans": spans, "sep": separate}


def left_out(*rows, change=True):
    d = pd.DataFrame(rows)
    native = d["spans"] if change else ~d["spans"]
    return SC.borrowed_duplicates(d, native, d["sep"] if change else None).tolist()


def test_separate_values_win_over_the_reported_change():
    assert left_out(row("x", True, False), row("x", False, True)) == [True, False]


def test_a_change_row_with_its_own_separate_values_stays():
    assert left_out(row("x", True, True), row("x", False, True)) == [False, True]


def test_the_change_row_is_used_when_nothing_else_exists():
    assert left_out(row("x", True, False), row("y", False, True)) == [False, False]


def test_the_level_questions_keep_the_studys_own_row():
    assert left_out(row("x", True, False), row("x", False, True), change=False) == [True, False]


def test_every_listed_pair_is_one_cell():
    for (key, sid, name), (post, g1, g2) in SE.SAME_OUTCOME_ROWS.items():
        assert left_out(row(name, True, False, key, sid), row(post, False, True, key, sid, g1, g2)) == [True, False]
