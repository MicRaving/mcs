"""The SN abstract-screening route: queue, blind batches, merge shape, kappa math."""
from __future__ import annotations

import csv
import gzip
import itertools
import json
import os

import pytest

import sn_screen_irr as IRR
import sn_screen_lib as L
import sn_screen_route as R

CRITERIA = L.load_criteria()          # the repo's own scheme criteria


# ------------------------------------------------------------------ fixtures
def og_entry(verdicts, decision=None, rationale="SECRET-OG-RATIONALE"):
    return {"an": "x", "coder": "OG",
            "criteria": {k: {"verdict": v, "certainty": "High", "rationale": rationale}
                         for k, v in zip(L.CRITERIA, verdicts)},
            "decision": decision if decision is not None else L.derive_decision(
                dict(zip(L.CRITERIA, verdicts))),
            "id": "x", "saved_at": "2026-01-01T00:00:00"}


YES = ("Yes",) * 4
NO = ("No", "No", "Yes", "No")
UNS = ("Yes", "Unsure", "Yes", "Yes")


@pytest.fixture
def world(tmp_path):
    """A 40-record corpus: 3 unsure, 1 incomplete, 30 exclude, 6 include; one repeat an."""
    rows = []
    for i in range(40):
        rows.append({"an": f"{1000 + i}", "title": f"Title {i}", "abstract": f"Abstract {i}",
                     "authors": "A, B", "year": "2024.0", "doi": f"10.1/{i}", "source": "J"})
    rows[39]["an"] = rows[0]["an"]            # a repeated accession number -> row alias
    rows[38]["an"] = ""                       # no accession number -> row alias
    path = tmp_path / "Project"
    path.mkdir()
    with gzip.open(path / "master_records.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    recs = L.read_records(str(tmp_path))
    og = {}
    for n, r in enumerate(recs):
        if n < 3:
            og[r["uid"]] = og_entry(UNS)
        elif n == 3:
            og[r["uid"]] = og_entry(("", "", "", ""), decision="")
        elif n < 34:
            og[r["uid"]] = og_entry(NO)
        else:
            og[r["uid"]] = og_entry(YES)
    paths = R.Paths(str(tmp_path / "data"))
    return {"root": str(tmp_path), "recs": recs, "og": og, "paths": paths}


def plan(world, size=10, seed=7):
    return R.make_plan(world["paths"], world["recs"], world["og"], size, seed, CRITERIA)


def code_batch(world, bid, verdicts=YES):
    items = [{"an": a, **{k: [v, "High", f"because {k}"] for k, v in zip(L.CRITERIA, verdicts)}}
             for a in R.batch_ans(world["paths"], bid)]
    L.write_json(world["paths"].result(bid), items)
    return items


# ------------------------------------------------------------------ record ids
def test_uid_rule_matches_og_alias_keys(world):
    uids = [r["uid"] for r in world["recs"]]
    assert len(uids) == len(set(uids)) == 40
    assert uids[0] == "1000"
    assert uids[38] == "row-40"            # blank an: header is row 1, so record 39 is row 40
    assert uids[39] == "row-41"            # a repeat of 1000 is keyed by its row, not "1000#2"


# ------------------------------------------------------------------ decision rule
def test_decision_rule_equals_the_apps_screen_outcome():
    screening_lib = pytest.importorskip("screening_lib")
    app_criteria = [{"key": c["key"], "pass_values": c.get("pass_values"),
                     "gating": c.get("gating", True), "kind": c.get("kind")} for c in CRITERIA]
    for combo in itertools.product(("Yes", "No", "Unsure", ""), repeat=4):
        verdicts = dict(zip(L.CRITERIA, combo))
        assert L.derive_decision(verdicts, CRITERIA) == screening_lib.screen_outcome(
            app_criteria, lambda k: verdicts.get(k)), combo


def test_decision_rule_table():
    d = lambda *v: L.derive_decision(dict(zip(L.CRITERIA, v)))      # noqa: E731
    assert d("Yes", "Yes", "Yes", "Yes") == "Include"
    assert d("Yes", "No", "Unsure", "Yes") == "Exclude"
    assert d("Yes", "Unsure", "Yes", "Yes") == "Unsure"
    assert d("Yes", "Yes", "", "Yes") == ""
    assert d("", "No", "", "") == "Exclude"


def test_og_unscreened_is_blank_and_criteria_beat_a_stale_decision():
    entry = og_entry(("Unscreened", "No", "Yes", "Yes"), decision="Include")
    assert L.entry_verdicts(entry)["C1"] == ""
    assert L.entry_decision(entry) == "Exclude"
    assert L.entry_decision(og_entry(("Yes", "Unsure", "Yes", "Yes"), decision="")) == "Unsure"
    assert L.entry_decision({"decision": "Include", "criteria": {}}) == "Include"


# ------------------------------------------------------------------ plan / blind
def test_plan_priority_order_and_balanced_sizes(world):
    state = plan(world, size=10)
    phases = {p["name"]: p for p in state["phases"]}
    assert phases["unsure_incomplete"]["records"] == 4 and phases["exclude"]["records"] == 30
    assert phases["include"]["records"] == 6
    assert [p["name"] for p in state["phases"]] == ["unsure_incomplete", "exclude", "include"]
    # first batch holds exactly the 4 unsure/incomplete records
    first = set(R.batch_ans(world["paths"], "B0001"))
    expect = {r["uid"] for n, r in enumerate(world["recs"]) if n < 4}
    assert first == expect
    sizes = [b["n"] for b in state["batches"].values()]
    assert sum(sizes) == 40
    ex = [state["batches"][f"B{i:04d}"]["n"] for i in range(phases["exclude"]["first"],
                                                            phases["exclude"]["last"] + 1)]
    assert max(ex) - min(ex) <= 1 and sum(ex) == 30
    last = set(R.batch_ans(world["paths"], f"B{phases['include']['first']:04d}"))
    assert all(world["og"][u]["decision"] == "Include" for u in last)


def test_plan_is_seeded_and_exclude_order_is_random(world, tmp_path):
    plan(world, seed=7)
    again = R.Paths(str(tmp_path / "data2"))
    R.make_plan(again, world["recs"], world["og"], 10, 7, CRITERIA)
    assert [R.batch_ans(world["paths"], f"B{i:04d}") for i in range(1, 6)] == \
        [R.batch_ans(again, f"B{i:04d}") for i in range(1, 6)]
    other = R.Paths(str(tmp_path / "data3"))
    R.make_plan(other, world["recs"], world["og"], 10, 8, CRITERIA)
    assert [R.batch_ans(world["paths"], f"B{i:04d}") for i in range(2, 5)] != \
        [R.batch_ans(other, f"B{i:04d}") for i in range(2, 5)]


def test_plan_refuses_to_overwrite_without_force(world):
    plan(world)
    with pytest.raises(SystemExit):
        plan(world)
    R.make_plan(world["paths"], world["recs"], world["og"], 10, 7, CRITERIA, force=True)


def test_batches_are_blind(world):
    plan(world)
    folder = world["paths"].batches
    for name in os.listdir(folder):
        text = open(os.path.join(folder, name), encoding="utf-8").read()
        payload = json.loads(text)
        assert set(payload) == {"batch", "records"}
        for rec in payload["records"]:
            assert tuple(rec) == L.BATCH_FIELDS
            assert not (set(rec) & L.LEAK_FIELDS - {"an"})
        assert "SECRET-OG-RATIONALE" not in text
        for word in ('"verdict"', '"decision"', '"certainty"', '"criteria"'):
            assert word not in text
    state_text = open(world["paths"].state, encoding="utf-8").read()
    assert "SECRET-OG-RATIONALE" not in state_text and '"verdict"' not in state_text


def test_coder_prompt_names_only_the_batch_and_the_brief(world):
    plan(world)
    text = R.coder_prompt(world["paths"], "B0002")
    assert world["paths"].batch("B0002") in text and world["paths"].result("B0002") in text
    assert R.INSTRUCTIONS in text and "--check B0002" in text
    assert "BLIND" in text and "do NOT open any file under Screening/" in text
    assert "OG" not in text.replace("Screening/", "").split("BLIND")[0]


# ------------------------------------------------------------------ queue
def test_next_claims_each_batch_once_in_order(world):
    plan(world)
    R.cmd_next(world["paths"], 2)
    state = R.load_state(world["paths"])
    assert state["batches"]["B0001"]["status"] == "running"
    assert state["batches"]["B0002"]["status"] == "running"
    assert state["batches"]["B0003"]["status"] == "todo"
    R.cmd_next(world["paths"], 1)
    assert R.load_state(world["paths"])["batches"]["B0003"]["status"] == "running"
    R.cmd_next(world["paths"], 1, peek=True)
    assert R.load_state(world["paths"])["batches"]["B0004"]["status"] == "todo"


def test_mark_done_validates_and_todo_releases_the_result(world):
    plan(world)
    assert R.cmd_mark(world["paths"], "B0001", "done", CRITERIA) == 1       # no result yet
    assert R.load_state(world["paths"])["batches"]["B0001"]["status"] == "failed"
    code_batch(world, "B0001")
    assert R.cmd_mark(world["paths"], "B0001", "done", CRITERIA) == 0
    assert R.load_state(world["paths"])["batches"]["B0001"]["status"] == "done"
    assert R.cmd_mark(world["paths"], "B0001", "todo", CRITERIA) == 0
    assert not os.path.exists(world["paths"].result("B0001"))
    assert os.listdir(world["paths"].rejected)


def test_check_rejects_missing_extra_duplicate_and_bad_values(world):
    plan(world)
    items = code_batch(world, "B0001")
    assert R.check_batch(world["paths"], "B0001", CRITERIA)[1] == []
    bad = json.loads(json.dumps(items))
    bad[0]["C1"][0] = "Maybe"
    bad[1]["C2"][1] = "Certain"
    bad[2]["C3"][2] = ""
    del bad[3]["C4"]
    bad.append(dict(items[0]))
    bad.append({"an": "nope", **{k: ["Yes", "High", "x"] for k in L.CRITERIA}})
    L.write_json(world["paths"].result("B0001"), bad[:-2] + bad[-1:])
    problems = " ".join(R.check_batch(world["paths"], "B0001", CRITERIA)[1])
    for needle in ("Maybe", "Certain", "empty rationale", "C4: missing", "not in this batch"):
        assert needle in problems
    L.write_json(world["paths"].result("B0001"), items[:2])
    assert "not coded" in " ".join(R.check_batch(world["paths"], "B0001", CRITERIA)[1])
    with open(world["paths"].result("B0001"), "w") as fh:
        fh.write('[{"an": "1"')
    assert "not valid JSON" in R.check_batch(world["paths"], "B0001", CRITERIA)[1][0]


def test_sweep_promotes_valid_running_batches(world):
    plan(world)
    R.cmd_next(world["paths"], 2)
    code_batch(world, "B0001")
    R.cmd_sweep(world["paths"], CRITERIA)
    st = R.load_state(world["paths"])["batches"]
    assert st["B0001"]["status"] == "done" and st["B0002"]["status"] == "running"


# ------------------------------------------------------------------ merge shape
def test_merge_has_ogs_shape_and_a_derived_decision(world):
    plan(world)
    code_batch(world, "B0001", UNS)
    code_batch(world, "B0002", NO)
    for bid in ("B0001", "B0002"):
        assert R.cmd_mark(world["paths"], bid, "done", CRITERIA) == 0
    sn, report = R.merge(world["paths"], {r["uid"] for r in world["recs"]}, CRITERIA)
    assert report["problems"] == [] and report["skipped"] == []
    og_shape = (set(next(iter(world["og"].values()))), set(next(iter(world["og"].values()))["criteria"]))
    n = len(R.batch_ans(world["paths"], "B0001")) + len(R.batch_ans(world["paths"], "B0002"))
    assert len(sn) == n
    for uid, entry in sn.items():
        assert (set(entry), set(entry["criteria"])) == (og_shape[0], {"C1", "C2", "C3", "C4"})
        assert entry["coder"] == "SN" and entry["an"] == entry["id"] == uid
        assert set(entry["criteria"]["C1"]) == {"verdict", "certainty", "rationale"}
        assert entry["decision"] == L.derive_decision(
            {k: v["verdict"] for k, v in entry["criteria"].items()})
    assert {e["decision"] for e in sn.values()} <= {"Unsure", "Exclude"}
    assert L.validate_sn_file(sn, {r["uid"] for r in world["recs"]}) == []


def test_merge_skips_a_done_batch_whose_result_no_longer_validates(world):
    plan(world)
    code_batch(world, "B0001")
    R.cmd_mark(world["paths"], "B0001", "done", CRITERIA)
    L.write_json(world["paths"].result("B0001"), [])
    sn, report = R.merge(world["paths"], None, CRITERIA)
    assert sn == {} and report["skipped"][0][0] == "B0001"


def test_validate_sn_file_catches_a_wrong_decision_and_foreign_key():
    entry = L.build_entry("a", {k: {"verdict": "Yes", "certainty": "High", "rationale": "r"}
                                for k in L.CRITERIA}, "2026-01-01T00:00:00")
    assert L.validate_sn_file({"a": entry}, {"a"}) == []
    entry["decision"] = "Exclude"
    assert L.validate_sn_file({"a": entry}, {"a"})
    assert L.validate_sn_file({"zz": entry}, {"a"})


# ------------------------------------------------------------------ the brief
def test_brief_carries_the_criteria_verbatim():
    text = open(R.INSTRUCTIONS, encoding="utf-8").read()
    for c in CRITERIA:
        assert c["prompt_text"] in text, c["key"]
    assert "Screening/*.json" in text and "master_dataset.xlsx" in text


# ------------------------------------------------------------------ kappa math
def test_cohen_kappa_known_values():
    assert L.cohen_kappa([[20, 5], [10, 15]]) == pytest.approx(0.4)
    assert L.cohen_kappa([[10, 0], [0, 10]]) == pytest.approx(1.0)
    assert L.cohen_kappa([[0, 10], [10, 0]]) == pytest.approx(-1.0)
    assert L.cohen_kappa([[10, 0], [0, 0]]) is None            # chance agreement 1
    assert L.cohen_kappa([[0, 0], [0, 0]]) is None
    # 3 categories, hand computed: po = .6, pe = .32 * ... (see below)
    m = [[10, 2, 0], [3, 8, 1], [1, 2, 3]]
    n = 30
    po = (10 + 8 + 3) / n
    rows, cols = [12, 12, 6], [14, 12, 4]
    pe = sum(r * c for r, c in zip(rows, cols)) / n ** 2
    assert L.cohen_kappa(m) == pytest.approx((po - pe) / (1 - pe))
    # weights scale every cell: kappa is unchanged
    assert L.cohen_kappa([[2 * v for v in row] for row in m]) == pytest.approx(L.cohen_kappa(m))


def test_wilson_interval():
    p, lo, hi = L.wilson(0, 10)
    assert (p, lo) == (0.0, 0.0) and hi == pytest.approx(0.2775, abs=1e-3)
    p, lo, hi = L.wilson(5, 10)
    assert (lo, hi) == pytest.approx((0.2366, 0.7634), abs=1e-3)
    assert L.wilson(0, 0) == (None, None, None)


def test_percent_agreement_and_matrix_labels():
    pairs = [("Yes", "Yes"), ("Yes", "No"), ("No", "No"), ("Unsure", "(blank)")]
    m = IRR.build_matrix(pairs, IRR.VERDICT_LABELS)
    assert L.percent_agreement(m) == 0.5 and m[0][1] == 1.0 and m[2][3] == 1.0


# ------------------------------------------------------------------ IRR
def sn_entry(verdicts):
    return L.build_entry("x", {k: {"verdict": v, "certainty": "High", "rationale": f"r {k}"}
                               for k, v in zip(L.CRITERIA, verdicts)}, "2026-01-01T00:00:00")


def test_irr_strata_weights_and_exclusion_estimate(world):
    og = world["og"]
    ex = [u for u, e in og.items() if e["decision"] == "Exclude"]          # 30 OG excludes
    inc = [u for u, e in og.items() if e["decision"] == "Include"]         # 6
    sn = {}
    for u in ex[:10]:
        sn[u] = sn_entry(NO)                                                # agrees
    sn[ex[0]] = sn_entry(YES)                                               # 1 missed include
    sn[ex[1]] = sn_entry(UNS)                                               # 1 unsure
    for u in inc[:2]:
        sn[u] = sn_entry(YES)
    report = IRR.build_report(sn, {"OG": og}, og, CRITERIA, boot=50)["vs_OG"]
    assert report["pooled"]["n"] == 12
    strata = report["strata"]["strata"]
    assert strata["Exclude"]["N"] == 30 and strata["Exclude"]["n_coded"] == 10
    assert strata["Include"]["coverage"] == pytest.approx(2 / 6)
    assert report["strata"]["uncovered"] == ["Unsure", "(incomplete)"]
    assert report["strata"]["covered_fraction"] == pytest.approx(36 / 40)
    weighted = report["weighted"]["decision"]
    assert weighted["n"] == pytest.approx(36)                               # projected corpus counts
    assert weighted["matrix"][2][2] == pytest.approx(8 * 3)                 # OG Exclude=SN Exclude
    assert weighted["matrix"][2][0] == pytest.approx(1 * 3)                 # OG Exclude, SN Include
    e = report["erroneous_exclusions"]
    assert e["coded"] == 10 and e["sn_include"]["k"] == 1 and e["sn_not_exclude"]["k"] == 2
    assert e["sn_include"]["share"] == pytest.approx(0.1)
    assert e["sn_include"]["projected"] == pytest.approx(3.0)
    lo, hi = e["sn_include"]["ci95"]
    assert lo < 0.1 < hi and (lo, hi) == pytest.approx(L.wilson(1, 10)[1:])
    assert report["bootstrap"]["reps"] == 50


def test_irr_missed_include_rows_and_csv(world, tmp_path):
    og = world["og"]
    ex = [u for u, e in og.items() if e["decision"] == "Exclude"]
    sn = {ex[0]: sn_entry(YES), ex[1]: sn_entry(UNS), ex[2]: sn_entry(NO)}
    by_uid = {r["uid"]: r for r in world["recs"]}
    rows = IRR.possible_missed(sn, og, by_uid, CRITERIA)
    assert [r["SN decision"] for r in rows] == ["Include", "Unsure"]
    assert rows[0]["title"] == by_uid[ex[0]]["title"] and rows[0]["OG decision"] == "Exclude"
    assert "C2 (Unsure)" in rows[1]["SN rationale"]
    path = tmp_path / "missed.csv"
    IRR.write_missed_csv(str(path), rows)
    got = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    assert list(got[0])[:5] == ["an", "title", "OG decision", "SN decision", "SN rationale"]


def test_irr_pooled_decision_kappa_and_other_coders(world):
    og = world["og"]
    ids = list(og)[:8]
    sn = {u: sn_entry(YES if og[u]["decision"] == "Include" else NO) for u in ids}
    mf = {ids[0]: og_entry(NO)}
    rep = IRR.build_report(sn, {"OG": og, "MF": mf}, og, CRITERIA, boot=0)
    assert rep["vs_MF"]["n"] == 1
    assert rep["vs_OG"]["pooled"]["criteria"]["C1"]["n"] == 8
    md = IRR.render_md(rep)
    assert "SN vs OG" in md and "Erroneous-exclusion" in md
