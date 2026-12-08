"""The release gates test what the code does today."""
import tempfile

import pandas as pd
import pytest

import parity_check as P
import publication_bias as PB
import suite_common as SC


@pytest.mark.parametrize("switch, kept", [("", 1), ("1", 2)])
def test_the_publication_bias_selector_follows_the_fully_within_switch(monkeypatch, switch, kept):
    monkeypatch.setenv(SC.FULLY_WITHIN_ENV, switch)
    specs = pd.DataFrame([{"layer": "meta", "spec": "did_all", "exclusions": "on",
                           "study_key": f"S{i}", "effect": 0.2, "var": 0.01, "r_used": 0.5,
                           "fully_within": bool(i)} for i in range(2)])
    assert len(PB.select(specs, "meta", "did_all", "on")) == kept


@pytest.mark.parametrize("check, table, column, label", [
    ("_check_subgroup", "pb_domain.csv", "dv_domain", "credibility"),
    ("_check_moderator", "pb_moderator.csv", "level_label", "Paper only"),
])
@pytest.mark.parametrize("estimate, agrees", [(0.25, True), (0.26, False)])
def test_parity_compares_the_apps_dl_estimate(monkeypatch, check, table, column, label,
                                              estimate, agrees):
    import analysis_lib as A

    shown = A._mod_label("dv_domain", label) if column == "dv_domain" else label
    published = pd.DataFrame([{"layer": "meta", "spec": "post_all", "exclusions": "on",
                               column: label, "k": 3, "est": 0.25}])
    monkeypatch.setattr(P, "_read_csv", lambda name: published if name == table else None)
    monkeypatch.setattr(P, "_app_subgroup",
                        lambda *a: [{"label": shown, "k": 3, "dl_est": estimate}])
    monkeypatch.setattr(P, "_CHECKS", [])
    getattr(P, check)()
    assert [c["ok"] for c in P._CHECKS] == [True, agrees]


def test_the_sdt_build_is_not_expected_to_skip_full_text_excluded_studies(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)   # the gate sets it on import
    import validate_fully_within as V

    for key in ("Kept (2020)", "Excluded (2020)"):
        (tmp_path / key).mkdir()
    monkeypatch.setattr(V.SC.SE, "is_fulltext_excluded", lambda key: key == "Excluded (2020)")
    keys = {"Kept (2020)", "Excluded (2020)", "No dataset (2020)"}
    assert V.expected_fw_datasets(keys, str(tmp_path)) == {"Kept (2020)"}


def test_the_opt_in_bound_counts_single_rows_of_other_experiments(monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    import validate_fully_within as V

    effects = pd.DataFrame([
        {"study_key": "A", "experiment_id": "A1", "bucket": "did", "fully_within": True},
        {"study_key": "B", "experiment_id": "B1", "bucket": "did", "fully_within": True},   # one row
        {"study_key": "B", "experiment_id": "B1", "bucket": "did", "fully_within": False},
        {"study_key": "B", "experiment_id": "B1", "bucket": "followup", "fully_within": True}])
    assert V.switch_covered_did(effects, {("A", "A1")}) == 2
