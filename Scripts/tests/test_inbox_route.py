"""The inbox lane: identification, study keys, intake, the state machine, checks, prompts.

Everything runs on a temp project; the network (OpenAlex, open-access fetch) is stubbed and
the corpus validators are stubbed where they would need the real Scripts/ beside the data.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import shutil

import pytest

import inbox_lib as L
import inbox_route as R


# ------------------------------------------------------------------ fixtures
def make_pdf(path, title, body="Abstract. We ran an experiment.\n" * 40, doi=None):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), title, fontsize=20)
    page.insert_text((72, 140), (("doi: " + doi + "\n") if doi else "") + body, fontsize=9)
    doc.save(path)
    doc.close()


def og_entry(c1="Yes", c2="Yes", c3="Yes", c4="Yes", decision="Include"):
    return {"decision": decision, "criteria": {
        "C1": {"verdict": c1, "rationale": "r1"}, "C2": {"verdict": c2, "rationale": "r2"},
        "C3": {"verdict": c3, "rationale": "German abstract."}, "C4": {"verdict": c4, "rationale": "r4"}}}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    for sub in ("Papers/inbox", "Text", "Extraction", "Codings", "Project", "Screening", "Results", "temp"):
        (root / sub).mkdir(parents=True)
    # screening records: 3 records for 3 papers, one C3-only, one plain include
    recs = [
        {"an": "A1", "title": "Prebunking works against fake news", "abstract": "", "authors": "",
         "year": "2024", "doi": "10.1000/new.one", "source": ""},
        {"an": "A2", "title": "Labels reduce sharing of false headlines", "abstract": "", "authors": "",
         "year": "2023", "doi": "10.1000/c3.only", "source": ""},
        {"an": "A3", "title": "An old coded paper", "abstract": "", "authors": "", "year": "2020",
         "doi": "10.1000/old.coded", "source": ""},
    ]
    with gzip.open(root / "Project" / "master_records.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(recs[0]))
        w.writeheader()
        w.writerows(recs)
    og = {"A1": og_entry(), "A2": og_entry(c3="No", decision="Exclude"),
          "A3": og_entry(c1="No", c3="No", decision="Exclude")}
    (root / "Screening" / "OG.json").write_text(json.dumps(og), encoding="utf-8")
    # one existing coded study (Extraction + Papers) -> duplicate / collision target
    old = [{"Study_ID": "Smith2024_Exp1", "Title": "An old coded paper", "DOI": "10.1000/old.coded",
            "Year": 2020}]
    (root / "Extraction" / "Smith et al. (2024).json").write_text(json.dumps(old), encoding="utf-8")
    make_pdf(str(root / "Papers" / "Smith et al. (2024).pdf"), "An old coded paper")
    monkeypatch.setenv("INBOX_ROOT", str(root))
    R.set_root(str(root))
    return root


WORKS = {
    "10.1000/new.one": {"title": "Prebunking works against fake news", "publication_year": 2024,
                        "doi": "https://doi.org/10.1000/new.one",
                        "authorships": [{"author": {"display_name": n}} for n in
                                        ("Ann Smith", "Bo Jones", "Cy Lee")]},
    "10.1000/c3.only": {"title": "Labels reduce sharing of false headlines", "publication_year": 2023,
                        "doi": "https://doi.org/10.1000/c3.only",
                        "authorships": [{"author": {"display_name": "Sander van der Linden"}},
                                        {"author": {"display_name": "Jon Roozenbeek"}}]},
    "10.1000/old.coded": {"title": "An old coded paper", "publication_year": 2020,
                          "doi": "https://doi.org/10.1000/old.coded",
                          "authorships": [{"author": {"display_name": "Zed Zimmer"}}]},
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(L, "openalex_by_doi", lambda doi: WORKS.get(doi))
    monkeypatch.setattr(L, "openalex_by_title", lambda title, year=None, min_sim=0.92: None)


def drop(root, name, title, doi=None):
    p = root / "Papers" / "inbox" / name
    make_pdf(str(p), title, doi=doi)
    return p


# ------------------------------------------------------------------ names and keys
def test_surnames_keep_particles_lowercase():
    assert L.surname_of("Sander van der Linden") == "van der Linden"
    assert L.surname_of("Jon Roozenbeek") == "Roozenbeek"
    assert L.surname_of("Smith, John") == "Smith"
    assert L.surname_of("Zoë Müller") == "Muller"


def test_key_base_follows_the_naming_convention():
    assert L.build_key_base(["A B"], 2024) == "B (2024)"
    assert L.build_key_base(["A B", "C D"], 2024) == "B & D (2024)"
    assert L.build_key_base(["A B", "C D", "E F"], 2024) == "B et al. (2024)"
    assert L.build_key_base([], 2024) == ""


def test_collisions_get_the_first_free_letter_and_never_rename():
    taken = {"Smith et al. (2024)"}
    assert L.assign_key("Smith et al. (2024)", taken) == ("Smith et al. (2024 a)", True)
    taken.add("Smith et al. (2024 a)")
    assert L.assign_key("Smith et al. (2024)", taken) == ("Smith et al. (2024 b)", True)
    assert L.assign_key("Smith et al. (2025)", taken) == ("Smith et al. (2025)", False)
    # base free but a lettered variant exists -> still a letter
    assert L.assign_key("Ku et al. (2025)", {"Ku et al. (2025 b)"}) == ("Ku et al. (2025 a)", True)


def test_c3_only_means_c3_no_and_no_other_no():
    assert L.c3_only(og_entry(c3="No", decision="Exclude"))
    assert not L.c3_only(og_entry(c1="No", c3="No", decision="Exclude"))
    assert not L.c3_only(og_entry(c3="No", decision="Include"))
    assert not L.c3_only({})


def test_doi_from_springer_file_name():
    assert L.doi_from_filename("s41598-021-94796-z.pdf") == "10.1038/s41598-021-94796-z"
    assert L.doi_from_filename("Abascal (2023).pdf") == ""


def test_dois_are_read_from_the_first_pages():
    assert L.find_dois(["Paper. https://doi.org/10.1016/j.ipm.2025.104244.\nrefs 10.1/x"]) == [
        "10.1016/j.ipm.2025.104244"]


# ------------------------------------------------------------------ intake
def test_intake_places_files_matches_records_and_archives(proj):
    drop(proj, "x1.pdf", "Prebunking works against fake news", doi="10.1000/new.one")
    drop(proj, "x2.pdf", "Labels reduce sharing of false headlines", doi="10.1000/c3.only")
    assert R.main(["--intake"]) == 0
    st = R.load_state()
    assert set(st["keys"]) == {"Smith et al. (2024 a)", "van der Linden & Roozenbeek (2023)"}
    e = st["keys"]["van der Linden & Roozenbeek (2023)"]
    assert e["paper"]["c3_only"] is True and e["paper"]["records"][0]["an"] == "A2"
    assert st["keys"]["Smith et al. (2024 a)"]["flags"][0].startswith("key_collision")
    for k in st["keys"]:
        assert (proj / "Papers" / (k + ".pdf")).is_file() and (proj / "Text" / (k + ".txt")).is_file()
        assert R.stage_status(st["keys"][k], "intake") == "done"
    # the existing study is untouched, the inbox is empty, the originals are in the archive
    assert (proj / "Papers" / "Smith et al. (2024).pdf").is_file()
    assert not list((proj / "Papers" / "inbox").glob("*.pdf"))
    archived = list((proj / "archive").glob("_inbox_processed_*/*.pdf"))
    assert len(archived) == 2


def test_intake_flags_a_duplicate_of_a_coded_study_and_stops(proj):
    drop(proj, "again.pdf", "An old coded paper", doi="10.1000/old.coded")
    R.main(["--intake"])
    st = R.load_state()
    assert st["keys"] == {}                                   # no key was created
    assert not (proj / "Papers" / "Zimmer (2020).pdf").exists()
    log = list(csv.DictReader(open(R.INTAKE_LOG, encoding="utf-8")))
    assert log[0]["outcome"] == "duplicate" and "Smith et al. (2024)" in log[0]["duplicate_of"]
    assert list((proj / "archive").glob("_inbox_processed_*/again.pdf.intake.json"))


def test_intake_leaves_an_unidentifiable_file_in_the_inbox(proj, monkeypatch):
    drop(proj, "mystery.pdf", "Completely unknown work", doi=None)
    R.main(["--intake"])
    assert (proj / "Papers" / "inbox" / "mystery.pdf").is_file()
    log = list(csv.DictReader(open(R.INTAKE_LOG, encoding="utf-8")))
    assert log[0]["outcome"] == "needs_owner"


def test_an_owner_sidecar_supplies_authors_and_year(proj):
    drop(proj, "mystery.pdf", "Completely unknown work", doi=None)
    (proj / "Papers" / "inbox" / "mystery.meta.json").write_text(
        json.dumps({"authors": ["Anna Helfers"], "year": 2024, "title": "Risk communication"}),
        encoding="utf-8")
    R.main(["--intake"])
    st = R.load_state()
    assert list(st["keys"]) == ["Helfers (2024)"]
    assert st["keys"]["Helfers (2024)"]["paper"]["resolved_by"] == "owner_sidecar"
    assert not list((proj / "Papers" / "inbox").iterdir())          # pdf and sidecar archived
    assert list((proj / "archive").glob("_inbox_processed_*/mystery.meta.json"))


def test_intake_is_idempotent_on_the_same_bytes(proj):
    p = drop(proj, "x1.pdf", "Prebunking works against fake news", doi="10.1000/new.one")
    keep = proj / "copy.pdf"
    shutil.copyfile(p, keep)
    R.main(["--intake"])
    shutil.copyfile(keep, proj / "Papers" / "inbox" / "copy.pdf")
    R.main(["--intake"])
    assert len(R.load_state()["keys"]) == 1
    log = list(csv.DictReader(open(R.INTAKE_LOG, encoding="utf-8")))
    assert [r["outcome"] for r in log] == ["new", "already_in_lane"]


def test_dry_run_changes_nothing(proj):
    drop(proj, "x1.pdf", "Prebunking works against fake news", doi="10.1000/new.one")
    R.main(["--intake", "--dry-run"])
    assert (proj / "Papers" / "inbox" / "x1.pdf").is_file()
    assert not os.path.isfile(R.STATE) and not (proj / "archive").exists()


# ------------------------------------------------------------------ the state machine
def seed(proj, keys=("A (2024)", "B (2024)")):
    with R.transaction() as st:
        for i, k in enumerate(keys):
            e = R.new_entry({"title": "t " + k, "doi": "", "year": "2024", "records": [], "c3_only": False})
            e["created"] = 1000 + i
            R.set_stage(e, "intake", "done")
            st["keys"][k] = e
    return list(keys)


def test_next_stage_hands_out_one_job_per_key_and_marks_running(proj, capsys):
    seed(proj)
    R.main(["--next-stage", "5"])
    out = json.loads(capsys.readouterr().out)
    assert [(j["key"], j["stage"]) for j in out] == [("A (2024)", "canonical"), ("B (2024)", "canonical")]
    assert {j["model"] for j in out} == {"commandcode/deepseek/deepseek-v4.1-flash"}
    st = R.load_state()
    assert R.stage_status(st["keys"]["A (2024)"], "canonical") == "running"
    R.main(["--next-stage", "5"])                              # nothing is handed out twice
    assert json.loads(capsys.readouterr().out) == []


def test_routes_run_after_the_canonical_stage_one_at_a_time(proj, capsys):
    seed(proj, ("A (2024)",))
    with R.transaction() as st:
        R.set_stage(st["keys"]["A (2024)"], "canonical", "done")
    R.main(["--next-stage", "3"])
    assert [j["stage"] for j in json.loads(capsys.readouterr().out)] == ["ds"]
    with R.transaction() as st:
        R.set_stage(st["keys"]["A (2024)"], "ds", "done")
    R.main(["--next-stage", "3", "--parallel-routes"])
    got = json.loads(capsys.readouterr().out)
    assert [(j["stage"], j["model"]) for j in got] == [
        ("mm", "opencode-go/minimax-m3.1-flash"), ("sb", "opencode-go/minimax-m3.1-flash")]


def test_parallel_routes_does_not_hand_out_a_running_stage_twice(proj, capsys):
    seed(proj, ("A (2024)",))
    with R.transaction() as st:
        R.set_stage(st["keys"]["A (2024)"], "canonical", "done")
    R.main(["--next-stage", "9", "--parallel-routes"])
    assert [j["stage"] for j in json.loads(capsys.readouterr().out)] == ["ds", "mm", "sb"]
    R.main(["--next-stage", "9", "--parallel-routes"])
    assert json.loads(capsys.readouterr().out) == []


def test_stages_filter_hands_out_only_the_workers_own_stages(proj, capsys):
    seed(proj, ("A (2024)", "B (2024)"))
    with R.transaction() as st:
        R.set_stage(st["keys"]["A (2024)"], "canonical", "done")
    R.main(["--next-stage", "9", "--parallel-routes", "--stages", "mm,sb"])
    got = [(j["key"], j["stage"]) for j in json.loads(capsys.readouterr().out)]
    assert got == [("A (2024)", "mm"), ("A (2024)", "sb")]       # no canonical for B, no ds
    R.main(["--next-stage", "9", "--parallel-routes", "--stages", "canonical,ds"])
    got = sorted((j["key"], j["stage"]) for j in json.loads(capsys.readouterr().out))
    assert got == [("A (2024)", "ds"), ("B (2024)", "canonical")]


def test_has_work_is_a_silent_scheduler_check(proj, capsys):
    seed(proj, ("A (2024)",))
    assert R.main(["--has-work", "2", "--stages", "mm,sb", "--parallel-routes"]) == 1
    assert capsys.readouterr().out == ""
    assert R.main(["--has-work", "2", "--stages", "canonical,ds"]) == 0
    assert "1 runnable" in capsys.readouterr().out
    R.main(["--next-stage", "1", "--stages", "canonical,ds"])
    capsys.readouterr()
    assert R.main(["--has-work", "1", "--stages", "canonical,ds"]) == 1   # no runnable job left


def test_reconcile_waits_for_all_three_routes(proj, monkeypatch):
    k = seed(proj, ("A (2024)",))[0]
    with R.transaction() as st:
        for s in ("canonical", "ds", "mm"):
            R.set_stage(st["keys"][k], s, "done")
    assert R.runnable(R.load_state()) == [(k, "sb")]
    with R.transaction() as st:
        R.set_stage(st["keys"][k], "sb", "done")
    assert R.runnable(R.load_state()) == [(k, "reconcile")]


def test_a_failed_stage_is_retried_up_to_three_times(proj, capsys):
    k = seed(proj, ("A (2024)",))[0]
    for attempt in range(1, 4):
        R.main(["--next-stage", "1"])
        assert json.loads(capsys.readouterr().out)[0]["stage"] == "canonical"
        with R.transaction() as st:
            R.set_stage(st["keys"][k], "canonical", "failed")
    R.main(["--next-stage", "1"])
    assert json.loads(capsys.readouterr().out) == []
    assert R.key_phase(R.load_state()["keys"][k]) == "blocked"
    R.main(["--mark", k, "canonical", "todo"])                  # the owner releases it
    capsys.readouterr()
    R.main(["--next-stage", "1"])
    assert json.loads(capsys.readouterr().out)[0]["stage"] == "canonical"


def test_state_survives_a_lost_primary_file(proj):
    seed(proj)
    os.remove(R.STATE)
    assert set(R.load_state()["keys"]) == {"A (2024)", "B (2024)"}


# ------------------------------------------------------------------ checks
def good_record(excl=None):
    return [{"Study_ID": "X2024_Exp1", "Fulltext_Exclusion_Criterion": excl or [],
             "DV_Metrics": [{"eligible_primary": 1}]}]


@pytest.fixture
def validators_ok(monkeypatch):
    monkeypatch.setattr(R, "run_validator", lambda script, args, timeout=600: (True, "ok"))


def test_canonical_check_needs_the_md_and_a_dataset_record(proj, validators_ok):
    k = seed(proj, ("A (2024)",))[0]
    R.pdf_path(k)
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(good_record()), encoding="utf-8")
    assert R.check(k, "canonical")[0] is False                  # no .md
    (proj / "Extraction" / (k + ".md")).write_text("# notes\n", encoding="utf-8")
    ok, why = R.check(k, "canonical")
    assert not ok and "dataset record" in why
    (proj / "Extraction" / (k + ".md")).write_text("# notes\n## Dataset acquisition\nnone: on request\n",
                                                   encoding="utf-8")
    assert R.check(k, "canonical")[0] is True
    assert R.load_state()["keys"][k]["excluded"] is None


def test_a_full_text_exclusion_stops_the_lane_and_continue_resumes_it(proj, validators_ok, capsys):
    k = seed(proj, ("A (2024)",))[0]
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(good_record(["C4"])), encoding="utf-8")
    (proj / "Extraction" / (k + ".md")).write_text("## Dataset acquisition\nnone\n", encoding="utf-8")
    assert R.main(["--mark", k, "canonical", "done"]) == 0
    st = R.load_state()
    assert st["keys"][k]["excluded"] == ["C4"] and R.key_phase(st["keys"][k]) == "excluded"
    assert R.runnable(st) == []
    R.main(["--continue", k])
    assert R.runnable(R.load_state()) == [(k, "ds")]


def test_an_unknown_exclusion_code_fails_the_check(proj, validators_ok):
    k = seed(proj, ("A (2024)",))[0]
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(good_record(["insufficient reporting"])),
                                                     encoding="utf-8")
    (proj / "Extraction" / (k + ".md")).write_text("## Dataset acquisition\n", encoding="utf-8")
    ok, why = R.check(k, "canonical")
    assert not ok and "insufficient reporting" in why


def test_marking_done_is_refused_when_the_check_fails(proj, validators_ok, capsys):
    k = seed(proj, ("A (2024)",))[0]
    assert R.main(["--mark", k, "mm", "done"]) == 1
    assert "NOT marked done" in capsys.readouterr().out


def test_route_check_requires_both_files(proj, validators_ok):
    k = seed(proj, ("A (2024)",))[0]
    os.makedirs(proj / "Codings", exist_ok=True)
    (proj / "Codings" / (k + " - MM.json")).write_text(json.dumps(good_record()), encoding="utf-8")
    assert R.check(k, "mm")[0] is False
    (proj / "Codings" / (k + " - MM.md")).write_text("notes", encoding="utf-8")
    assert R.check(k, "mm")[0] is True


def test_protected_fields_may_not_change_in_the_reconcile_stage(proj, validators_ok):
    k = seed(proj, ("A (2024)",))[0]
    data = [{"Study_ID": "X_Exp1", "n_arms": 2, "Setting": 1, "Fulltext_Exclusion_Criterion": [],
             "DV_Metrics": [{"eligible_primary": 1, "dv_polarity": 1, "yi": 0.3, "dv_name": "a"}]}]
    os.makedirs(R.scratch(k), exist_ok=True)
    L.write_json(os.path.join(R.scratch(k), "protected_snapshot.json"), R.protected_view(data))
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(data), encoding="utf-8")
    assert R.check(k, "reconcile")[0] is True
    data[0]["Setting"] = 2                                       # not protected: fine
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(data), encoding="utf-8")
    assert R.check(k, "reconcile")[0] is True
    data[0]["DV_Metrics"][0]["yi"] = 0.9                         # a numeric effect: refused
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(data), encoding="utf-8")
    ok, why = R.check(k, "reconcile")
    assert not ok and "yi" in why
    data[0]["DV_Metrics"][0]["yi"] = 0.3
    data[0]["n_arms"] = 3
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(data), encoding="utf-8")
    assert "n_arms" in R.check(k, "reconcile")[1]


def test_ds_vs_canonical_lists_the_record_level_differences(proj):
    k = seed(proj, ("A (2024)",))[0]
    can = [{"Study_ID": "A_Exp1", "Setting": 1, "Country": ["US"], "N_Analyzed": 100, "DV_Metrics": [{}, {}]}]
    ds = [{"Study_ID": "A_Exp1", "Setting": 2, "Country": ["US"], "N_Analyzed": 100, "DV_Metrics": [{}]}]
    (proj / "Extraction" / (k + ".json")).write_text(json.dumps(can), encoding="utf-8")
    (proj / "Codings" / (k + " - DS.json")).write_text(json.dumps(ds), encoding="utf-8")
    dest = str(proj / "temp" / "diff.csv")
    assert R.ds_vs_canonical(k, dest) == 2
    rows = list(csv.DictReader(open(dest, encoding="utf-8")))
    assert {r["field"] for r in rows} == {"Setting", "(number of DV rows)"}


def test_reconcile_prompt_refuses_until_the_routes_exist(proj):
    k = seed(proj, ("A (2024)",))[0]
    with pytest.raises(SystemExit):
        R.build_prompt(k, "reconcile")


# ------------------------------------------------------------------ prompts
def test_every_stage_prompt_names_the_model_key_and_independence(proj):
    k = seed(proj, ("A (2024)",))[0]
    with R.transaction() as st:
        st["keys"][k]["paper"].update(c3_only=True, records=[{"an": "A2", "match": "doi",
                                      "og_decision": "Exclude", "c3_only": True}])
    for stage, model in (("canonical", "commandcode/deepseek/deepseek-v4.1-flash"), ("ds", "commandcode/deepseek/deepseek-v4.1-flash"),
                         ("mm", "opencode-go/minimax-m3.1-flash"), ("sb", "opencode-go/minimax-m3.1-flash")):
        p = R.build_prompt(k, stage)
        assert p.splitlines()[0] == "MODEL: " + model
        assert "Study key: " + k in p and "EXCLUDED ONLY ON C3" in p
        assert "irretrievable" in p and "domain_mismatch" in p          # the eight criteria
        assert "--check" in p
    for stage in ("ds", "mm", "sb"):
        p = R.build_prompt(k, stage)
        assert "NEVER read: Extraction/%s.*" % k in p
        assert "Codings/%s - %s.json" % (k, R.SUFFIX[stage].upper()) in p or R.SUFFIX[stage] in p
    assert "Datasets/%s/SOURCE.md" % k in R.build_prompt(k, "canonical")
    assert "Extraction/%s.json" % k in R.build_prompt(k, "canonical")


def test_route_prompts_use_their_own_instruction_file(proj):
    k = seed(proj, ("A (2024)",))[0]
    assert "DS_CODING_INSTRUCTIONS.md" in R.build_prompt(k, "ds")
    assert "MM_CODING_INSTRUCTIONS.md" in R.build_prompt(k, "mm")
    assert "SB_CODING_INSTRUCTIONS.md" in R.build_prompt(k, "sb")


# ------------------------------------------------------------------ the C3 list
def test_c3_list_reports_where_each_pdf_is_and_fetches_the_rest(proj, monkeypatch):
    # A2 is C3-only; A3 is not (C1 = No).  A2 is not held anywhere -> fetch.
    calls = []

    def fake_fetch(title, doi, year, dest_dir, stem, pause=0.3):
        calls.append(stem)
        make_pdf(os.path.join(dest_dir, stem + ".pdf"), title)
        return {"status": "fetched", "file": stem + ".pdf", "url": "u", "attempts": []}

    monkeypatch.setattr(L, "fetch_open_access", fake_fetch)
    R.main(["--c3-list"])
    rows = list(csv.DictReader(open(proj / "Results" / "c3_only_candidates.csv", encoding="utf-8-sig")))
    assert [r["an"] for r in rows] == ["A2"] and calls == ["c3_A2"]
    assert rows[0]["pdf_status"] == "fetched_into_inbox"
    assert (proj / "Papers" / "inbox" / "c3_A2.pdf").is_file()
    # a second run finds it in the inbox and does not fetch again
    R.main(["--c3-list"])
    rows = list(csv.DictReader(open(proj / "Results" / "c3_only_candidates.csv", encoding="utf-8-sig")))
    assert rows[0]["pdf_status"] == "in_inbox" and calls == ["c3_A2"]


def test_c3_list_marks_what_still_needs_the_owner(proj, monkeypatch):
    monkeypatch.setattr(L, "fetch_open_access", lambda *a, **k: {"status": "not_open_access",
                                                                  "file": "", "url": "", "attempts": ["x"]})
    R.main(["--c3-list"])
    rows = list(csv.DictReader(open(proj / "Results" / "c3_only_candidates.csv", encoding="utf-8-sig")))
    assert rows[0]["pdf_status"] == "missing" and rows[0]["needs_owner"] == "yes"


def test_c3_list_sees_a_coded_study(proj, monkeypatch):
    og = json.loads((proj / "Screening" / "OG.json").read_text(encoding="utf-8"))
    og["A3"] = og_entry(c3="No", decision="Exclude")            # now C3-only; its paper is coded
    (proj / "Screening" / "OG.json").write_text(json.dumps(og), encoding="utf-8")
    monkeypatch.setattr(L, "fetch_open_access", lambda *a, **k: {"status": "no_match", "file": "",
                                                                 "url": "", "attempts": []})
    R.main(["--c3-list", "--no-fetch"])
    rows = {r["an"]: r for r in csv.DictReader(open(proj / "Results" / "c3_only_candidates.csv",
                                                    encoding="utf-8-sig"))}
    assert rows["A3"]["pdf_status"] == "in_papers" and rows["A3"]["pdf_where"] == "Smith et al. (2024)"
    assert rows["A2"]["pdf_status"] == "missing"
