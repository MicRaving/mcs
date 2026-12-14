"""The lane setting ``reconcile_routes`` and reconcile with ONE other route (canonical vs DS).

Unit tests for the route list, the runnable rules and the single-route classification, plus an end to end
run of the prep on a synthetic key (the existing triage in a mini project, canonical untouched, protected
differences in the human queue, the rest in the master agent's worklist).
"""
from __future__ import annotations

import csv
import hashlib
import json
import os

import pytest

import inbox_lib as L
import inbox_reconcile as RC
import inbox_route as R

KEY = "Smith et al. (2026)"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    for sub in ("Papers/inbox", "Text", "Extraction", "Codings", "Datasets", "Results", "Project", "temp"):
        (root / sub).mkdir(parents=True)
    monkeypatch.setenv("INBOX_ROOT", str(root))
    R.set_root(str(root))
    return root


def seed(keys=(KEY,), **done):
    with R.transaction() as st:
        for i, k in enumerate(keys):
            e = R.new_entry({"title": "t", "doi": "", "year": "2026", "records": [], "c3_only": False})
            e["created"] = 1000 + i
            R.set_stage(e, "intake", "done")
            R.set_stage(e, "canonical", "done")
            for s in done.get("done", ()):
                R.set_stage(e, s, "done")
            st["keys"][k] = e
    return list(keys)


def jobs(parallel=True, stages=None, allow=False):
    return R.runnable(R.load_state(), parallel, stages, allow)


# ------------------------------------------------------------------ the setting
def test_route_lists_are_validated_and_ordered():
    assert RC.normalize_routes("sb, ds") == ["ds", "sb"]
    assert RC.normalize_routes(["MM", "mm"]) == ["mm"]
    for bad in ("", "xx", []):
        with pytest.raises(ValueError):
            RC.normalize_routes(bad)


def test_the_plan_names_voters_and_evidence():
    assert RC.plan(["ds", "mm", "sb"]) == {"routes": ["ds", "mm", "sb"], "voters": ["mm", "sb"],
                                           "evidence": ["ds"], "single": False}
    assert RC.plan(["ds"])["voters"] == ["ds"] and RC.plan(["ds"])["single"] is True
    assert RC.plan(["mm"])["single"] and RC.plan(["ds", "mm"])["voters"] == ["mm"]
    assert RC.plan(["mm", "sb"])["evidence"] == [] and not RC.plan(["mm", "sb"])["single"]


def test_the_setting_defaults_to_all_three_and_is_written_by_the_command(proj, capsys):
    seed()
    assert R.reconcile_routes(R.load_state()) == ["ds", "mm", "sb"]
    assert R.main(["--set-reconcile-routes", "ds"]) == 0
    assert R.load_state()["reconcile_routes"] == ["ds"]
    assert R.load_state()["keys"][KEY]["stages"]["intake"]["status"] == "done"      # nothing else moved
    capsys.readouterr()
    R.main(["--status"])
    assert "reconcile waits for: ds" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        R.main(["--set-reconcile-routes", "nonsense"])
    assert R.load_state()["reconcile_routes"] == ["ds"]


def test_an_old_state_without_the_setting_behaves_as_before(proj):
    seed()
    st = R.load_state()
    assert "reconcile_routes" not in st
    assert [j[1] for j in R.runnable(st, True)] == ["ds", "mm", "sb"]
    assert R.runnable(st, True, ["reconcile"]) == []


# ------------------------------------------------------------------ the queue honours it
def test_reconcile_waits_only_for_the_listed_routes(proj):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    assert [j[1] for j in jobs()] == ["reconcile"]                       # mm/sb are not waited for
    R.main(["--set-reconcile-routes", "ds,mm"])
    assert [j[1] for j in jobs()] == ["mm"]                              # now it waits for mm
    R.main(["--set-reconcile-routes", "ds,mm,sb"])
    assert [j[1] for j in jobs()] == ["mm", "sb"]


def test_unlisted_routes_are_not_handed_out_even_when_stages_names_them(proj, capsys):
    seed()
    R.main(["--set-reconcile-routes", "ds"])
    capsys.readouterr()
    assert jobs(stages=["mm", "sb"]) == []                               # --stages mm,sb gets nothing
    assert jobs(stages=["ds"]) == [(KEY, "ds")]
    assert [j[1] for j in jobs()] == ["ds"]
    R.main(["--next-stage", "5", "--parallel-routes", "--stages", "mm,sb"])
    assert json.loads(capsys.readouterr().out) == []
    assert R.main(["--has-work", "2", "--stages", "mm,sb", "--parallel-routes"]) == 1
    capsys.readouterr()
    # an explicit override hands them out (reliability codings)
    assert [j[1] for j in jobs(stages=["mm", "sb"], allow=True)] == ["mm", "sb"]
    assert R.main(["--has-work", "2", "--stages", "mm,sb", "--parallel-routes",
                   "--allow-unlisted-routes"]) == 0
    capsys.readouterr()
    R.main(["--next-stage", "5", "--parallel-routes", "--stages", "mm,sb", "--allow-unlisted-routes"])
    assert [j["stage"] for j in json.loads(capsys.readouterr().out)] == ["mm", "sb"]


def test_a_reconciled_key_is_never_reopened_and_later_routes_are_only_compared(proj):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "reconcile", "done", routes=["ds"])
    assert R.key_phase(R.load_state()["keys"][KEY]) == "done"
    assert jobs() == []                                                  # not reconciled again, no mm/sb
    R.main(["--set-reconcile-routes", "ds,mm,sb"])                       # later: MM/SB become routes
    assert [j[1] for j in jobs()] == ["mm", "sb"]                        # coded for comparison ...
    assert not any(j[1] == "reconcile" for j in jobs())                  # ... never a second reconcile
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "mm", "done")
        R.set_stage(st["keys"][KEY], "sb", "done")
    assert jobs() == []
    assert R.load_state()["keys"][KEY]["stages"]["reconcile"]["routes"] == ["ds"]


# ------------------------------------------------------------------ the single-route classification
def row(field, kind="field", rule="paper: read the paper, settle the value", routes=None):
    return {"study_key": KEY, "kind": kind, "field": field, "dv": "", "rule": rule, "why": "",
            "routes": json.dumps(routes or {"canonical": "a", "SB": "b"})}


def test_protected_differences_and_the_experiment_count_go_to_the_human_queue():
    agent = [row(f) for f in ("n_arms", "control_group_type", "Fully_Within", "Fulltext_Exclusion_Criterion",
                              "eligible_primary", "dv_polarity", "yi", "vi", "d_val", "t_val", "n1i",
                              "m2i", "sd1i", "df_den", "r_val")]
    agent += [row("", kind="n_experiments")]
    agent += [row("Setting"), row("dv_domain", kind="dv"), row("Intervention_Type"),
              row("N_Analyzed", rule="majority: 2 of 2 routes agree")]
    human, kept = RC.classify_single([row("eligible_primary", rule="human: judgement, no majority")],
                                     agent, "DS", "SB")
    assert {r["field"] for r in kept} == {"Setting", "dv_domain", "Intervention_Type", "N_Analyzed"}
    assert len(human) == 1 + 16
    assert all(r["rule"].startswith("human") for r in human)
    assert all(r["rule"].startswith("paper") for r in kept)          # no "majority" survives
    assert all('"DS"' in r["routes"] and '"SB"' not in r["routes"] for r in human + kept)


def test_the_head_of_the_worklist_is_rewritten_for_one_route_and_still_matches_the_builder():
    import build_master_agent_worklist as B
    text, n = RC.rewrite_head(B.HEAD.format(root="/r", fields="-"), "DS")
    assert n == 3                       # the builder's wording changed -> update _HEAD_REWRITES
    assert "three" not in text.split("WHAT TO READ")[0]
    assert "Codings/<Key> - SB.json" not in text and "Codings/<Key> - MM.json" not in text
    assert "Codings/<Key> - DS.json" in text


# ------------------------------------------------------------------ end to end on a synthetic key
def dv(name, g1="Group A", g2="Group B", **kw):
    base = {"dv_name": name, "dv_domain": ["credibility"], "dv_polarity": 1, "contrast_type": 1,
            "eligible_primary": 1, "timepoint_1": "post", "group1_label": g1, "group2_label": g2,
            "comparison_label": "posttest", "yi": 0.30, "vi": 0.04, "score_types": ["separate_true"],
            "effect_size_type_reported": ["d"]}
    base.update(kw)
    return base


def record(**kw):
    rec = {"Study_ID": "Smith2026_Exp1", "Year": 2026, "Authors": "Smith, A", "Title": "A paper",
           "Study_Description": "d", "Intervention_Type": ["other"], "Intervention_Type_Detail": "x",
           "n_arms": 2, "control_group_type": 1, "Setting": 1, "N_Analyzed": 200,
           "Fulltext_Exclusion_Criterion": [],
           "DV_Metrics": [dv("Credibility of true news (Group A vs Group B, posttest)"),
                          dv("Sharing intention (Group A vs Group B, posttest)", yi=0.1,
                             dv_domain=["sharing_intention"])]}
    rec.update(kw)
    return rec


def write_codings(proj, canonical, ds):
    (proj / "Extraction" / (KEY + ".json")).write_text(json.dumps(canonical), encoding="utf-8")
    (proj / "Codings" / (KEY + " - DS.json")).write_text(json.dumps(ds), encoding="utf-8")
    (proj / "Papers" / (KEY + ".pdf")).write_bytes(b"%PDF-1.4 stub")
    (proj / "Text" / (KEY + ".txt")).write_text("text " * 400, encoding="utf-8")


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def human_rows(proj):
    p = proj / "temp" / "inbox_route" / "human_queue.csv"
    if not p.is_file():
        return []
    return list(csv.DictReader(open(p, encoding="utf-8")))


def test_end_to_end_prep_with_only_ds(proj):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    can = [record()]
    ds_dvs = [
        # the same two rows, named by the OUTCOME alone (the contrast-aligned pass must pair them)
        dv("Credibility of true news", g1="Group A (control)", g2="Group B (treatment)",
           dv_domain=["trust"], yi=0.55),
        dv("Sharing intention", g1="Group A (control)", g2="Group B (treatment)", eligible_primary=0,
           yi=0.1),
    ]
    ds = [record(Setting=3, n_arms=3, control_group_type=2, DV_Metrics=ds_dvs)]
    write_codings(proj, can, ds)
    before = sha(proj / "Extraction" / (KEY + ".json"))
    text, info = R.reconcile_prep(KEY)
    assert sha(proj / "Extraction" / (KEY + ".json")) == before                 # canonical untouched
    assert info["single_route"] is True and info["majority_applied"] == 0 and info["head_rewritten"] == 3
    assert not (proj / "archive").exists()                                      # nothing was applied
    fields = {r["field"] for r in human_rows(proj)}
    assert {"n_arms", "control_group_type", "yi", "eligible_primary"} <= fields   # protected -> human
    assert "Setting" not in fields and "dv_domain" not in fields
    assert all(r["rule"].startswith("human") for r in human_rows(proj))
    assert all("DS" in r["routes"] for r in human_rows(proj))
    # the master agent's list: what the paper can settle, in the DS wording, nothing protected
    assert "Setting" in text and "dv_domain" in text
    items = [ln for ln in text.splitlines() if ln.lstrip().startswith("- field:")]
    assert items and not any(any(p in ln for p in ("n_arms", "control_group_type", "eligible_primary",
                                                    " yi ")) for ln in items)
    assert "DS         Codings/<Key> - DS.json" in text
    snap = L.read_json(os.path.join(R.scratch(KEY), "protected_snapshot.json"))
    assert snap and snap[0]["n_arms"] == 2                                      # the canonical values
    # a rerun adds nothing to the human queue
    n = len(human_rows(proj))
    R.reconcile_prep(KEY)
    assert len(human_rows(proj)) == n


def test_the_prompt_for_one_route_says_so_and_reads_only_ds(proj):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    write_codings(proj, [record()], [record(Setting=3)])
    p = R.build_prompt(KEY, "reconcile")
    assert p.splitlines()[0] == "MODEL: claude-agent/sonnet#high"
    assert "ONE OTHER ROUTE, NO MAJORITY" in p
    assert "Codings/%s - DS.json for THIS key only" % KEY in p
    assert "MM.json" not in p.split("THE WORKLIST")[0] and "SB" not in p.split("THE WORKLIST")[0]
    assert "FOR THE HUMAN MASTER" in p


@pytest.fixture
def validators_ok(monkeypatch):
    monkeypatch.setattr(R, "run_validator", lambda script, args, timeout=600: (True, "ok"))


def test_with_no_difference_the_stage_closes_by_itself(proj, capsys, validators_ok):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    write_codings(proj, [record()], [record()])
    cap = capsys
    cap.readouterr()
    R.main(["--next-stage", "1", "--stages", "reconcile", "--with-prompt"])
    out = json.loads(cap.readouterr().out)
    assert out[0]["stage"] == "reconcile" and "nothing for the master agent" in out[0].get("auto", "")
    slot = R.load_state()["keys"][KEY]["stages"]["reconcile"]
    assert slot["status"] == "done" and slot["routes"] == ["ds"]


def test_a_difference_only_in_protected_fields_goes_to_the_human_without_a_sonnet_job(
        proj, capsys, validators_ok):
    seed(done=["ds"])
    R.main(["--set-reconcile-routes", "ds"])
    write_codings(proj, [record()], [record(n_arms=3)])
    capsys.readouterr()
    R.main(["--next-stage", "1", "--stages", "reconcile", "--with-prompt"])
    out = json.loads(capsys.readouterr().out)
    assert "nothing for the master agent" in out[0]["auto"]
    assert [r["field"] for r in human_rows(proj)] == ["n_arms"]


def test_compare_route_writes_a_csv_and_leaves_the_canonical_alone(proj, capsys):
    seed(done=["ds"])
    write_codings(proj, [record()], [record(Setting=3, n_arms=3)])
    before = sha(proj / "Extraction" / (KEY + ".json"))
    assert R.main(["--compare-route", KEY, "ds"]) == 0
    assert sha(proj / "Extraction" / (KEY + ".json")) == before
    rows = list(csv.DictReader(open(proj / "temp" / "inbox_route" / "work" / KEY / "ds_compare.csv",
                                    encoding="utf-8-sig")))
    cls = {r["field"]: r["class"] for r in rows}
    assert cls["n_arms"].startswith("protected") and cls["Setting"] == "open question"
    assert not (proj / "temp" / "inbox_route" / "human_queue.csv").exists()         # compare only
