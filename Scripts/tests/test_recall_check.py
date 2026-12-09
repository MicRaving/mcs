"""The Screening tab's Recall check: blind list, own answers, owner results."""

from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import screening_recall_audit as RA  # noqa: E402
from online_shared import protocol  # noqa: E402
from studio_state import S, configure  # noqa: E402
from test_screening_recall import make  # noqa: E402


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    make(root)
    for name in ("Papers", "Text", "Extraction", "Codings", "temp", "Results"):
        (root / name).mkdir(exist_ok=True)
    RA.build(str(root), str(root / "Results"), screener="OG", seed=1, top=10, sample=30,
             also=("C2",))
    previous = S.ROOT
    configure(str(root))
    try:
        from app import app as flask_app

        yield flask_app.test_client(), root
    finally:
        configure(previous)


def _key(root):
    return {r["record_id"]: r for r in RA._read_csv(str(root / "Results" / RA.KEY))}


def test_the_list_is_a_product_with_strata(project):
    _client, root = project
    data = json.loads((root / "Results" / RA.LIST).read_text(encoding="utf-8"))
    assert data["screener"] == "OG" and data["records"]
    assert {r["stratum"] for r in data["records"]} <= {"top", "high", "middle", "low", "only_C2"}
    assert {r["record_id"] for r in data["records"]} == set(_key(root))
    assert (root / "Results" / RA.CHECK).is_file() and (root / "Results" / RA.KEY).is_file()


def test_defaults_are_600_200_and_c2(project):
    assert (RA.TOP, RA.SAMPLE, RA.ALSO) == (200, 600, "C2")


def test_a_screener_sees_no_rank_score_stratum_or_verdict(project):
    client, _root = project
    listed = client.get("/api/recall/list?coder=UXR2").get_json()
    assert listed["available"] and listed["total"] > 20
    assert set(listed["rows"][0]) == {"i", "t", "y", "a", "d"}
    record = client.get(f"/api/recall/record/{listed['rows'][0]['i']}?coder=UXR2").get_json()
    blob = json.dumps(record).lower()
    assert set(record["record"]) == {"record_id", "title", "authors", "year", "doi", "abstract"}
    for word in ("stratum", "rank", "score", "failed", "only_c2"):
        assert word not in blob
    # every person meets the records in an order of their own
    other = client.get("/api/recall/list?coder=AB").get_json()
    mine = [r["i"] for r in listed["rows"]]
    assert sorted(mine) == sorted(r["i"] for r in other["rows"]) and mine != [r["i"] for r in other["rows"]]
    assert mine == [r["i"] for r in client.get("/api/recall/list?coder=UXR2").get_json()["rows"]]


def test_answers_are_the_coders_own_and_leave_everything_else_alone(project):
    client, root = project
    og = (root / "Screening" / "OG.json").read_bytes()
    uid = client.get("/api/recall/list?coder=UXR2").get_json()["rows"][0]["i"]
    post = lambda **kw: client.post("/api/recall/decision", json={"coder": "UXR2", "id": uid, **kw})  # noqa: E731
    assert post(verdict="include", reason="control group in the full text").status_code == 200
    stored = json.loads((root / "Screening" / "recall - UXR2.json").read_text(encoding="utf-8"))
    assert stored[uid]["verdict"] == "include" and stored[uid]["reason"].startswith("control")
    assert (root / "Screening" / "OG.json").read_bytes() == og            # the AI verdict stands
    assert not (root / "Screening" / "UXR2.json").exists()                # no normal screening entry
    status = client.get("/api/recall/status?coder=UXR2").get_json()
    assert status["checked"] == 1
    assert client.get(f"/api/recall/record/{uid}?coder=UXR2").get_json()["decision"]["verdict"] == "include"
    # "no answer" takes it back; nonsense and the screener itself are refused
    assert post(verdict="").status_code == 200
    assert client.get("/api/recall/status?coder=UXR2").get_json()["checked"] == 0
    assert post(verdict="maybe").status_code == 400
    assert client.post("/api/recall/decision", json={"coder": "OG", "id": uid, "verdict": "include"}).status_code == 400
    assert client.post("/api/recall/decision", json={"coder": "UXR2", "id": "nope", "verdict": "include"}).status_code == 400


def test_recall_files_stay_out_of_the_master_the_counts_and_the_agreement(project):
    client, root = project
    uid = client.get("/api/recall/list?coder=UXR2").get_json()["rows"][0]["i"]
    client.post("/api/recall/decision", json={"coder": "UXR2", "id": uid, "verdict": "include"})
    import compile_master
    import agreement_lib

    tags = [t for t, _d in compile_master.screening_decisions(str(root))[0]]
    assert "recall - UXR2" not in tags and not any("recall" in t for t in tags)
    assert not agreement_lib.is_screening_coder("recall - UXR2")
    assert "recall - UXR2.json" not in [os.path.basename(p) for p in agreement_lib._abstract_files()]
    assert "recall - UXR2" not in RA.read_decisions(str(root))


def test_the_protocol_knows_it_as_the_persons_own_file():
    fc = protocol.classify("Screening/recall - AB.json")
    assert (fc.kind, fc.tag, fc.stage) == ("owned", "AB", "abstract")
    assert protocol.classify("Results/screening_recall_list.json").blind_stages == ("abstract",)


def test_results_are_the_estimate_of_the_one_implementation(project):
    client, root = project
    key = _key(root)
    rows = client.get("/api/recall/list?coder=UXR2").get_json()["rows"]
    for row in rows:
        verdict = "include" if row["i"].startswith("near") else "exclude"
        client.post("/api/recall/decision", json={"coder": "UXR2", "id": row["i"], "verdict": verdict})
    d = client.get("/api/recall/results").get_json()
    rater = d["raters"][0]
    assert rater["rater"] == "UXR2" and rater["checked"] == len(rows)
    said = RA.read_recall(str(root / "Screening" / "recall - UXR2.json"))
    expected = RA.evaluate(str(root / "Results"), said, write=False)
    assert rater["estimate"] == expected
    assert rater["estimate"]["strata"]["top"]["misses"] == sum(
        1 for u, r in key.items() if r["stratum"] == "top" and u.startswith("near"))
    assert {c["id"] for c in rater["candidates"]} == {u for u in key if u.startswith("near")}
    assert rater["estimate"]["all_exclusions"]["upper_95"] >= rater["estimate"]["all_exclusions"]["miss_rate"]
    # the command line gives the same numbers, and the list is now kept
    before = (root / "Results" / RA.CHECK).read_bytes()
    assert RA.main(["--root", str(root), "--out", str(root / "Results"), "--evaluate"]) == 0
    assert RA.main(["--root", str(root), "--out", str(root / "Results"), "--top", "3"]) == 0
    assert (root / "Results" / RA.CHECK).read_bytes() == before


def test_only_the_owner_sees_results(project, monkeypatch):
    client, _root = project
    import routes_recall

    monkeypatch.setattr(routes_recall, "_is_owner", lambda: False)
    assert client.get("/api/recall/results").status_code == 403
    assert client.get("/api/recall/status?coder=AB").get_json()["raters"] == []
    assert client.get("/api/recall/list?coder=AB").get_json()["available"] is True


def test_without_a_list_the_check_says_how_to_build_it(project):
    client, root = project
    (root / "Results" / RA.LIST).unlink()
    status = client.get("/api/recall/status?coder=AB").get_json()
    assert status["available"] is False and "screening_recall_audit.py" in status["why"]
    assert client.post("/api/recall/decision", json={"coder": "AB", "id": "x", "verdict": "include"}).status_code == 404
