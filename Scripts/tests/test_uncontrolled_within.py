"""A within-person change without a control follows the fully-within switch."""
import json

import pytest

import analysis_multiverse_meta as AM
import contract as CT


@pytest.mark.parametrize("g1, g2, uncontrolled", [
    ("Post fact-check", "Pre fact-check", True),
    ("Pre-intervention", "Post-intervention", True),
    ("Retraction", "Pre-intervention baseline (within-person)", True),
    ("AI-assisted", "own pretest (no intervention yet)", True),
    ("After the label", "Before the label", True),
    ("1 correction", "Test-only baseline", False),
    ("Explanation prompt", "Control", False),
    ("Pre-bunking", "No-correction control", False),
    ("Warning shown before the claim", "Warning shown after the claim", False),
])
def test_which_rows_have_no_control(g1, g2, uncontrolled):
    dv = {"contrast_type": 4, "group1_label": g1, "group2_label": g2}
    assert CT.is_uncontrolled_within(dv) is uncontrolled
    assert not CT.is_uncontrolled_within({**dv, "contrast_type": 1})


def test_a_pretest_named_only_by_the_timepoint_is_uncontrolled():
    """Moravec et al. (2020) training rows: labels "X (after training)" / "X (before training)" do
    not match the label patterns, the coded timepoint_2 = pre does - the row follows the switch."""
    dv = {"contrast_type": 4, "group1_label": "Flagged (after training)",
          "group2_label": "Flagged (before training)", "timepoint_1": "post", "timepoint_2": "pre"}
    assert CT.is_uncontrolled_within(dv) is True
    assert CT.is_uncontrolled_within({**dv, "timepoint_2": None}) is False
    assert CT.is_uncontrolled_within({**dv, "contrast_type": 1}) is False


@pytest.mark.parametrize("switch, expected", [("", [2]), ("1", [1, 2])])
def test_the_switch_covers_single_rows(tmp_path, monkeypatch, switch, expected):
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    monkeypatch.setattr(AM, "EXTRACT", str(extraction))
    monkeypatch.setattr(AM.SE, "is_fulltext_excluded", lambda key: False)
    monkeypatch.setenv(AM.SC.FULLY_WITHIN_ENV, switch)
    base = {"dv_name": "belief", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "pre", "timepoint_2": "post", "posttest_type": 1,
            "d_val": 0.4, "n1i": 50, "n2i": 50}
    rows = [{**base, "contrast_type": 4, "group1_label": "Post", "group2_label": "Pre fact-check"},
            {**base, "contrast_type": 1, "group1_label": "Fact check", "group2_label": "Control"}]
    (extraction / "Study (2020).json").write_text(
        json.dumps([{"Study_ID": "S1", "n_arms": 2, "DV_Metrics": rows}]), encoding="utf-8")
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    assert sorted(AM.build_spec(coded, "did_all")["contrast"]) == expected


# ---------------------------------------------------------------- the single-arm fallback of is_fully_within
def _record(rows, n_arms=1, **extra):
    return dict({"n_arms": n_arms, "DV_Metrics": rows}, **extra)


def _row(g1, g2, t1="post", t2=None, ct=4):
    return {"contrast_type": ct, "eligible_primary": 1, "group1_label": g1, "group2_label": g2,
            "timepoint_1": t1, "timepoint_2": t2}


def test_a_single_group_that_sees_every_condition_is_not_a_fully_within_study():
    """Pretus (2023) Exp3: fact-checked vs control trials of one fMRI group, coded contrast_type 4.
    The control trials are a within-subject control cell: there is no pre->post change, so the
    no-control fallback must not catch it (the opt-in switch would otherwise route a posttest row)."""
    rec = _record([_row("Fact-checked trials", "Control trials (no fact-check)")])
    assert CT.is_fully_within(rec) is False
    assert CT.is_pre_post_contrast(rec["DV_Metrics"][0]) is False


@pytest.mark.parametrize("row", [
    _row("Post-test", "Pre-test", "post", "pre"),                                  # the coded timepoints say so
    _row("Post-feedback", "Pre-feedback", "pre", "post"),                          # the other order
    _row("Follow-up session", "Pretest (same participants)", "follow_up", "pre"),
    _row("After the video", "Before the video", "post", None),                    # only the labels say so
])
def test_the_fallback_still_catches_a_pre_post_study(row):
    assert CT.is_pre_post_contrast(row)
    assert CT.is_fully_within(_record([row])) is True


def test_one_non_pre_post_row_keeps_the_study_out_and_an_explicit_field_always_wins():
    rows = [_row("Post", "Pre", "post", "pre"), _row("Fact-checked trials", "Control trials")]
    assert CT.is_fully_within(_record(rows)) is False
    assert CT.is_fully_within(_record(rows, Fully_Within=True)) is True            # the coder's field decides
    assert CT.is_fully_within(_record([_row("A", "B", "post", "pre")], Fully_Within=False)) is False
    assert CT.is_fully_within(_record([_row("Post", "Pre", "post", "pre")], n_arms=2)) is False
