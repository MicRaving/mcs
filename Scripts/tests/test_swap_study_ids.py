"""The Study_ID swap across the canonical file and the other routes (dry run by default)."""
import json
import os

import pytest

import swap_study_ids_routes as SW

KEY = "F et al. (2026 b)"
E1, E2 = "F2026_Exp1", "F2026_Exp2"


def rec(sid, n, rows=2, arms=4, with_ivs=True):
    r = {"Study_ID": sid, "N_Analyzed": n, "n_arms": arms, "Rationale_Notes": "note",
         "DV_Metrics": [{"dv_name": f"dv{j}", "Intervention_ID": f"{sid}_I{1 + j % 2}"} for j in range(rows)]}
    if with_ivs:
        r["Interventions"] = [{"Intervention_ID": f"{sid}_I1"}, {"Intervention_ID": f"{sid}_I2"}]
    return r


def write(path, data, crlf=True):
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if crlf:
        text = text.replace("\n", "\r\n") + "\r\n"
    path.write_text(text, encoding="utf-8", newline="")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for d in ("Extraction", "Codings", "Datasets/" + KEY, "Reproduction"):
        (root / d).mkdir(parents=True)
    # the canonical labelling is swapped: record 0 (N 627) is the paper's experiment 2
    write(root / "Extraction" / f"{KEY}.json", [rec(E1, 627), rec(E2, 637)])
    write(root / "Codings" / f"{KEY} - DS.json", [rec(E1, 627), rec(E2, 637)])           # follows the canonical
    write(root / "Codings" / f"{KEY} - SB.json", [rec(E1, 637), rec(E2, 630)])           # paper-correct
    write(root / "Codings" / f"{KEY} - MM.json", [rec("F2026b_Exp1", 637, with_ivs=False),
                                                   rec("F2026b_Exp2", 630, with_ivs=False)])
    (root / "Codings" / f"{KEY} - SB.md").write_text(f"{E1} is the first experiment", encoding="utf-8")
    (root / "Datasets" / KEY / f"{KEY} - repro_facts.json").write_text(f'{{"{E1}": 1, "{E2}": 2}}', encoding="utf-8")
    (root / "Reproduction" / f"{KEY}.md").write_text(f"{E1}, {E2}, {E1}", encoding="utf-8")
    props = tmp_path / "props"
    props.mkdir()
    changes = [{"record": 0, "row": None, "field": "Study_ID", "old": E1, "new": E2, "kind": "rule"},
               {"record": 1, "row": None, "field": "Study_ID", "old": E2, "new": E1, "kind": "rule"}]
    (props / f"{KEY}.json").write_text(json.dumps({"key": KEY, "round": 17, "changes": changes}), encoding="utf-8")
    return root, props


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def mapping(props):
    return SW.mapping_from_proposal(str(props), KEY)


def ids(root, rel):
    return [r["Study_ID"] for r in json.loads((root / rel).read_text(encoding="utf-8"))]


def test_a_dry_run_writes_nothing_and_decides_each_route_by_content(project):
    root, props = project
    before = snapshot(root)
    pl = SW.plan(str(root), KEY, mapping(props))
    assert snapshot(root) == before and not pl["problems"]
    by = {f["name"]: f for f in pl["files"] if f.get("records")}
    ds, sb, mm = (by[f"{KEY} - {c}.json"] for c in ("DS", "SB", "MM"))
    assert ds["targets"] == {0: E2, 1: E1}                                   # the old labelling follows
    assert sb["targets"] == {} and [r["action"] for r in sb["records"]] == ["keep (already right)"] * 2
    assert mm["targets"] == {} and all("another naming scheme" in r["action"] for r in mm["records"])


def test_the_other_mentions_are_listed_and_never_edited(project):
    root, props = project
    pl = SW.plan(str(root), KEY, mapping(props))
    rels = {k.replace("\\", "/") for k in pl["mentions"]}
    assert f"Codings/{KEY} - SB.md" in rels and f"Reproduction/{KEY}.md" in rels
    assert f"Datasets/{KEY}/{KEY} - repro_facts.json" in rels
    assert pl["mentions"][os.path.join("Reproduction", f"{KEY}.md")][E1] == 2


def test_apply_changes_the_canonical_file_and_the_following_route_only(project):
    root, props = project
    before = snapshot(root)
    pl = SW.plan(str(root), KEY, mapping(props))
    result = SW.apply_plan(str(root), pl, stamp="2026-12-10")
    after = snapshot(root)
    changed = {k for k in after if after[k] != before.get(k)} - {k for k in after if k.startswith("archive")}
    assert {c.replace("\\", "/") for c in changed} == {f"Extraction/{KEY}.json", f"Codings/{KEY} - DS.json"}
    assert ids(root, f"Extraction/{KEY}.json") == [E2, E1] and ids(root, f"Codings/{KEY} - DS.json") == [E2, E1]
    assert ids(root, f"Codings/{KEY} - SB.json") == [E1, E2]                     # untouched
    assert len(result["written"]) == 2


def test_the_intervention_ids_follow_their_record_and_nothing_else_changes(project):
    root, props = project
    SW.apply_plan(str(root), SW.plan(str(root), KEY, mapping(props)))
    got = json.loads((root / "Extraction" / f"{KEY}.json").read_text(encoding="utf-8"))
    assert got[0]["Study_ID"] == E2 and [i["Intervention_ID"] for i in got[0]["Interventions"]] == [f"{E2}_I1", f"{E2}_I2"]
    assert {d["Intervention_ID"] for d in got[0]["DV_Metrics"]} <= {f"{E2}_I1", f"{E2}_I2"}
    assert got[0]["N_Analyzed"] == 627 and [d["dv_name"] for d in got[0]["DV_Metrics"]] == ["dv0", "dv1"]
    assert "Study_ID swap" in got[0]["Rationale_Notes"] and got[0]["Rationale_Notes"].startswith("note\n")
    ds = json.loads((root / "Codings" / f"{KEY} - DS.json").read_text(encoding="utf-8"))
    assert "Rationale_Notes" in ds[0] and ds[0]["Rationale_Notes"] == "note"      # another coder's note stays


def test_the_intervention_ids_can_be_left_alone(project):
    root, props = project
    SW.apply_plan(str(root), SW.plan(str(root), KEY, mapping(props), rename_interventions=False))
    got = json.loads((root / "Extraction" / f"{KEY}.json").read_text(encoding="utf-8"))
    assert got[0]["Study_ID"] == E2 and got[0]["Interventions"][0]["Intervention_ID"] == f"{E1}_I1"


def test_every_file_is_archived_first_and_keeps_its_format(project):
    root, props = project
    before = snapshot(root)
    SW.apply_plan(str(root), SW.plan(str(root), KEY, mapping(props)), stamp="2026-12-10")
    arch = root / "archive" / "_study_id_swap_2026-12-10"
    assert (arch / "Extraction" / f"{KEY}.json").read_bytes() == before[os.path.join("Extraction", f"{KEY}.json")]
    assert (arch / "Codings" / f"{KEY} - DS.json").read_bytes() == before[os.path.join("Codings", f"{KEY} - DS.json")]
    assert not (arch / "Codings" / f"{KEY} - SB.json").exists()
    raw = (root / "Extraction" / f"{KEY}.json").read_bytes()
    assert b"\r\n" in raw and raw.endswith(b"\r\n")


def test_a_second_run_finds_nothing_to_change(project):
    root, props = project
    SW.apply_plan(str(root), SW.plan(str(root), KEY, mapping(props)))
    once = snapshot(root)
    pl = SW.plan(str(root), KEY, mapping(props))
    assert SW.canonical_changes(pl) == [] and all(not f.get("targets") for f in pl["files"])
    result = SW.apply_plan(str(root), pl)
    assert result["written"] == [] and snapshot(root) == once


def test_an_ambiguous_route_is_left_alone_unless_allowed(project):
    root, props = project
    write(root / "Codings" / f"{KEY} - DS.json", [rec(E1, 630), rec(E2, 630)])         # N says nothing
    pl = SW.plan(str(root), KEY, mapping(props))
    ds = next(f for f in pl["files"] if f["name"].endswith("DS.json"))
    assert ds["status"].startswith("ambiguous")
    SW.apply_plan(str(root), pl)
    assert ids(root, f"Codings/{KEY} - DS.json") == [E1, E2]
    assert ids(root, f"Extraction/{KEY}.json") == [E2, E1]                              # the canonical file still moves


def test_a_new_id_that_belongs_to_another_key_is_refused(project):
    root, props = project
    write(root / "Extraction" / "Other (2020).json", [rec("F2026_Exp9", 100)])
    mapping_ = {0: (E1, "F2026_Exp9"), 1: (E2, E1)}
    pl = SW.plan(str(root), KEY, mapping_)
    assert any("belong to another key" in p for p in pl["problems"])
    with pytest.raises(SystemExit):
        SW.apply_plan(str(root), pl)
    assert ids(root, f"Extraction/{KEY}.json") == [E1, E2]


def test_ids_that_would_collide_inside_the_file_are_refused(project):
    root, _ = project
    pl = SW.plan(str(root), KEY, {0: (E1, E2)})                  # record 1 keeps E2
    assert any("not be unique" in p for p in pl["problems"])


def test_a_stale_proposal_is_refused(project):
    root, _ = project
    pl = SW.plan(str(root), KEY, {0: ("Something else", E2)})
    assert any("holds" in p for p in pl["problems"])


def test_a_key_a_running_master_batch_holds_is_refused(project):
    root, props = project
    route = root / "temp" / "mm_route"
    (route / "master_batches").mkdir(parents=True)
    (route / "master_state.json").write_text(json.dumps({"batches": {"b1": {"status": "running"}}}), encoding="utf-8")
    (route / "master_batches" / "b1.txt").write_text(f"Study key: {KEY}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        SW.apply_plan(str(root), SW.plan(str(root), KEY, mapping(props)))


def test_the_command_line_is_a_dry_run_without_apply_and_takes_a_map(project, tmp_path, capsys):
    root, props = project
    before = snapshot(root)
    assert SW.main(["--key", KEY, "--root", str(root), "--proposals", str(props), "--out", str(tmp_path / "o")]) == 0
    text = capsys.readouterr().out
    assert "DRY RUN" in text and "change to F2026_Exp2" in text and snapshot(root) == before
    assert (tmp_path / "o" / "study_id_swap_plan.csv").is_file()
    assert SW.main(["--key", KEY, "--root", str(root), "--map", f"{E1}={E2}", "--map", f"{E2}={E1}", "--apply"]) == 0
    assert ids(root, f"Extraction/{KEY}.json") == [E2, E1]
