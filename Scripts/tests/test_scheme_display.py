"""The optional result-row display properties: ``layer`` and ``advanced``.

A scheme field may carry two OPTIONAL display properties that tell the coding
form how to lay out a result (DV) row:

* ``layer``    - ``outcome`` | ``contrast`` | ``numbers`` | ``detail``
* ``advanced`` - the form folds the field away behind "More" by default

They are display data only: no stored coding changes.  The properties are
optional, so a scheme written before they existed (or by another project)
stays valid, and the normaliser must not crash on a scheme that omits them.
"""

from __future__ import annotations

import json
import os
import sys

import dv_row_layout as DRL
import scheme_legacy
import scheme_lib as SL

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
LEGACY_PATH = os.path.join(SCRIPTS, "coding_web", "schema.json")
STORED_SCHEME_PATH = os.path.join(SCRIPTS, "coding_web", "Schemes",
                                  "misinformation", "scheme.json")


def _legacy():
    with open(LEGACY_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _codes(problems, level=None):
    return {p["code"] for p in problems if level is None or p["level"] == level}


# --------------------------------------------------------------------------- #
# normalise_field
# --------------------------------------------------------------------------- #

def test_normalise_defaults_when_absent():
    field = SL.normalise_field({"name": "dv_name"}, "DV_Metrics", "metric")
    assert field["layer"] is None
    assert field["advanced"] is False


def test_normalise_keeps_a_known_layer():
    for layer in SL.FIELD_LAYERS:
        field = SL.normalise_field({"name": "x", "layer": layer}, "G", "metric")
        assert field["layer"] == layer
    field = SL.normalise_field({"name": "x", "layer": "  Outcome "}, "G", "metric")
    assert field["layer"] == "outcome"


def test_normalise_keeps_an_unknown_layer_for_the_validator():
    # Dropping it would silently throw away the author's intent, so the
    # normaliser keeps the spelling and validate_scheme reports it.
    field = SL.normalise_field({"name": "x", "layer": "mood"}, "G", "metric")
    assert field["layer"] == "mood"


def test_normalise_coerces_advanced():
    for raw, expected in ((True, True), (1, True), ("yes", True), ("true", True),
                          (False, False), (0, False), ("no", False), (None, False)):
        field = SL.normalise_field({"name": "x", "advanced": raw}, "G", "metric")
        assert field["advanced"] is expected, raw


def test_normalise_is_idempotent_for_the_properties():
    field = SL.normalise_field(
        {"name": "x", "scope": "metric", "group": "G", "type": "number",
         "layer": "contrast", "advanced": True}, "G", "metric")
    again = SL.normalise_field(field, "G", "metric")
    assert again == field


# --------------------------------------------------------------------------- #
# validate_scheme
# --------------------------------------------------------------------------- #

def _scheme_with(field):
    """A minimal valid scheme whose metrics block holds ``field``."""
    return SL.normalise_scheme({
        "id": "t", "name": "t",
        "groups": [{"name": "Study", "label": "Study"}],
        "fields": [{"name": "Study_ID", "group": "Study"}],
        "metrics": {"enabled": True, "group": "DV_Metrics",
                    "fields": [dict({"name": "dv_name"}, **field)]},
    })


def test_validate_accepts_a_known_layer_and_a_missing_one():
    assert "invalid_layer" not in _codes(SL.validate_scheme(_scheme_with({})))
    assert "invalid_layer" not in _codes(
        SL.validate_scheme(_scheme_with({"layer": "numbers", "advanced": True})))


def test_validate_reports_an_unknown_layer():
    problems = SL.validate_scheme(_scheme_with({"layer": "mood"}))
    assert "invalid_layer" in _codes(problems, "error")
    assert any("mood" in p["message"] for p in problems if p["code"] == "invalid_layer")


def test_validate_warns_when_a_layer_is_outside_the_row_scope():
    scheme = SL.normalise_scheme({
        "id": "t", "name": "t",
        "groups": [{"name": "Study", "label": "Study"}],
        "fields": [{"name": "Study_ID", "group": "Study", "layer": "outcome"}],
    })
    problems = SL.validate_scheme(scheme)
    assert "layer_outside_rows" in _codes(problems, "warning")
    assert "invalid_layer" not in _codes(problems, "error")


# --------------------------------------------------------------------------- #
# the campaign's own assignment
# --------------------------------------------------------------------------- #

def test_the_table_is_structurally_sound():
    assert DRL.problems() == []


def test_every_converted_dv_field_gets_a_layer():
    scheme = SL.normalise_scheme(
        scheme_legacy.convert(_legacy()))
    metric = (scheme.get("metrics") or {}).get("fields") or []
    assert metric, "the converted scheme has no metric fields"
    for field in metric:
        assert field["layer"] in SL.FIELD_LAYERS, field["name"]
        assert isinstance(field["advanced"], bool), field["name"]


def test_the_assignment_names_real_dv_fields():
    scheme = SL.normalise_scheme(
        scheme_legacy.convert(_legacy()))
    names = {f["name"] for f in (scheme.get("metrics") or {}).get("fields") or []}
    assert set(DRL.LAYER_BY_NAME) <= names, sorted(set(DRL.LAYER_BY_NAME) - names)
    assert set(DRL.ADVANCED) <= names, sorted(set(DRL.ADVANCED) - names)


def test_the_layers_partition_the_dv_fields():
    scheme = SL.normalise_scheme(
        scheme_legacy.convert(_legacy()))
    names = {f["name"] for f in (scheme.get("metrics") or {}).get("fields") or []}
    assert set(DRL.LAYER_BY_NAME) == names
    assert set(DRL.ROW_LAYER_LABELS) == set(SL.FIELD_LAYERS)


def test_study_fields_carry_no_layer():
    scheme = SL.normalise_scheme(
        scheme_legacy.convert(_legacy()))
    for field in scheme.get("fields") or []:
        assert field["layer"] is None, field["name"]
    for mod in (scheme.get("modules") or {}).values():
        for field in mod.get("fields") or []:
            assert field["layer"] is None, field["name"]


# --------------------------------------------------------------------------- #
# the materialised app schema and the legacy view
# --------------------------------------------------------------------------- #

def test_the_app_schema_carries_both_properties():
    doc = _legacy()
    dv = doc.get("dv_fields") or []
    assert dv
    for field in dv:
        assert field.get("layer") in SL.FIELD_LAYERS, field["name"]
        assert isinstance(field.get("advanced"), bool), field["name"]
    for field in dv:
        assert field["layer"] == DRL.layer_of(field["name"]), field["name"]
        assert field["advanced"] is DRL.is_advanced(field["name"]), field["name"]


def test_the_legacy_view_passes_both_properties_through():
    import studio_lib
    scheme = SL.normalise_scheme(
        scheme_legacy.convert(_legacy()))
    view = studio_lib.legacy_schema_view(scheme)
    by_name = {f["name"]: f for f in view["dv_fields"]}
    for name, layer in DRL.LAYER_BY_NAME.items():
        assert by_name[name]["layer"] == layer, name
    for name in DRL.ADVANCED:
        assert by_name[name]["advanced"] is True, name
    assert by_name["dv_name"]["advanced"] is False


def test_the_stored_scheme_round_trips():
    with open(STORED_SCHEME_PATH, encoding="utf-8") as fh:
        stored = json.load(fh)
    assert SL.normalise_scheme(stored) == stored


def test_the_form_schema_keeps_the_columns_of_table_fields():
    import scheme_lib
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "coding_web"))
    import studio_lib

    scheme = scheme_lib.normalise_scheme({"fields": [
        {"name": "factor_levels", "type": "list", "editor": "objectlist",
         "columns": [{"name": "factor", "type": "string"},
                     {"name": "levels", "type": "list"}]}]})
    field = studio_lib.legacy_schema_view(scheme)["common_fields"][0]
    assert [c["name"] for c in field["columns"]] == ["factor", "levels"]
