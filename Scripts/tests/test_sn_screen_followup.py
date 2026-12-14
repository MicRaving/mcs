"""SN follow-up: candidate coverage, recall against the full-text-included set, AC1/PABAK, C4 pattern."""
from __future__ import annotations

import csv
import gzip
import json
import os

import pandas as pd
import pytest

import sn_screen_followup as F
import sn_screen_irr as IRR
import sn_screen_lib as L

CRITERIA = L.load_criteria()
YES, NO = ("Yes",) * 4, ("No", "No", "Yes", "No")
UNS = ("Yes", "Unsure", "Yes", "Yes")


def entry(verdicts, rationale="r"):
    crit = {k: {"verdict": v, "certainty": "High", "rationale": f"{rationale} {k}"}
            for k, v in zip(L.CRITERIA, verdicts)}
    return {"an": "x", "coder": "T", "criteria": crit,
            "decision": L.derive_decision(dict(zip(L.CRITERIA, verdicts))),
            "id": "x", "saved_at": "2026-01-01T00:00:00"}


ROWS = [  # an, title, doi, effective verdict, OG verdicts, SN verdicts
    ("100", "Inoculation against fake news works well in adolescents", "10.1/a", "Include", YES, YES),
    ("101", "Inoculation against fake news works well in adolescents (preprint)", "10.1/A", "Abstract excluded", NO, YES),
    ("200", "A debunking trial that was excluded at full text for lack of a control", "10.1/b", "Exclude", YES, YES),
    ("201", "A debunking trial that was excluded at full text for lack of a control", "", "Abstract excluded", NO, UNS),
    ("300", "Brand new candidate paper about prebunking in older adults", "10.1/c", "Abstract excluded", NO, YES),
    ("301", "Brand new candidate paper about prebunking in older adults", "10.1/c", "Abstract excluded", NO, UNS),
    ("400", "A paper with only a full-text decision on file about warning labels", "10.1/d", "Abstract excluded", NO, UNS),
    ("500", "An unrelated paper on gardening and wildlife in suburban areas", "10.1/e", "Abstract excluded", NO, NO),
    ("600", "An included study that OG screened out at the abstract stage somehow", "10.1/f", "Abstract excluded", NO, YES),
]


@pytest.fixture
def world(tmp_path):
    proj = tmp_path
    (proj / "Project").mkdir()
    with gzip.open(proj / "Project" / "master_records.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["an", "title", "abstract", "authors", "year", "doi", "source"])
        for an, title, doi, *_ in ROWS:
            w.writerow([an, title, "abs", "A", "2024", doi, "J"])
    records = L.read_records(str(proj))
    df = pd.DataFrame({"an": [r[0] for r in ROWS], "title": [r[1] for r in ROWS],
                       "doi": [r[2] for r in ROWS], "doids": [""] * len(ROWS),
                       "Duplicate_Of": [""] * len(ROWS), "Curation_Note": [""] * len(ROWS),
                       "Effective_Verdict": [r[3] for r in ROWS]})
    og = {r[0]: entry(r[4], "og") for r in ROWS}
    sn = {r[0]: entry(r[5], "sn") for r in ROWS}
    (proj / "Extraction").mkdir()
    for key, title, doi in (("Smith et al. (2024)", ROWS[0][1], "10.1/a"),
                            ("Jones (2023)", ROWS[8][1], "10.1/f")):
        (proj / "Extraction" / f"{key}.json").write_text(json.dumps(
            [{"Title": title, "DOI": doi, "Fulltext_Exclusion_Criterion": ""}]), encoding="utf-8")
    (proj / "Extraction" / "Excl (2022).json").write_text(json.dumps(
        [{"Title": ROWS[2][1], "DOI": "10.1/b", "Fulltext_Exclusion_Criterion": "C2"}]), encoding="utf-8")
    (proj / "Fulltext").mkdir()
    (proj / "Fulltext" / "MF.json").write_text(json.dumps(
        {"400": {"exclude": True, "criterion": "C1"}}), encoding="utf-8")
    (proj / "Papers").mkdir()
    (proj / "Text").mkdir()
    ctx = F.load_context(str(proj), df, records)
    return {"proj": proj, "df": df, "records": records, "og": og, "sn": sn, "ctx": ctx}


def test_candidates_are_og_exclude_and_sn_advance(world):
    rows, _ = F.candidate_rows(world["og"], world["sn"], world["records"], world["ctx"], CRITERIA)
    assert {r["an"] for r in rows} == {"101", "201", "300", "301", "400", "600"}


def test_coverage_reasons_and_one_new_report(world):
    rows, new = F.candidate_rows(world["og"], world["sn"], world["records"], world["ctx"], CRITERIA)
    by = {r["an"]: r for r in rows}
    assert by["101"]["primary_reason"] == "coded_included"          # DOI duplicate of a coded paper
    assert "report_included" in by["101"]["all_reasons"]
    assert by["201"]["primary_reason"] == "coded_ft_excluded"
    assert "report_ft_excluded" in by["201"]["all_reasons"]
    assert by["400"]["primary_reason"] == "fulltext_decision"
    assert by["600"]["primary_reason"] == "coded_included"          # coded although OG excluded
    assert by["300"]["primary_reason"] == by["301"]["primary_reason"] == "new"
    assert [r["an"] for r in new] == ["300"]                         # one row per report, best SN record
    assert new[0]["SN decision"] == "Include" and new[0]["duplicate_records"] == "301"
    cov = F.coverage_counts(rows, new)
    assert (cov["candidates"], cov["covered"], cov["new_records"], cov["new_reports"]) == (6, 4, 2, 1)
    assert cov["new_reports_include"] == 1 and cov["new_reports_unsure"] == 0


def test_a_pdf_in_papers_covers_an_uncoded_paper(world):
    proj = world["proj"]
    (proj / "Papers" / "Nobody (2025).pdf").write_bytes(b"%PDF")
    (proj / "Text" / "Nobody (2025).txt").write_text(
        "Brand new candidate paper about prebunking in older adults\nAbstract ...", encoding="utf-8")
    ctx = F.load_context(str(proj), world["df"], world["records"])
    rows, new = F.candidate_rows(world["og"], world["sn"], world["records"], ctx, CRITERIA)
    assert new == []
    assert {r["primary_reason"] for r in rows if r["an"] in ("300", "301")} == {"paper_pdf"}


def test_new_candidates_sort_include_first_then_unsure_by_yes_count(world):
    # three new single-record reports: SN Unsure with 3 Yes, SN Include, SN Unsure with 2 Yes
    extra = [("700", "Zeta unrelated new study of media literacy", "", YES),
             ("701", "Alpha another new study of lateral reading", "", ("Yes", "Unsure", "Unsure", "Yes")),
             ("702", "Mu a third new report on warning labels", "", ("Yes", "Unsure", "Yes", "Unsure"))]
    ctx = world["ctx"]
    df = pd.concat([world["df"], pd.DataFrame({
        "an": [e[0] for e in extra], "title": [e[1] for e in extra], "doi": [""] * 3,
        "doids": [""] * 3, "Duplicate_Of": [""] * 3, "Curation_Note": [""] * 3,
        "Effective_Verdict": ["Abstract excluded"] * 3})], ignore_index=True)
    records = world["records"] + [{"uid": e[0], "an": e[0], "title": e[1], "abstract": "", "year": 2024,
                                   "authors": "", "doi": ""} for e in extra]
    og = dict(world["og"], **{e[0]: entry(NO) for e in extra})
    sn = dict(world["sn"], **{e[0]: entry(e[3]) for e in extra})
    ctx = F.load_context(str(world["proj"]), df, records)
    _, new = F.candidate_rows(og, sn, records, ctx, CRITERIA)
    order = [r["an"] for r in new]
    assert order[:2] == ["300", "700"]                    # both SN Include first
    assert order[2:] == ["702", "701"] or order[2:] == ["701", "702"]
    assert [r["n_yes"] for r in new[2:]] == sorted([r["n_yes"] for r in new[2:]], reverse=True)


def test_recall_against_the_fulltext_included_set(world):
    res = F.recall_analysis(world["og"], world["sn"], world["ctx"], CRITERIA)
    # included set: Smith (report of 100/101) and Jones (report of 600)
    assert res["included_reports"] == 2
    assert res["recall_OG"]["found"] == 1 and res["recall_OG"]["lost"] == 1     # OG screened 600 out
    assert res["recall_SN"]["found"] == 2
    assert res["recall_SN_include_only"]["found"] == 2
    table = res["og_include_by_sn_decision"]
    assert table["Include"]["og_include_records"] == 2 and table["Include"]["in_included_report"] == 1
    lost = F.lost_rows(res, world["ctx"], world["og"], world["sn"], CRITERIA)
    assert [r["study_key"] for r in lost] == ["Jones (2023)"] and lost[0]["lost_by"] == "OG"


def test_recall_when_sn_excludes_an_og_include(world):
    sn = dict(world["sn"])
    sn["100"] = entry(NO)
    sn["101"] = entry(NO)
    res = F.recall_analysis(world["og"], sn, world["ctx"], CRITERIA)
    assert res["recall_SN"]["found"] == 1 and res["recall_SN"]["lost"] == 1
    t = res["og_include_by_sn_decision"]["Exclude"]
    assert t["og_include_records"] == 1 and t["in_included_report"] == 1
    assert t["reports_lost_entirely_by_sn"] == 1 and t["included_papers"] == 1


# ------------------------------------------------------------------ AC1 / PABAK
def test_ac1_and_pabak_known_values():
    m = [[20, 5], [10, 15]]
    assert L.pabak(m) == pytest.approx(0.4)                 # 2 * .7 - 1
    assert L.gwet_ac1(m) == pytest.approx((0.7 - 0.495) / (1 - 0.495))
    assert L.gwet_ac1([[10, 0], [0, 10]]) == pytest.approx(1.0)
    assert L.pabak([[0, 10], [10, 0]]) == pytest.approx(-1.0)
    assert L.gwet_ac1([[0, 0], [0, 0]]) is None and L.pabak([[0, 0], [0, 0]]) is None
    # 3 categories: PABAK = (3 po - 1) / 2
    m3 = [[10, 2, 0], [3, 8, 1], [1, 2, 3]]
    assert L.pabak(m3) == pytest.approx((3 * 21 / 30 - 1) / 2)


def test_the_prevalence_paradox_kappa_low_ac1_high():
    # 94 % observed agreement on a 96/4 split: kappa is poor (.22), AC1 is not (.94)
    m = [[93, 3], [3, 1]]
    assert L.cohen_kappa(m) == pytest.approx(0.21875)
    assert L.gwet_ac1(m) == pytest.approx(0.935, abs=1e-3)
    assert L.pabak(m) == pytest.approx(0.88)


def test_summarise_uses_only_the_categories_in_use():
    labels = IRR.VERDICT_LABELS                  # Yes, No, Unsure, (blank)
    matrix = [[8, 2, 0, 0], [1, 9, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    s = IRR.summarise(matrix, labels)
    assert s["categories_used"] == 2 and s["pabak"] == pytest.approx(2 * 0.85 - 1)


def test_report_table_has_ac1_and_pabak_columns():
    og = {f"{i}": entry(YES if i % 2 else NO) for i in range(20)}
    sn = {f"{i}": entry(YES if i % 3 else NO) for i in range(20)}
    rep = IRR.build_report(sn, {"OG": og}, og, CRITERIA, boot=0, titles={"1": "T1"})
    md = IRR.render_md(rep)
    assert "| AC1 | PABAK |" in md and "C4 disagreement pattern" in md


# ------------------------------------------------------------------ C4 pattern
def test_c4_pattern_cells_and_examples():
    og, sn, titles = {}, {}, {}
    plan = ([("Yes", "No")] * 6 + [("No", "Yes")] * 2 + [("Yes", "Unsure")] * 4
            + [("Yes", "Yes")] * 5 + [("No", "No")] * 5)
    for i, (a, b) in enumerate(plan):
        og[f"u{i}"] = entry(("Yes", "Yes", "Yes", a), f"og{i}")
        sn[f"u{i}"] = entry(("Yes", "Yes", "Yes", b), f"sn{i}")
        titles[f"u{i}"] = f"Title {i}"
    pat = IRR.criterion_pattern(og, sn, "C4", titles, top=2, per=3)
    assert pat["off_diagonal_total"] == 12
    cells = pat["main_disagreements"]
    assert [(c["og"], c["sn"], c["n"]) for c in cells] == [("Yes", "No", 6), ("Yes", "Unsure", 4)]
    assert len(cells[0]["examples"]) == 3 and len(cells[1]["examples"]) == 3
    for ex in cells[0]["examples"]:
        assert ex["og_rationale"].startswith("og") and ex["sn_rationale"].startswith("sn")
        assert ex["title"].startswith("Title")
    md = "\n".join(IRR.c4_pattern_md(pat))
    assert "OG Yes / SN No: 6 records" in md
    # deterministic: the same call gives the same examples
    assert IRR.criterion_pattern(og, sn, "C4", titles, top=2, per=3) == pat
