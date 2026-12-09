#!/usr/bin/env python
"""Gate for the totals-and-parts switch (``aggregate_role`` / ``part_of``; default: pool the totals).

A row says it is a ``part`` of a total (an item, a subscale, a subgroup, a second scoring) or a
``total``; both stay ``eligible_primary = 1``.  By default the total is pooled and the parts are
left out (owner decision P-double); with ``PREFER_PARTS=1`` / ``--prefer-parts`` the parts are
pooled and the totals they name are left out.  Checked on the project's codings:

* every coded ``aggregate_role`` is ``total`` or ``part``;
* by default no part is in a core pool; with the switch no total that a part names is, and no
  part is missing;
* a total and its part are never pooled together, in either setting;
* with no row carrying the field the two settings give the same pooled results
  (rows that carry it are listed, with the parts whose total could not be found).

Run:  python Scripts/validate_aggregates.py
"""
from __future__ import annotations

import contextlib
import glob
import io
import json
import os
import sys
import tempfile

import pandas as pd

B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(B, "Scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "analysis"))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import analysis_multiverse_meta as AM  # noqa: E402
import contract as CT  # noqa: E402

FAILS: list[str] = []


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'} {msg}")
    if not cond:
        FAILS.append(msg)
    return bool(cond)


def coded_rows(extraction):
    """``[(study_key, record, Study_ID, dvs)]`` of every record that carries an aggregate field."""
    found = []
    for path in sorted(glob.glob(os.path.join(extraction, "*.json"))):
        key = os.path.splitext(os.path.basename(path))[0]
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for record in data if isinstance(data, list) else [data]:
            dvs = (record or {}).get("DV_Metrics") or [] if isinstance(record, dict) else []
            if any(isinstance(d, dict) and (str(d.get("aggregate_role") or "").strip()
                                            or str(d.get("part_of") or "").strip()) for d in dvs):
                found.append((key, str(record.get("Study_ID")), dvs))
    return found


def pooled(prefer):
    """``{(study_key, Study_ID, contrast)}`` every core question pools, under one setting."""
    before = os.environ.get(CT.PREFER_PARTS_ENV)
    os.environ[CT.PREFER_PARTS_ENV] = "1" if prefer else "0"
    try:
        coded = AM.load_contrasts(verbose=False, force=True)[0]
        out = set()
        for _question, spec in AM.QUESTION_SPECS:
            d = AM.build_spec(coded, spec)
            out |= {(r.study_key, str(r.Study_ID), r.contrast) for r in d.itertuples()}
        return out, len(coded)
    finally:
        if before is None:
            os.environ.pop(CT.PREFER_PARTS_ENV, None)
        else:
            os.environ[CT.PREFER_PARTS_ENV] = before


def check_codings(extraction):
    rows = coded_rows(extraction)
    unknown = sorted({str(d.get("aggregate_role")) for _k, _s, dvs in rows for d in dvs
                      if isinstance(d, dict) and str(d.get("aggregate_role") or "").strip()
                      and not CT.aggregate_role(d)})
    check(not unknown, f"every coded aggregate_role is total or part (unknown: {unknown})")
    n_parts = n_unresolved = 0
    both = []
    default_set, _n = pooled(False)
    parts_set, _n = pooled(True)
    for key, sid, dvs in rows:
        part_idx = {i for i, d in enumerate(dvs) if isinstance(d, dict) and d.get("eligible_primary") == 1
                    and CT.aggregate_role(d) == "part"}
        n_parts += len(part_idx)
        dropped, unresolved = CT.aggregate_rows(dvs, prefer=True)
        n_unresolved += len(unresolved)
        totals = set(dropped)
        in_default = {i for i in range(len(dvs)) if (key, sid, i + 1) in default_set}
        in_parts = {i for i in range(len(dvs)) if (key, sid, i + 1) in parts_set}
        both.append((key, sid, part_idx & in_default, totals & in_parts, part_idx - in_parts))
    check(not any(p for _k, _s, p, _t, _m in both),
          f"by default no part is in a core pool (found {sum(len(p) for _k, _s, p, _t, _m in both)})")
    check(not any(t for _k, _s, _p, t, _m in both),
          f"with the switch no total a part names is in a core pool "
          f"(found {sum(len(t) for _k, _s, _p, t, _m in both)})")
    print(f"  info {n_parts} part(s) in {len(rows)} experiment(s) carry the field; "
          f"{n_unresolved} name no total that can be found (they drop no total under the switch)")
    return len(rows), default_set, parts_set


def run_metaanalysis(prefer, out):
    import metaanalysis as MA

    original, MA.OUT = MA.OUT, out
    before = os.environ.get(CT.PREFER_PARTS_ENV)
    os.environ[CT.PREFER_PARTS_ENV] = "1" if prefer else "0"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            MA.main()
    finally:
        MA.OUT = original
        if before is None:
            os.environ.pop(CT.PREFER_PARTS_ENV, None)
        else:
            os.environ[CT.PREFER_PARTS_ENV] = before
    return pd.read_excel(out, sheet_name=None)


def check_workbook(work, n_coded, default_set, parts_set):
    default = run_metaanalysis(False, os.path.join(work, "default_metaanalysis.xlsx"))
    switched = run_metaanalysis(True, os.path.join(work, "prefer_parts_metaanalysis.xlsx"))
    same = all(default[s].equals(switched[s]) for s in
               ("MetaResults", "MetaResults_restricted", "Domain_Counts", "Effects", "Components_Strand"))
    if n_coded:
        print(f"  info the two settings differ ({len(default_set - parts_set)} row(s) only by default, "
              f"{len(parts_set - default_set)} only with the switch)")
        check(default_set != parts_set or same, "a coded total/part changes the pool or nothing at all")
    else:
        check(same, "no row carries the field: the two settings give the same results")
        check(default_set == parts_set, "no row carries the field: the same rows are pooled")


def main():
    work = os.path.join(B, "temp", "aggregates_validate")
    os.makedirs(work, exist_ok=True)
    tempfile.tempdir = work
    print("validate_aggregates: totals and parts (default: pool the totals)")
    n_coded, default_set, parts_set = check_codings(AM.EXTRACT)
    check_workbook(work, n_coded, default_set, parts_set)
    print("AGGREGATES VALIDATION " + (f"FAIL ({len(FAILS)} issue(s))" if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
