"""The Scheme tab's routes: field usage, prompts, versions and saving.

Everything runs on a temporary project with a temporary scheme library, so the
repository's own scheme is never written.
"""

from __future__ import annotations

import json
import os

import pytest

import project_context
import scheme_lib
from studio_state import S, configure, refresh_keys

SCHEME = {
    "id": "t", "name": "t", "label": "Test",
    "groups": [{"name": "Study", "label": "Study"}],
    "fields": [
        {"name": "Setting", "group": "Study", "type": "integer", "editor": "select",
         "options": [{"value": 1, "label": "Lab"}, {"value": 2, "label": "Online"}]},
        {"name": "Cues", "group": "Study", "type": "list", "editor": "multiselect",
         "vocab": ["a", "b"], "controlled_values": ["a", "b"]},
    ],
    "metrics": {"enabled": True, "group": "DV_Metrics", "fields": [
        {"name": "yi", "type": "number", "editor": "number", "role": "yi"}]},
    "modules": {"m": {"label": "Module M", "fields": [
        {"name": "Module_Only_Field", "label": "Only in the module"}]}},
    "rules": {"weight": 5.0},
}


def _write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    library = tmp_path / "library"
    monkeypatch.setattr(project_context, "_beside_schemes_dir", lambda: str(library))
    monkeypatch.setenv("CODING_STUDIO_SCHEMES", str(tmp_path / "user-library"))
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    _write(library / "t" / "scheme.json", scheme_lib.normalise_scheme(SCHEME))
    _write(library / "t" / "criteria.json", {"version": 1, "abstract": [], "fulltext": []})
    _write(root / "Project" / "project.json", {"id": "p", "scheme": "t", "criteria": "t"})
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    project_context.invalidate()
    from app import app as flask_app
    try:
        yield flask_app.test_client(), root, library / "t"
    finally:
        configure(previous)
        refresh_keys()
        project_context.invalidate()


def test_usage_counts_corpus_rows_overrides_and_coder_files(client):
    http, root, _ = client
    _write(root / "Extraction" / "A (2020).json", [
        {"Setting": 1, "Cues": ["a", "b"], "DV_Metrics": [{"yi": 0.2}, {"yi": None}]},
        {"Setting": None, "Interventions": [{"overrides": {"Setting": 2}}], "DV_Metrics": []},
    ])
    _write(root / "Codings" / "A (2020) - XY.json", [{"Setting": 2, "DV_Metrics": [{"yi": 1}]}])
    _write(root / "Codings" / "A (2020) - harmonizer - XY.json", [{"Setting": 1}])
    data = http.get("/api/scheme/usage").get_json()
    setting = data["fields"]["Setting"]
    assert (setting["n"], setting["values"]) == (2, {"1": 1, "2": 1})
    assert (setting["coder_n"], setting["coder_files"]) == (1, 1)
    assert data["fields"]["Cues"]["values"] == {"a": 1, "b": 1}
    yi = data["fields"]["yi"]
    assert (yi["unit"], yi["n"], yi["range"]) == ("results", 1, [0.2, 0.2, 0.2])
    assert data["totals"]["experiments"] == 2 and data["totals"]["results"] == 2


def test_the_copied_prompt_includes_module_fields_of_the_draft(client):
    http, _, _ = client
    draft = http.get("/api/scheme").get_json()
    draft["modules"]["m"]["fields"][0]["label"] = "Edited in the draft"
    data = http.post("/api/scheme/prompt", json={"scheme": draft}).get_json()
    assert "Module_Only_Field" in data["prompt"] and "Edited in the draft" in data["prompt"]
    line = http.post("/api/scheme/prompt-line",
                     json={"scheme": draft, "name": "Module_Only_Field"}).get_json()
    assert "Edited in the draft" in line["line"]


def test_saving_changes_only_what_was_edited(client):
    http, _, folder = client
    before = json.loads((folder / "scheme.json").read_text(encoding="utf-8"))
    draft = http.get("/api/scheme").get_json()
    draft["rules"]["weight"] = 5                     # what a browser sends back
    draft["fields"][0]["label"] = "Where"
    assert http.put("/api/scheme", json=draft).status_code == 200
    text = (folder / "scheme.json").read_text(encoding="utf-8")
    after = json.loads(text)
    assert '"weight": 5.0' in text
    before["fields"][0]["label"] = "Where"
    assert after == before


def test_restore_keeps_every_version(client, monkeypatch):
    http, _, folder = client
    monkeypatch.setattr(project_context, "HISTORY_LIMIT", 2)
    original = (folder / "scheme.json").read_text(encoding="utf-8")
    for label in ("one", "two"):
        draft = http.get("/api/scheme").get_json()
        draft["label"] = label
        assert http.put("/api/scheme", json=draft).status_code == 200
    versions = http.get("/api/scheme/history").get_json()["versions"]
    assert len(versions) == 2
    oldest = versions[-1]["name"]
    shown = http.get(f"/api/scheme/history/{oldest}").get_json()
    assert shown["kind"] == "scheme" and shown["document"]["label"] == "Test"
    assert http.post(f"/api/scheme/history/{oldest}/restore").status_code == 200
    assert http.get("/api/scheme").get_json()["label"] == "Test"
    assert json.loads((folder / "scheme.json").read_text(encoding="utf-8")) == json.loads(original)
    # the replaced version was added and none was removed, limit or not
    names = os.listdir(folder / "history")
    assert len([n for n in names if n.startswith("scheme-")]) == 3


def test_history_refuses_other_files(client):
    http, _, _ = client
    for name in ("project.json", "scheme-..json", "scheme-20200101-000000.json"):
        assert http.get(f"/api/scheme/history/{name}").status_code == 404
        assert http.post(f"/api/scheme/history/{name}/restore").status_code == 404
