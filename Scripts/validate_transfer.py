#!/usr/bin/env python
"""Gate for the transfer-outcomes switch (``outcome_scope``; default OFF).

Peripheral outcomes are pooled on their own, never with the core outcomes.
Checked on the project's codings:

* every coded ``outcome_scope`` is one of core / transfer / unrelated;
* no row coded transfer or unrelated is in a core pool;
* every row of the transfer pool is coded transfer and has a desirable direction;
* ``metaanalysis.py`` reports the same core results with the switch off and on,
  and writes the transfer sheets only when it is on.

Rows coded transfer/unrelated that still say ``eligible_primary = 1`` are listed
(they are kept out of the core pools).  Run:  python Scripts/validate_transfer.py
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
import suite_common as SC  # noqa: E402

FAILS: list[str] = []


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'} {msg}")
    if not cond:
        FAILS.append(msg)
    return bool(cond)


def coded_scopes(extraction):
    """``{(study_key, Study_ID, contrast): dv}`` of every row with an ``outcome_scope``."""
    found = {}
    for path in glob.glob(os.path.join(extraction, "*.json")):
        key = os.path.splitext(os.path.basename(path))[0]
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for record in data if isinstance(data, list) else [data]:
            if not isinstance(record, dict):
                continue
            for _iv, _eff, i, dv in SC.effective_dvs_unique(record, key):
                if str(dv.get("outcome_scope") or "").strip():
                    found[(key, str(record.get("Study_ID")), i + 1)] = dv
    return found


def pooled_rows(coded):
    """``(study_key, Study_ID, contrast)`` of every row a core question pools."""
    out = set()
    for _question, spec in AM.QUESTION_SPECS:
        d = AM.build_spec(coded, spec)
        out |= {(r.study_key, str(r.Study_ID), r.contrast) for r in d.itertuples()}
    return out


def check_names(extraction):
    """A reading list, not a rule: pooled rows whose name mentions confidence.

    Pooling goes by the domain and ``outcome_scope`` only; a coder decides what
    these rows measure.
    """
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    if not len(coded):
        return []
    named = coded[(coded["outcome_scope"] == "") & coded["dv_name"].map(
        lambda n: bool(SC.is_metacognition("", n)))]
    names = sorted({(r.study_key, str(r.dv_name)) for r in named.itertuples()})
    print(f"  info {len(names)} eligible outcome(s) without an outcome_scope mention confidence, "
          f"certainty or metacognition (core or transfer? code outcome_scope)")
    return names


def check_pools(extraction):
    """The coding-level checks; returns the number of rows coded ``transfer``."""
    scopes = coded_scopes(extraction)
    unknown = sorted({str(dv.get("outcome_scope")) for dv in scopes.values()
                      if not CT.outcome_scope(dv)})
    check(not unknown, f"every coded outcome_scope is a known value (unknown: {unknown})")
    outside = {k for k, dv in scopes.items() if CT.outcome_scope(dv) in ("transfer", "unrelated")}
    core = pooled_rows(AM.load_contrasts(verbose=False, force=True)[0])
    check(not core & outside,
          f"core pools hold no row coded transfer/unrelated (found {len(core & outside)})")
    rows = AM.transfer_results(force=True)[1]
    wanted = {k for k, dv in scopes.items() if CT.outcome_scope(dv) == "transfer"}
    got = ({(r.study_key, str(r.Study_ID), r.contrast) for r in rows.itertuples()}
           if len(rows) else set())
    check(got <= wanted, f"the transfer pool holds only rows coded transfer "
                         f"({len(got)} pooled of {len(wanted)} coded)")
    if len(rows):
        check(rows["dv_polarity"].isin([0, 1]).all(), "every transfer row has a desirable direction")
    both = sorted(k for k, dv in scopes.items()
                  if k in outside and dv.get("eligible_primary") == 1)
    print(f"  info {len(both)} row(s) coded transfer/unrelated still say eligible_primary = 1 "
          f"(kept out of the core pools)" + (f": {both[:5]}" if both else ""))
    check_names(extraction)
    return len(wanted)


def run_metaanalysis(include, out):
    import metaanalysis as MA

    original, MA.OUT = MA.OUT, out
    before = os.environ.get(CT.TRANSFER_ENV)
    os.environ[CT.TRANSFER_ENV] = "1" if include else "0"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            MA.main()
    finally:
        MA.OUT = original
        if before is None:
            os.environ.pop(CT.TRANSFER_ENV, None)
        else:
            os.environ[CT.TRANSFER_ENV] = before
    return pd.read_excel(out, sheet_name=None)


def check_workbook(work):
    off = run_metaanalysis(False, os.path.join(work, "default_metaanalysis.xlsx"))
    on = run_metaanalysis(True, os.path.join(work, "optin_metaanalysis.xlsx"))
    for sheet in ("MetaResults", "MetaResults_restricted", "Domain_Counts", "Effects",
                  "Components_Strand"):
        check(off[sheet].equals(on[sheet]), f"sheet {sheet} is the same with the switch off and on")
    check("Transfer" not in off and "Transfer_Rows" not in off,
          "no transfer sheet with the switch off")
    check("Transfer" in on, "the transfer sheet is written with the switch on")


def main():
    work = os.path.join(B, "temp", "transfer_validate")
    os.makedirs(work, exist_ok=True)
    tempfile.tempdir = work
    print("validate_transfer: transfer outcomes (own pool; default OFF)")
    check_pools(AM.EXTRACT)
    check_workbook(work)
    print("TRANSFER VALIDATION " + (f"FAIL ({len(FAILS)} issue(s))" if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
