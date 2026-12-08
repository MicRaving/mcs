"""Transfer outcomes: their own pool, never part of the core pools."""
import json
import os
import tempfile

import pytest

import analysis_multiverse_meta as AM
import contract as CT


def row(**fields):
    base = {"dv_name": "accuracy", "dv_domain": "credibility", "eligible_primary": 1,
            "dv_polarity": 1, "timepoint_1": "post", "posttest_type": 1, "contrast_type": 1,
            "group1_label": "treatment", "group2_label": "control", "n1i": 50, "n2i": 50,
            "d_val": 0.4}
    return {**base, **fields}


def transfer(**fields):
    return row(**{"outcome_scope": "transfer", "eligible_primary": 0,
                  "dv_name": "vaccination intention", "dv_domain": "attitude_policy", **fields})


ROWS = [
    row(),                                                                   # 1 core
    row(dv_name="sharing", dv_domain="sharing_intention", outcome_scope="core"),  # 2 core
    transfer(),                                                              # 3 transfer
    transfer(dv_name="own judgments", dv_domain="confidence"),               # 4 transfer, metacog
    transfer(dv_name="intention (delayed)", posttest_type=2),                # 5 transfer, follow-up
    row(dv_name="screen time", dv_domain="other", outcome_scope="unrelated"),  # 6 neither
    transfer(dv_name="flagged eligible", eligible_primary=1),                # 7 transfer only
    transfer(dv_name="confidence, no direction", dv_polarity=None),          # 8 refused
    transfer(dv_name="interaction", contrast_type=10),                       # 9 refused
    transfer(dv_name="omnibus", d_val=None, F_val=5.0, df_num=3),            # 10 refused
    row(dv_name="not eligible", eligible_primary=0),                         # 11 neither
]


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    extraction = tmp_path / "Extraction"
    extraction.mkdir()
    monkeypatch.setattr(AM, "EXTRACT", str(extraction))
    monkeypatch.setattr(AM.AL, "RESULTS", str(tmp_path / "Results"))
    monkeypatch.setattr(AM.AL, "LOG_PATH", str(tmp_path / "Results" / "analysis_log.jsonl"))
    monkeypatch.setattr(AM.SE, "is_fulltext_excluded", lambda key: False)

    def write(rows):
        (extraction / "Study (2020).json").write_text(
            json.dumps([{"Study_ID": "S1", "n_arms": 2, "DV_Metrics": rows}]), encoding="utf-8")
        return str(extraction)

    write(ROWS)
    return write


def core(spec="post_all"):
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    return sorted(AM.build_spec(coded, spec)["contrast"]) if len(coded) else []


@pytest.mark.parametrize("switch", ["", "1"])
def test_the_core_pools_never_take_transfer_or_unrelated_rows(corpus, monkeypatch, switch):
    monkeypatch.setenv(CT.TRANSFER_ENV, switch)
    assert core() == [1, 2]
    assert core("persistence_all") == []


def test_rows_without_a_scope_count_as_before(corpus):
    corpus([{k: v for k, v in r.items() if k != "outcome_scope"} for r in ROWS])
    assert core() == [1, 2, 6, 7]


def test_the_transfer_pool_holds_the_transfer_rows_that_can_be_signed(corpus):
    pooled, rows = AM.transfer_results(force=True)
    by_question = {q: sorted(g["contrast"]) for q, g in rows.groupby("question")}
    assert by_question == {"posttest": [3, 4, 7], "persistence": [5]}
    post = pooled[pooled["question"] == "posttest"].set_index("group")["dl_k"].to_dict()
    assert post == {AM.TRANSFER_ALL: 3, "attitude_policy": 2, "metacognition/confidence": 1}


def test_building_the_transfer_pool_leaves_the_core_diagnostics(corpus):
    AM.load_contrasts(verbose=False, force=True)
    before = (list(AM.REFUSED), list(AM.METACOG_DROPPED))
    AM.transfer_results(force=True)
    assert (AM.REFUSED, AM.METACOG_DROPPED) == before


def test_a_refused_core_row_says_why(corpus):
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    reasons = {r["contrast"]: r["reason"] for r in AM.refusals(coded)}
    assert reasons[6].startswith("outcome_scope unrelated")
    assert reasons[7].startswith("outcome_scope transfer")


@pytest.mark.parametrize("name", ["Truth discernment with certainty",
                                  "Confidence in the rumor", "Metacognition"])
def test_the_name_never_decides_what_is_confidence(corpus, name):
    corpus([row(dv_name=name)])
    assert core() == [1]


def test_a_blank_domain_is_not_read_from_the_name(corpus):
    corpus([row(dv_name="decision_confidence", dv_domain=None)])
    assert core() == [1]
    assert AM.DR.resolve_domain("", "S", "decision_confidence") == "other"


@pytest.mark.parametrize("scope", ["transfer", "unrelated"])
def test_outcome_scope_keeps_a_row_out_of_core(corpus, scope):
    corpus([row(dv_name="Confidence in own judgments", dv_domain="other", outcome_scope=scope)])
    assert core() == []


def test_the_gate_lists_unjudged_confidence_names_without_changing_them(corpus, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    import validate_transfer as V

    folder = corpus([row(dv_name="Confidence in the rumor"), row(dv_name="accuracy"),
                     row(dv_name="certainty", outcome_scope="core")])
    assert V.check_names(folder) == [("Study (2020)", "Confidence in the rumor")]
    assert core() == [1, 2, 3]


def test_the_confidence_domain_stays_out_of_core_even_when_coded_core(corpus):
    corpus([row(dv_domain="confidence", outcome_scope="core")])
    assert core() == []


@pytest.mark.parametrize("switch, written", [("1", True), ("", False)])
def test_the_app_product_exists_only_with_the_switch(corpus, monkeypatch, tmp_path, switch, written):
    stale = tmp_path / AM.TRANSFER_PRODUCT
    stale.write_text("question,group\n", encoding="utf-8")
    monkeypatch.setenv(CT.TRANSFER_ENV, switch)
    AM.write_transfer_product(str(tmp_path))
    assert stale.exists() is written
    if written:
        assert "metacognition/confidence" in stale.read_text(encoding="utf-8-sig")


def test_the_command_line_flag_sets_the_switch(monkeypatch):
    monkeypatch.setenv(CT.TRANSFER_ENV, "")
    assert not CT.include_transfer_cli(["x.py"])
    assert CT.include_transfer_cli(["x.py", "--include-transfer"])


def test_the_gate_passes_and_catches_a_leak(corpus, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    import validate_transfer as V

    folder = corpus(ROWS)
    monkeypatch.setattr(V, "FAILS", [])
    assert V.check_pools(folder) == 7
    assert V.FAILS == []
    monkeypatch.setattr(V, "pooled_rows", lambda coded: {("Study (2020)", "S1", 3)})
    V.check_pools(folder)
    assert any("core pools" in f for f in V.FAILS)


def test_the_gate_is_part_of_the_release_gates():
    run = os.path.join(os.path.dirname(__file__), "..", "..", "run_analysis.py")
    with open(run, encoding="utf-8") as fh:
        assert "validate_transfer.py" in fh.read()
