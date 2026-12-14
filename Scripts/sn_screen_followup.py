"""SN screening follow-up: what the abstract-screening disagreement means for the review.

Reads (READ-ONLY): the project's master workbook, ``Extraction/``, ``Papers/``,
``Text/``, ``Fulltext/*.json``, ``Screening/OG.json`` and the route's ``SN.json``.
Writes to the route's data folder only.

1. ``sn_new_candidates.csv`` - of the OG-Exclude / SN-advance records (``sn_possible_missed_
   includes.csv``) the ones that are NOT already in the review some other way.  A record is
   *already covered* when its REPORT (the PRISMA union-find over DOI / title / accession /
   ``Duplicate_Of``, ``prisma_report.report_ids``) or the paper behind it is
   already in the pipeline: a coded paper in ``Extraction/``, a report that reached full
   text (included or excluded), a full-text decision in ``Fulltext/*.json`` or a PDF in
   ``Papers/``.  What is left are genuinely new candidates, one row per report.
   ``sn_candidates_coverage.csv`` lists all of them with the reason.
2. The reverse direction: how many of OG's Includes SN would have lost, measured against
   what really ended up included (the "full-text-included" set: papers coded in
   ``Extraction/`` that carry no ``Fulltext_Exclusion_Criterion``), as record counts and as
   recall per REPORT for OG and for SN.  ``sn_recall_lost_studies.csv`` names the lost ones.
Both are written to ``sn_followup.json`` / ``sn_followup.md``.

Usage:  python Scripts/sn_screen_followup.py [--data DIR] [--project DIR] [--refresh-master]
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sn_screen_lib as L  # noqa: E402
import prisma_report as P  # noqa: E402

ADVANCE = ("Include", "Unsure")
#: Reasons in priority order: the first applicable one is the record's primary reason.
REASONS = (
    ("coded_included", "paper coded in Extraction, included (no full-text exclusion)"),
    ("coded_ft_excluded", "paper coded in Extraction, excluded at full text"),
    ("report_included", "another record of the same report is included"),
    ("report_ft_excluded", "report already assessed and excluded at full text"),
    ("report_not_retrieved", "report already sought, not retrieved"),
    ("fulltext_decision", "full-text decision recorded in Fulltext/*.json"),
    ("paper_pdf", "paper PDF on file in Papers/ (not coded)"),
)
REASON_TEXT = dict(REASONS)


# ------------------------------------------------------------------ context
def load_master(project, cache=None, refresh=False):
    """The master workbook as a frame (46 s to parse: cached as a pickle when asked)."""
    import pandas as pd
    if cache and os.path.isfile(cache) and not refresh:
        return pd.read_pickle(cache)
    df = P.load_master(os.path.join(project, "master_dataset.xlsx"))
    if cache:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        df.to_pickle(cache)
    return df


def read_fulltext_decisions(project):
    """``{uid: [decision dicts]}`` from every ``Fulltext/*.json`` (keyed like the screening)."""
    out = defaultdict(list)
    for path in sorted(glob.glob(os.path.join(project, "Fulltext", "*.json"))):
        try:
            data = L.read_json(path)
        except Exception:
            continue
        if isinstance(data, dict):
            for uid, dec in data.items():
                if isinstance(dec, dict):
                    out[str(uid)].append(dec)
    return out


def whole_paper_exclusions():
    """Study keys the pooled analysis drops completely (``study_exclusions`` ``"*"``)."""
    try:
        import study_exclusions as se
        return {key for (key, exp) in se.ALL_EXCLUSIONS if exp == "*"}
    except Exception:
        return set()


def load_context(project, df, records, extraction=None, papers_dir=None, text_dir=None):
    """Everything the two analyses need, built once."""
    if len(df) != len(records):
        raise SystemExit(f"master has {len(df)} rows, records {len(records)}")
    for i in range(0, len(df), max(1, len(df) // 200)):          # alignment spot check
        if P.norm_title(df.at[i, "title"]) != P.norm_title(records[i]["title"]):
            raise SystemExit(f"master row {i} and record {i} disagree on the title")
    uids = [r["uid"] for r in records]
    roots = P.report_ids(df)
    stages = P.report_stages(df, roots)
    members = defaultdict(list)
    for i, root in enumerate(roots):
        members[root].append(i)
    papers = P.coded_papers(extraction or os.path.join(project, "Extraction"))
    agreed = P.agreed_fulltext_exclusions(os.path.join(project, "Screening",
                                                       "fulltext_agreed.json"))
    index = P._build_match_index(df)
    root_papers = defaultdict(list)
    paper_roots = {}
    for key, meta in papers.items():
        hits = P._match_master(df, index, meta["doi"], meta["title"])
        paper_roots[key] = {roots[i] for i in hits}
        for root in paper_roots[key]:
            root_papers[root].append(key)
    papers_dir = papers_dir or os.path.join(project, "Papers")
    text_dir = text_dir or os.path.join(project, "Text")
    pdf_keys = {os.path.splitext(n)[0] for n in os.listdir(papers_dir)
                if n.lower().endswith(".pdf")} if os.path.isdir(papers_dir) else set()
    coded_keys = set(papers)
    uncoded_pdf = sorted(k for k in pdf_keys
                         if re.sub(r"\s+Exp\d+$", "", k) not in coded_keys)
    pdf_text = {}
    for key in uncoded_pdf:
        path = os.path.join(text_dir, key + ".txt")
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                pdf_text[key] = P.norm_title(fh.read(6000))
    return {"df": df, "uids": uids, "roots": roots, "stages": stages, "members": members,
            "root_of": dict(zip(uids, roots)), "papers": papers, "agreed": agreed,
            "paper_roots": paper_roots, "root_papers": root_papers, "pdf_keys": pdf_keys,
            "pdf_text": pdf_text, "fulltext": read_fulltext_decisions(project),
            "pooled_excluded": whole_paper_exclusions()}


def paper_is_included(ctx, key):
    """A coded paper counts as included at full text when no record carries a
    full-text exclusion criterion and the agreed file does not exclude it."""
    return not ctx["papers"][key]["criteria"] and key not in ctx["agreed"]


# ------------------------------------------------------------------ task 1
def coverage_of(ctx, uid, title=""):
    """Every reason a record is already in the review (priority order), with detail."""
    root = ctx["root_of"][uid]
    stage = ctx["stages"][root]
    keys = ctx["root_papers"].get(root, [])
    found = {}
    inc = [k for k in keys if paper_is_included(ctx, k)]
    exc = [k for k in keys if k not in inc]
    if inc:
        found["coded_included"] = "; ".join(inc[:3])
    if exc:
        found["coded_ft_excluded"] = "; ".join(exc[:3])
    if stage == "Include":
        found["report_included"] = ""
    if stage == "Exclude":
        found["report_ft_excluded"] = ""
    if stage == "Not retrieved / not assessed":
        found["report_not_retrieved"] = ""
    member_uids = [ctx["uids"][i] for i in ctx["members"][root]]
    if any(u in ctx["fulltext"] for u in member_uids):
        found["fulltext_decision"] = ""
    pdfs = [k for k in keys if k in ctx["pdf_keys"]]
    nt = P.norm_title(title)
    if not pdfs and len(nt) >= 25:
        pdfs = [k for k, text in ctx["pdf_text"].items() if nt in text]
    if pdfs:
        found["paper_pdf"] = "; ".join(pdfs[:3])
    return [(code, found[code]) for code, _ in REASONS if code in found]


def sn_verdict_text(entry):
    crit = entry["criteria"]
    return {f"SN_{k}": crit[k]["verdict"] for k in L.CRITERIA}, \
           {f"SN_{k}_rationale": crit[k]["rationale"] for k in L.CRITERIA}


def og_exclusion_text(entry):
    crit = (entry or {}).get("criteria") or {}
    parts = [f"{k} ({crit[k]['verdict']}): {crit[k].get('rationale', '')}"
             for k in L.CRITERIA if isinstance(crit.get(k), dict)
             and crit[k].get("verdict") == "No"]
    return " | ".join(parts)


def candidate_rows(og, sn, records, ctx, criteria=None):
    """Classify the OG-Exclude / SN-advance records; returns ``(all_rows, new_rows)``."""
    by_uid = {r["uid"]: r for r in records}
    rows = []
    for uid in sorted(sn):
        if L.entry_decision(og.get(uid), criteria) != "Exclude":
            continue
        decision = L.entry_decision(sn[uid], criteria)
        if decision not in ADVANCE:
            continue
        rec = by_uid[uid]
        reasons = coverage_of(ctx, uid, rec["title"])
        verdicts, rationales = sn_verdict_text(sn[uid])
        rows.append({"an": uid, "title": rec["title"], "year": rec["year"], "doi": rec["doi"],
                     "SN decision": decision, **verdicts, **rationales,
                     "n_yes": sum(v == "Yes" for v in verdicts.values()),
                     "OG decision": "Exclude", "OG rationale": og_exclusion_text(og.get(uid)),
                     "primary_reason": reasons[0][0] if reasons else "new",
                     "all_reasons": "; ".join(c for c, _ in reasons),
                     "detail": " | ".join(f"{c}: {d}" for c, d in reasons if d),
                     "_root": ctx["root_of"][uid]})
    # one row per REPORT among the new ones: keep the strongest SN record, list the others
    new_by_root = defaultdict(list)
    for row in rows:
        if row["primary_reason"] == "new":
            new_by_root[row["_root"]].append(row)
    new = []
    for root, group in new_by_root.items():
        group.sort(key=lambda r: (r["SN decision"] != "Include", -r["n_yes"], r["an"]))
        best = dict(group[0])
        best["duplicate_records"] = "; ".join(r["an"] for r in group[1:])
        best["report_records"] = len(group)
        new.append(best)
    new.sort(key=lambda r: (r["SN decision"] != "Include", -r["n_yes"], r["an"]))
    return rows, new


NEW_FIELDS = ["an", "title", "year", "doi", "SN decision", "n_yes",
              "SN_C1", "SN_C2", "SN_C3", "SN_C4",
              "SN_C1_rationale", "SN_C2_rationale", "SN_C3_rationale", "SN_C4_rationale",
              "OG decision", "OG rationale", "duplicate_records"]
COVERAGE_FIELDS = ["an", "title", "year", "doi", "SN decision", "n_yes", "primary_reason",
                   "all_reasons", "detail", "OG rationale"]


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def coverage_counts(rows, new):
    """741 -> covered (by primary reason) -> new (records, reports; Include / Unsure)."""
    by_reason = Counter(r["primary_reason"] for r in rows if r["primary_reason"] != "new")
    any_reason = Counter()
    for r in rows:
        for code in filter(None, r["all_reasons"].split("; ")):
            any_reason[code] += 1
    new_records = [r for r in rows if r["primary_reason"] == "new"]
    return {"candidates": len(rows),
            "sn_include": sum(r["SN decision"] == "Include" for r in rows),
            "sn_unsure": sum(r["SN decision"] == "Unsure" for r in rows),
            "covered": sum(by_reason.values()),
            "covered_by_primary_reason": {c: by_reason.get(c, 0) for c, _ in REASONS},
            "covered_by_any_reason": {c: any_reason.get(c, 0) for c, _ in REASONS},
            "new_records": len(new_records),
            "new_records_include": sum(r["SN decision"] == "Include" for r in new_records),
            "new_records_unsure": sum(r["SN decision"] == "Unsure" for r in new_records),
            "new_reports": len(new),
            "new_reports_include": sum(r["SN decision"] == "Include" for r in new),
            "new_reports_unsure": sum(r["SN decision"] == "Unsure" for r in new)}


# ------------------------------------------------------------------ task 2
def included_reports(ctx, pooled=False):
    """Reports of the full-text-included set: ``{root: [paper keys]}``.

    ``pooled`` also drops papers the pooled analysis excludes as a whole
    (``study_exclusions``, experiment ``"*"``)."""
    out = defaultdict(list)
    for key in ctx["papers"]:
        if not paper_is_included(ctx, key):
            continue
        if pooled and key in ctx["pooled_excluded"]:
            continue
        for root in ctx["paper_roots"].get(key, ()):
            out[root].append(key)
    return dict(out)


def recall_analysis(og, sn, ctx, criteria=None, pooled=False):
    """OG's and SN's recall of the full-text-included set, and OG-Include x SN splits."""
    inc = included_reports(ctx, pooled)
    unmatched = sorted(k for k in ctx["papers"] if paper_is_included(ctx, k)
                       and not ctx["paper_roots"].get(k)
                       and not (pooled and k in ctx["pooled_excluded"]))
    uids = ctx["uids"]

    def decision(entries, uid):
        return L.entry_decision(entries.get(uid), criteria)

    def screened(entries, root, accept):
        return any(decision(entries, uids[i]) in accept for i in ctx["members"][root])

    n = len(inc)
    result = {"definition": "pooled-eligible" if pooled else "coded, no full-text exclusion",
              "included_papers": sum(1 for k in ctx["papers"] if paper_is_included(ctx, k)
                                     and not (pooled and k in ctx["pooled_excluded"])),
              "included_reports": n, "papers_without_a_master_row": unmatched}
    lost = {"OG": [], "SN": [], "SN_include_only": []}
    for name, entries, accept in (("OG", og, ADVANCE), ("SN", sn, ADVANCE),
                                  ("SN_include_only", sn, ("Include",))):
        hit = [root for root in inc if screened(entries, root, accept)]
        result[f"recall_{name}"] = {"found": len(hit), "of": n,
                                    "recall": len(hit) / n if n else None,
                                    "lost": n - len(hit)}
        lost[name] = [root for root in inc if root not in set(hit)]
    result["recall_OG_include_only"] = None
    hit = [root for root in inc if screened(og, root, ("Include",))]
    result["recall_OG_include_only"] = {"found": len(hit), "of": n,
                                        "recall": len(hit) / n if n else None,
                                        "lost": n - len(hit)}
    # OG Includes x SN decision: records, and how many sit in an included report
    inc_roots = set(inc)
    table = {}
    for sn_dec in ("Include", "Unsure", "Exclude", ""):
        recs = [u for u in sorted(sn) if decision(og, u) == "Include"
                and decision(sn, u) == sn_dec]
        in_inc = [u for u in recs if ctx["root_of"][u] in inc_roots]
        stage = Counter(ctx["stages"][ctx["root_of"][u]] for u in recs)
        # reports (not records) that SN would lose entirely
        lost_reports = {ctx["root_of"][u] for u in in_inc
                        if ctx["root_of"][u] in set(lost["SN"])}
        in_roots = {ctx["root_of"][u] for u in in_inc}
        table[sn_dec or "(incomplete)"] = {
            "og_include_records": len(recs), "in_included_report": len(in_inc),
            "included_reports": len(in_roots),
            "included_papers": len({k for r in in_roots for k in inc[r]}),
            "report_stage": dict(stage), "reports_lost_entirely_by_sn": len(lost_reports)}
    result["og_include_by_sn_decision"] = table
    result["lost_reports"] = {k: len(v) for k, v in lost.items()}
    result["_lost_roots"] = lost
    return result


def lost_rows(result, ctx, og, sn, criteria=None):
    """Rows naming the included reports one screener would have lost."""
    rows = []
    lost = result["_lost_roots"]
    names = {}
    for who in ("OG", "SN", "SN_include_only"):
        for root in lost[who]:
            names.setdefault(root, []).append(who)
    for root, who in sorted(names.items(), key=lambda kv: ctx["uids"][ctx["members"][kv[0]][0]]):
        if not ({"OG", "SN"} & set(who)):
            continue            # lost only by "SN Include only": a stricter reading, not a loss
        if "SN" in who:
            who = [w for w in who if w != "SN_include_only"]
        idxs = ctx["members"][root]
        uids = [ctx["uids"][i] for i in idxs]
        rows.append({"study_key": "; ".join(ctx["root_papers"].get(root, [])),
                     "title": ctx["df"].at[idxs[0], "title"],
                     "lost_by": ", ".join(who), "records": len(uids),
                     "OG_decisions": "/".join(sorted({L.entry_decision(og.get(u), criteria) or "-"
                                                      for u in uids})),
                     "SN_decisions": "/".join(sorted({L.entry_decision(sn.get(u), criteria) or "-"
                                                      for u in uids})),
                     "an": "; ".join(uids[:4])})
    return rows


# ------------------------------------------------------------------ report
def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def render_md(cov, rec_main, rec_pooled):
    out = ["# SN screening follow-up", "",
           "## 1. OG-Exclude / SN-advance candidates vs the corpus", "",
           f"**{cov['candidates']}** records (SN Include {cov['sn_include']}, "
           f"SN Unsure {cov['sn_unsure']}) -> **{cov['covered']}** already covered "
           f"-> **{cov['new_records']}** new records in **{cov['new_reports']}** new reports "
           f"(reports: Include {cov['new_reports_include']}, Unsure {cov['new_reports_unsure']}; "
           f"records: Include {cov['new_records_include']}, Unsure {cov['new_records_unsure']}).", "",
           "| already covered by (first applicable reason) | records | any reason |",
           "|---|---:|---:|"]
    for code, text in REASONS:
        out.append(f"| {text} | {cov['covered_by_primary_reason'][code]} | "
                   f"{cov['covered_by_any_reason'][code]} |")
    out += ["", "A *report* is a PRISMA duplicate cluster (same DOI / title / accession / "
            "`Duplicate_Of`); `sn_new_candidates.csv` has one row per new report.", ""]
    for title, rec in (("Full-text-included set: papers coded in Extraction without a "
                        "full-text exclusion", rec_main),
                       ("Stricter: the same minus papers the pooled analysis drops "
                        "completely (study_exclusions)", rec_pooled)):
        out += [f"## 2. Recall against the full-text-included set", "", f"*{title}*", "",
                f"{rec['included_papers']} papers -> {rec['included_reports']} reports in the "
                f"master (papers without a master row: {len(rec['papers_without_a_master_row'])}).", "",
                "| screener (abstract stage) | included reports found | recall | lost |",
                "|---|---:|---:|---:|"]
        for name, label in (("OG", "OG advances (Include or Unsure)"),
                            ("OG_include_only", "OG Include only"),
                            ("SN", "SN advances (Include or Unsure)"),
                            ("SN_include_only", "SN Include only")):
            r = rec[f"recall_{name}"]
            out.append(f"| {label} | {r['found']} / {r['of']} | {pct(r['recall'])} | {r['lost']} |")
        out += ["", "OG's 1,190 Includes by SN decision, and how many sit in a full-text-included "
                "report:", "",
                "| SN decision | OG-Include records | in an included report (records) | "
                "distinct reports / papers | included reports SN loses entirely | "
                "master stage of the records' reports |",
                "|---|---:|---:|---:|---:|---|"]
        for dec, t in rec["og_include_by_sn_decision"].items():
            stage = ", ".join(f"{k}={v}" for k, v in sorted(t["report_stage"].items()))
            out.append(f"| {dec} | {t['og_include_records']} | {t['in_included_report']} | "
                       f"{t['included_reports']} / {t['included_papers']} | "
                       f"{t['reports_lost_entirely_by_sn']} | {stage} |")
        out.append("")
        break           # the pooled variant is in the JSON; the report stays short
    p = rec_pooled
    sn_ex = p["og_include_by_sn_decision"]["Exclude"]
    out += [f"Pooled-eligible variant (papers the pooled analysis drops completely removed): "
            f"{p['included_reports']} reports; recall OG {pct(p['recall_OG']['recall'])}, "
            f"SN {pct(p['recall_SN']['recall'])}, SN Include-only "
            f"{pct(p['recall_SN_include_only']['recall'])}; of the OG Includes SN excludes, "
            f"{sn_ex['in_included_report']} records / {sn_ex['included_papers']} papers are in "
            f"that set.", "",
            "**Caveat - OG's recall is flattered by construction**: the included set is the "
            "outcome of a review that followed OG's abstract screening, so a study OG excluded "
            "could only get in by another route (reference lists, hand additions). SN is "
            "independent of that outcome, so SN's recall is the fair figure; OG's is an upper "
            "bound. 'Lost' studies are named in `sn_recall_lost_studies.csv`.", ""]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=None)
    ap.add_argument("--project", default=None)
    ap.add_argument("--refresh-master", action="store_true")
    args = ap.parse_args(argv)
    data = os.path.abspath(args.data or L.DEFAULT_DATA)
    project = args.project or L.DEFAULT_PROJECT
    criteria = L.load_criteria(project)
    sn = L.read_json(os.path.join(data, "SN.json"))
    og = L.read_json(os.path.join(project, "Screening", "OG.json"))
    records = L.read_records(project)
    df = load_master(project, os.path.join(data, "_cache", "master.pkl"), args.refresh_master)
    ctx = load_context(project, df, records)
    rows, new = candidate_rows(og, sn, records, ctx, criteria)
    write_csv(os.path.join(data, "sn_new_candidates.csv"), new, NEW_FIELDS)
    write_csv(os.path.join(data, "sn_candidates_coverage.csv"),
              sorted(rows, key=lambda r: (r["primary_reason"], r["an"])), COVERAGE_FIELDS)
    cov = coverage_counts(rows, new)
    rec_main = recall_analysis(og, sn, ctx, criteria)
    rec_pooled = recall_analysis(og, sn, ctx, criteria, pooled=True)
    lost = lost_rows(rec_main, ctx, og, sn, criteria)
    write_csv(os.path.join(data, "sn_recall_lost_studies.csv"), lost,
              ["study_key", "title", "lost_by", "records", "OG_decisions", "SN_decisions", "an"])
    for rec in (rec_main, rec_pooled):
        rec.pop("_lost_roots", None)
    report = {"coverage": cov, "recall": rec_main, "recall_pooled_eligible": rec_pooled}
    L.write_json(os.path.join(data, "sn_followup.json"), report, indent=1)
    md = render_md(cov, rec_main, rec_pooled)
    with open(os.path.join(data, "sn_followup.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(md)
    print(md)
    print(f"wrote sn_new_candidates.csv ({len(new)} rows), sn_candidates_coverage.csv "
          f"({len(rows)}), sn_recall_lost_studies.csv ({len(lost)}), sn_followup.json/.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
