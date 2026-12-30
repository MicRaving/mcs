"""The inbox lane's harmonize stage: dataset detection, queue rules, backward compatibility with
state files written before the stage existed, the prompt, the cached check and - end to end on a tiny
synthetic study - the mini-project check (harmonizer twice, contract audits, reproduction engine, report
parser)."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

import inbox_harmonize as H
import inbox_lib as L
import inbox_route as R

KEY = "Smith et al. (2026)"
DEEPSEEK = "commandcode/deepseek/deepseek-v4.1-flash"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    for sub in ("Papers/inbox", "Text", "Extraction", "Codings", "Datasets", "Reproduction", "Results",
                "Screening", "Project", "temp"):
        (root / sub).mkdir(parents=True)
    monkeypatch.setenv("INBOX_ROOT", str(root))
    R.set_root(str(root))
    return root


def seed(keys=(KEY,), canonical="done", **entry_extra):
    """An entry in the OLD state shape: no ``harmonize`` slot at all."""
    with R.transaction() as st:
        for i, k in enumerate(keys):
            e = {"paper": {"title": "t", "doi": "", "year": "2026", "records": [], "c3_only": False},
                 "created": 1000 + i, "excluded": None, "flags": [],
                 "stages": {s: {"status": "todo", "attempts": 0}
                            for s in ("intake", "canonical", "ds", "mm", "sb", "reconcile")}}
            e["stages"]["intake"]["status"] = "done"
            e["stages"]["canonical"]["status"] = canonical
            e.update(entry_extra)
            st["keys"][k] = e
    return list(keys)


def put(root, rel, text="x,y\n1,2\n"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


# ------------------------------------------------------------------ what counts as acquired data
def test_a_source_note_alone_is_not_a_dataset(proj):
    put(proj, "Datasets/%s/SOURCE.md" % KEY, "no public data")
    assert H.data_files(str(proj), KEY) == [] and not H.has_dataset(str(proj), KEY)


def test_raw_files_count_but_products_and_code_do_not(proj):
    d = "Datasets/%s/" % KEY
    put(proj, d + "SOURCE.md")
    put(proj, d + "harmonizer.py", "print(1)")
    put(proj, d + KEY + " - harmonized.csv")
    put(proj, d + KEY + " - variables.csv")
    put(proj, d + "README.txt", "readme")
    assert not H.has_dataset(str(proj), KEY)
    put(proj, d + "data/responses.xlsx", "binary-ish")
    put(proj, d + "study1.sav", "binary-ish")
    assert H.data_files(str(proj), KEY) == ["data/responses.xlsx", "study1.sav"]


def test_a_data_file_whose_name_begins_with_sources_counts(proj):
    put(proj, "Datasets/%s/SOURCE.md" % KEY)
    put(proj, "Datasets/%s/Sources and labels.csv" % KEY)
    assert H.data_files(str(proj), KEY) == ["Sources and labels.csv"]


def test_an_empty_file_is_no_data(proj):
    put(proj, "Datasets/%s/data.csv" % KEY, "")
    assert not H.has_dataset(str(proj), KEY)


# ------------------------------------------------------------------ the queue
def test_an_old_state_entry_gets_the_stage_lazily(proj, capsys):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    st = R.load_state()
    assert "harmonize" not in st["keys"][KEY]["stages"]
    assert R.stage_status(st["keys"][KEY], "harmonize") == "todo"
    R.main(["--next-stage", "9", "--stages", "harmonize"])
    out = json.loads(capsys.readouterr().out)
    assert [(j["key"], j["stage"], j["model"]) for j in out] == [(KEY, "harmonize", DEEPSEEK)]
    assert R.load_state()["keys"][KEY]["stages"]["harmonize"]["status"] == "running"
    R.main(["--status"])                                          # the table copes with the new column
    assert "harmonize" in capsys.readouterr().out


def test_without_a_dataset_the_stage_is_closed_as_skipped_with_the_reason(proj, capsys):
    seed()
    put(proj, "Datasets/%s/SOURCE.md" % KEY, "no dataset")
    R.main(["--next-stage", "9", "--stages", "harmonize"])
    assert json.loads(capsys.readouterr().out) == []
    slot = R.load_state()["keys"][KEY]["stages"]["harmonize"]
    assert slot["status"] == "skipped" and "no dataset acquired" in slot["reason"]
    assert R.runnable(R.load_state(), True, ["harmonize"]) == []


def test_harmonize_waits_for_the_canonical_stage_and_skips_excluded_keys(proj):
    seed(canonical="todo")
    put(proj, "Datasets/%s/data.csv" % KEY)
    assert R.runnable(R.load_state(), True, ["harmonize"]) == []          # canonical not done
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "canonical", "done")
        st["keys"][KEY]["excluded"] = ["C4"]
    assert R.runnable(R.load_state(), True, ["harmonize"]) == []          # excluded
    assert R.skip_harmonize_without_data() == []                          # ... and not "skipped" either
    with R.transaction() as st:
        st["keys"][KEY]["continue"] = True
    assert R.runnable(R.load_state(), True, ["harmonize"]) == [(KEY, "harmonize")]


def test_it_runs_beside_the_routes_with_parallel_and_alone_without(proj):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    st = R.load_state()
    assert [j[1] for j in R.runnable(st, True)] == ["ds", "mm", "sb", "harmonize"]
    assert [j[1] for j in R.runnable(st, False)] == ["ds"]                # one job per key
    assert [j[1] for j in R.runnable(st, False, ["harmonize"])] == ["harmonize"]
    assert [j[1] for j in R.runnable(st, True, ["canonical", "ds", "harmonize"])] == ["ds", "harmonize"]


def test_a_running_harmonize_blocks_the_key_only_without_parallel_routes(proj):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "harmonize", "running")
    st = R.load_state()
    assert R.runnable(st, False) == []
    assert [j[1] for j in R.runnable(st, True)] == ["ds", "mm", "sb"]


def test_reconcile_and_harmonize_do_not_wait_for_each_other(proj):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    with R.transaction() as st:
        for s in ("ds", "mm", "sb"):
            R.set_stage(st["keys"][KEY], s, "done")
    assert {j[1] for j in R.runnable(R.load_state(), True)} == {"reconcile", "harmonize"}
    with R.transaction() as st:                                           # reconcile done: key phase "done"
        R.set_stage(st["keys"][KEY], "reconcile", "done")
    assert R.key_phase(R.load_state()["keys"][KEY]) == "done"
    assert R.runnable(R.load_state(), True) == [(KEY, "harmonize")]       # harmonize still runs
    with R.transaction() as st:                                           # harmonize done, reconcile todo
        R.set_stage(st["keys"][KEY], "reconcile", "todo")
        R.set_stage(st["keys"][KEY], "harmonize", "done")
    assert R.runnable(R.load_state(), True) == [(KEY, "reconcile")]


def test_a_blocked_harmonize_does_not_block_the_key(proj):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "harmonize", "failed", attempts=3)
    assert R.key_phase(R.load_state()["keys"][KEY]) == "active"
    assert [j[1] for j in R.runnable(R.load_state(), True)] == ["ds", "mm", "sb"]


def test_has_work_sees_a_harmonize_job(proj):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    assert R.main(["--has-work", "2", "--stages", "harmonize"]) == 0
    assert R.main(["--has-work", "2", "--stages", "reconcile"]) == 1        # the routes are not done


# ------------------------------------------------------------------ the prompt
def test_the_prompt_carries_model_contract_and_guards(proj):
    seed()
    put(proj, "Datasets/%s/data/responses.csv" % KEY)
    p = R.build_prompt(KEY, "harmonize")
    assert p.splitlines()[0] == "MODEL: " + DEEPSEEK
    for needle in ("Scripts/HARMONIZER_INSTRUCTIONS.md", "data/responses.csv",
                   "generate_repro_wrappers.py --key", "_01 twin", "flag_* columns",
                   "NEVER run Scripts/analysis/run_harmonizers.py", "READ ONLY",
                   "## (a) Original results", "## (e) Failures", "--check \"%s\" harmonize" % KEY,
                   "Do NOT read Codings/%s - *.json" % KEY, "temp/harmonize/%s/" % KEY):
        assert needle in p, needle


# ------------------------------------------------------------------ the check (cache and gates)
def test_the_check_names_missing_products(proj):
    seed()
    ok, why = R.check(KEY, "harmonize")
    assert not ok and "missing products" in why and "harmonizer" in why


def test_the_slow_check_is_cached_against_the_products(proj, monkeypatch):
    seed()
    for rel in ("harmonizer.py", KEY + " - harmonized.csv", KEY + " - harmonized_variables.csv",
                KEY + " - exclusions.csv", KEY + " - conditions.csv", KEY + " - variables.csv",
                KEY + " - reproduction.py"):
        put(proj, "Datasets/%s/%s" % (KEY, rel))
    put(proj, "Reproduction/%s.md" % KEY, "# r\n")
    calls = []
    monkeypatch.setattr(H, "run_check", lambda code, root, key, work, timeout=3600: (
        calls.append(1) or {"ok": False, "problems": ["numeric column dv_x has no dv_x_01 twin"],
                            "warnings": [], "info": {}}))
    assert R.check(KEY, "harmonize") == (False, "numeric column dv_x has no dv_x_01 twin")
    assert R.check(KEY, "harmonize")[0] is False and len(calls) == 1          # cached
    put(proj, "Datasets/%s/harmonizer.py" % KEY, "# changed, longer\nprint(1)\n")
    monkeypatch.setattr(H, "run_check", lambda *a, **k: (calls.append(1) or {
        "ok": True, "problems": [], "warnings": ["w1"], "info": {"rows": 3}}))
    ok, why = R.check(KEY, "harmonize")
    assert ok and "w1" in why and len(calls) == 2
    assert R.main(["--mark", KEY, "harmonize", "done"]) == 0


def test_a_sweep_waits_for_the_agent_to_finish_writing(proj, monkeypatch):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    for rel in ("harmonizer.py", KEY + " - harmonized.csv", KEY + " - harmonized_variables.csv",
                KEY + " - exclusions.csv", KEY + " - conditions.csv", KEY + " - variables.csv",
                KEY + " - reproduction.py"):
        put(proj, "Datasets/%s/%s" % (KEY, rel))
    put(proj, "Reproduction/%s.md" % KEY, "# r\n")
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "harmonize", "running", started=R.now())
    monkeypatch.setattr(H, "run_check", lambda *a, **k: pytest.fail("must not run: files are fresh"))
    assert R.sweep(quiet=True) == []
    assert R.load_state()["keys"][KEY]["stages"]["harmonize"]["status"] == "running"


# ------------------------------------------------------------------ the review list
def test_the_review_list_names_products_and_audit_and_can_be_marked_reviewed(proj, capsys):
    seed()
    put(proj, "Datasets/%s/data.csv" % KEY)
    for rel in ("harmonizer.py", KEY + " - harmonized.csv", KEY + " - exclusions.csv"):
        put(proj, "Datasets/%s/%s" % (KEY, rel))
    put(proj, "Reproduction/%s.md" % KEY, "# r\n")
    L.write_json(R.harmonize_result_path(KEY), {"sig": "x", "ok": True, "detail": "ok", "result": {
        "ok": True, "warnings": ["w"], "info": {"rows": 10, "n_dv": 2, "n_cov": 1, "n_flag": 1,
                                                "repro_status": "reproduced"}}})
    R.main(["--harmonize-review-list", "--json"])
    assert json.loads(capsys.readouterr().out) == []                       # harmonize not done yet
    with R.transaction() as st:
        R.set_stage(st["keys"][KEY], "harmonize", "done")
    R.main(["--harmonize-review-list", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["key"] == KEY and rows[0]["harmonizer"] == "Datasets/%s/harmonizer.py" % KEY
    assert rows[0]["reproduction_report"] == "Reproduction/%s.md" % KEY
    assert rows[0]["audit"]["info"]["repro_status"] == "reproduced"
    assert rows[0]["audit_summary"].endswith("harmonize_check.json")
    R.main(["--harmonize-review-list", "--review-prompt"])
    prompt = capsys.readouterr().out
    assert prompt.startswith("MODEL: claude-agent/sonnet#high") and KEY in prompt
    R.main(["--harmonize-reviewed", KEY])
    capsys.readouterr()
    R.main(["--harmonize-review-list", "--json"])
    assert json.loads(capsys.readouterr().out) == []                       # reviewed ones drop out
    R.main(["--harmonize-review-list", "--json", "--all"])
    assert len(json.loads(capsys.readouterr().out)) == 1


# ------------------------------------------------------------------ end to end on a synthetic study
HARMONIZER = '''# -*- coding: utf-8 -*-
"""Synthetic harmonizer of the test study."""
import os
import pandas as pd

KEY = "{key}"
HERE = os.path.dirname(os.path.abspath(__file__))
raw = pd.read_csv(os.path.join(HERE, "raw_responses.csv"))
df = pd.DataFrame({{"study_key": KEY, "id": raw["id"], "condition": raw["arm"],
                   "flag_attention": raw["attn"],
                   "dv_credibility_true_post": raw["cred_true"]}})
lo, hi = df["dv_credibility_true_post"].min(), df["dv_credibility_true_post"].max()
df["dv_credibility_true_post_01"] = (df["dv_credibility_true_post"] - lo) / (hi - lo)
df.to_csv(os.path.join(HERE, KEY + " - harmonized.csv"), index=False)
side = pd.DataFrame([
    dict(uniform_variable="dv_credibility_true_post", role="dv", dv_domain="credibility", veracity="true",
         timepoint="post", dv_polarity="higher_is_better", original_variable="cred_true",
         notes="higher = more credibility for true news"),
    dict(uniform_variable="dv_credibility_true_post_01", role="dv", dv_domain="credibility", veracity="true",
         timepoint="post", dv_polarity="higher_is_better", original_variable="cred_true", notes="0-1 twin")])
side.to_csv(os.path.join(HERE, KEY + " - harmonized_variables.csv"), index=False)
pd.DataFrame([dict(flag="flag_attention", keep="==1", applies_to="*", reason="failed attention check")]
             ).to_csv(os.path.join(HERE, KEY + " - exclusions.csv"), index=False)
'''

REPORT = """# Reproduction report - {key}
<!-- REPRO_DONE -->
**reproduced:** partial
**reason:** synthetic study of the test suite
**Paper:** A synthetic paper (2026)

## Data used
The raw_responses.csv deposit: 20 participants, two arms, one credibility outcome. The file holds one
row per participant with the participant id, the arm label, the attention-check result and the credibility
rating of the true news item on a one-to-nine scale. No other file of the deposit contains responses; the
codebook is the header of the csv itself. The deposit is already one row per participant, so no reshaping
was needed to obtain the wide table.

## (a) Original results from the paper
The paper reports a higher credibility rating for true news in the treatment arm (d = 0.5).

## (b) Reproduced results
The shared reproduction engine recomputes the treatment-control difference on the 0-1 scale.

## (c) Results without exclusions
Without the attention-check exclusion the difference is the same sign and about the same size.

## (d) Preparations to derive the dataset from raw data
The harmonizer renames the columns, rescales the DV to 0-1 and keeps the attention flag verbatim.

## Exclusions
Participants who failed the attention check are excluded from every DV.

## DVs and polarity
dv_credibility_true_post: higher = more credibility for true news = more desirable.

## (e) Failures / discrepancies
- The synthetic data cannot reproduce the paper's printed effect; only the sign is checked.
- The deposit carries no covariates.
"""


def build_study(root, key=KEY):
    d = root / "Datasets" / key
    rows = ["id,arm,attn,cred_true"] + ["%d,%s,%d,%d" % (i, "Control" if i % 2 else "Treatment",
                                                         0 if i == 3 else 1, 3 + (i * 7) % 5 + (i % 2 == 0))
                                         for i in range(20)]
    put(root, "Datasets/%s/raw_responses.csv" % key, "\n".join(rows) + "\n")
    put(root, "Datasets/%s/harmonizer.py" % key, HARMONIZER.format(key=key))
    put(root, "Datasets/%s/%s - variables.csv" % (key, key),
        "artifact,original_variable,uniform_variable,role,dv_domain,notes,dv_polarity\n"
        "main,cred_true,dv_credibility_true_post,dv,credibility,x,higher_is_better\n")
    put(root, "Datasets/%s/%s - conditions.csv" % (key, key),
        "code,role,label,evidence,artifact\nControl,control,Control,Methods,main\n"
        "Treatment,intervention,Treatment,Methods,main\n")
    subprocess.run([sys.executable, "harmonizer.py"], cwd=str(d), check=True, capture_output=True)
    rec = [{"Study_ID": "Smith2026_Exp1", "Year": 2026, "Authors": "Smith, A", "Title": "t",
            "Study_Description": "d", "Intervention_Type": ["other"], "Intervention_Type_Detail": "x",
            "DV_Metrics": [{"dv_name": "credibility of true news", "dv_domain": ["credibility"],
                            "dv_polarity": 1, "contrast_type": 1, "eligible_primary": 1, "yi": 0.3, "vi": 0.04,
                            "timepoint_1": "post", "group1_label": "Treatment", "group2_label": "Control",
                            "n1i": 10, "n2i": 10}]}]
    put(root, "Extraction/%s.json" % key, json.dumps(rec))
    put(root, "Reproduction/%s.md" % key, REPORT.format(key=key))
    subprocess.run([sys.executable, os.path.join(L.CODE, "Scripts", "generate_repro_wrappers.py"),
                    "--root", str(root), "--key", key], check=True, capture_output=True)


def test_end_to_end_the_mini_check_accepts_a_sound_study(proj):
    build_study(proj)
    res = H.run_check(L.CODE, str(proj), KEY, str(proj / "temp" / "work"))
    assert res["ok"], res
    assert res["info"]["rows"] == 20 and res["info"]["n_dv"] == 1 and res["info"]["n_flag"] == 1
    assert res["info"]["audit_harmonizers"] == "7/7 clauses" and res["info"]["validate_polarity"] == "PASS"
    # the durable reproduction product was added to the real folder, nothing else changed
    assert (proj / "Datasets" / KEY / (KEY + " - repro_facts.json")).is_file()


def test_end_to_end_the_mini_check_catches_each_kind_of_defect(proj):
    build_study(proj)
    folder = proj / "Datasets" / KEY
    work = str(proj / "temp" / "work")
    # 1. a non-deterministic harmonizer (writes a changing id) -> flagged
    src = (folder / "harmonizer.py").read_text(encoding="utf-8")
    (folder / "harmonizer.py").write_text(src.replace(
        'df.to_csv(os.path.join(HERE, KEY + " - harmonized.csv"), index=False)',
        'import time; df["stamp"] = time.time_ns()\n'
        'df.to_csv(os.path.join(HERE, KEY + " - harmonized.csv"), index=False)'), encoding="utf-8")
    res = H.run_check(L.CODE, str(proj), KEY, work)
    assert not res["ok"] and any("not deterministic" in p for p in res["problems"])
    (folder / "harmonizer.py").write_text(src, encoding="utf-8")
    # 2. a missing _01 twin and a flag twin
    (folder / "harmonizer.py").write_text(src.replace(
        'df["dv_credibility_true_post_01"] = ', 'df["flag_attention_01"] = df["flag_attention"]\n'
        'df["dv_x"] = df["dv_credibility_true_post"] * 1.0\ndf["dv_credibility_true_post_01"] = '),
        encoding="utf-8")
    res = H.run_check(L.CODE, str(proj), KEY, work)
    assert not res["ok"]
    assert any("flag columns carry _01 twins" in p for p in res["problems"])
    assert any("dv_x has no dv_x_01 twin" in p for p in res["problems"])
    (folder / "harmonizer.py").write_text(src, encoding="utf-8")
    # 3. a reproduction report missing elements
    (proj / "Reproduction" / (KEY + ".md")).write_text(
        "# Reproduction report\n**reproduced:** yes\n" + "## Data used\n" + "text " * 300, encoding="utf-8")
    res = H.run_check(L.CODE, str(proj), KEY, work)
    assert not res["ok"] and any("reproduction report lacks" in p for p in res["problems"])
    # 4. a crashing harmonizer
    (folder / "harmonizer.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    res = H.run_check(L.CODE, str(proj), KEY, work)
    assert not res["ok"] and "exited 3" in res["problems"][0]
