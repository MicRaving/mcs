"""Inter-rater reliability of the SN abstract-screening route against OG (and MF / EM).

Reads (READ-ONLY): the project's ``Screening/OG.json`` (+ ``MF.json``, ``EM.json``),
``Project/master_records.csv.gz`` (titles) and the route's ``SN.json``.
Writes to the route's data folder (never to the project):

    sn_irr.json                      every number below, machine readable
    sn_irr.md                        the same as a readable report
    sn_possible_missed_includes.csv  OG Excludes that SN would Include (or keep Unsure)

What is reported
----------------
Per criterion C1-C4 and for the DECISION (the app's four-valued outcome derived from
the verdicts, ``Include / Unsure / Exclude / (incomplete)``): % agreement, Cohen's
kappa and the confusion matrix, on the records both coders have coded.  The
decision is also reported as the binary "advances to full text" (Include or Unsure)
vs Exclude, because that is the question screening has to get right.

**The coded sample is not random across strata** (the route codes OG's unsure
records first, then a seeded random sample of OG's Excludes, Includes last), so a
pooled kappa describes the coded sample, not the corpus.  The strata are OG's
decision; the report therefore gives, per stratum, n coded, N in the corpus,
agreement and SN's decision distribution, and a **corpus-weighted** estimate
(every coded pair weighted N_stratum / n_stratum, strata not yet coded left out and
listed) with a stratified-bootstrap 95% CI.  Kappa inside one stratum is meaningless
(OG's decision is constant there), so per stratum only agreement is given.

**Erroneous-exclusion estimate**: among OG Excludes coded so far (a random sample
while the Exclude batches are processed in order), the share SN would Include - and
the share SN would not Exclude (Include or Unsure) - with a Wilson 95% CI, projected
over all OG Excludes.

Usage:  python Scripts/sn_screen_irr.py [--data DIR] [--project DIR] [--boot 1000]
"""
from __future__ import annotations

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sn_screen_lib as L  # noqa: E402

VERDICT_LABELS = ("Yes", "No", "Unsure", "(blank)")
DECISION_LABELS = ("Include", "Unsure", "Exclude", "(incomplete)")
BINARY_LABELS = ("advance", "exclude")


# ------------------------------------------------------------------ matrices
def build_matrix(pairs, labels, weights=None):
    """``matrix[i][j]``: rater A said labels[i], rater B labels[j] (weights optional)."""
    index = {lab: i for i, lab in enumerate(labels)}
    size = len(labels)
    matrix = [[0.0] * size for _ in range(size)]
    for n, (a, b) in enumerate(pairs):
        matrix[index[a]][index[b]] += 1.0 if weights is None else weights[n]
    return matrix


def summarise(matrix, labels):
    """n, % agreement, kappa and the matrix (rows = first coder, columns = second)."""
    n = sum(sum(row) for row in matrix)
    # AC1 / PABAK depend on the number of categories k: use the categories either
    # rater actually used (an unused "(blank)" column is not a category).
    used = [i for i in range(len(labels))
            if sum(matrix[i]) > 0 or sum(row[i] for row in matrix) > 0]
    reduced = [[matrix[i][j] for j in used] for i in used]
    return {"n": round(n, 6), "agreement": L.percent_agreement(matrix),
            "kappa": L.cohen_kappa(matrix), "ac1": L.gwet_ac1(reduced),
            "pabak": L.pabak(reduced), "categories_used": len(used),
            "labels": list(labels),
            "matrix": [[round(v, 6) for v in row] for row in matrix]}


def verdict_label(value):
    return value if value in L.VERDICTS else "(blank)"


def decision_label(value):
    return value or "(incomplete)"


def binary_label(decision):
    return "exclude" if decision == "Exclude" else "advance"


# ------------------------------------------------------------------ pairing
def paired(first, second, criteria=None, uids=None):
    """``[(uid, {C1..C4, decision} of first, same of second)]`` over the shared records."""
    out = []
    for uid in (sorted(set(first) & set(second)) if uids is None else uids):
        a, b = first.get(uid), second.get(uid)
        if a is None or b is None:
            continue
        va, vb = L.entry_verdicts(a), L.entry_verdicts(b)
        va["decision"] = L.entry_decision(a, criteria)
        vb["decision"] = L.entry_decision(b, criteria)
        out.append((uid, va, vb))
    return out


def compare(pairs, weights=None):
    """Agreement and kappa per criterion and on the decision (weights optional)."""
    result = {"n": len(pairs), "criteria": {}}
    for key in L.CRITERIA:
        matrix = build_matrix([(verdict_label(a[key]), verdict_label(b[key]))
                               for _, a, b in pairs], VERDICT_LABELS, weights)
        result["criteria"][key] = summarise(matrix, VERDICT_LABELS)
    result["decision"] = summarise(build_matrix(
        [(decision_label(a["decision"]), decision_label(b["decision"])) for _, a, b in pairs],
        DECISION_LABELS, weights), DECISION_LABELS)
    result["advance_vs_exclude"] = summarise(build_matrix(
        [(binary_label(a["decision"]), binary_label(b["decision"])) for _, a, b in pairs],
        BINARY_LABELS, weights), BINARY_LABELS)
    return result


# ------------------------------------------------------------------ strata
def stratum_name(decision):
    """OG's stratum: its decision; an unfinished record is its own stratum."""
    return decision or "(incomplete)"


def stratified(pairs, og_all, criteria=None):
    """Per-stratum figures and the corpus-weighted comparison (OG = first coder).

    *og_all* is every OG entry (the corpus): N per stratum comes from it.  Pairs are
    weighted N_h / n_h; a stratum with no coded pair is dropped and listed.
    """
    corpus = {}
    for entry in og_all.values():
        name = stratum_name(L.entry_decision(entry, criteria))
        corpus[name] = corpus.get(name, 0) + 1
    by = {}
    for uid, a, b in pairs:
        by.setdefault(stratum_name(a["decision"]), []).append((uid, a, b))
    strata, weights, weighted_pairs, uncovered = {}, [], [], []
    for name in L.STRATA:
        total = corpus.get(name, 0)
        items = by.get(name, [])
        if total == 0:
            continue
        sn_dist = {}
        for _, _, b in items:
            sn_dist[decision_label(b["decision"])] = sn_dist.get(decision_label(b["decision"]), 0) + 1
        agree = sum(1 for _, a, b in items if a["decision"] == b["decision"])
        strata[name] = {"N": total, "n_coded": len(items),
                        "coverage": len(items) / total,
                        "agreement": agree / len(items) if items else None,
                        "sn_decisions": sn_dist}
        if not items:
            uncovered.append(name)
            continue
        for item in items:
            weighted_pairs.append(item)
            weights.append(total / len(items))
    covered_N = sum(s["N"] for s in strata.values() if s["n_coded"])
    return {"strata": strata, "uncovered": uncovered, "weighted_pairs": weighted_pairs,
            "weights": weights, "corpus_N": sum(corpus.values()),
            "covered_fraction": covered_N / max(1, sum(corpus.values()))}


def bootstrap_weighted_kappa(strat, reps=1000, seed=1):
    """Stratified bootstrap 95% CI of the corpus-weighted decision kappa / agreement.

    Within each coded stratum the pairs' cells (SN decision x OG decision) are
    resampled from their empirical distribution (a multinomial draw of n_h pairs),
    then re-weighted N_h / n_h.  Needs numpy; returns ``None`` without it.
    """
    try:
        import numpy as np
    except ImportError:
        return None
    rng = np.random.default_rng(seed)
    index = {lab: i for i, lab in enumerate(DECISION_LABELS)}
    size = len(DECISION_LABELS)
    cells = {}
    for (uid, a, b), w in zip(strat["weighted_pairs"], strat["weights"]):
        name = stratum_name(a["decision"])
        counts = cells.setdefault(name, {"w": w, "c": np.zeros(size * size)})
        counts["c"][index[decision_label(a["decision"])] * size
                    + index[decision_label(b["decision"])]] += 1
    if not cells:
        return None
    kappas, agreements = [], []
    for _ in range(reps):
        total = np.zeros(size * size)
        for item in cells.values():
            n = int(item["c"].sum())
            total += item["w"] * rng.multinomial(n, item["c"] / n)
        matrix = total.reshape(size, size).tolist()
        k = L.cohen_kappa(matrix)
        if k is not None:
            kappas.append(k)
        agreements.append(L.percent_agreement(matrix))
    def band(values):
        if not values:
            return None
        values = sorted(values)
        return [values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]]
    return {"reps": reps, "kappa_ci95": band(kappas), "agreement_ci95": band(agreements)}


# ------------------------------------------------------ erroneous exclusions
def erroneous_exclusions(pairs, og_all, criteria=None):
    """Among OG Excludes coded by SN: the share SN includes / does not exclude."""
    excl_total = sum(1 for e in og_all.values()
                     if L.entry_decision(e, criteria) == "Exclude")
    rows = [(uid, b) for uid, a, b in pairs if a["decision"] == "Exclude"]
    n = len(rows)
    out = {"og_excludes_total": excl_total, "coded": n}
    for name, test in (("sn_include", lambda b: b["decision"] == "Include"),
                       ("sn_not_exclude", lambda b: b["decision"] != "Exclude")):
        k = sum(1 for _, b in rows if test(b))
        p, lo, hi = L.wilson(k, n)
        out[name] = {"k": k, "share": p, "ci95": None if p is None else [lo, hi],
                     "projected": None if p is None else round(p * excl_total, 1),
                     "projected_ci95": None if p is None else
                     [round(lo * excl_total, 1), round(hi * excl_total, 1)]}
    return out


def possible_missed(sn, og, records_by_uid, criteria=None):
    """Rows for the CSV: OG Exclude, SN Include (first) or Unsure."""
    rows = []
    for uid, entry in sn.items():
        if L.entry_decision(og.get(uid), criteria) != "Exclude":
            continue
        decision = L.entry_decision(entry, criteria)
        if decision not in ("Include", "Unsure"):
            continue
        crit = entry["criteria"]
        why = " | ".join(f"{k} ({crit[k]['verdict']}): {crit[k]['rationale']}"
                         for k in L.CRITERIA if crit[k]["verdict"] != "Yes") \
            or " | ".join(f"{k}: {crit[k]['rationale']}" for k in L.CRITERIA)
        rows.append({"an": uid, "title": (records_by_uid.get(uid) or {}).get("title", ""),
                     "OG decision": "Exclude", "SN decision": decision,
                     "SN rationale": why,
                     "SN verdicts": "/".join(crit[k]["verdict"] for k in L.CRITERIA)})
    rows.sort(key=lambda r: (r["SN decision"] != "Include", r["an"]))
    return rows


def write_missed_csv(path, rows):
    fields = ["an", "title", "OG decision", "SN decision", "SN rationale", "SN verdicts"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------- one criterion's pattern
def criterion_pattern(og, sn, criterion, titles=None, top=4, per=3, seed=1):
    """OG x SN crosstab of one criterion and examples for its main disagreements.

    The ``top`` largest off-diagonal cells each carry ``per`` examples (title, both
    coders' rationales), drawn with a seeded random sample so they are representative,
    not the first rows.  Only records both coders gave a verdict for are counted.
    """
    import random
    cells = {}
    for uid in sorted(set(og) & set(sn)):
        a = L.entry_verdicts(og[uid])[criterion] or "(blank)"
        b = L.entry_verdicts(sn[uid])[criterion] or "(blank)"
        cells.setdefault((a, b), []).append(uid)
    matrix = build_matrix([(a, b) for (a, b), uids in cells.items() for _ in uids],
                          VERDICT_LABELS)
    off = sorted(((k, v) for k, v in cells.items() if k[0] != k[1]),
                 key=lambda kv: (-len(kv[1]), kv[0]))
    rng = random.Random(seed)
    main = []
    for (a, b), uids in off[:top]:
        picks = rng.sample(uids, min(per, len(uids)))
        examples = []
        for uid in picks:
            def rationale(entry):
                item = (entry.get("criteria") or {}).get(criterion) or {}
                return str(item.get("rationale") or "").strip()
            examples.append({"an": uid, "title": (titles or {}).get(uid, ""),
                             "og_rationale": rationale(og[uid]),
                             "sn_rationale": rationale(sn[uid])})
        main.append({"og": a, "sn": b, "n": len(uids), "examples": examples})
    summary = summarise(matrix, VERDICT_LABELS)
    return {"criterion": criterion, "summary": summary, "main_disagreements": main,
            "off_diagonal_total": sum(len(v) for _, v in off)}


def _cell(text, limit=170):
    text = " ".join(str(text or "").split()).replace("|", "/")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def c4_pattern_md(pattern):
    crit = pattern["criterion"]
    s = pattern["summary"]
    out = [f"## {crit} disagreement pattern (OG x SN)", "",
           f"Agreement {pct(s['agreement'])}, kappa {num(s['kappa'])}, "
           f"AC1 {num(s['ac1'])}, PABAK {num(s['pabak'])}; "
           f"{pattern['off_diagonal_total']} of {s['n']:g} records disagree.", ""]
    out += matrix_md(s, "OG", "SN") + [""]
    for cell in pattern["main_disagreements"]:
        out += [f"### OG {cell['og']} / SN {cell['sn']}: {cell['n']} records", ""]
        for ex in cell["examples"]:
            out += [f"* **{_cell(ex['title'], 110) or ex['an']}** ({ex['an']})",
                    f"  * OG: {_cell(ex['og_rationale'])}",
                    f"  * SN: {_cell(ex['sn_rationale'])}"]
        out.append("")
    return out


# ------------------------------------------------------------------ report
def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def num(x, digits=3):
    return "n/a" if x is None else f"{x:.{digits}f}"


def matrix_md(item, row_name, col_name):
    labels, matrix = item["labels"], item["matrix"]
    lines = [f"| {row_name} \\ {col_name} | " + " | ".join(labels) + " |",
             "|---|" + "---:|" * len(labels)]
    for lab, row in zip(labels, matrix):
        lines.append(f"| {lab} | " + " | ".join(f"{v:g}" for v in row) + " |")
    return lines


def stat_row(label, c, with_n=True):
    """One table row: agreement, kappa and the prevalence-robust AC1 / PABAK."""
    n = f" {c['n']:g} |" if with_n else ""
    return (f"| {label} |{n} {pct(c['agreement'])} | {num(c['kappa'])} | "
            f"{num(c.get('ac1'))} | {num(c.get('pabak'))} |")


STAT_NOTE = ("AC1 = Gwet's AC1, PABAK = prevalence- and bias-adjusted kappa (both over the "
             "categories either coder used). Kappa falls when one category dominates "
             "(the prevalence paradox); AC1 and PABAK do not, so a large gap between kappa "
             "and AC1/PABAK means the kappa is low mainly because of skewed prevalence, "
             "not because the coders disagree more.")


def compare_md(title, result, first, second):
    lines = [f"### {title}", "", f"Records coded by both: **{result['n']}**", "",
             "| | n | agreement | kappa | AC1 | PABAK |", "|---|---:|---:|---:|---:|---:|"]
    for key in L.CRITERIA:
        lines.append(stat_row(key, result["criteria"][key]))
    for label, key in (("decision (4-valued)", "decision"),
                       ("advance vs exclude", "advance_vs_exclude")):
        lines.append(stat_row(label, result[key]))
    lines += ["", STAT_NOTE]
    lines += ["", f"Decision confusion matrix ({first} rows x {second} columns):", ""]
    lines += matrix_md(result["decision"], first, second)
    return lines + [""]


def render_md(report):
    out = ["# SN abstract-screening reliability", "",
           f"SN records coded: **{report['sn_records']}** of {report['corpus_records']} "
           f"({pct(report['sn_records'] / max(1, report['corpus_records']))}).", ""]
    og = report.get("vs_OG")
    if og:
        out += ["## SN vs OG - coded sample (NOT corpus-representative)", ""]
        out += compare_md("Pooled over the records both coded", og["pooled"], "OG", "SN")
        out += ["## OG strata (OG's decision)", "",
                "| stratum | N corpus | n coded | coverage | agreement | SN decisions |",
                "|---|---:|---:|---:|---:|---|"]
        for name, s in og["strata"]["strata"].items():
            dist = ", ".join(f"{k}={v}" for k, v in sorted(s["sn_decisions"].items())) or "-"
            out.append(f"| {name} | {s['N']} | {s['n_coded']} | {pct(s['coverage'])} | "
                       f"{pct(s['agreement'])} | {dist} |")
        out.append("")
        w = og.get("weighted")
        if w:
            out += ["## Corpus-weighted estimate (weights N_stratum / n_stratum)", "",
                    f"Covers **{pct(og['strata']['covered_fraction'])}** of the corpus "
                    f"(strata with no coded record left out: "
                    f"{', '.join(og['strata']['uncovered']) or 'none'}).", ""]
            if og["strata"]["covered_fraction"] < 0.999:
                out += ["> Partial coverage: this is an estimate for the covered strata only, "
                        "not for the whole corpus.", ""]
            out += ["| | agreement | kappa | AC1 | PABAK |", "|---|---:|---:|---:|---:|"]
            for key in L.CRITERIA:
                out.append(stat_row(key, w["criteria"][key], with_n=False))
            for label, key in (("decision (4-valued)", "decision"),
                               ("advance vs exclude", "advance_vs_exclude")):
                out.append(stat_row(label, w[key], with_n=False))
            boot = og.get("bootstrap")
            if boot:
                def band(ci, fmt):
                    return "n/a" if not ci else f"{fmt(ci[0])} - {fmt(ci[1])}"
                out += ["", f"Stratified bootstrap ({boot['reps']} reps), decision: kappa 95% CI "
                        f"{band(boot['kappa_ci95'], num)}, agreement 95% CI "
                        f"{band(boot['agreement_ci95'], pct)}."]
            out.append("")
            out += ["Weighted decision matrix (projected corpus counts, OG rows x SN columns):", ""]
            out += matrix_md(w["decision"], "OG", "SN") + [""]
        ex = og.get("erroneous_exclusions")
        if ex:
            out += ["## Erroneous-exclusion estimate (OG Excludes that SN would not exclude)", "",
                    f"OG Excludes in the corpus: {ex['og_excludes_total']}; coded by SN so far: "
                    f"**{ex['coded']}**.", ""]
            for name, label in (("sn_include", "SN Include"),
                                ("sn_not_exclude", "SN Include or Unsure")):
                e = ex[name]
                ci = "n/a" if e["ci95"] is None else f"{pct(e['ci95'][0])} - {pct(e['ci95'][1])}"
                proj = ("n/a" if e["projected"] is None else
                        f"{e['projected']:g} ({e['projected_ci95'][0]:g} - {e['projected_ci95'][1]:g})")
                out.append(f"* **{label}**: {e['k']} / {ex['coded']} = {pct(e['share'])} "
                           f"(Wilson 95% CI {ci}); projected over all OG Excludes: {proj}")
            out += ["", "The coded Excludes are a random sample only while the Exclude batches are "
                    "worked in the planned order; a small n gives a wide interval.", ""]
    pattern = report.get("c4_pattern")
    if pattern:
        out += c4_pattern_md(pattern)
    for name in ("MF", "EM"):
        other = report.get(f"vs_{name}")
        if other and other["n"]:
            out += compare_md(f"SN vs {name}", other, name, "SN")
        elif name in report.get("others_present", []):
            out += [f"### SN vs {name}", "", "No record coded by both.", ""]
    return "\n".join(out) + "\n"


def build_report(sn, others, og_all, criteria=None, boot=1000, titles=None):
    """Everything as one dict; *others* is ``{"OG": entries, "MF": ..., "EM": ...}``."""
    report = {"sn_records": len(sn), "corpus_records": len(og_all),
              "others_present": sorted(k for k in others if k != "OG")}
    for name, entries in others.items():
        pairs = paired(entries, sn, criteria)          # first coder = the other coder
        if name != "OG":
            report[f"vs_{name}"] = compare([(u, a, b) for u, a, b in pairs])
            continue
        strat = stratified(pairs, og_all, criteria)
        entry = {"pooled": compare(pairs), "strata": {k: v for k, v in strat.items()
                                                       if k not in ("weighted_pairs", "weights")}}
        if strat["weighted_pairs"]:
            entry["weighted"] = compare(strat["weighted_pairs"], strat["weights"])
            if boot:
                entry["bootstrap"] = bootstrap_weighted_kappa(strat, boot)
        entry["erroneous_exclusions"] = erroneous_exclusions(pairs, og_all, criteria)
        report["vs_OG"] = entry
        report["c4_pattern"] = criterion_pattern(entries, sn, "C4", titles)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=None)
    ap.add_argument("--project", default=None)
    ap.add_argument("--boot", type=int, default=1000)
    args = ap.parse_args(argv)
    data = os.path.abspath(args.data or L.DEFAULT_DATA)
    project = args.project or L.DEFAULT_PROJECT
    criteria = L.load_criteria(project)
    sn_path = os.path.join(data, "SN.json")
    if not os.path.isfile(sn_path):
        raise SystemExit(f"{sn_path} missing: run sn_screen_route.py --merge first")
    sn = L.read_json(sn_path)
    others = {}
    for name in ("OG", "MF", "EM"):
        path = os.path.join(project, "Screening", name + ".json")
        if os.path.isfile(path):
            others[name] = L.read_json(path)
    if "OG" not in others:
        raise SystemExit("Screening/OG.json not found in the project")
    records = {r["uid"]: r for r in L.read_records(project)}
    report = build_report(sn, others, others["OG"], criteria, args.boot,
                          {u: r["title"] for u, r in records.items()})
    rows = possible_missed(sn, others["OG"], records, criteria)
    write_missed_csv(os.path.join(data, "sn_possible_missed_includes.csv"), rows)
    report["possible_missed_rows"] = len(rows)
    L.write_json(os.path.join(data, "sn_irr.json"), report, indent=1)
    md = render_md(report)
    with open(os.path.join(data, "sn_irr.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(md)
    print(md)
    print(f"wrote sn_irr.json, sn_irr.md, sn_possible_missed_includes.csv ({len(rows)} rows) in {data}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
