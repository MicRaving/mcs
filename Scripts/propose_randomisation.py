"""PROPOSE a ``randomisation`` for every experiment record - a list for the correction lane.

The coder answers one question per experiment: how were participants assigned to the arms
(``individual`` / ``cluster`` / ``quasi_experimental`` / ``self_selected`` / ``not_reported``)?
No existing field says it (``within_between`` is about exposure to the conditions;
``Assignment_Level`` belongs to the platform-exposure module).  This script reads what is
there - the module field ``Assignment_Level``, the paper text in ``Text/<Key>.txt`` and the
record's own description - and writes its reading to a CSV.  It NEVER writes a coding: the
pipeline reads ``randomisation`` only where a person has set it.

Rules, in this order (``rule`` names the one that fired):

``assignment_level``  the platform-exposure module field: 1 user-level randomisation ->
                      individual, 2 cluster/geography -> cluster (high); 3 platform-wide policy,
                      4 natural experiment -> quasi_experimental (medium)
``text_explicit``     the paper says it in so many words: "quasi-experiment", "non-randomised",
                      "not randomly assigned", "intact classes", "natural experiment" ->
                      quasi_experimental; "self-selected", "opted in" -> self_selected;
                      "cluster-randomised", "schools were randomly assigned" -> cluster
                      (medium)
``text_random``       "randomly assigned", "random assignment", "randomised" ->
                      individual (medium; low when the text also names a non-random design)
``description``       the same words in the record's own ``Study_Description`` / notes (low)
``no_statement``      a paper text exists and none of these words occur -> not_reported
                      (low: read the paper)
``no_text``           nothing to read -> no proposal

A paper-level text answers for every experiment of the paper, so a multi-experiment paper whose
text names more than one design is marked ``conflict`` and left for the coder.

Output (``--out``, default ``<root>/Results``): ``randomisation_proposal.csv`` with ``key,
record, experiment, current, proposed, rule, confidence, matched, evidence, agrees`` and
``randomisation_proposal_summary.csv``.

Usage::

    python Scripts/propose_randomisation.py [--root DIR] [--out DIR] [--key KEY ...]
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import Counter

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import contract as CT  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

COLS = ["key", "record", "experiment", "current", "proposed", "rule", "confidence", "matched",
        "evidence", "agrees"]
OUT_NAME = "randomisation_proposal.csv"

ASSIGNMENT_LEVEL = {1: ("individual", "high"), 2: ("cluster", "high"),
                    3: ("quasi_experimental", "medium"), 4: ("quasi_experimental", "medium")}

# (class, pattern); order = priority when several classes match
EXPLICIT = [
    ("quasi_experimental", re.compile(
        r"quasi[\s-]?experiment|non[\s-]?randomi[sz]|not\s+(?:been\s+)?randomi[sz]ed|"
        r"not\s+randomly\s+(?:assigned|allocated)|without\s+random(?:i[sz]ation|\s+assignment)|"
        r"intact\s+(?:classes|groups|classrooms)|natural\s+experiment|"
        r"(?:matched|non[\s-]?equivalent)\s+(?:control|comparison)\s+group", re.I)),
    ("self_selected", re.compile(
        r"self[\s-]?select|opted[\s-]?(?:in|into)|chose\s+(?:whether|to)\s+(?:to\s+)?"
        r"(?:participate|receive|take|join)|volunteered\s+(?:to|for)\s+(?:the\s+)?(?:intervention|training|treatment)",
        re.I)),
    ("cluster", re.compile(
        r"cluster[\s-]?randomi[sz]|(?:schools?|classes|classrooms?|villages?|sites?|clusters?)\s+"
        r"(?:were|was)\s+(?:randomly\s+)?(?:randomi[sz]ed|assigned|allocated)|"
        r"randomi[sz]ed\s+(?:at|by)\s+the\s+(?:school|class|classroom|village|site|cluster)", re.I)),
]
RANDOM = re.compile(
    r"randomly\s+(?:assigned|allocated|divided|distributed|placed)|random\s+(?:assignment|allocation)|"
    r"were\s+randomi[sz]ed|randomi[sz]ed\s+(?:to|into|controlled|trial|experiment|study|design)|randomi[sz]ation", re.I)


def snippet(text, m, width=110):
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return re.sub(r"\s+", " ", text[a:b]).strip()


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def classes_in(text):
    """``({class: first match}, random_match)`` for one text."""
    found = {}
    for cls, rx in EXPLICIT:
        m = rx.search(text)
        if m:
            found[cls] = m
    return found, RANDOM.search(text)


def propose_record(rec, paper_text, n_records):
    """``(proposed, rule, confidence, matched, evidence)`` for one experiment record."""
    level = rec.get("Assignment_Level")
    try:
        level = int(level)
    except (TypeError, ValueError):
        level = None
    if level in ASSIGNMENT_LEVEL:
        value, conf = ASSIGNMENT_LEVEL[level]
        return value, "assignment_level", conf, value, f"Assignment_Level = {level}"
    if paper_text:
        found, rnd = classes_in(paper_text)
        matched = sorted(found) + (["individual"] if rnd else [])
        if found:
            cls = next(c for c, _ in EXPLICIT if c in found)
            conf = "medium" if len(found) == 1 and n_records == 1 else "low"
            return cls, "text_explicit", conf, "+".join(matched), snippet(paper_text, found[cls])
        if rnd:
            return "individual", "text_random", "medium" if n_records == 1 else "low", \
                "individual", snippet(paper_text, rnd)
    own = " ".join(str(rec.get(k) or "") for k in ("Study_Description", "Rationale_Notes"))
    if own.strip():
        found, rnd = classes_in(own)
        if found:
            cls = next(c for c, _ in EXPLICIT if c in found)
            return cls, "description", "low", "+".join(sorted(found)), snippet(own, found[cls])
        if rnd:
            return "individual", "description", "low", "individual", snippet(own, rnd)
    if paper_text:
        return "not_reported", "no_statement", "low", "", "no assignment statement in the paper text"
    return "", "no_text", "", "", ""


def run(root, out=None, keys=None):
    rows = []
    for path in sorted(glob.glob(os.path.join(root, "Extraction", "*.json"))):
        key = os.path.splitext(os.path.basename(path))[0]
        if keys and key not in keys:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                recs = json.load(fh)
        except Exception:
            continue
        recs = [r for r in (recs if isinstance(recs, list) else [recs]) if isinstance(r, dict)]
        text = read(os.path.join(root, "Text", key + ".txt"))
        for i, rec in enumerate(recs):
            value, rule, conf, matched, evidence = propose_record(rec, text, len(recs))
            current = CT.randomisation(rec)
            rows.append({"key": key, "record": i, "experiment": rec.get("Study_ID", ""),
                         "current": current, "proposed": value, "rule": rule, "confidence": conf,
                         "matched": matched, "evidence": evidence[:400],
                         "agrees": ("" if not (current and value) else int(current == value))})
    if out:
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, OUT_NAME), "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=COLS)
            writer.writeheader()
            writer.writerows(rows)
        summary = Counter((r["rule"], r["proposed"], r["confidence"]) for r in rows)
        with open(os.path.join(out, "randomisation_proposal_summary.csv"), "w",
                  encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["rule", "proposed", "confidence", "records"])
            for (rule, value, conf), n in sorted(summary.items()):
                writer.writerow([rule, value, conf, n])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT, help="project folder (default: this project)")
    ap.add_argument("--out", default=None, help="folder for the CSV (default: <root>/Results)")
    ap.add_argument("--key", action="append", help="only this study key (repeatable)")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out) if args.out else os.path.join(root, "Results")
    rows = run(root, out, set(args.key) if args.key else None)
    by = Counter((r["rule"], r["proposed"]) for r in rows)
    print(f"{len(rows)} experiment record(s); proposals written to {os.path.join(out, OUT_NAME)} "
          "(nothing is coded)")
    for (rule, value), n in by.most_common():
        print(f"   {n:5d}  {rule:17s} {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
