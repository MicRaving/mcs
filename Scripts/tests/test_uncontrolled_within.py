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
