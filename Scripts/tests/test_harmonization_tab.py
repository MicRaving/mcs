"""The Harmonization tab: what a save writes and what the screen claims.

* a save needs a coder name;
* arm roles reach ``<Key> - conditions.csv`` (the file the analysis reads) and
  close the question; the save can be undone;
* two answers for one column, saved on different days, are both kept;
* the data preview is never another coding route's file;
* "not applicable" and one-sided true/false labels do not let a study count for
  the signal-detection pool.
"""

from __future__ import annotations

import csv
import gzip
import pathlib

import pandas as pd
import pytest

import harmonization_coverage as hc
import suite_common
from studio_state import S, configure, refresh_keys

KEY = "Arms (2024)"
SIDECAR = ("uniform_variable,role,dv_domain,veracity,timepoint,dv_polarity,original_variable,"
           "artifact,item_scope,notes\n"
           "dv_credibility_post,dv,credibility,,,higher_is_better,q1,*,,\n")
WIDE = ("pid,condition,dv_credibility_post,dv_credibility_post_01\n"
        "1,ctl,3,0.5\n2,video,4,0.75\n3,video,5,1\n4,test,1,0\n")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    folder = root / "Datasets" / KEY
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp", "Results"):
        (root / name).mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True)
    (folder / f"{KEY} - harmonized_variables.csv").write_text(SIDECAR, encoding="utf-8")
    with gzip.open(folder / f"{KEY} - harmonized.csv.gz", "wt", encoding="utf-8") as fh:
        fh.write(WIDE)
    (folder / f"{KEY} - conditions - SB.csv").write_text("code,role\nctl,control\n", encoding="utf-8")
    rows, summary = hc.coverage_for_study(KEY, str(folder))
    pd.DataFrame(rows, columns=hc.MATRIX_COLS).to_csv(
        root / "Results" / "harmonization_coverage.csv", index=False)
    pd.DataFrame([summary]).to_csv(
        root / "Results" / "harmonization_coverage_summary.csv", index=False)
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    try:
        from app import app as flask_app

        yield flask_app.test_client(), folder
    finally:
        configure(previous)
        refresh_keys()


def _row(**extra):
    row = {"artifact": "*", "original_variable": "condition", "item_scope": "",
           "status": "confirmed"}
    row.update(extra)
    return row


def _roles(**roles):
    return [_row(item_scope=f"S3:{code}", slot_fix="S3",
                 evidence='{"code":"%s","role":"%s"}' % (code, role))
            for code, role in roles.items()]


def _save(client, rows, coder="UXH"):
    return client.post(f"/api/assignments/{KEY}", json={"coder": coder, "assignments": rows})


def _csv(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _gap_slots(client):
    return [c["slot"] for c in client.get(f"/api/gapwalk/{KEY}").get_json()["queue"]]


@pytest.mark.parametrize("coder", ["", "   ", " . "])
def test_a_save_without_a_coder_is_refused_and_writes_nothing(project, coder):
    client, folder = project
    resp = _save(client, _roles(ctl="control"), coder=coder)
    assert resp.status_code == 400
    assert resp.get_json()["need_coder"] is True
    assert not (folder / f"{KEY} - variable_assignments.csv").exists()
    assert not (folder / f"{KEY} - conditions.csv").exists()


def test_the_role_card_lists_every_group_value_of_the_table(project):
    client, _folder = project
    queue = client.get(f"/api/gapwalk/{KEY}").get_json()["queue"]
    card = next(c for c in queue if c["slot"] == "S3")
    assert [(o["code"], o["n"]) for o in card["answer"]["observed"]] == [
        ("ctl", 1), ("test", 1), ("video", 2)]


def test_arm_roles_reach_the_file_the_analysis_reads_and_can_be_undone(project):
    client, folder = project
    assert "S3" in _gap_slots(client)
    body = _save(client, _roles(ctl="control", video="intervention", test="not_an_arm")).get_json()
    assert body["ok"] is True, body

    suite_common.CONDITION_MAP_CACHE.clear()
    assert suite_common.load_condition_map(str(folder), KEY) == {
        ("*", "ctl"): "control", ("*", "video"): "intervention", ("*", "test"): "other"}
    assert "S3" not in _gap_slots(client)

    undone = client.post(f"/api/assignments/{KEY}/undo", json={"token": body["undo_token"]})
    assert undone.status_code == 200, undone.get_json()
    assert not (folder / f"{KEY} - conditions.csv").exists()
    assert not (folder / f"{KEY} - variable_assignments.csv").exists()
    assert "S3" in _gap_slots(client)


def test_an_existing_arm_file_keeps_its_other_rows_and_columns(project):
    client, folder = project
    path = folder / f"{KEY} - conditions.csv"
    path.write_text("code,role,note,artifact\nold,other,keep me,*\nctl,,,*\n", encoding="utf-8")
    assert _save(client, _roles(ctl="control")).status_code == 200
    rows = {r["code"]: r for r in _csv(path)}
    assert rows["old"]["note"] == "keep me" and rows["old"]["role"] == "other"
    assert rows["ctl"]["role"] == "control"


def test_undo_is_refused_once_the_files_changed_again(project):
    client, folder = project
    token = _save(client, _roles(ctl="control")).get_json()["undo_token"]
    path = folder / f"{KEY} - conditions.csv"
    path.write_text("code,role\nctl,intervention\n", encoding="utf-8")
    resp = client.post(f"/api/assignments/{KEY}/undo", json={"token": token})
    assert resp.status_code == 409
    assert "intervention" in path.read_text(encoding="utf-8")


def test_a_second_answer_for_a_column_keeps_the_first(project):
    client, folder = project
    assert _save(client, [_row(original_variable="q1", timepoint="post")]).status_code == 200
    assert _save(client, [_row(original_variable="q1", role="na",
                               slot_fix="na:S6")]).status_code == 200
    (row,) = _csv(folder / f"{KEY} - variable_assignments.csv")
    assert (row["timepoint"], row["role"], row["slot_fix"]) == ("post", "na", "na:S6")
    rows, _summary = hc.coverage_for_study(KEY, str(folder))
    status = {(r["slot"], r["target"]): r["status"] for r in rows}
    assert status[("S6", "dv_credibility_post")] == "na"
    assert status[("S7", "dv_credibility_post")] == "confirmed"


def test_not_applicable_closes_the_question_but_still_blocks_the_pool(project):
    client, folder = project
    rows = [_row(item_scope="S3", slot_fix="S3", role="na"),
            _row(item_scope="S6cell", slot_fix="S6cell", role="na")]
    assert _save(client, rows).status_code == 200
    matrix, summary = hc.coverage_for_study(KEY, str(folder))
    status = {r["slot"]: r["status"] for r in matrix}
    assert status["S3"] == "na" and status["S6cell"] == "na"
    assert summary["blocks_sdt"] == 1
    # a decision about the study never marks a variable's own slots
    assert status["S6"] != "na"


def test_a_one_sided_true_false_cell_blocks_signal_detection(project):
    _client, folder = project
    side = folder / f"{KEY} - harmonized_variables.csv"
    side.write_text(SIDECAR.replace("credibility,,,", "credibility,false,,"), encoding="utf-8")
    (folder / f"{KEY} - conditions.csv").write_text(
        "code,role\nctl,control\nvideo,intervention\n", encoding="utf-8")
    _rows, summary = hc.coverage_for_study(KEY, str(folder))
    assert summary["S3"] == "filled" and summary["S6cell"] == "partial"
    assert summary["blocks_sdt"] == 1


def test_the_preview_is_the_data_never_another_routes_file(project):
    client, _folder = project
    preview = client.get(f"/api/rawvar/{KEY}").get_json()["dataset_preview"]
    assert preview["file"] == f"{KEY} - harmonized.csv.gz"
    assert preview["n_rows"] == 4


def test_the_list_counts_ten_slots_and_one_true_false_number(project):
    client, _folder = project
    data = client.get("/api/coverage?lite=1").get_json()
    assert len(data["ui_slots"]) == 10
    (study,) = data["studies"]
    assert study["needs_na_verdict"] == 1
    assert data["audit"]["needs_veracity"] == data["counts"]["needs_na_verdict"] == 1
    assert "open_slots" not in study


def test_a_dataset_is_listed_when_the_coverage_products_are_missing(project):
    client, _folder = project
    results = pathlib.Path(S.ROOT) / "Results"
    for name in ("harmonization_coverage.csv", "harmonization_coverage_summary.csv"):
        (results / name).unlink()
    data = client.get("/api/coverage?lite=1").get_json()
    row = next(s for s in data["studies"] if s["study_key"] == KEY)
    assert row["has_dataset"] is True and row["unchecked"] is True
    assert data["warning"] and data["funnel"]["pools"] == {
        "sdt": 0, "did": 0, "any": 0, "exclusions_on": 0, "datasets": 1, "unchecked": 1}
    # opening it checks that study
    assert "S3" in _gap_slots(client)


def test_a_dataset_newer_than_the_products_is_not_called_paper_only(project):
    client, folder = project
    new = folder.parent / "New (2025)"
    new.mkdir()
    (new / "New (2025) - harmonized_variables.csv").write_text(SIDECAR, encoding="utf-8")
    (folder.parent / "Only sources (2020)").mkdir()
    data = client.get("/api/coverage?lite=1").get_json()
    rows = {s["study_key"]: s for s in data["studies"]}
    assert rows["New (2025)"]["unchecked"] is True and rows["New (2025)"]["has_dataset"]
    assert not rows[KEY].get("unchecked") and "Only sources (2020)" not in rows
    assert data["warning"] == ""
