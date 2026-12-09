"""PROPOSE a ``veracity_basis`` for every DV row - a list for the correction lane, nothing more.

The coder answers one question per outcome row: is the score based on true and false
items together (``combined``), on one veracity only (``true_only`` / ``false_only``) or
not on veracity at all (``not_veracity``)?  Today that is only implicit in the score
types (``separate_*``, ``discernment_difference``, ``composite``), in
``discernment_defined_as`` and in the DV name.  This script reads those and writes its
reading to a CSV; it never writes a coding (the pipeline reads ``veracity_basis`` only
where a person has set it).

Rules, in this order (``rule`` names the one that fired):

``score_types``     a difference / SDT type -> combined; separate_true/_nonmanipulative ->
                    true_only; separate_false/_manipulative -> false_only  (high)
``defined_as``      ``discernment_defined_as`` is filled -> combined  (medium)
``name_both``       the name speaks of true AND false items, of discernment, d' or AUC,
                    or of "overall" accuracy -> combined  (medium)
``name_one_side``   the name decodes to one veracity (``contract.dv_veracity``) -> that
                    side  (medium for ``composite`` rows, else low)
``scale``           none of the above -> not_veracity  (low: read the paper)

Output (``--out``, default ``<root>/Results``): ``veracity_basis_proposal.csv`` with
``key, record, row, experiment, dv_name, score_types, eligible_primary, current,
proposed, rule, confidence, polarity_hint`` (``polarity_hint`` is filled when the
proposed side and the coded ``dv_polarity`` disagree for a credibility or sharing
outcome) and ``veracity_basis_proposal_summary.csv``.

Usage::

    python Scripts/propose_veracity_basis.py [--root DIR] [--out DIR] [--eligible-only]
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

COLS = ["key", "record", "row", "experiment", "dv_name", "score_types", "eligible_primary",
        "current", "proposed", "rule", "confidence", "polarity_hint"]
OUT_NAME = "veracity_basis_proposal.csv"

COMBINED_SCORE_TYPES = {"discernment_difference", "proportion_difference", "signal_detection_auc",
                        "signal_detection_d_prime", "signal_detection_other",
                        "signal_detection_c"}
TRUE_TYPES = {"separate_true", "separate_nonmanipulative"}
FALSE_TYPES = {"separate_false", "separate_manipulative"}
BOTH_RE = re.compile(
    r"discern|\bd[′']|\bd-?prime\b|\bauc\b|sensitivity|\boverall\b|\bboth\b|combined|"
    r"real\s*(?:\+|and|&|vs\.?|versus|/|-)\s*(?:fake|false)|true\s*(?:\+|and|&|vs\.?|versus|/|-)\s*false|"
    r"(?:fake|false)\s*(?:\+|and|&|vs\.?|versus|/|-)\s*(?:real|true)|"
    r"(?:true|real|accurate).{0,40}(?:false|fake|inaccurate).{0,40}(?:headline|news|item|claim|statement)",
    re.I)
# the words a name uses for the false side that are not "false" itself
FALSE_ONLY_RE = re.compile(r"misinformation|disinformation|fake|false|misleading|myth|conspirac|"
                           r"manipulat|hoax|rumou?r|propaganda", re.I)


def tokens(value):
    if isinstance(value, (list, tuple, set)):
        return {str(v).strip().lower() for v in value if v}
    return {str(value).strip().lower()} if value else set()


def propose(dv):
    """``(proposed, rule, confidence)`` for one DV row."""
    st = tokens(dv.get("score_types"))
    name = str(dv.get("dv_name") or "")
    sides = ({"true"} if st & TRUE_TYPES else set()) | ({"false"} if st & FALSE_TYPES else set())
    if st & COMBINED_SCORE_TYPES and not sides:
        return "combined", "score_types", "high"
    if sides == {"true"}:
        return "true_only", "score_types", "high"
    if sides == {"false"}:
        return "false_only", "score_types", "high"
    if sides == {"true", "false"}:
        return "combined", "score_types", "low"
    if str(dv.get("discernment_defined_as") or "").strip():
        return "combined", "defined_as", "medium"
    if BOTH_RE.search(name):
        return "combined", "name_both", "medium"
    side = CT.dv_veracity(name, st, "", dv.get("dv_domain"))
    if side:
        return side + "_only", "name_one_side", "medium" if "composite" in st else "low"
    return "not_veracity", "scale", "low"


def polarity_hint(dv, proposed):
    """A note when the proposed side and the coded polarity cannot both be right."""
    domains = tokens(dv.get("dv_domain"))
    if proposed not in ("true_only", "false_only") or not domains & {
            "credibility", "sharing_intention", "belief_accuracy"}:
        return ""
    want = 1 if proposed == "true_only" else 0
    have = dv.get("dv_polarity")
    if have in (0, 1) and have != want:
        return f"{proposed} but dv_polarity {have}"
    return ""


def rows(root, eligible_only=False):
    for path in sorted(glob.glob(os.path.join(root, "Extraction", "*.json"))):
        key = os.path.basename(path)[:-5]
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        for ri, rec in enumerate(data if isinstance(data, list) else [data]):
            if not isinstance(rec, dict):
                continue
            for j, dv in enumerate(rec.get("DV_Metrics") or []):
                if not isinstance(dv, dict) or (eligible_only and dv.get("eligible_primary") != 1):
                    continue
                proposed, rule, confidence = propose(dv)
                yield {"key": key, "record": ri, "row": j, "experiment": rec.get("Study_ID") or "",
                       "dv_name": dv.get("dv_name") or "",
                       "score_types": ";".join(sorted(tokens(dv.get("score_types")))),
                       "eligible_primary": dv.get("eligible_primary"),
                       "current": CT.veracity_basis(dv), "proposed": proposed, "rule": rule,
                       "confidence": confidence, "polarity_hint": polarity_hint(dv, proposed)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT, help="project folder (read only)")
    ap.add_argument("--out", default=None, help="folder for the products (default <root>/Results)")
    ap.add_argument("--eligible-only", action="store_true", help="only eligible_primary == 1 rows")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out or os.path.join(root, "Results"))
    os.makedirs(out, exist_ok=True)
    listed = list(rows(root, args.eligible_only))
    with open(os.path.join(out, OUT_NAME), "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLS)
        writer.writeheader()
        writer.writerows(listed)
    counts = Counter((r["proposed"], r["rule"], r["confidence"]) for r in listed)
    with open(os.path.join(out, "veracity_basis_proposal_summary.csv"), "w", encoding="utf-8-sig",
              newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["proposed", "rule", "confidence", "rows"])
        for (proposed, rule, confidence), n in sorted(counts.items()):
            writer.writerow([proposed, rule, confidence, n])
    print(f"{len(listed)} rows ({sum(r['current'] != '' for r in listed)} already carry a value)")
    for (proposed, rule, confidence), n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {proposed:13s} {rule:14s} {confidence:7s} {n:6d}")
    print(f"  polarity hints: {sum(bool(r['polarity_hint']) for r in listed)}")
    print("wrote", os.path.join(out, OUT_NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())
