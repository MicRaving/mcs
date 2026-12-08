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


def _renamed(http, old, new):
    """Save the draft with one stored name changed, as the editor does."""
    draft = http.get("/api/scheme").get_json()
    next(f for f in draft["fields"] if f["name"] == old)["name"] = new
    return http.put(f"/api/scheme?renamed={old}", json=draft)


@pytest.mark.parametrize("folder, name, record", [
    ("Extraction", "A (2020).json", {"Setting": 1}),
    ("Codings", "A (2020) - XY.json", {"Setting": 1}),
    ("Codings", "A (2020) - XY.json", {"Interventions": [{"overrides": {"Setting": 2}}]}),
    ("Codings", "A (2020) - XY.json", {"Interventions": [{"Setting": 2}]}),
])
def test_a_stored_name_with_answers_cannot_be_renamed(client, folder, name, record):
    http, root, scheme_dir = client
    _write(root / folder / name, [record])
    before = (scheme_dir / "scheme.json").read_text(encoding="utf-8")
    assert http.get("/api/scheme/usage").get_json()["fields"]["Setting"]["locked"] is True
    answer = _renamed(http, "Setting", "Place")
    assert answer.status_code == 409 and answer.get_json()["stranded"] == ["Setting"]
    assert (scheme_dir / "scheme.json").read_text(encoding="utf-8") == before


def test_a_stored_name_without_answers_can_be_renamed(client):
    http, root, _ = client
    # the key is there but empty, and another field is answered
    _write(root / "Codings" / "A (2020) - XY.json",
           [{"Setting": None, "Cues": ["a"], "DV_Metrics": [{"yi": 1}]}])
    fields = http.get("/api/scheme/usage").get_json()["fields"]
    assert fields["Setting"]["locked"] is False
    assert fields["Cues"]["locked"] is True and fields["yi"]["locked"] is True
    assert _renamed(http, "Setting", "Place").status_code == 200
    saved = http.get("/api/scheme").get_json()
    assert saved["fields"][0]["name"] == "Place"
    assert "Place" not in (saved.get("field_aliases") or {})


def test_a_coding_file_that_cannot_be_read_blocks_renaming(client):
    http, root, _ = client
    (root / "Codings" / "A (2020) - XY.json").write_text("[{", encoding="utf-8")
    data = http.get("/api/scheme/usage").get_json()
    assert data["totals"]["unread"] == 1
    assert data["fields"]["Setting"]["locked"] is True
    assert _renamed(http, "Setting", "Place").status_code == 409


def _moved(draft, name, to):
    """Move one field of a draft, as "Where it belongs" does."""
    buckets = {"study": draft["fields"], "row": draft["metrics"]["fields"],
               "module": draft["modules"]["m"]["fields"]}
    for bucket in buckets.values():
        for field in list(bucket):
            if field["name"] == name:
                bucket.remove(field)
                field["scope"] = {"row": "metric"}.get(to, to)
                field["module"] = "m" if to == "module" else None
                field["group"] = {"study": "Study", "row": "DV_Metrics", "module": "m"}[to]
                buckets[to].append(field)
                return draft
    raise AssertionError(name)


# every coding file below answers the field being moved
ANSWERS = [{"Setting": 1, "Module_Only_Field": "x", "DV_Metrics": [{"yi": 0.5}]}]


@pytest.mark.parametrize("name, to", [
    ("Setting", "row"), ("Module_Only_Field", "row"), ("yi", "study"), ("yi", "module")])
def test_a_used_field_cannot_change_level(client, name, to):
    http, root, scheme_dir = client
    _write(root / "Codings" / "A (2020) - XY.json", ANSWERS)
    before = (scheme_dir / "scheme.json").read_text(encoding="utf-8")
    answer = http.put("/api/scheme", json=_moved(http.get("/api/scheme").get_json(), name, to))
    assert answer.status_code == 409 and answer.get_json()["stranded"] == [name]
    assert (scheme_dir / "scheme.json").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("name, to", [("Setting", "module"), ("Module_Only_Field", "study")])
def test_a_used_field_may_move_within_the_experiment(client, name, to):
    http, root, _ = client
    _write(root / "Extraction" / "A (2020).json", ANSWERS)
    assert http.put("/api/scheme", json=_moved(http.get("/api/scheme").get_json(), name, to)).status_code == 200
    assert http.get("/api/scheme/usage").get_json()["fields"][name]["n"] == 1


@pytest.mark.parametrize("layer", ["outcome", "contrast", "numbers", "detail", None])
def test_a_used_row_field_may_change_its_place_in_the_row(client, layer):
    http, root, _ = client
    _write(root / "Extraction" / "A (2020).json", ANSWERS)
    draft = http.get("/api/scheme").get_json()
    draft["metrics"]["fields"][0]["layer"] = layer
    assert http.put("/api/scheme", json=draft).status_code == 200


def test_an_unused_field_may_change_level_and_unreadable_files_block_it(client):
    http, root, _ = client
    draft = http.get("/api/scheme").get_json()
    broken = root / "Codings" / "A (2020) - XY.json"
    broken.write_text("[{", encoding="utf-8")
    assert http.put("/api/scheme", json=_moved(draft, "Setting", "row")).status_code == 409
    broken.unlink()
    assert http.put("/api/scheme", json=draft).status_code == 200


def test_restoring_a_version_does_not_move_a_used_field(client):
    http, root, scheme_dir = client
    draft = http.get("/api/scheme").get_json()
    assert http.put("/api/scheme", json=_moved(draft, "Setting", "row")).status_code == 200
    version = http.get("/api/scheme/history").get_json()["versions"][0]["name"]
    _write(root / "Codings" / "A (2020) - XY.json", [{"DV_Metrics": [{"Setting": 1}]}])
    before = (scheme_dir / "scheme.json").read_text(encoding="utf-8")
    answer = http.post(f"/api/scheme/history/{version}/restore")
    assert answer.status_code == 409 and answer.get_json()["stranded"] == ["Setting"]
    assert (scheme_dir / "scheme.json").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("op, value, words", [
    ("equals", 3, "status equals 3"),
    ("equals", 0, "status equals 0"),
    ("not_equals", "x", "status does not equal x"),
    ("in", [1, 2], "status is one of 1, 2"),
    ("not_in", ["a"], "status is none of a"),
    ("contains", "other", "status includes other"),
    ("not_empty", None, "status has a value"),
    ("empty", None, "status is empty"),
    ("gt", 1, "status is greater than 1"),
    ("gte", 1, "status is at least 1"),
    ("lt", 1, "status is less than 1"),
    ("lte", 1, "status is at most 1"),
])
def test_conditions_read_as_sentences_in_the_prompt(op, value, words):
    import scheme_export

    assert set(scheme_export.CONDITION_WORDS) == set(scheme_lib.CONDITION_OPS)
    condition = {"field": "status", "op": op, "value": value}
    scheme = scheme_lib.normalise_scheme({"groups": [{"name": "Study"}], "fields": [
        {"name": "status", "group": "Study"},
        {"name": "url", "group": "Study", "show_if": condition, "required_if": condition}]})
    prompt = scheme_export.scheme_to_prompt(scheme)
    assert f"Code only if {words}." in prompt
    assert f"(required if {words})" in prompt

