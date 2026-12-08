"""One cell feeds a question once."""
import json

import pytest

import analysis_multiverse_meta as AM


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    monkeypatch.setattr(AM, "EXTRACT", str(extraction))
    monkeypatch.setattr(AM.AL, "RESULTS", str(tmp_path / "Results"))
    monkeypatch.setattr(AM.AL, "LOG_PATH", str(tmp_path / "Results" / "analysis_log.jsonl"))
    monkeypatch.setattr(AM.SE, "is_fulltext_excluded", lambda key: False)

    def load(rows):
        (extraction / "Study (2020).json").write_text(
            json.dumps([{"Study_ID": "S1", "n_arms": 2, "DV_Metrics": rows}]), encoding="utf-8")
        return AM.load_contrasts(verbose=False, force=True)[0]

    return load


CELLS = [{"group": g, "timepoint": t, "mean": m, "sd": 1.0, "n": 50}
         for g, t, m in (("treatment", "pre", 3.0), ("treatment", "post", 3.5),
                         ("control", "pre", 3.0), ("control", "post", 3.0))]


def row(**fields):
    base = {"dv_name": "accuracy", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "post", "posttest_type": 1,
            "group1_label": "treatment", "group2_label": "control", "n1i": 50, "n2i": 50}
    return {**base, **fields}


def posttest_row(**fields):
    return row(**{"m1i": 3.5, "sd1i": 1.0, "m2i": 3.0, "sd2i": 1.0, **fields})


def change_row(**fields):
    return row(**{"timepoint_1": "pre", "timepoint_2": "post", "cell_descriptives": CELLS,
                  **fields})


def kept(coded, spec):
    return sorted(AM.build_spec(coded, spec)["contrast"])


def test_the_posttest_takes_the_studys_posttest_row_not_the_change_rows_cells(corpus):
    coded = corpus([posttest_row(), change_row()])
    assert kept(coded, "post_all") == [1]
    assert kept(coded, "did_all") == [2]
    reasons = {(r["contrast"], r["question"]): r["reason"] for r in AM.refusals(coded)}
    assert reasons[(2, "posttest")].startswith("same cell already enters")


def test_a_change_rows_posttest_cells_count_when_there_is_no_posttest_row(corpus):
    assert kept(corpus([change_row()]), "post_all") == [1]


def test_another_outcome_arm_pair_or_measurement_is_another_cell(corpus):
    coded = corpus([posttest_row(), change_row(dv_name="sharing"),
                    change_row(group1_label="booster"),
                    posttest_row(timepoint_1="followup_1w", posttest_type=2),
                    change_row(timepoint_2="followup_4w", posttest_type=2, d_val=0.2)])
    assert kept(coded, "post_all") == [1, 2, 3]
    assert kept(coded, "persistence_all") == [4, 5]


def test_the_change_question_takes_the_change_row_not_a_posttest_row_with_pretest_fields(corpus):
    pre = {"m1i_pre": 3.0, "sd1i_pre": 1.0, "m2i_pre": 3.0, "sd2i_pre": 1.0}
    coded = corpus([posttest_row(**pre), change_row()])
    assert kept(coded, "did_all") == [2]
    assert kept(coded, "post_all") == [1]


def test_follow_up_and_its_difference_in_differences_twin_count_once(corpus):
    later = {"posttest_type": 2, "d_val": 0.3}
    coded = corpus([row(**later), row(**later, timepoint_2="pre")])
    assert kept(coded, "persistence_all") == [1]


def test_a_baseline_row_enters_no_question(corpus):
    coded = corpus([posttest_row(timepoint_1="pre")])
    for _question, spec in AM.QUESTION_SPECS:
        assert kept(coded, spec) == []
