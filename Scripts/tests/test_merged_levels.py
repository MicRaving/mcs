"""One level for online studies (owner, 2026-12-22): 4 "online panel survey" is read as 5 "online"."""
import json
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "coding_web"))

import scheme_lib as SL  # noqa: E402


def test_merged_level_keeps_the_type_and_leaves_other_fields_alone():
    assert SL.merged_level("Setting", 4) == 5 and isinstance(SL.merged_level("Setting", 4), int)
    assert SL.merged_level("Setting", "4") == "5"
    assert SL.merged_level("Setting", 4.0) == 5
    assert SL.merged_level("Setting", 3) == 3
    assert SL.merged_level("Setting", None) is None
    assert SL.merged_level("Age_Group", 4) == 4


def test_the_form_no_longer_offers_the_old_level():
    with open(os.path.join(SCRIPTS, "coding_web", "schema.json"), encoding="utf-8") as fh:
        field = next(f for f in json.load(fh)["common_fields"] if f["name"] == "Setting")
    assert {o["value"]: o["label"] for o in field["options"]}[5] == "Online"
    assert 4 not in {o["value"] for o in field["options"]}


def test_routes_that_kept_the_old_level_agree_with_the_new_one():
    import agreement_lib as AL
    field = next(f for f in AL._agreement_field_defs() if f["name"] == "Setting")
    if "4" in field["levels"]:          # another project's scheme may still offer it
        return
    assert AL._field_value(4, field) == AL._field_value(5, field) == "5"

    import tier_coder_disagreements as T
    assert T.canon(4, "Setting") == T.canon(5, "Setting")
    assert T.canon(4, "Age_Group") != T.canon(5, "Age_Group")
