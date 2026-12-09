"""Totals and their parts: the default pools the total, the switch pools the parts."""
import json
import os

import pytest

import analysis_multiverse_meta as AM
import contract as CT
import scheme_legacy
import scheme_lib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def dv(name, role="", part_of="", **extra):
    row = {"dv_name": name, "eligible_primary": 1, "group1_label": "A", "group2_label": "B",
           "timepoint_1": "post", "Intervention_ID": ""}
    if role:
        row["aggregate_role"] = role
    if part_of:
        row["part_of"] = part_of
    row.update(extra)
    return row


# ---------------------------------------------------------------- the contract
def test_by_default_every_part_is_left_out_and_nothing_else():
    rows = [dv("Total"), dv("Item 1", "part", "Total"), dv("Item 2", "part", "Total"), dv("Other")]
    dropped, unresolved = CT.aggregate_rows(rows, prefer=False)
    assert sorted(dropped) == [1, 2] and unresolved == []
    assert set(dropped.values()) == {CT.PART_REASON}


def test_with_the_switch_the_total_the_parts_name_is_left_out_instead():
    rows = [dv("Total"), dv("Item 1", "part", "Total"), dv("Item 2", "part", "Total"), dv("Other")]
    dropped, unresolved = CT.aggregate_rows(rows, prefer=True)
    assert dropped == {0: CT.TOTAL_REASON} and unresolved == []


def test_without_a_coded_part_the_two_settings_agree():
    rows = [dv("Total"), dv("Other"), dv("Item", "total")]
    assert CT.aggregate_rows(rows, prefer=False) == CT.aggregate_rows(rows, prefer=True) == ({}, [])


def test_a_part_that_names_no_total_drops_none():
    rows = [dv("Total"), dv("Item 1", "part"), dv("Item 2", "part", "No such total")]
    dropped, unresolved = CT.aggregate_rows(rows, prefer=True)
    assert dropped == {} and unresolved == [1, 2]


def test_the_total_is_found_in_the_comparison_of_the_part():
    rows = [dv("Total", group2_label="C"), dv("Total"), dv("Item", "part", "Total")]
    assert set(CT.aggregate_rows(rows, prefer=True)[0]) == {1}            # same arms
    rows = [dv("Total", group2_label="C"), dv("Item", "part", "Total")]
    assert set(CT.aggregate_rows(rows, prefer=True)[0]) == {0}            # else the name alone


def test_another_intervention_keeps_its_total():
    rows = [dv("Total", Intervention_ID="I1"), dv("Total", Intervention_ID="I2"),
            dv("Item", "part", "Total", Intervention_ID="I2")]
    assert set(CT.aggregate_rows(rows, prefer=True)[0]) == {1}


def test_a_group_id_names_the_total_too():
    rows = [dv("Index", "total", "family-1"), dv("Item", "part", "family-1")]
    assert CT.aggregate_rows(rows, prefer=True)[0] == {0: CT.TOTAL_REASON}


def test_an_ineligible_row_takes_no_part():
    rows = [dv("Total", eligible_primary=0), dv("Item", "part", "Total")]
    assert CT.aggregate_rows(rows, prefer=True) == ({}, [0 + 1])
    assert set(CT.aggregate_rows([dv("Item", "part", "Total", eligible_primary=0)], prefer=False)[0]) == set()


def test_the_switch_is_one_env_var_and_one_flag(monkeypatch):
    monkeypatch.delenv(CT.PREFER_PARTS_ENV, raising=False)
    assert not CT.prefer_parts()
    assert not CT.prefer_parts_cli(["x.py"])
    assert CT.prefer_parts_cli(["x.py", "--prefer-parts"]) and CT.prefer_parts()
    assert CT.aggregate_rows([dv("T"), dv("I", "part", "T")])[0] == {0: CT.TOTAL_REASON}


def test_the_table_marker_follows_both_switches(tmp_path, monkeypatch):
    path = tmp_path / "specs.csv"
    for fw, parts, text in (("", "", "0"), ("1", "", "1"), ("", "1", "0p"), ("1", "1", "1p")):
        for name, value in (("INCLUDE_FULLY_WITHIN", fw), ("PREFER_PARTS", parts)):
            monkeypatch.setenv(name, value) if value else monkeypatch.delenv(name, raising=False)
        CT.write_fully_within_marker(path)
        assert (tmp_path / "specs.csv.fullywithin").read_text() == text
        assert CT.fully_within_marker_matches(path)
    monkeypatch.delenv("PREFER_PARTS")
    assert not CT.fully_within_marker_matches(path)        # built with the parts, read as the default


# ---------------------------------------------------------------- the pools
ARMS = {"n1i": 100, "n2i": 100, "dv_domain": "credibility", "contrast_type": 1,
        "timepoint_1": "post", "posttest_type": 1, "group1_label": "Inoculation",
        "group2_label": "Control", "effect_size_type_reported": "d", "dv_polarity": 1}


def project(tmp_path, monkeypatch, rows):
    rec = {"Study_ID": "S1", "Title": "S", "N_Analyzed": 200, "n_arms": 2,
           "DV_Metrics": [{**ARMS, "eligible_primary": 1, **r} for r in rows]}
    (tmp_path / "S (2020).json").write_text(json.dumps([rec]), encoding="utf-8")
    monkeypatch.setattr(AM, "EXTRACT", str(tmp_path))
    monkeypatch.setattr(AM.SE, "_EXTRACTION_DIR", str(tmp_path))
    AM.SE._FIELD_MEMO.clear()
    monkeypatch.setattr(AM.AL, "log", lambda *a, **k: None)


ROWS = [{"dv_name": "Index", "yi": 0.4, "vi": 0.02},
        {"dv_name": "Item 1", "yi": 0.2, "vi": 0.03, "aggregate_role": "part", "part_of": "Index"},
        {"dv_name": "Item 2", "yi": 0.6, "vi": 0.03, "aggregate_role": "part", "part_of": "Index"}]


def pooled_names(monkeypatch, prefer):
    monkeypatch.setenv(CT.PREFER_PARTS_ENV, "1" if prefer else "0")
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    return (sorted(coded["dv_name"]) if len(coded) else []), AM.REFUSED


def test_the_default_pools_the_total_and_the_switch_the_parts(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, ROWS)
    names, refused = pooled_names(monkeypatch, False)
    assert names == ["Index"]
    assert {r["dv_name"]: r["reason"] for r in refused} == {"Item 1": CT.PART_REASON,
                                                            "Item 2": CT.PART_REASON}
    names, refused = pooled_names(monkeypatch, True)
    assert names == ["Item 1", "Item 2"]
    assert [(r["dv_name"], r["reason"]) for r in refused] == [("Index", CT.TOTAL_REASON)]


def test_total_and_part_are_never_pooled_together(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, ROWS)
    for prefer in (False, True):
        names, _ = pooled_names(monkeypatch, prefer)
        assert not ("Index" in names and {"Item 1", "Item 2"} & set(names))


def test_with_no_coded_part_the_pools_do_not_change(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, [{k: v for k, v in r.items() if k not in ("aggregate_role", "part_of")}
                                    for r in ROWS])
    assert pooled_names(monkeypatch, False)[0] == pooled_names(monkeypatch, True)[0] == \
        ["Index", "Item 1", "Item 2"]


def test_a_part_whose_total_is_missing_is_not_pooled_by_default(tmp_path, monkeypatch):
    """The approved P-double result: a part is never pooled, with or without its total."""
    project(tmp_path, monkeypatch, ROWS[1:])
    assert pooled_names(monkeypatch, False)[0] == []
    assert pooled_names(monkeypatch, True)[0] == ["Item 1", "Item 2"]


def test_the_default_equals_setting_the_parts_ineligible(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, ROWS)
    monkeypatch.setenv(CT.PREFER_PARTS_ENV, "0")
    a = AM.load_contrasts(verbose=False, force=True)[0]
    zero = [{**r, "eligible_primary": 0} if r.get("aggregate_role") == "part" else r for r in ROWS]
    for r in zero:
        r.pop("aggregate_role", None)
    project(tmp_path, monkeypatch, zero)
    b = AM.load_contrasts(verbose=False, force=True)[0]
    assert list(a["dv_name"]) == list(b["dv_name"]) and list(a["post_yi"]) == list(b["post_yi"])


# ---------------------------------------------------------------- the scheme
def fields():
    with open(os.path.join(ROOT, "Scripts", "coding_web", "schema.json"), encoding="utf-8") as fh:
        legacy = json.load(fh)
    return {f["name"]: f for f in scheme_lib.all_fields(scheme_legacy.convert_to_normalised(legacy))}


def test_the_two_fields_are_optional_detail_fields_of_a_result_row():
    f = fields()
    role, part_of = f["aggregate_role"], f["part_of"]
    assert [o["value"] for o in role["options"]] == list(CT.AGGREGATE_ROLES)
    assert role["editor"] == "select" and part_of["editor"] == "text"
    assert role["layer"] == part_of["layer"] == "detail" and role["advanced"] and part_of["advanced"]
    assert role["role"] == "aggregate_role" and part_of["role"] == "part_of"
    assert not role["required"] and not part_of["required"]

