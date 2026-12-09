"""The coding form's schema comes from the active scheme.

The form reads the v3.1 shape (``GET /api/schema``).  The scheme decides which
fields exist, where they sit and which modules list them; the old
``schema.json`` only supplies what a scheme cannot hold (some names are used in
several modules, each with its own wording).
"""

from __future__ import annotations

import copy
import json
import os

import pytest

import scheme_lib as SL
import scheme_legacy
import studio_lib

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(SCRIPTS, "coding_web")


def _read(*parts):
    with open(os.path.join(WEB, *parts), encoding="utf-8") as fh:
        return json.load(fh)


LEGACY = _read("schema.json")


@pytest.fixture
def scheme():
    return SL.normalise_scheme(_read("Schemes", "misinformation", "scheme.json"))


def _form(scheme):
    """What ``studio_lib.legacy_schema_document`` serves for ``scheme``."""
    legacy = copy.deepcopy(LEGACY)
    doc = studio_lib.legacy_schema_view(scheme)
    studio_lib._restore_module_membership(doc, legacy, scheme)
    studio_lib._restore_legacy_field_detail(doc, legacy, scheme)
    return doc


def _names(fields):
    return [f["name"] for f in fields]


def _field(fields, name):
    return next(f for f in fields if f["name"] == name)


def _modules_of(doc, name):
    return [k for k, m in doc["modules"].items() if name in _names(m["fields"])]


def _new(name, group, scope, **extra):
    return SL.normalise_field(dict({"name": name, "nullable": True}, **extra), group, scope)


def _take(scheme, name):
    for bucket in [scheme["fields"], scheme["metrics"]["fields"]] + [
            m["fields"] for m in scheme["modules"].values()]:
        for field in bucket:
            if field["name"] == name:
                bucket.remove(field)
                return field
    raise AssertionError(name)


def test_the_campaign_scheme_renders_the_same_fields_in_the_same_places(scheme):
    doc = _form(scheme)
    assert set(LEGACY["groups"]) <= set(doc["groups"])
    assert _names(doc["common_fields"]) == _names(LEGACY["common_fields"])
    assert _names(doc["dv_fields"]) == _names(LEGACY["dv_fields"])
    assert list(doc["modules"]) == list(LEGACY["modules"])
    for key, mod in LEGACY["modules"].items():
        got = doc["modules"][key]["fields"]
        assert _names(got) == _names(mod["fields"]), key
        for old, new in zip(mod["fields"], got):
            for attr in ("label", "description", "type", "options", "editor"):
                if attr == "options" and not old.get(attr):
                    continue            # the scheme adds display names to tags
                assert (new.get(attr) or None) == (old.get(attr) or None), (key, old["name"], attr)
    assert "group_labels" not in doc


def test_the_later_added_fields_sit_where_the_scheme_puts_them(scheme):
    doc = _form(scheme)
    for name, layer, advanced in (("outcome_scope", "outcome", False),
                                  ("effect_standardiser", "detail", False),
                                  ("prepost_r", "numbers", True)):
        field = _field(doc["dv_fields"], name)
        assert (field["layer"], field["advanced"]) == (layer, advanced), name


def test_only_the_internal_fields_are_left_out(scheme):
    doc = _form(scheme)
    shown = set(_names(doc["common_fields"])) | set(_names(doc["dv_fields"]))
    for mod in doc["modules"].values():
        shown.update(_names(mod["fields"]))
    missing = {f["name"] for f in SL.all_fields(scheme)} - shown
    assert missing == {"Fully_Within", "source_span"}
    assert missing <= scheme_legacy.INTERNAL_FIELDS
    # the other internal fields are the ones the form already hides by flag
    for name in scheme_legacy.INTERNAL_FIELDS - missing:
        field = next(f for f in SL.all_fields(scheme) if f["name"] == name)
        assert field["coder"].get("form") == "hide", name


def test_fields_added_in_the_scheme_reach_the_form(scheme):
    scheme["groups"].append({"name": "Extra", "label": "Extra questions", "show_if": None})
    scheme["fields"].append(_new("study_added", "Extra", "study"))
    scheme["metrics"]["fields"].append(_new(
        "row_added", "DV_Metrics", "metric", type="number", editor="number", layer="numbers"))
    scheme["modules"]["friction"]["fields"].append(_new("module_added", "friction", "module"))
    doc = _form(scheme)
    study = _field(doc["common_fields"], "study_added")
    assert (study["group"], study["type"]) == ("Extra", "string|null")
    assert "Extra" in doc["groups"] and doc["group_labels"] == {"Extra": "Extra questions"}
    row = _field(doc["dv_fields"], "row_added")
    assert (row["layer"], row["group"]) == ("numbers", doc["dv_fields"][0]["group"])
    assert _modules_of(doc, "module_added") == ["friction"]
    assert _names(doc["modules"]["friction"]["fields"])[-1] == "module_added"


def test_a_renamed_field_reaches_the_form(scheme):
    field = _field(scheme["modules"]["friction"]["fields"],
                   scheme["modules"]["friction"]["fields"][0]["name"])
    old = field["name"]
    field["name"] = "renamed_one"
    doc = _form(scheme)
    assert _modules_of(doc, "renamed_one") == ["friction"] and _modules_of(doc, old) == []


def test_the_scheme_decides_the_module_and_the_order(scheme):
    moved = _take(scheme, "Technique_Count")          # inoculation -> study
    moved.update(scope="study", module=None, group="Sample")
    scheme["fields"].append(moved)
    other = _take(scheme, "Forewarning_Explicitness")  # inoculation -> friction
    other.update(scope="module", module="friction", group="friction")
    scheme["modules"]["friction"]["fields"].insert(0, other)
    doc = _form(scheme)
    assert _modules_of(doc, "Technique_Count") == []
    assert _field(doc["common_fields"], "Technique_Count")["group"] == "Sample"
    assert _modules_of(doc, "Forewarning_Explicitness") == ["friction"]
    assert _names(doc["modules"]["friction"]["fields"])[0] == "Forewarning_Explicitness"


def test_a_name_used_in_several_modules_keeps_them(scheme):
    # Search_Task has no choices, so only schema.json knows it is also in sourcing
    assert _modules_of(_form(scheme), "Search_Task") == ["lateral_reading_and_verification", "sourcing"]
    moved = _take(scheme, "Search_Task")
    moved.update(scope="module", module="friction", group="friction")
    scheme["modules"]["friction"]["fields"].append(moved)
    assert _modules_of(_form(scheme), "Search_Task") == ["friction", "sourcing"]
    _take(scheme, "Search_Task")
    assert _modules_of(_form(scheme), "Search_Task") == []


def test_new_wording_of_a_shared_field_shows_in_every_module(scheme):
    name = "Correction_Source"
    before = _modules_of(_form(scheme), name)
    owner = next(f for f in SL.all_fields(scheme) if f["name"] == name)
    owner["label"] = "Who corrects"
    doc = _form(scheme)
    assert len(before) == 3 and _modules_of(doc, name) == before
    for key in before:
        assert _field(doc["modules"][key]["fields"], name)["label"] == "Who corrects"
