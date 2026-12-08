"""A coded d/g counts the same in every question."""
import json

import pytest

import analysis_multiverse_meta as AM
import stat_core as SC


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
            json.dumps([{"Study_ID": "S1", "DV_Metrics": rows}]), encoding="utf-8")
        return AM.load_contrasts(verbose=False, force=True)[0]

    return load


def row(**fields):
    base = {"dv_name": "accuracy", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "post", "posttest_type": 1,
            "group1_label": "treatment", "group2_label": "control", "n1i": 50, "n2i": 50}
    return {**base, **fields}


def kept(coded, spec):
    return sorted(AM.build_spec(coded, spec)["contrast"])


@pytest.mark.parametrize("stat", ["d_val", "g_val"])
@pytest.mark.parametrize("reported_type", ["beta", "odds_ratio", "none", "other", "d", ""])
def test_a_coded_d_or_g_is_standardised_in_every_question(corpus, stat, reported_type):
    effect = {stat: 0.4, "effect_size_type_reported": reported_type}
    coded = corpus([
        row(**effect),
        row(**effect, timepoint_1="followup_2w", posttest_type=2),
        row(**effect, timepoint_1="pre", timepoint_2="post"),
    ])
    assert kept(coded, "post_all") == [1]
    assert kept(coded, "persistence_all") == [2]
    assert kept(coded, "did_all") == [3]


@pytest.mark.parametrize("prefix", ["", "reported:followup:", "reported:prepost:"])
def test_a_raw_yi_stays_refused_everywhere(prefix):
    for reported_type in ("beta", "odds_ratio", "none"):
        assert not SC.source_is_standardised(prefix + "yi/vi", reported_type)
    assert SC.source_is_standardised(prefix + "yi/vi", "d")
    assert SC.source_is_standardised(prefix + "g", "beta")
