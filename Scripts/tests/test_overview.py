"""The "Project overview": counts, people against AI routes, and what needs a person."""

from __future__ import annotations

import json
import time

import openpyxl
import pytest

import overview
from studio_state import S, configure, refresh_keys


def _json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "Fulltext",
                 "Datasets", "Reproduction", "Results", "Project", "temp"):
        (root / name).mkdir(parents=True)
    keys = ["A (2020)", "B (2021)", "C (2022)"]
    for key in keys:
        (root / "Text" / f"{key}.txt").write_text("x", encoding="utf-8")
    _json(root / "Extraction" / "A (2020).json",
          [{"DV_Metrics": [{"eligible_primary": 1}, {"eligible_primary": 0}]}])
    _json(root / "Extraction" / "B (2021).json", [{"DV_Metrics": [{"eligible_primary": 1}]}])
    for tag in ("DS", "MM", "ROBOT", "AB", "CD"):
        _json(root / "Codings" / f"A (2020) - {tag}.json", [{}])
    _json(root / "Codings" / "B (2021) - AB.json", [{}])
    _json(root / "Codings" / "B (2021) - assignments - AB.json", [{}])
    _json(root / "Project" / "project.json", {"ai_tags": ["robot"]})
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["an", "title", "C1_verdict", "C2_verdict", "C3_verdict", "C4_verdict",
               "Fulltext_Verdict"])
    ws.append(["1", "in", "Yes", "Yes", "Yes", "Yes", "Include"])
    ws.append(["2", "out", "No", "Yes", "Yes", "Yes", None])
    ws.append(["3", "open", None, None, None, None, None])
    ws.append(["4", "In", "Yes", "Yes", "Yes", "Yes", None])       # the same report as 1
    wb.save(root / "master_dataset.xlsx")
    _json(root / "Screening" / "AB.json",
          {"2": {"criteria": {c: {"verdict": "No"} for c in ("C1", "C2", "C3", "C4")}}})
    for key in ("A (2020)", "B (2021)"):
        (root / "Datasets" / key).mkdir()
    (root / "Datasets" / "A (2020)" / "A (2020) - harmonized_variables.csv").write_text("x\n", encoding="utf-8")
    (root / "Datasets" / "C (2022)").mkdir()           # a stub: not a dataset
    (root / "Datasets" / "C (2022)" / "SOURCE - retrieval.md").write_text("x", encoding="utf-8")
    (root / "Datasets" / "B (2021)" / "B (2021) - dataset.sav").write_bytes(b"x")
    (root / "Reproduction" / "A (2020).md").write_text("ok", encoding="utf-8")
    (root / "Results" / "human_decisions_review.csv").write_text(
        "study_key,decision\nA,\nB,approve\nC,\n", encoding="utf-8")
    _json(root / "Results" / "gate_results.json",
          {"ts": "2026-01-02T03:04:05", "gates": {"parity": False, "scheme": True}})
    (root / "Results" / "possible_duplicate_trials.csv").write_text(
        "key_a,key_b\nA,B\nA,C\nB,C\n", encoding="utf-8")
    (root / "Results" / "duplicate_trial_decisions.csv").write_text(
        "key_a,key_b,verdict\nB,A,SAME TRIAL\nA,C,CONTESTED\n", encoding="utf-8")
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    try:
        yield root
    finally:
        configure(previous)
        refresh_keys()


def test_the_numbers_and_people_against_ai(project):
    d = overview.compute(str(project))
    assert d["abstracts"] == {"records": 4, "reports": 3, "screened": 2, "excluded": 1,
                              "human": 1}
    assert d["fulltext"]["included"] == 1 and d["fulltext"]["assessed"] == 1
    assert d["coding"] == {"papers": 3, "coded": 2, "primary": 2}
    # DS, MM and the project's own "robot" are not people; the draft file is no coder
    assert d["second"] == {"papers": 2, "double": 1, "single": 1, "coders": {"AB": 2, "CD": 1}}
    assert d["harmonization"]["datasets"] == 2 and d["harmonization"]["mapped"] == 1
    assert d["reproduction"] == {"datasets": 1, "reports": 1}
    assert d["analysis"] == {"ran": "", "changed": 0, "outdated": False, "elsewhere": False}
    assert {n["id"]: n["n"] for n in d["needs"]} == {"decisions": 2, "gates": 1, "duplicates": 2}


def test_codings_changed_after_the_last_run_are_out_of_date(project):
    import os

    (project / "Results" / "metaanalysis.xlsx").write_bytes(b"x")
    os.utime(project / "Results" / "metaanalysis.xlsx", (time.time() - 100, time.time() - 100))
    out = overview.compute(str(project))["analysis"]
    assert out["outdated"] is True and out["changed"] == 2


def test_the_route_answers_at_once_and_counts_behind(project):
    from app import app as flask_app

    client = flask_app.test_client()
    first = client.get("/api/overview").get_json()
    assert first["project"]["name"] == "proj"
    for _ in range(200):
        out = client.get("/api/overview").get_json()
        if not out["computing"]:
            break
        time.sleep(0.05)
    assert out["data"]["coding"]["coded"] == 2 and not out["error"]
    # the next start shows the last numbers immediately
    overview._reset()
    again = client.get("/api/overview").get_json()
    assert again["data"]["coding"]["coded"] == 2


def test_curated_stages_follow_the_prisma_rules(project):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["an", "title", "doi", "Effective_Verdict"])
    ws.append(["1", "in", "10.1000/a", "Include"])
    ws.append(["9", "in again", "10.1000/a", "Abstract excluded"])     # same report
    ws.append(["2", "out", "", "Abstract excluded"])
    ws.append(["3", "dropped", "", "Exclude"])
    ws.append(["4", "new", "", "Unscreened"])
    wb.save(project / "master_dataset.xlsx")
    d = overview.compute(str(project))
    assert d["abstracts"] == {"records": 5, "reports": 4, "screened": 3, "excluded": 1,
                              "human": 1}
    assert d["fulltext"] == {"assessed": 2, "included": 1, "excluded": 1, "human": 0,
                             "expected": 2}
