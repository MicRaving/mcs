"""The lane apply tool: approved changes only, canonical route only, stale-safe, idempotent."""
import json
import os

import pytest

import apply_lane_proposals as AP


def dv(name, **extra):
    row = {"dv_name": name, "eligible_primary": 1, "contrast_type": 1, "group1_label": "A",
           "group2_label": "B", "timepoint_1": "post", "yi": 0.3, "vi": 0.02,
           "comparison_label": f"{name} A vs B"}
    row.update(extra)
    return row


def record(rows):
    return {"Study_ID": "S1", "Title": "S", "N_Analyzed": 100, "Rationale_Notes": "old note",
            "control_group_type": 1, "DV_Metrics": rows}


def change(row, field, old, new, kind="rule", policy="", record_=0, why="", **extra):
    c = {"record": record_, "row": row, "field": field, "old": old, "new": new, "kind": kind,
         "why": why}
    if policy:
        c["policy"] = policy
    c.update(extra)
    return c


ROWS = [dv("Index"), dv("Item 1"), dv("Item 2"), dv("Lonely"), dv("Remove me", yi=0.1)]

CHANGES = [
    change(0, "yi", 0.3, 0.35),                                              # rule
    change(1, "n1i", None, 50, "policy", "P-data"),
    change(2, "effect_standardiser", None, "change_score", "policy", "P-standardiser"),
    change(0, "posttest_type", None, 1, "policy", "P-timing"),
    change(0, "contrast_type", 1, 2, "policy", "P-control"),
    change(None, "control_group_type", 1, 3),                                # record level
    change(0, "eligible_primary", 1, 0, "policy", "P-scope"),                # approved: scope
    change(0, "dv_domain", None, "trust", "judgement"),                      # held
    change(None, "Fulltext_Exclusion_Criterion", None, "C1", "judgement"),   # held
    change(0, "veracity_basis", None, "combined", "policy", "P-onesided"),   # approved
    change(2, "eligible_primary", 1, 0, "policy", "P-double",
           why="Item of the composite in row 0 (P-double keeps the total)."),
    change(1, "eligible_primary", 1, 0, "policy", "P-double", why="Item of row 0."),
    change(3, "eligible_primary", 1, 0, "policy", "P-double", why="Counterfactual policy."),
    change(4, "yi", 0.9, 0.5),                                               # stale: file says 0.1
    change(5, "<new row>", None, dv("Brand new", yi=0.2), "rule", record_=0),
    change(4, "<remove row>", "Remove me", None, "rule"),
]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "Extraction").mkdir(parents=True)
    (root / "Codings").mkdir()
    text = json.dumps([record(json.loads(json.dumps(ROWS)))], indent=2, ensure_ascii=False)
    (root / "Extraction" / "S (2020).json").write_text(text.replace("\n", "\r\n") + "\r\n",
                                                       encoding="utf-8", newline="")
    (root / "Codings" / "S (2020) - SB.json").write_text('[{"keep": "me"}]', encoding="utf-8")
    proposals = tmp_path / "proposals"
    proposals.mkdir()
    (proposals / "S (2020).json").write_text(json.dumps(
        {"key": "S (2020)", "round": 11, "changes": CHANGES, "rows": []}), encoding="utf-8")
    (proposals / "judgements_remaining.json").write_text("{}", encoding="utf-8")
    return root, proposals


def read(root):
    return json.loads((root / "Extraction" / "S (2020).json").read_text(encoding="utf-8"))


def outcomes(result):
    return {(r["field"], r["row"], r["policy"] or r["kind"]): r["outcome"] for r in result["log"]}


def test_a_dry_run_writes_nothing(project, tmp_path):
    root, proposals = project
    before = (root / "Extraction" / "S (2020).json").read_bytes()
    result = AP.run(str(proposals), str(root), apply=False)
    assert (root / "Extraction" / "S (2020).json").read_bytes() == before
    assert not (root / "archive").exists() and result["written"] == []
    assert result["per_key"]["S (2020)"]["status"] == "changed"


def test_only_the_approved_changes_are_applied(project):
    root, proposals = project
    result = AP.run(str(proposals), str(root), apply=True)
    got = read(root)[0]
    dvs = got["DV_Metrics"]
    assert dvs[0]["yi"] == 0.35 and dvs[0]["posttest_type"] == 1 and dvs[0]["contrast_type"] == 2
    assert dvs[1]["n1i"] == 50 and dvs[2]["effect_standardiser"] == "change_score"
    assert got["control_group_type"] == 3
    # held: judgement, full-text exclusion (outside the owner's list)
    assert "dv_domain" not in dvs[0] and "Fulltext_Exclusion_Criterion" not in got
    # approved by the owner on 2026-12-09: scope and veracity_basis
    assert dvs[0]["eligible_primary"] == 0 and dvs[0]["veracity_basis"] == "combined"
    out = outcomes(result)
    assert out[("eligible_primary", 0, "P-scope")] == "applied"
    assert out[("dv_domain", 0, "judgement")] == "held"
    assert out[("Fulltext_Exclusion_Criterion", None, "judgement")] == "held"
    assert out[("veracity_basis", 0, "P-onesided")] == "applied"


def test_the_veracity_basis_can_be_left_out(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True, include_veracity_basis=False)
    assert "veracity_basis" not in read(root)[0]["DV_Metrics"][0]


def test_a_part_is_marked_never_set_to_zero(project):
    root, proposals = project
    result = AP.run(str(proposals), str(root), apply=True)
    dvs = read(root)[0]["DV_Metrics"]
    for j in (1, 2):
        assert dvs[j]["eligible_primary"] == 1 and dvs[j]["aggregate_role"] == "part"
    assert dvs[1]["part_of"] == dvs[2]["part_of"] == "Index"        # named in the explanation
    # no total to name: still a part (default), with an empty part_of
    assert dvs[3]["aggregate_role"] == "part" and "part_of" not in dvs[3] and dvs[3]["eligible_primary"] == 1
    last = [r for r in result["log"] if r["row"] == 3 and r["policy"] == "P-double"]
    assert last[0]["outcome"] == "applied" and "not identified" in last[0]["reason"]


def test_a_row_without_a_total_can_be_held_instead(project):
    root, proposals = project
    result = AP.run(str(proposals), str(root), apply=True, without_total="hold")
    row = read(root)[0]["DV_Metrics"][3]
    assert "aggregate_role" not in row and row["eligible_primary"] == 1
    held = [r for r in result["log"] if r["row"] == 3 and r["policy"] == "P-double"]
    assert held[0]["outcome"] == "held" and "identifiable total" in held[0]["reason"]




def test_the_same_outcome_in_the_same_comparison_is_the_total_of_a_subgroup(tmp_path):
    rows = [dv("Belief"), dv("Belief", comparison_label="Belief A vs B (women)")]
    recs = [record(rows)]
    study = AP.apply_study("S", recs, {"changes": [
        change(1, "eligible_primary", 1, 0, "policy", "P-double", why="Subgroup of the full sample.")]})
    assert recs[0]["DV_Metrics"][1]["part_of"] == "Belief" and study.log[0]["outcome"] == "applied"


def test_the_total_of_a_part_comes_from_the_rows_the_explanation_names():
    rows = [dv("Other outcome"), dv("Total score"), dv("Item"), dv("Item 2")]
    recs = [record(rows)]
    AP.apply_study("S", recs, {"changes": [
        change(2, "eligible_primary", 1, 0, "policy", "P-double", why="Item of rows 1 and 2"),
        change(3, "eligible_primary", 1, 0, "policy", "P-double", why="Item of row 1.")]})
    assert recs[0]["DV_Metrics"][2]["part_of"] == "Total score"
    assert recs[0]["DV_Metrics"][3]["part_of"] == "Total score"


@pytest.mark.parametrize("why, record_, expect", [
    ("subsets of rows 0-2", 0, {(0, 0), (0, 1), (0, 2)}),
    ("parts of row 0 and row 3", 1, {(1, 0), (1, 3)}),
    ("same arms as rows 3.0-3.2", 0, {(3, 0), (3, 1), (3, 2)}),
    ("the overall accuracy row (1.6)", 0, set()),
])
def test_row_references_in_an_explanation(why, record_, expect):
    assert AP.referenced_rows(why, record_) == expect


def test_a_stale_change_is_listed_not_applied(project):
    root, proposals = project
    result = AP.run(str(proposals), str(root), apply=True)
    assert outcomes(result)[("yi", 4, "rule")] == "stale"
    assert not [r for r in result["log"] if r["outcome"] == "stale" and r["row"] != 4]


def test_a_new_row_is_appended_once_and_a_removed_row_is_gone(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True)
    names = [d["dv_name"] for d in read(root)[0]["DV_Metrics"]]
    assert names.count("Brand new") == 1 and "Remove me" not in names


def test_a_second_run_applies_nothing(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True)
    once = (root / "Extraction" / "S (2020).json").read_bytes()
    second = AP.run(str(proposals), str(root), apply=True)
    assert (root / "Extraction" / "S (2020).json").read_bytes() == once
    assert not [r for r in second["log"] if r["outcome"] == "applied"]
    assert second["written"] == []


def test_the_file_is_archived_first_and_keeps_its_format(project):
    root, proposals = project
    original = (root / "Extraction" / "S (2020).json").read_bytes()
    AP.run(str(proposals), str(root), apply=True, stamp="2026-12-10")
    archived = root / "archive" / "_lane_apply_2026-12-10" / "Extraction" / "S (2020).json"
    assert archived.read_bytes() == original
    raw = (root / "Extraction" / "S (2020).json").read_bytes()
    assert b"\r\n" in raw and raw.endswith(b"\r\n") and b'\n  {' in raw.replace(b"\r\n", b"\n")


def test_each_changed_record_says_where_its_changes_came_from(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True)
    note = read(root)[0]["Rationale_Notes"]
    assert note.startswith("old note\nLane corrections ") and "S (2020).json" in note
    assert "P-double (aggregate_role part) 3" in note and note.count("Lane corrections") == 1


def test_the_other_coders_and_routes_are_never_touched(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True)
    assert (root / "Codings" / "S (2020) - SB.json").read_text(encoding="utf-8") == '[{"keep": "me"}]'


def test_a_key_a_running_master_batch_holds_is_skipped(project):
    root, proposals = project
    route = root / "temp" / "mm_route"
    (route / "master_batches").mkdir(parents=True)
    (route / "master_state.json").write_text(json.dumps({"batches": {"b1": {"status": "running"}}}),
                                             encoding="utf-8")
    (route / "master_batches" / "b1.txt").write_text("Study key: S (2020)\n", encoding="utf-8")
    result = AP.run(str(proposals), str(root), apply=True)
    assert result["per_key"]["S (2020)"]["status"].startswith("skipped")
    assert result["written"] == [] and result["busy"] == ["S (2020)"]
    assert AP.run(str(proposals), str(root), apply=True, include_running=True)["written"] == ["S (2020)"]


def test_a_policy_can_be_left_out(project):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True, skip_policies=("P-data", "rule"))
    got = read(root)[0]
    assert "n1i" not in got["DV_Metrics"][1] and got["DV_Metrics"][0]["yi"] == 0.3
    assert got["DV_Metrics"][2]["effect_standardiser"] == "change_score"


def test_the_log_is_written_where_asked(project, tmp_path):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "out"))
    import csv
    rows = list(csv.DictReader(open(tmp_path / "out" / "lane_apply_log.csv", encoding="utf-8-sig")))
    assert {r["outcome"] for r in rows} == {"applied", "held", "stale"}


def test_the_default_pools_do_not_move_when_a_part_is_marked(project, monkeypatch):
    """A part left out by the pipeline equals the part set to eligible 0 (the approved result)."""
    import contract as CT
    root, proposals = project
    AP.run(str(proposals), str(root), apply=True)
    dvs = read(root)[0]["DV_Metrics"]
    dropped = CT.aggregate_rows(dvs, prefer=False)[0]
    assert set(dropped) == {1, 2, 3}


# ---------------------------------------------------------------- owner decisions of 2026-12-09
def scope_proposal(name_core, name_other):
    rows = [dv(name_core), dv(name_other)]
    recs = [record(rows)]
    changes = []
    for j in (0, 1):
        changes += [change(j, "outcome_scope", None, "transfer", "policy", "P-scope"),
                    change(j, "eligible_primary", 1, 0, "policy", "P-scope")]
    return recs, {"changes": changes}


def test_the_owner_correction_keeps_the_core_rows_core():
    recs, prop = scope_proposal("COVID-19 vaccine knowledge (count of incorrect answers, 0-6)",
                                "Influenza vaccine knowledge (count of incorrect answers, 0-6)")
    study = AP.apply_study("Jones et al. (2026)", recs, prop)
    core, other = recs[0]["DV_Metrics"]
    assert core["outcome_scope"] == "core" and core["eligible_primary"] == 1
    assert other["outcome_scope"] == "transfer" and other["eligible_primary"] == 0
    assert any("OWNER OVERRIDE" in r["why"] for r in study.log)


def test_the_override_table_touches_only_its_own_study():
    recs, prop = scope_proposal("COVID-19 vaccine knowledge (count)", "Flu knowledge")
    AP.apply_study("Somebody else (2026)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["outcome_scope"] == "transfer" \
        and recs[0]["DV_Metrics"][0]["eligible_primary"] == 0


def test_the_kobayashi_literacy_rows_are_transfer_as_proposed():
    recs, prop = scope_proposal("HPV vaccine literacy (7 factual items, 0-7) - immediate", "Other")
    AP.apply_study("Kobayashi et al. (2026)", recs, prop)
    row = recs[0]["DV_Metrics"][0]
    assert row["outcome_scope"] == "transfer" and row["eligible_primary"] == 0


def test_the_five_owner_exclusions_are_written_on_every_record(tmp_path):
    root = tmp_path / "p"
    (root / "Extraction").mkdir(parents=True)
    props = tmp_path / "props"
    props.mkdir()
    for key, crit in AP.OWNER_EXCLUSIONS.items():
        two = [record([dv("A")]), record([dv("B")])]
        two[1]["Fulltext_Exclusion_Criterion"] = []
        (root / "Extraction" / f"{key}.json").write_text(json.dumps(two), encoding="utf-8")
    # one key has a proposal that carries the change, the others have none (SEMENOG: empty list)
    (props / "Okop et al. (2025).json").write_text(json.dumps({"key": "Okop et al. (2025)", "changes": [
        change(None, "Fulltext_Exclusion_Criterion", None, "C1", "judgement")]}), encoding="utf-8")
    result = AP.run(str(props), str(root), apply=True)
    assert sorted(result["written"]) == sorted(AP.OWNER_EXCLUSIONS)
    for key, crit in AP.OWNER_EXCLUSIONS.items():
        recs = json.loads((root / "Extraction" / f"{key}.json").read_text(encoding="utf-8"))
        assert [r["Fulltext_Exclusion_Criterion"] for r in recs] == [[crit], [crit]]
    assert AP.run(str(props), str(root), apply=True)["written"] == []            # idempotent


def test_no_other_full_text_exclusion_is_ever_set(project):
    root, proposals = project           # S (2020) is not on the owner's list
    AP.run(str(proposals), str(root), apply=True)
    assert "Fulltext_Exclusion_Criterion" not in read(root)[0]


def test_a_record_with_other_criteria_is_listed_not_overwritten():
    recs = [record([dv("A")])]
    recs[0]["Fulltext_Exclusion_Criterion"] = ["C2"]
    study = AP.apply_study("Comer et al. (2008)", recs, {"changes": []})
    assert recs[0]["Fulltext_Exclusion_Criterion"] == ["C2"] and study.log[0]["outcome"] == "stale"


def test_a_kept_transfer_only_study_moves_every_row_to_transfer():
    rows = [dv("Gift card switch"), dv("Belief")]
    recs = [record(rows)]
    changes = []
    for j, scope in ((0, "unrelated"), (1, "transfer")):
        changes += [change(j, "outcome_scope", None, scope, "policy", "P-scope"),
                    change(j, "eligible_primary", 1, 0, "policy", "P-scope")]
    AP.apply_study("Ahmad et al. (2024)", recs, {"changes": changes})
    for d in recs[0]["DV_Metrics"]:
        assert d["outcome_scope"] == "transfer" and d["eligible_primary"] == 0


def test_gidron_adherence_is_transfer_and_everything_else_unrelated_even_untouched_rows():
    rows = [dv("Adherence to COVID-19 guidelines at T2"), dv("Anxiety at T2"),
            dv("Adherence change T1 to T2 (within PI group)", eligible_primary=0),
            dv("Correlation of refutation strength with anxiety", eligible_primary=0)]
    recs = [record(rows)]
    changes = [change(0, "outcome_scope", None, "transfer", "policy", "P-scope"),
               change(1, "outcome_scope", None, "unrelated", "policy", "P-scope")]
    AP.apply_study("Gidron et al. (2023)", recs, {"changes": changes})
    got = [d["outcome_scope"] for d in recs[0]["DV_Metrics"]]
    assert got == ["transfer", "unrelated", "transfer", "unrelated"]
    assert recs[0]["DV_Metrics"][2]["eligible_primary"] == 0       # extras never change eligibility


def test_manipulativeness_ratings_are_core_but_confidence_stays_as_proposed():
    rows = [dv("Manipulation discernment (perceived manipulativeness)"),
            dv("Emotion discernment (sharing intentions)")]
    recs = [record(rows)]
    changes = []
    for j in (0, 1):
        changes += [change(j, "outcome_scope", None, "transfer", "policy", "P-scope"),
                    change(j, "eligible_primary", 1, 0, "policy", "P-scope")]
    AP.apply_study("Pennycook et al. (2024)", recs, {"changes": changes})
    assert [(d["outcome_scope"], d["eligible_primary"]) for d in recs[0]["DV_Metrics"]] == [("core", 1)] * 2
    rows = [dv("Confidence (manipulative posts)")]
    recs = [record(rows)]
    AP.apply_study("Roozenbeek et al. (2022 a)", recs, {"changes": [
        change(0, "outcome_scope", None, "transfer", "policy", "P-scope"),
        change(0, "eligible_primary", 1, 0, "policy", "P-scope")]})
    assert recs[0]["DV_Metrics"][0]["outcome_scope"] == "transfer"


# ---------------------------------------------------------------- structure changes + the snapshot
def move_change(row, target, record_=0):
    return {"record": record_, "row": row, "field": "<move row to experiment>", "old": None,
            "new": target, "kind": "policy", "policy": "P-double", "why": "separate samples"}


def two_country_project(tmp_path, extra=None):
    root = tmp_path / "proj"
    (root / "Extraction").mkdir(parents=True)
    (root / "Codings").mkdir()
    rec = record([dv("A"), dv("A"), dv("B"), dv("B")])
    rec["Study_ID"] = "X2020_Exp1"
    rec["N_Analyzed"] = 461
    (root / "Extraction" / "X (2020).json").write_text(json.dumps([rec], indent=2), encoding="utf-8")
    (root / "Codings" / "X (2020) - SB.json").write_text(json.dumps([{"Study_ID": "X2020_Exp1"}]), encoding="utf-8")
    props = tmp_path / "props"
    props.mkdir()
    changes = [move_change(0, "X2020_Exp1_GR"), move_change(1, "X2020_Exp1_GR"),
               move_change(2, "X2020_Exp1_NL"), move_change(3, "X2020_Exp1_NL")]
    changes += extra or []
    (props / "X (2020).json").write_text(json.dumps({"key": "X (2020)", "round": 16, "changes": changes}),
                                         encoding="utf-8")
    return root, props


def xread(root):
    return json.loads((root / "Extraction" / "X (2020).json").read_text(encoding="utf-8"))


def test_row_moves_are_held_and_listed_by_default(tmp_path):
    root, props = two_country_project(tmp_path)
    before = (root / "Extraction" / "X (2020).json").read_bytes()
    result = AP.run(str(props), str(root), apply=True, snapshot=None)
    assert (root / "Extraction" / "X (2020).json").read_bytes() == before
    assert {r["outcome"] for r in result["log"]} == {"held"}
    assert [(s["type"], s.get("target"), s.get("rows"), s["status"]) for s in result["structure"]] == \
        [("move", "X2020_Exp1_GR", 2, "held"), ("move", "X2020_Exp1_NL", 2, "held"),
         ("drop", None, None, "held")]                      # the record that would be emptied
    assert result["structure"][0]["source_rows_left"] == {0: 0}


def test_row_moves_make_new_records_with_the_source_fields(tmp_path):
    root, props = two_country_project(tmp_path)
    AP.run(str(props), str(root), apply=True, move_rows=True)
    recs = xread(root)
    assert [r["Study_ID"] for r in recs] == ["X2020_Exp1_GR", "X2020_Exp1_NL"]    # the emptied source is dropped
    assert [len(r["DV_Metrics"]) for r in recs] == [2, 2]
    assert recs[0]["N_Analyzed"] == 461 and recs[0]["Title"] == "S" and recs[1]["control_group_type"] == 1
    assert [d["dv_name"] for d in recs[1]["DV_Metrics"]] == ["B", "B"]
    assert "Lane corrections" in recs[0]["Rationale_Notes"]
    assert any(s["type"] == "drop" and s["status"] == "dropped" for s in AP.run(
        str(props), str(root), apply=False, move_rows=True)["structure"]) is False   # nothing left to drop


def test_row_moves_use_the_rows_after_their_other_changes_and_are_idempotent(tmp_path):
    fix = [change(0, "yi", 0.3, 0.9, "rule")]
    root, props = two_country_project(tmp_path, fix)
    AP.run(str(props), str(root), apply=True, move_rows=True)
    assert xread(root)[0]["DV_Metrics"][0]["yi"] == 0.9
    once = (root / "Extraction" / "X (2020).json").read_bytes()
    second = AP.run(str(props), str(root), apply=True, move_rows=True)
    assert (root / "Extraction" / "X (2020).json").read_bytes() == once and second["written"] == []
    assert {r["outcome"] for r in second["log"]} == {"already"}      # the row indices no longer apply
    assert all("no longer apply" in r["reason"] for r in second["log"])


def test_a_move_target_used_by_another_key_is_refused(tmp_path):
    root, props = two_country_project(tmp_path)
    other = record([dv("Z")])
    other["Study_ID"] = "X2020_Exp1_GR"
    (root / "Extraction" / "Other (2021).json").write_text(json.dumps([other]), encoding="utf-8")
    result = AP.run(str(props), str(root), apply=True, move_rows=True)
    assert [s["status"] for s in result["structure"]] == ["stale", "applied", "kept (still holds rows)"]
    assert [r["Study_ID"] for r in xread(root)] == ["X2020_Exp1", "X2020_Exp1_NL"]   # GR rows stay: not dropped


def swap_project(tmp_path):
    root = tmp_path / "proj"
    (root / "Extraction").mkdir(parents=True)
    (root / "Codings").mkdir()
    a, b = record([dv("A")]), record([dv("B")])
    a["Study_ID"], b["Study_ID"] = "F2026_Exp1", "F2026_Exp2"
    (root / "Extraction" / "F (2026).json").write_text(json.dumps([a, b], indent=2), encoding="utf-8")
    for coder in ("SB", "MM"):
        (root / "Codings" / f"F (2026) - {coder}.json").write_text(json.dumps(
            [{"Study_ID": "F2026_Exp1"}, {"Study_ID": "F2026_Exp2"}]), encoding="utf-8")
    (root / "Codings" / "F (2026) - SB.md").write_text("notes", encoding="utf-8")
    props = tmp_path / "props"
    props.mkdir()
    changes = [change(None, "Study_ID", "F2026_Exp1", "F2026_Exp2", record_=0),
               change(None, "Study_ID", "F2026_Exp2", "F2026_Exp1", record_=1)]
    (props / "F (2026).json").write_text(json.dumps({"key": "F (2026)", "round": 17, "changes": changes}),
                                         encoding="utf-8")
    return root, props


def test_a_study_id_swap_is_held_listed_and_names_the_route_files(tmp_path):
    root, props = swap_project(tmp_path)
    before = (root / "Extraction" / "F (2026).json").read_bytes()
    result = AP.run(str(props), str(root), apply=True)
    assert (root / "Extraction" / "F (2026).json").read_bytes() == before
    swap = result["structure"][0]
    assert swap["type"] == "swap" and swap["status"] == "held"
    assert set(swap["routes"]) == {"F (2026) - MM.json", "F (2026) - SB.json"}
    assert swap["routes"]["F (2026) - SB.json"] == {"F2026_Exp1": 1, "F2026_Exp2": 1}


def test_a_study_id_swap_is_atomic_and_never_touches_the_other_routes(tmp_path):
    root, props = swap_project(tmp_path)
    routes = {p.name: p.read_bytes() for p in (root / "Codings").iterdir()}
    result = AP.run(str(props), str(root), apply=True, swap_study_ids=True)
    got = json.loads((root / "Extraction" / "F (2026).json").read_text(encoding="utf-8"))
    assert [r["Study_ID"] for r in got] == ["F2026_Exp2", "F2026_Exp1"]
    assert result["structure"][0]["status"] == "applied"
    assert {p.name: p.read_bytes() for p in (root / "Codings").iterdir()} == routes
    again = AP.run(str(props), str(root), apply=True, swap_study_ids=True)
    assert again["written"] == [] and again["structure"][0]["status"] == "already"


def test_a_stale_swap_changes_nothing(tmp_path):
    root, props = swap_project(tmp_path)
    data = json.loads((root / "Extraction" / "F (2026).json").read_text(encoding="utf-8"))
    data[1]["Study_ID"] = "F2026_Other"
    (root / "Extraction" / "F (2026).json").write_text(json.dumps(data), encoding="utf-8")
    before = (root / "Extraction" / "F (2026).json").read_bytes()
    result = AP.run(str(props), str(root), apply=True, swap_study_ids=True)
    assert (root / "Extraction" / "F (2026).json").read_bytes() == before
    assert result["structure"][0]["status"] == "stale"
    assert {r["outcome"] for r in result["log"]} == {"stale"}


def test_a_dry_run_records_the_proposal_files_with_their_hashes(project, tmp_path):
    root, proposals = project
    result = AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "out"))
    snap = json.loads((tmp_path / "out" / AP.SNAPSHOT_NAME).read_text(encoding="utf-8"))
    assert [f["name"] for f in snap["files"]] == ["S (2020).json"]        # judgements_remaining is no proposal
    assert len(snap["files"][0]["sha256"]) == 64 and snap["combined_sha256"] == result["snapshot"]["combined_sha256"]


def test_apply_takes_exactly_the_snapshot(project, tmp_path):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "out"))
    snapshot = AP.read_snapshot(str(tmp_path / "out" / AP.SNAPSHOT_NAME))
    late = json.loads((proposals / "S (2020).json").read_text(encoding="utf-8"))
    (proposals / "Late (2021).json").write_text(json.dumps({"key": "Late (2021)", "changes": []}), encoding="utf-8")
    result = AP.run(str(proposals), str(root), apply=True, snapshot=snapshot)
    assert result["written"] == ["S (2020)"] and result["frozen"]
    assert any(n == "Late (2021).json" and "not in the snapshot" in why for n, why in result["notes"])
    assert (root / "archive").exists()
    # a file that changed after the snapshot is left out
    late["changes"] = late["changes"][:1]
    (proposals / "S (2020).json").write_text(json.dumps(late), encoding="utf-8")
    again = AP.run(str(proposals), str(root), apply=True, snapshot=snapshot)
    assert again["written"] == [] and any("changed since the snapshot" in why for _, why in again["notes"])


def test_the_command_line_refuses_to_apply_without_a_snapshot(project):
    root, proposals = project
    with pytest.raises(SystemExit):
        AP.main(["--proposals", str(proposals), "--root", str(root), "--apply"])


# ---------------------------------------------------------------- merge into an existing record, drop, <field>@<Study_ID>
def interv(rec_id, n):
    return [{"Intervention_ID": f"{rec_id}_I{k}", "Intervention_Type": "inoculation", "label": f"arm {k}",
             "overrides": {}} for k in range(1, n + 1)]


def dutta_project(tmp_path, with_exp3=False):
    root = tmp_path / "proj"
    (root / "Extraction").mkdir(parents=True)
    r0 = record([dv("Literacy", Intervention_ID="D_Exp1_I1"), dv("Control only")])
    r1 = record([dv("Prebunk A", Intervention_ID="D_Exp2_I2"), dv("Prebunk B", Intervention_ID="D_Exp2_I2")])
    r0["Study_ID"], r1["Study_ID"] = "D_Exp1", "D_Exp2"
    r0["Interventions"], r1["Interventions"] = interv("D_Exp1", 2), interv("D_Exp2", 2)
    recs = [r0, r1]
    if with_exp3:
        r2 = record([dv("Third")])
        r2["Study_ID"] = "D_Exp3"
        recs.append(r2)
    (root / "Extraction" / "D (2024).json").write_text(json.dumps(recs, indent=2), encoding="utf-8")
    props = tmp_path / "props"
    props.mkdir()
    changes = [move_change(0, "D_Exp1", 1), move_change(1, "D_Exp1", 1),
               change(0, "outcome_scope", None, "core", "policy", "P-scope", record_=1)]
    (props / "D (2024).json").write_text(json.dumps({"key": "D (2024)", "round": 18, "changes": changes}),
                                         encoding="utf-8")
    return root, props


def dread(root):
    return json.loads((root / "Extraction" / "D (2024).json").read_text(encoding="utf-8"))


def test_rows_move_into_an_existing_record_and_the_emptied_source_is_dropped(tmp_path):
    root, props = dutta_project(tmp_path, with_exp3=True)
    result = AP.run(str(props), str(root), apply=True, move_rows=True, stamp="2026-12-10")
    recs = dread(root)
    assert [r["Study_ID"] for r in recs] == ["D_Exp1", "D_Exp3"]           # D_Exp2 dropped
    assert [d["dv_name"] for d in recs[0]["DV_Metrics"]] == ["Literacy", "Control only", "Prebunk A", "Prebunk B"]
    assert recs[0]["DV_Metrics"][2]["outcome_scope"] == "core"            # its other change came along
    assert [e["Intervention_ID"] for e in recs[0]["Interventions"]] == \
        ["D_Exp1_I1", "D_Exp1_I2", "D_Exp2_I1", "D_Exp2_I2"]               # merged, none twice
    assert [(s["type"], s["status"]) for s in result["structure"]] == [("move", "applied"), ("drop", "dropped")]
    assert result["structure"][0]["into"] == "existing record"
    archived = root / "archive" / "_lane_apply_2026-12-10" / "Extraction" / "D (2024).json"
    assert len(json.loads(archived.read_text(encoding="utf-8"))) == 3       # the original is archived first
    assert "moved in from D_Exp2" in recs[0]["Rationale_Notes"] and AP.MOVED_MARK in recs[0]["Rationale_Notes"]


def test_an_existing_target_does_not_get_an_intervention_entry_twice(tmp_path):
    root, props = dutta_project(tmp_path)
    data = dread(root)
    data[0]["Interventions"].append(dict(data[1]["Interventions"][1]))      # D_Exp2_I2 already there
    (root / "Extraction" / "D (2024).json").write_text(json.dumps(data), encoding="utf-8")
    AP.run(str(props), str(root), apply=True, move_rows=True)
    ids = [e["Intervention_ID"] for e in dread(root)[0]["Interventions"]]
    assert ids.count("D_Exp2_I2") == 1 and "D_Exp2_I1" in ids


def test_a_record_that_still_holds_rows_is_never_dropped(tmp_path):
    root, props = dutta_project(tmp_path)
    data = dread(root)
    data[1]["DV_Metrics"].append(dv("Stays behind"))
    (root / "Extraction" / "D (2024).json").write_text(json.dumps(data), encoding="utf-8")
    result = AP.run(str(props), str(root), apply=True, move_rows=True)
    recs = dread(root)
    assert [r["Study_ID"] for r in recs] == ["D_Exp1", "D_Exp2"]
    assert [d["dv_name"] for d in recs[1]["DV_Metrics"]] == ["Stays behind"]
    assert all(s["type"] != "drop" for s in result["structure"])             # not emptied: nothing to list
    # only the interventions the moved rows use were merged
    assert [e["Intervention_ID"] for e in recs[0]["Interventions"]] == ["D_Exp1_I1", "D_Exp1_I2", "D_Exp2_I2"]


def test_nothing_is_dropped_without_the_flag_and_the_drop_is_listed(tmp_path):
    root, props = dutta_project(tmp_path)
    result = AP.run(str(props), str(root), apply=True)
    recs = dread(root)
    assert [(r["Study_ID"], len(r["DV_Metrics"])) for r in recs] == [("D_Exp1", 2), ("D_Exp2", 2)]
    assert recs[1]["DV_Metrics"][0]["outcome_scope"] == "core"      # the ordinary change was applied
    drops = [s for s in result["structure"] if s["type"] == "drop"]
    assert drops and drops[0]["status"] == "held" and drops[0]["Study_ID"] == "D_Exp2"


def test_the_second_run_does_not_touch_a_file_whose_record_was_dropped(tmp_path):
    root, props = dutta_project(tmp_path)
    AP.run(str(props), str(root), apply=True, move_rows=True)
    once = (root / "Extraction" / "D (2024).json").read_bytes()
    second = AP.run(str(props), str(root), apply=True, move_rows=True)
    assert (root / "Extraction" / "D (2024).json").read_bytes() == once and second["written"] == []
    assert {r["outcome"] for r in second["log"]} == {"already"}


def test_record_level_changes_addressed_by_study_id(tmp_path):
    root, props = two_country_project(tmp_path, [
        change(None, "N_Analyzed@X2020_Exp1_GR", None, 69, "rule"),
        change(None, "n_arms@X2020_Exp1_NL", None, 2, "rule"),
        change(None, "N_Analyzed@X2020_Exp1_XX", None, 5, "rule")])
    held = AP.run(str(props), str(root), apply=False)
    out = {r["field"]: r for r in held["log"] if "@" in r["field"]}
    assert {r["outcome"] for r in out.values()} == {"held"}
    assert "needs --move-rows" in out["N_Analyzed@X2020_Exp1_GR"]["reason"]
    result = AP.run(str(props), str(root), apply=True, move_rows=True)
    recs = xread(root)
    assert recs[0]["N_Analyzed"] == 69 and recs[1]["n_arms"] == 2 and recs[1]["N_Analyzed"] == 461
    assert "N_Analyzed@X2020_Exp1_GR" not in recs[0]                       # never written as a literal key
    by = {r["field"]: r["outcome"] for r in result["log"] if "@" in r["field"]}
    assert by == {"N_Analyzed@X2020_Exp1_GR": "applied", "n_arms@X2020_Exp1_NL": "applied",
                  "N_Analyzed@X2020_Exp1_XX": "held"}
    assert not any("@" in k for rec in recs for k in rec)


def test_a_record_level_change_by_study_id_on_an_existing_record_needs_the_old_value(tmp_path):
    root, props = dutta_project(tmp_path)
    prop = json.loads((props / "D (2024).json").read_text(encoding="utf-8"))
    prop["changes"] = [change(None, "N_Analyzed@D_Exp1", 100, 250, "rule"),
                       change(None, "N_Analyzed@D_Exp2", 7, 8, "rule")]
    (props / "D (2024).json").write_text(json.dumps(prop), encoding="utf-8")
    result = AP.run(str(props), str(root), apply=True)
    assert dread(root)[0]["N_Analyzed"] == 250 and [r["outcome"] for r in result["log"]] == ["applied", "stale"]


def test_a_row_with_only_pre_post_cells_is_complete_for_the_validators_not_contradictory():
    import contract as CT
    cells = {k: 1.0 for k in ("m1i_pre", "sd1i_pre", "m2i_pre", "sd2i_pre", "m1i_post", "sd1i_post",
                              "m2i_post", "sd2i_post")}
    row = {"dv_name": "x", "n1i": 40, "n2i": 40, **cells}
    assert not CT.dv_has_effect(row) and CT.dv_has_prepost_cells(row) and CT.dv_is_complete(row)
    assert not CT.dv_is_complete({**row, "n1i": None, "n2i": None})                      # no arm sizes
    assert not CT.dv_is_complete({k: v for k, v in row.items() if k != "sd2i_post"})     # a cell missing
    assert not CT.dv_missing_reason_contradiction({**row, "missing_metrics_reason": "partial"})


def test_b_validate_accepts_the_lane_rows_that_carry_only_pre_post_cells(tmp_path):
    import B_validate as BV
    cells = {k: 1.0 for k in ("m1i_pre", "sd1i_pre", "m2i_pre", "sd2i_pre", "m1i_post", "sd1i_post",
                              "m2i_post", "sd2i_post")}
    assert BV.has_fallback({"n1i": 40, "n2i": 40, **cells})


# ---------------------------------------------------------------- owner decisions, second round (fix/overrides)
def test_nagler_keeps_every_outcome_transfer_and_is_not_excluded():
    rows = [dv("Counterarguing science"), dv("Science knowledge"), dv("Untouched outcome"),
            dv("Already out", eligible_primary=0)]
    recs = [record(rows)]
    changes = [change(0, "outcome_scope", None, "unrelated", "policy", "P-scope"),
               change(0, "eligible_primary", 1, 0, "policy", "P-scope"),
               change(1, "outcome_scope", None, "unrelated", "policy", "P-scope"),
               change(None, "Fulltext_Exclusion_Criterion", None, "domain_mismatch", "judgement")]
    study = AP.apply_study("Nagler et al. (2023)", recs, {"changes": changes})
    got = [(d["outcome_scope"], d["eligible_primary"]) for d in recs[0]["DV_Metrics"]]
    assert got == [("transfer", 0), ("transfer", 1), ("transfer", 1), ("transfer", 0)]
    assert "Fulltext_Exclusion_Criterion" not in recs[0]
    assert "Nagler et al. (2023)" not in AP.OWNER_EXCLUSIONS
    assert [r["outcome"] for r in study.log if r["field"] == "Fulltext_Exclusion_Criterion"] == ["held"]


def test_the_decisions_the_proposals_already_carry_need_no_override():
    for key in ("Tommasi et al. (2023)", "Jalbert et al. (2025)", "Hirshleifer et al. (2026)"):
        assert key not in AP.SCOPE_OVERRIDES and key not in AP.OWNER_EXCLUSIONS
    rows = [dv("California Critical Thinking Scale"), dv("Self-nudging: managing data"),
            dv("Truth rating of false Tweet (pooled)"), dv("Number of shares - Misinformation posts"),
            dv("Number of shares - Overall platform usage")]
    recs = [record(rows)]
    changes = [change(0, "outcome_scope", None, "unrelated", "policy", "P-scope"),
               change(0, "eligible_primary", 1, 0, "policy", "P-scope"),
               change(1, "outcome_scope", None, "transfer", "policy", "P-scope"),
               change(2, "eligible_primary", 1, 0, "rule"),
               change(3, "outcome_scope", None, "core", "policy", "P-scope"),
               change(4, "outcome_scope", None, "unrelated", "policy", "P-scope"),
               change(4, "eligible_primary", 1, 0, "policy", "P-scope")]
    AP.apply_study("Whatever (2026)", recs, {"changes": changes})
    got = [(d.get("outcome_scope"), d["eligible_primary"]) for d in recs[0]["DV_Metrics"]]
    assert got == [("unrelated", 0), ("transfer", 1), (None, 0), ("core", 1), ("unrelated", 0)]


# ---------------------------------------------------------------- the frozen folder
def frozen_dry_run(project, tmp_path):
    root, proposals = project
    out = tmp_path / "out"
    AP.run(str(proposals), str(root), apply=False, out=str(out))
    return root, proposals, out, out / AP.SNAPSHOT_NAME


def test_a_dry_run_with_out_copies_every_proposal_into_the_frozen_folder(project, tmp_path):
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    frozen = out / AP.FROZEN_DIR
    assert sorted(p.name for p in frozen.iterdir()) == ["S (2020).json"]        # no judgements_remaining
    assert (frozen / "S (2020).json").read_bytes() == (proposals / "S (2020).json").read_bytes()
    snap = AP.read_snapshot(str(snap_path))
    assert snap["frozen_dir"] == AP.FROZEN_DIR and snap["files"][0]["name"] == "S (2020).json"


def test_a_dry_run_without_out_writes_nothing_and_a_run_can_skip_the_copy(project, tmp_path):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=False)
    assert not (tmp_path / "out").exists()
    AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "o2"), freeze=False)
    assert not (tmp_path / "o2" / AP.FROZEN_DIR).exists()
    assert "frozen_dir" not in AP.read_snapshot(str(tmp_path / "o2" / AP.SNAPSHOT_NAME))


def test_the_apply_reads_the_frozen_copy_whatever_the_live_folder_becomes(project, tmp_path):
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    live = json.loads((proposals / "S (2020).json").read_text(encoding="utf-8"))
    live["changes"] = live["changes"][:1]                                    # the lane rewrites the file
    (proposals / "S (2020).json").write_text(json.dumps(live), encoding="utf-8")
    (proposals / "Late (2021).json").write_text(json.dumps({"key": "Late (2021)", "changes": []}), encoding="utf-8")
    (proposals / "S (2020).md").write_text("x", encoding="utf-8")
    code = AP.main(["--root", str(root), "--apply", "--snapshot", str(snap_path), "--out", str(tmp_path / "o2")])
    assert code == 0
    got = read(root)[0]
    assert got["DV_Metrics"][0]["posttest_type"] == 1 and got["control_group_type"] == 3     # the FROZEN content
    assert (root / "archive").exists()
    kept = list((root / "archive").glob("_lane_apply_*/proposals_frozen/S (2020).json"))
    assert len(kept) == 1 and kept[0].read_bytes() == (out / AP.FROZEN_DIR / "S (2020).json").read_bytes()


def test_a_frozen_file_that_no_longer_matches_its_hash_is_left_out(project, tmp_path):
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    (out / AP.FROZEN_DIR / "S (2020).json").write_text(json.dumps({"key": "S (2020)", "changes": [
        change(0, "yi", 0.3, 0.99)]}), encoding="utf-8")
    snapshot = AP.read_snapshot(str(snap_path))
    result = AP.run(str(out / AP.FROZEN_DIR), str(root), apply=True, snapshot=snapshot, from_frozen=True)
    assert result["written"] == [] and result["from_frozen"]
    assert any("frozen copy no longer matches" in why for _, why in result["notes"])
    assert read(root)[0]["DV_Metrics"][0]["yi"] == 0.3


def test_a_frozen_file_that_is_gone_is_listed(project, tmp_path):
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    (out / AP.FROZEN_DIR / "S (2020).json").unlink()
    result = AP.run(str(out / AP.FROZEN_DIR), str(root), apply=True, snapshot=AP.read_snapshot(str(snap_path)),
                    from_frozen=True)
    assert result["written"] == [] and any("gone from the frozen folder" in why for _, why in result["notes"])


def test_the_command_line_needs_neither_proposals_nor_the_live_folder(project, tmp_path, capsys):
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    for p in proposals.iterdir():
        p.unlink()
    proposals.rmdir()                                                        # the live folder is gone
    assert AP.main(["--root", str(root), "--snapshot", str(snap_path)]) == 0            # a dry run too
    text = capsys.readouterr().out
    assert "read from the frozen copy" in text and "hashes verified" in text
    assert AP.main(["--root", str(root), "--apply", "--snapshot", str(snap_path)]) == 0
    assert read(root)[0]["DV_Metrics"][0]["yi"] == 0.35


def test_a_missing_frozen_folder_is_an_error_unless_proposals_are_given(project, tmp_path):
    import shutil
    root, proposals, out, snap_path = frozen_dry_run(project, tmp_path)
    shutil.rmtree(out / AP.FROZEN_DIR)
    with pytest.raises(SystemExit):
        AP.main(["--root", str(root), "--snapshot", str(snap_path)])
    assert AP.main(["--root", str(root), "--snapshot", str(snap_path), "--proposals", str(proposals)]) == 0


def test_an_old_snapshot_without_a_frozen_folder_still_reads_the_live_folder(project, tmp_path):
    root, proposals = project
    AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "old"), freeze=False)
    snap_path = tmp_path / "old" / AP.SNAPSHOT_NAME
    with pytest.raises(SystemExit):
        AP.main(["--root", str(root), "--snapshot", str(snap_path)])           # no folder to read at all
    assert AP.main(["--root", str(root), "--proposals", str(proposals), "--apply",
                    "--snapshot", str(snap_path)]) == 0


# ---------------------------------------------------------------- kind owner (owner decisions of 2026-12-10)
def owner(row, field, old, new, decision="Q-B3", record_=0, **extra):
    return change(row, field, old, new, "owner", "", record_, decision=decision, **extra)


def test_an_owner_change_with_a_decision_is_applied_and_labelled():
    recs = [record([dv("Trait scale"), dv("Mechanism")])]
    prop = {"changes": [owner(0, "outcome_scope", None, "transfer"), owner(1, "outcome_scope", None, "unrelated")]}
    study = AP.apply_study("T (2026)", recs, prop)
    assert [d["outcome_scope"] for d in recs[0]["DV_Metrics"]] == ["transfer", "unrelated"]
    assert {r["decision"] for r in study.log} == {"Q-B3"} and {r["outcome"] for r in study.log} == {"applied"}
    assert study.touched[0]["owner Q-B3"] == 2


def test_an_owner_change_without_a_decision_and_a_plain_judgement_stay_held():
    recs = [record([dv("A")])]
    prop = {"changes": [owner(0, "outcome_scope", None, "transfer", decision=""),
                        change(0, "dv_domain", None, "trust", "judgement", decision="Q-B3")]}
    study = AP.apply_study("T (2026)", recs, prop)
    assert "outcome_scope" not in recs[0]["DV_Metrics"][0] and "dv_domain" not in recs[0]["DV_Metrics"][0]
    assert [r["outcome"] for r in study.log] == ["held", "held"]
    assert "without a decision" in study.log[0]["reason"]


def test_an_owner_decision_wins_the_cell_over_a_policy_change():
    recs = [record([dv("A")])]
    prop = {"changes": [change(0, "outcome_scope", None, "unrelated", "policy", "P-scope"),
                        owner(0, "outcome_scope", None, "core", "Q-B2")]}
    AP.apply_study("T (2026)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["outcome_scope"] == "core"


def test_an_owner_change_is_stale_safe_and_idempotent():
    recs = [record([dv("A", outcome_scope="core")])]
    prop = {"changes": [owner(0, "outcome_scope", "transfer", "unrelated")]}
    assert AP.apply_study("T (2026)", recs, prop).log[0]["outcome"] == "stale"
    recs = [record([dv("A")])]
    prop = {"changes": [owner(0, "outcome_scope", None, "unrelated")]}
    AP.apply_study("T (2026)", recs, prop)
    assert AP.apply_study("T (2026)", recs, prop).log[0]["outcome"] == "already"


def crit(new, old=None, decision="Q-A1"):
    return owner(None, "Fulltext_Exclusion_Criterion", old, new, decision)


def test_an_owner_exclusion_is_written_on_every_record_as_a_list():
    recs = [record([dv("A")]), record([dv("B")]), record([dv("C")])]
    study = AP.apply_study("Other (2026)", recs, {"changes": [crit("domain_mismatch")]})
    assert [r["Fulltext_Exclusion_Criterion"] for r in recs] == [["domain_mismatch"]] * 3
    assert [r["outcome"] for r in study.log] == ["applied"] * 3 and {r["decision"] for r in study.log} == {"Q-A1"}
    assert AP.apply_study("Other (2026)", recs, {"changes": [crit("domain_mismatch")]}).log[0]["outcome"] == "already"


def test_a_relabel_needs_the_old_criterion_and_a_clearing_means_include():
    recs = [record([dv("A")]), record([dv("B")])]
    recs[0]["Fulltext_Exclusion_Criterion"] = ["C1"]
    recs[1]["Fulltext_Exclusion_Criterion"] = "C1"                                  # the string form
    AP.apply_study("O (2026)", recs, {"changes": [crit("domain_mismatch", old=["C1"], decision="Q-T2")]})
    assert [r["Fulltext_Exclusion_Criterion"] for r in recs] == [["domain_mismatch"]] * 2
    AP.apply_study("O (2026)", recs, {"changes": [crit([], old="domain_mismatch", decision="Q-T2")]})
    assert [r["Fulltext_Exclusion_Criterion"] for r in recs] == [[], []]                      # included
    import study_exclusions as SE
    assert not any(str(r.get("Fulltext_Exclusion_Criterion") or "").strip() for r in recs)


def test_dropping_one_criterion_keeps_the_other():
    recs = [record([dv("A")])]
    recs[0]["Fulltext_Exclusion_Criterion"] = ["C1", "C4"]
    AP.apply_study("Saman (2025)", recs, {"changes": [crit(["C1"], old=["C1", "C4"], decision="Q-T2")]})
    assert recs[0]["Fulltext_Exclusion_Criterion"] == ["C1"]


def test_a_record_with_another_criterion_is_listed_not_overwritten_by_an_owner_change():
    recs = [record([dv("A")]), record([dv("B")])]
    recs[1]["Fulltext_Exclusion_Criterion"] = ["C2"]
    study = AP.apply_study("O (2026)", recs, {"changes": [crit("domain_mismatch")]})
    assert [r["outcome"] for r in study.log] == ["applied", "stale"]
    assert recs[1]["Fulltext_Exclusion_Criterion"] == ["C2"]


def test_an_owner_exclusion_beside_the_owner_list_is_not_applied_twice():
    recs = [record([dv("A")])]
    study = AP.apply_study("Comer et al. (2008)", recs, {"changes": [crit("domain_mismatch")]})
    assert recs[0]["Fulltext_Exclusion_Criterion"] == ["domain_mismatch"]
    assert [r["outcome"] for r in study.log if r["field"] == "Fulltext_Exclusion_Criterion"] == ["applied", "already"]


def test_the_report_lists_the_owner_changes_per_q_id(project, tmp_path, capsys):
    root, proposals = project
    prop = json.loads((proposals / "S (2020).json").read_text(encoding="utf-8"))
    prop["changes"] += [owner(0, "outcome_scope", None, "transfer", "Q-B3", record_=0),
                        crit("domain_mismatch", decision="Q-A1")]
    (proposals / "S (2020).json").write_text(json.dumps(prop), encoding="utf-8")
    import csv
    result = AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "out"))
    AP.report(result, False)
    text = capsys.readouterr().out
    assert "OWNER DECISIONS" in text and "Q-A1" in text and "Q-B3" in text
    with open(tmp_path / "out" / "lane_apply_log.csv", encoding="utf-8-sig") as fh:
        assert {r["decision"] for r in csv.DictReader(fh)} >= {"", "Q-A1", "Q-B3"}



# ---------------------------------------------------------------- repeated owner changes, notes
def test_a_later_owner_decision_supersedes_an_earlier_one_of_the_same_cell():
    recs = [record([dv("A", yi=0.558)])]
    prop = {"changes": [owner(0, "yi", 0.558, -0.869, "Q-F2"), owner(0, "yi", 0.558, -0.882, "Q-F4")]}
    study = AP.apply_study("C (2024)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["yi"] == -0.882
    assert [r["outcome"] for r in study.log] == ["stale", "applied"]
    assert "superseded by the owner decision Q-F4" in study.log[0]["reason"]


def test_the_same_value_proposed_twice_is_no_conflict_and_a_policy_never_beats_an_owner():
    recs = [record([dv("A", yi=0.5)])]
    prop = {"changes": [owner(0, "yi", 0.5, 0.7, "Q-F3"), owner(0, "yi", 0.5, 0.7, "Q-F4"),
                        change(0, "yi", 0.5, 0.9, "policy", "P-data")]}
    study = AP.apply_study("C (2024)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["yi"] == 0.7
    assert sorted(r["outcome"] for r in study.log) == ["already", "applied", "stale"]


def test_the_first_policy_change_still_wins_without_an_owner_change():
    recs = [record([dv("A", yi=0.5)])]
    prop = {"changes": [change(0, "yi", 0.5, 0.6, "rule"), change(0, "yi", 0.5, 0.8, "rule")]}
    AP.apply_study("C (2024)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["yi"] == 0.6


def test_several_texts_for_one_note_field_are_joined_and_all_kept():
    recs = [record([dv("A")])]
    prop = {"changes": [owner(None, "study_issues", None, "eyewitness_misinformation_family: marker", "Q-T2-include"),
                        owner(None, "study_issues", None, "Study 1 has no estimable debriefing effect",
                              "Q-T2-include"),
                        owner(None, "study_issues", None, "eyewitness_misinformation_family: marker",
                              "Q-T2-include")]}
    study = AP.apply_study("G (2022)", recs, prop)
    assert recs[0]["study_issues"] == ("eyewitness_misinformation_family: marker\n"
                                       "Study 1 has no estimable debriefing effect")
    assert [r["outcome"] for r in study.log].count("applied") == 1
    assert AP.apply_study("G (2022)", recs, prop).log[0]["outcome"] == "already"


def test_an_owner_decision_applies_after_an_earlier_change_of_the_same_proposal_was_applied():
    """The rule moved 0.35 -> 0.39 earlier; the owner decision (old 0.35) sets 0.38 on top of it."""
    prop = {"changes": [change(1, "yi", 0.35, 0.39, "rule"), owner(1, "yi", 0.35, 0.38, "Q-F4")]}
    recs = [record([dv("A"), dv("B", yi=0.39)])]
    study = AP.apply_study("C (2024)", recs, prop)
    assert recs[0]["DV_Metrics"][1]["yi"] == 0.38
    assert sorted(r["outcome"] for r in study.log) == ["applied", "stale"]
    other = [record([dv("A"), dv("B", yi=0.8)])]                                   # an unrelated value stays stale
    assert [r["outcome"] for r in AP.apply_study("C (2024)", other, prop).log] == ["stale", "stale"]



def test_the_lane_pass_tag_is_in_the_log_and_the_report(project, tmp_path, capsys):
    import csv
    root, proposals = project
    prop = json.loads((proposals / "S (2020).json").read_text(encoding="utf-8"))
    prop["changes"] += [dict(change(None, "randomisation", None, "individual", "policy", "P-design"), **{"pass": "r59-randomisation"}),
                        dict(change(0, "outcome_scope", None, "core", "judgement", "P-scope"), **{"pass": "r59-scope"})]
    (proposals / "S (2020).json").write_text(json.dumps(prop), encoding="utf-8")
    result = AP.run(str(proposals), str(root), apply=False, out=str(tmp_path / "out"))
    AP.report(result, False)
    text = capsys.readouterr().out
    assert "LANE PASSES" in text and "r59-randomisation / policy / P-design / randomisation" in text
    assert "r59-scope / judgement / P-scope / outcome_scope" in text
    with open(tmp_path / "out" / "lane_apply_log.csv", encoding="utf-8-sig") as fh:
        assert {r["pass"] for r in csv.DictReader(fh)} >= {"", "r59-randomisation", "r59-scope"}


def test_a_later_change_that_continues_an_earlier_one_wins_the_chain():
    """Round 1 moved 1.04 -> 1.08 (applied earlier); the paired-variance pass moves 1.08 -> 0.77."""
    prop = {"changes": [change(0, "yi", 1.04, 1.08, "policy", "P-data"), change(0, "yi", 1.08, 0.77, "policy", "P-data")]}
    for current, outcomes in ((1.08, ["already", "applied"]), (1.04, ["already", "applied"])):
        recs = [record([dv("A", yi=current)])]
        study = AP.apply_study("E (2024)", recs, prop)
        assert recs[0]["DV_Metrics"][0]["yi"] == 0.77 and [r["outcome"] for r in study.log] == outcomes
    assert AP.apply_study("E (2024)", recs, prop).log[1]["outcome"] == "already"             # idempotent
    other = [record([dv("A", yi=0.5)])]                                                       # a value off the chain
    assert [r["outcome"] for r in AP.apply_study("E (2024)", other, prop).log] == ["already", "stale"]


def test_two_unrelated_changes_of_one_cell_still_keep_the_first():
    prop = {"changes": [change(0, "yi", 0.5, 0.6, "policy", "P-data"), change(0, "yi", 0.5, 0.8, "policy", "P-data")]}
    recs = [record([dv("A", yi=0.5)])]
    study = AP.apply_study("E (2024)", recs, prop)
    assert recs[0]["DV_Metrics"][0]["yi"] == 0.6 and [r["outcome"] for r in study.log] == ["applied", "stale"]
