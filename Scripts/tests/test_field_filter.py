"""The paper list's "filter by any field": levels, counts and Blind mode."""

from __future__ import annotations

import json
import os

import pytest

import field_index
from studio_state import S, configure, refresh_keys


def _write(path, records):
    path.write_text(json.dumps(records), encoding="utf-8")


@pytest.fixture
def client(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "temp"):
        (root / name).mkdir(parents=True)
    for key in ("A (2020)", "B (2021)", "C (2022)"):
        (root / "Text" / f"{key}.txt").write_text("x", encoding="utf-8")
    _write(root / "Extraction" / "A (2020).json", [
        {"Setting": 1, "Intervention_Type": ["debunking", "warning"], "DV_Metrics": [
            {"dv_domain": "credibility"}, {"dv_domain": "sharing"}]}])
    _write(root / "Extraction" / "B (2021).json", [
        {"Setting": 2, "Intervention_Type": [], "DV_Metrics": [{"dv_domain": "sharing"}]},
        {"Setting": 2, "Interventions": [{"id": 1, "overrides": {"Setting": 1}}]}])
    _write(root / "Codings" / "B (2021) - ME.json", [{"Setting": 3, "DV_Metrics": []}])
    _write(root / "Codings" / "C (2022) - OTHER.json", [{"Setting": 4}])
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    try:
        from app import app as flask_app

        yield flask_app.test_client(), root
    finally:
        configure(previous)
        refresh_keys()


def _levels(client, **query):
    resp = client.get("/api/filter/levels", query_string=query)
    assert resp.status_code == 200, resp.get_json()
    return {l["value"]: l["keys"] for l in resp.get_json()["levels"]}


def test_study_and_result_levels(client):
    c, _root = client
    assert _levels(c, field="Setting") == {
        "1": ["A (2020)", "B (2021)"], "2": ["B (2021)"]}       # the arm override counts
    assert _levels(c, field="Intervention_Type") == {
        "debunking": ["A (2020)"], "warning": ["A (2020)"], "": ["B (2021)"]}
    assert _levels(c, field="dv_domain", kind="result") == {
        "sharing": ["A (2020)", "B (2021)"], "credibility": ["A (2020)"]}
    assert c.get("/api/filter/levels").status_code == 400


def test_blind_mode_counts_only_the_coders_own_files(client):
    c, _root = client
    assert _levels(c, field="Setting", source="own", coder="ME") == {"3": ["B (2021)"]}
    assert _levels(c, field="Setting", source="own", coder="NOBODY") == {}
    assert c.get("/api/filter/levels?field=Setting&source=own").status_code == 400


def test_only_changed_files_are_read_again(client, monkeypatch):
    c, root = client
    _levels(c, field="Setting")
    read = []
    original = field_index._read
    monkeypatch.setattr(field_index, "_read", lambda p: read.append(os.path.basename(p)) or original(p))
    _levels(c, field="Setting")
    _levels(c, field="dv_domain", kind="result")
    assert read == []
    _write(root / "Extraction" / "A (2020).json", [{"Setting": 99}])
    assert "99" in _levels(c, field="Setting")
    assert read == ["A (2020).json"]


def test_filtering_writes_nothing(client):
    c, root = client
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*.json")}
    _levels(c, field="Setting", source="own", coder="ME")
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*.json")} == before
