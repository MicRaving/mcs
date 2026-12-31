"""analysis_multiverse_meta.py -- META-LAYER (reported-effects) multiverse analysis suite.

Entry point for the *reported-effects* half of `Scripts/ANALYSIS_SUITE_SPEC.md`.  It reads
`Extraction/*.json`, derives one effect per eligible contrast (`eligible_primary == 1`) for the
four specs, runs them with author exclusions ON (coded effects) and OFF (re-derived from the
harmonized participant data where a contrast can be matched), adds the data-availability
moderator, runs the publication-bias battery, draws the figures and writes:

  temp/meta_specs.csv            tidy per-effect table (spec x exclusions x contrast)
  analysis_suite.xlsx            consolidated results / moderator / publication-bias sheets
  metaanalysis.xlsx              + `Suite_<spec>_<ON|OFF>` sheets (existing sheets untouched)
  figures/*.png|pdf              forest / funnel / LOO / moderator / PET-PEESE graphics
  Scripts/ANALYSIS_SUITE_NOTE.md meta section (regenerated)

The four specifications
------------------------
1. `did_all`   DiD = (post_IG - pre_IG) - (post_CG - pre_CG), standardised by the pooled
               *pretest* SD; all DVs.  Requires a pretest and an immediate posttest.
2. `did_cred`  same, credibility DVs; a study with no credibility contrast falls back to
               sharing_intention (every fallback recorded).
3. `post_all`  posttest only (immediate), all DVs.
4. `post_cred` posttest only, credibility (same sharing fallback).
5. `persistence_all`  follow-up only, all DVs (does the effect persist?).
6. `persistence_cred` follow-up only, credibility (same sharing fallback).

The immediate posttest and the follow-up are separate questions and are never pooled
together; pretest rows are used only as the DiD baseline.

Units & nesting: a contrast is one eligible coded effect; contrasts are nested in studies, so
each pooled result is reported as (a) a one-level DerSimonian-Laird random-effects estimate
(the pre-existing `metaanalysis.py` model), (b) a two-stage (within-study / between-study)
random-effects estimate, and (c) the DL estimate with a cluster-robust (by study) SE.

No invented numbers: every derived effect records its `source` and `conversion_inputs`.  Raw
files are never edited; intermediates go to `temp/`; inputs changed in the last 15 minutes are
skipped (concurrent sessions).

Run:  python Scripts/analysis_multiverse_meta.py
"""
import fnmatch
import contextlib
import glob
import json
import math
import os
import re
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMP = os.path.join(ROOT, "temp")
# Contract (AGENTS.md): analysis-suite figures live under Results/
FIG = os.path.join(ROOT, "Results", "figures")
os.makedirs(TEMP, exist_ok=True)
os.makedirs(FIG, exist_ok=True)

import tempfile  # noqa: E402
tempfile.tempdir = TEMP

sys.path.insert(0, os.path.join(ROOT, "Scripts"))
import domain_restriction as DR  # noqa: E402
import study_exclusions as SE  # noqa: E402
import suite_common as SC  # noqa: E402  (dependence-aware pooling: 3-level + RVE)
import csvio as CSVIO  # noqa: E402  (plain or gzip-compressed dataset products)
import contract as CT  # noqa: E402  (canonical timepoint terms)
import forest_style as FS  # noqa: E402  (one forest layout and one set of human labels)
from stat_core import (arm_n, first_num, fisher_z_to_g, r_to_g,  # noqa: E402
                       t_to_g)  # shared rules

sys.path.insert(0, os.path.join(ROOT, "Scripts", "analysis"))
import analysis_log as AL  # noqa: E402  (durable log of dropped / refused rows)

try:  # console-safe output for study names with non-cp1252 characters
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

EXTRACT = os.path.join(ROOT, "Extraction")
DATASETS = os.path.join(ROOT, "Datasets")
META_XLSX = os.path.join(ROOT, "Results", "metaanalysis.xlsx")
# Contract (AGENTS.md): the consolidated suite workbook lives under Results/
SUITE_XLSX = os.path.join(ROOT, "Results", "analysis_suite.xlsx")
TIDY_CSV = os.path.join(TEMP, "meta_specs.csv")
NOTE_MD = os.path.join(ROOT, "Scripts", "ANALYSIS_SUITE_NOTE.md")

SKIP_SECONDS = 0 if os.environ.get("SUITE_FORCE") else 15 * 60   # skip inputs changed recently
# Strands removed from the primary pool by the dependent-effects guards:
# confidence/metacognition (separate strand) and non-standardised effect types.
METACOG_DROPPED = []
STD_DROPPED = []
#: spec -> row_ids ``build_spec`` left out as repeats of the study's own row
DUPLICATE_ROWS = {}
#: eligible rows of the last load whose value is an unadjusted conversion of an adjusted F
ADJUSTED_F = []
#: eligible rows of the last load that are a LATER measurement of an immediate posttest
#: (same comparison and outcome, a longer coded delay): routed to the follow-up question
LATER_IMMEDIATE = []
#: eligible rows of the last load converted to the raw-score SD, rows whose coding
#: says the paper does not name the SD, and reported changes with the field empty
CONVERTED = []
STANDARDISER_UNKNOWN = []
STANDARDISER_NOT_STATED = []
# Eligible contrasts that ``load_contrasts`` refuses outright (before any question
# is assigned); ``refusals`` adds the per-question ones.
REFUSED = []
QUESTION_SPECS = (("posttest", "post_all"), ("persistence", "persistence_all"),
                  ("pre->post", "did_all"))
# Study keys with at least one fully-within (single-arm, no-control) record.
# ``load_contrasts`` fills this on every call; ``write_meta_spec_table`` uses it
# to label a fully-within DiD row as the paper's reported pre->post change even
# on the exclusions-OFF path (which for a single-arm record has no control arm to
# re-derive from and therefore keeps the same reported effect).
FW_STUDY_KEYS = set()
# Eligible contrasts refused by the W7-STRUCT omnibus guard (multi-df omnibus /
# contrast_type==11).  ``load_contrasts`` clears and refills it on every call so
# ``metaanalysis.py`` can report the pooled count.
OMNIBUS_SKIPPED = []
SPECS = ["did_all", "did_cred", "post_all", "post_cred",
         "persistence_all", "persistence_cred"]
R_PRIMARY = CT.DEFAULT_PREPOST_R
R_SENS = sorted([R_PRIMARY, *CT.PREPOST_R_SENSITIVITY])
DID_ABS_MAX = 3.0      # |standardised DiD| implausible above this (coded SD likely a SE)

# ---------------------------------------------------------------------------- helpers
def num(x):
    try:
        if x is None:
            return np.nan
        if isinstance(x, float) and math.isnan(x):
            return np.nan
        return float(x)
    except (TypeError, ValueError):
        return np.nan


def fresh(path, seconds=SKIP_SECONDS):
    """True if the file was modified within `seconds` (concurrent-session guard)."""
    try:
        return (time.time() - os.path.getmtime(path)) < seconds
    except OSError:
        return False


def norm_tp(x):
    return re.sub(r"\s+", "_", str(x).strip().lower()) if x is not None else ""


PRE_TOKENS = {"pre", "pretest", "baseline", "t1", "w1", "pre_t1", "pre_t1_t2_t3_t4", "pre_"
              "baseline_w1", "pre_treatment", "t0", "wave1"}
POST_TOKENS = {"post", "posttest", "t2", "w2", "post_decision", "endline", "first_endline_immediate",
               "post_t4", "post_w2", "t1_immediate", "immediate_post", "post_intervention_1",
               "post-intervention", "post_test", "wave2", "endline_immediate"}
#: Delay words of a timepoint field that names no known measurement ("1_week").
DELAY_RE = re.compile(r"_w\d|\bweek|month|\b\d+\s*w\b|\b\d+_?m\b|\b\d+_?d\b|\bday|"
                      r"\d+mo\b|\d+month|\d+week|\d+_week|\d+w\b|\d+m\b", re.I)


def timing(dv):
    """Classify a coded contrast's timepoint: (is_immediate_post, is_followup, spans_pre_post).

    Each of ``timepoint_1``/``timepoint_2`` goes through the canonical classifier
    (``contract.classify_timepoint``: exact vocabulary, T-labels, waves resolved by
    ``posttest_type``, terms matched as words).  ``posttest_type`` 1 or 4 also
    marks a posttest; 2 ("delayed") makes a posttest a follow-up
    (``contract.is_delayed_posttest``).  A row marked ``_later_immediate``
    (:func:`later_immediate_rows`) is a later measurement of an immediate posttest and
    answers the follow-up question.  The free-text ``comparison_label`` is a
    last resort: it counts only when neither timepoint field names a measurement
    and no ``posttest_type`` is coded, and then only the term "follow-up" itself.
    """
    pre = post = follow = delayed = named = False
    kind = CT.pretest_only_kind(dv)
    if kind == "baseline":
        return False, False, False
    for slot in ("timepoint_1", "timepoint_2"):
        raw = dv.get(slot)
        text = str(raw).strip().lower() if raw is not None else ""
        # a cross-sectional measurement is the study's posttest, not a pretest
        if text in ("", "none", "nan", "cross_sectional", "cross-sectional"):
            continue
        named = True
        bucket = SC.classify_timepoint(raw, dv=dv)
        post = post or bucket == "post" or CT.says_post(text)
        follow = follow or bucket == "followup"
        # a coded change starts at an earlier measurement
        pre = pre or bucket in ("pre", "change") or CT.says_pre(text)
        delayed = delayed or (bucket == "other" and bool(DELAY_RE.search(text)))
    if kind == "step":            # "pre_verification": before a later step, not a pretest
        pre = False
    if str(dv.get("posttest_type")) in ("1", "4"):
        post = True
    uncoded = not named and str(dv.get("posttest_type") or "").strip() in ("", "None", "nan")
    follow = (follow or (delayed and not post) or CT.is_delayed_posttest(dv)
              or (uncoded and CT.says_followup(dv.get("comparison_label"))))
    spans = pre and post          # the coded effect itself is a pre->post change / DiD
    if dv.get("_later_immediate") and post and not spans:
        return False, True, False
    return bool(post), bool(follow), bool(spans)


def _norm_text(x):
    return re.sub(r"[^a-z0-9]+", " ", str(x or "").lower()).strip()


def later_immediate_rows(record):
    """Indices of the DV rows of ``record`` that are a LATER immediate measurement.

    Owner decision 2026-12-09: only the FIRST measurement after the intervention is
    immediate; a later measurement of the same participants, even within 7 days, is
    follow-up.  The coded fields can say so only through ``delay_weeks``: rows of one
    comparison and outcome (intervention, outcome name, both arm labels, contrast type,
    second timepoint) that all read as an immediate posttest and carry a coded delay
    are ordered by it, and every row with a longer delay than the first is later.  A
    row without a coded delay is never moved (``check_coding_rules`` flags the
    ``second_immediate`` ones the fields cannot settle).
    """
    groups = {}
    for i, dv in enumerate((record or {}).get("DV_Metrics") or []):
        if not isinstance(dv, dict):
            continue
        delay = num(dv.get("delay_weeks"))
        if np.isnan(delay) or delay < 0:
            continue
        post, follow, spans = timing({k: v for k, v in dv.items() if k != "_later_immediate"})
        if not post or follow or spans:
            continue
        key = (str(dv.get("Intervention_ID") or ""), _norm_text(dv.get("dv_name")),
               _norm_text(dv.get("group1_label")), _norm_text(dv.get("group2_label")),
               str(dv.get("contrast_type")), _norm_text(dv.get("timepoint_2")))
        groups.setdefault(key, []).append((delay, i))
    later = set()
    for members in groups.values():
        first = min(delay for delay, _i in members)
        later |= {i for delay, i in members if delay > first + 1e-9}
    return later


def mark_later(dv, index, later):
    """``dv`` marked as a later immediate measurement when its index is in ``later``."""
    return {**dv, "_later_immediate": True} if index in later else dv


def pol_mult(dv):
    """+1 if higher scores are more desirable, -1 if higher is worse, else +1 (unknown)."""
    p = dv.get("dv_polarity")
    if p in (0, "0", False):
        return -1.0
    return 1.0


def hedges_g(m1, s1, n1, m2, s2, n2):
    if any(np.isnan(x) for x in (m1, s1, n1, m2, s2, n2)) or s1 <= 0 or s2 <= 0 or n1 + n2 <= 2:
        return np.nan, np.nan
    sp = math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / (n1 + n2 - 2))
    if sp <= 0:
        return np.nan, np.nan
    g = (m1 - m2) / sp * (1 - 3 / (4 * (n1 + n2) - 9))
    v = (n1 + n2) / (n1 * n2) + g * g / (2 * (n1 + n2))
    return g, v


def is_withheld(dv):
    """True when the coding explicitly withheld a derived large effect.

    Rows withheld by the large-effect sanity check (``conversion_inputs
    ['large_effect_verification']``, or a "plausible standardised range" reason) keep their
    reported cell means/SDs in ``cell_descriptives`` for audit, but must **never** be
    re-derived from them: the coded SDs behave like standard errors and the derived
    standardised effect exceeds the plausible range (|effect| > 3).  This mirrors
    ``exact_derive_completion.is_withheld`` and does **not** change the plausibility
    threshold; it only stops an already-withheld value from silently re-entering the pool
    through the ``cell_descriptives`` fallback.  See Scripts/ZHAO_CONTRAST_DERIVATION.md
    and Scripts/LARGE_EFFECTS_DERIVED_CHECK.md.
    """
    ci = dv.get("conversion_inputs")
    if isinstance(ci, dict) and ci.get("large_effect_verification"):
        return True
    reason = str(dv.get("missing_metrics_reason") or "").lower()
    return "plausible standardised range" in reason or "large-effect" in reason


def reported_effect(dv, change=False, r=None):
    """One coded/reported effect (yi, vi, how): ``stat_core.meta_effect``'s routes.

    The omnibus guard has already run when the pooled builder asks.
    """
    return SC._sc.reported_effect(dv, change, r)


def _cells(dv):
    out = []
    for c in (dv.get("cell_descriptives") or []):
        if not isinstance(c, dict):
            continue
        mean = first_num(c, "mean", "m")
        sd = num(c.get("sd"))
        grp = c.get("group")
        tp = c.get("timepoint")
        n = num(c.get("n"))
        if pd.isna(mean) or pd.isna(sd) or grp is None or tp is None:
            continue
        out.append({"group": str(grp), "tp": norm_tp(tp), "mean": mean, "sd": sd, "n": n})
    return out


def _match_group(cell_group, label):
    if not label:
        return 0.0
    a = set(re.findall(r"[a-z0-9]+", str(cell_group).lower()))
    b = set(re.findall(r"[a-z0-9]+", str(label).lower()))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def cells_post(dv):
    """Hedges g of intervention vs control at the immediate posttest from cell_descriptives.

    A cell that holds a change ("post-pre change", "change (pre-post)") is no posttest cell,
    although its label contains the word "post".
    """
    if is_withheld(dv):
        return np.nan, np.nan, ""
    cells = [c for c in _cells(dv) if SC._sc._cell_kind(c["tp"], dv) != "change"]
    if not cells:
        return np.nan, np.nan, ""
    tps = {c["tp"] for c in cells}
    post_tps = {t for t in tps if t in POST_TOKENS or "post" in t or "endline" in t}
    if not post_tps:
        return np.nan, np.nan, ""
    post = [c for c in cells if c["tp"] in post_tps]
    groups = sorted({c["group"] for c in post})
    if len(groups) < 2:
        return np.nan, np.nan, ""
    g1, g2 = _pick_arms(groups, dv)
    a = [c for c in post if c["group"] == g1]
    b = [c for c in post if c["group"] == g2]
    if not a or not b:
        return np.nan, np.nan, ""
    a, b = a[0], b[0]
    n1 = a["n"] if not pd.isna(a["n"]) else arm_n(dv, 1)
    n2 = b["n"] if not pd.isna(b["n"]) else arm_n(dv, 2)
    g, v = hedges_g(a["mean"], a["sd"], n1, b["mean"], b["sd"], n2)
    if np.isnan(g):
        return np.nan, np.nan, ""
    return pol_mult(dv) * g, v, "cells:post"


def _pick_arms(groups, dv):
    """(group1_intervention, group2_control) from a list of cell group names."""
    if len(groups) == 2:
        g1_lab, g2_lab = dv.get("group1_label"), dv.get("group2_label")
        s1 = [_match_group(x, g1_lab) for x in groups]
        s2 = [_match_group(x, g2_lab) for x in groups]
        # prefer the assignment maximising label agreement; tie -> order of appearance
        best, bi = -1, 0
        for i in range(2):
            score = s1[i] + s2[1 - i]
            if score > best:
                best, bi = score, i
        if best <= 0:
            bi = 0
        return groups[bi], groups[1 - bi]
    g1_lab, g2_lab = str(dv.get("group1_label") or ""), str(dv.get("group2_label") or "")
    s1 = [(x, _match_group(x, g1_lab)) for x in groups]
    s2 = [(x, _match_group(x, g2_lab)) for x in groups]
    s1.sort(key=lambda t: -t[1])
    s2.sort(key=lambda t: -t[1])
    if s1 and s2 and s1[0][0] != s2[0][0]:
        return s1[0][0], s2[0][0]
    return None, None


def _did_from_prepost(m1p, s1p, n1p, m1q, s1q, n1q,
                      m2p, s2p, n2p, m2q, s2q, n2q, r):
    need = [m1p, s1p, m1q, s1q, m2p, s2p, m2q, s2q]
    if any(np.isnan(x) for x in need):
        return np.nan, np.nan, None
    n1 = n1p if not np.isnan(n1p) else n1q
    n2 = n2p if not np.isnan(n2p) else n2q
    if np.isnan(n1) or np.isnan(n2) or n1 < 3 or n2 < 3 or s1p <= 0 or s2p <= 0:
        return np.nan, np.nan, None
    if not (-0.999 < r < 0.999):
        return np.nan, np.nan, None
    sp = math.sqrt(((n1 - 1) * s1p ** 2 + (n2 - 1) * s2p ** 2) / (n1 + n2 - 2))
    if sp <= 0:
        return np.nan, np.nan, None
    sd_c1 = math.sqrt(max(1e-12, s1p ** 2 + s1q ** 2 - 2 * r * s1p * s1q))
    sd_c2 = math.sqrt(max(1e-12, s2p ** 2 + s2q ** 2 - 2 * r * s2p * s2q))
    did = ((m1q - m1p) - (m2q - m2p)) / sp
    var = (sd_c1 ** 2 / n1 + sd_c2 ** 2 / n2) / sp ** 2
    return did, var, {"r": r, "n1": n1, "n2": n2, "sd_pre_pooled": sp,
                      "sd_change_ig": sd_c1, "sd_change_cg": sd_c2}


def did_effect(dv, r):
    """DiD standardised by the pooled pretest SD, and its variance, for one correlation r.

    A coded ``prepost_r`` replaces the assumed one.
    """
    r = CT.prepost_r(dv, r)[0]
    mult = pol_mult(dv)
    # (1) explicit pre/post fields
    m1p, s1p, n1p = num(dv.get("m1i_pre")), num(dv.get("sd1i_pre")), num(dv.get("n1i_pre"))
    m2p, s2p, n2p = num(dv.get("m2i_pre")), num(dv.get("sd2i_pre")), num(dv.get("n2i_pre"))
    changes = SC._sc.holds_change_means(dv)   # then m1i / sd1i are not posttest values
    plain = (lambda name: []) if changes else (lambda name: [name])
    m1q, s1q = (first_num(dv, "m1i_post", *plain("m1i")),
                first_num(dv, "sd1i_post", *plain("sd1i")))
    m2q, s2q = (first_num(dv, "m2i_post", *plain("m2i")),
                first_num(dv, "sd2i_post", *plain("sd2i")))
    n1q, n2q = first_num(dv, "n1i_post", "n1i"), first_num(dv, "n2i_post", "n2i")
    did, var, info = _did_from_prepost(m1p, s1p, n1p, m1q, s1q, n1q,
                                       m2p, s2p, n2p, m2q, s2q, n2q, r)
    if not np.isnan(did):
        return mult * did, var, "fields:did", info
    # (2) cell_descriptives with both pre and post cells for both arms
    cells = [] if is_withheld(dv) else _cells(dv)
    if cells:
        tps = {c["tp"] for c in cells}
        pre_tps = {t for t in tps if t in PRE_TOKENS or "pre" in t or "baseline" in t}
        post_tps = {t for t in tps if t in POST_TOKENS or "post" in t or "endline" in t}
        pre_tps, post_tps = pre_tps - post_tps, post_tps - pre_tps
        if pre_tps and post_tps:
            groups = sorted({c["group"] for c in cells})
            g1, g2 = _pick_arms(groups, dv)
            def cell(g, tset):
                for c in cells:
                    if c["group"] == g and c["tp"] in tset:
                        return c
                return None
            a_p, a_q = cell(g1, pre_tps), cell(g1, post_tps)
            b_p, b_q = cell(g2, pre_tps), cell(g2, post_tps)
            if all(x is not None for x in (a_p, a_q, b_p, b_q)):
                n1p = a_p["n"] if not pd.isna(a_p["n"]) else first_num(
                    dv, "n1i", "n1i_pre", "n1i_post")
                n2p = b_p["n"] if not pd.isna(b_p["n"]) else first_num(
                    dv, "n2i", "n2i_pre", "n2i_post")
                n1q = a_q["n"] if not pd.isna(a_q["n"]) else n1p
                n2q = b_q["n"] if not pd.isna(b_q["n"]) else n2p
                did, var, info = _did_from_prepost(
                    a_p["mean"], a_p["sd"], n1p, a_q["mean"], a_q["sd"], n1q,
                    b_p["mean"], b_p["sd"], n2p, b_q["mean"], b_q["sd"], n2q, r)
                if not np.isnan(did):
                    info = dict(info or {}, arm_map=f"{g1}|{g2}")
                    return mult * did, var, "cells:did", info
    return np.nan, np.nan, "", None


def harm_offsets_study(key, grp, spec, r_default=0.5):
    """Exclusions-OFF effects for every contrast of one study, loading the wide file once.

    Returns {(Study_ID, contrast): (yi, vi, source)}; missing entries mean the contrast could
    not be matched to harmonized data (the coded effect is then retained and flagged).
    """
    h = harm(key)
    if not h.ok:
        return {}
    f = CSVIO.resolve(os.path.join(h.folder, key + " - harmonized.csv"))
    if fresh(f):
        return {}                      # concurrent harmonizer writing this dataset
    try:
        header = list(pd.read_csv(f, nrows=0, encoding="utf-8-sig").columns)
    except Exception:
        return {}
    hdr = set(header)
    idcols = [c for c in ("condition", "condition_raw", "group", "cond") if c in hdr]
    plans, need = [], set(idcols)
    for _, row in grp.iterrows():
        cd = row.to_dict()
        dom = row["dv_domain"]
        # persistence contrasts live at the follow-up timepoint in the sidecar
        m = _match_side(cd, dom, "followup" if spec.startswith("persistence") else "post")
        if not m:
            plans.append((row, None, None, None, 0.0)); continue
        uv_post, score = m
        colq = uv_post + "_01" if uv_post + "_01" in hdr else (uv_post if uv_post in hdr else None)
        colp, uv_pre = None, None
        if spec.startswith("did"):
            base = re.sub(r"_(pre|post)$", "", uv_post)
            for suff in ("_pre", "_Pre", "_PRE"):
                cand = base + suff
                if cand + "_01" in hdr:
                    uv_pre, colp = cand, cand + "_01"; break
                if cand in hdr:
                    uv_pre, colp = cand, cand; break
        plans.append((row, colq, colp, uv_post, score))
        if colq:
            need.add(colq)
        if colp:
            need.add(colp)
    if not (need - set(idcols)):
        return {}
    try:
        wide = pd.read_csv(f, usecols=lambda c: c in need, encoding="utf-8-sig", low_memory=False)
    except Exception:
        return {}
    # condition masks (cached on h)
    base_dv = plans[0][0].to_dict() if plans else {}
    mask_i, mask_c, arm = _arm_masks_from(wide, hdr, idcols, base_dv)
    out = {}
    for row, colq, colp, uv_post, score in plans:
        kkey = (row["Study_ID"], row["contrast"])
        if not colq or colq not in wide.columns or mask_i is None:
            continue
        x = pd.to_numeric(wide[colq], errors="coerce")
        a, b = x[mask_i].dropna(), x[mask_c].dropna()
        if len(a) < 3 or len(b) < 3:
            continue
        side = next((s for s in h.side if s["uv"] == uv_post), {})
        mult = -1.0 if side.get("polarity", "") in ("higher_is_worse", "lower_is_better") else 1.0
        if spec.startswith("did") and colp and colp in wide.columns:
            p = pd.to_numeric(wide[colp], errors="coerce")
            q = x
            def st(mask):
                pp, qq = p[mask], q[mask]
                ok = pp.notna() & qq.notna()
                pp, qq = pp[ok], qq[ok]
                if len(pp) < 3:
                    return None
                rr = np.corrcoef(pp, qq)[0, 1] if pp.std() > 0 and qq.std() > 0 else np.nan
                return dict(n=len(pp), mp=pp.mean(), sp=pp.std(ddof=1), mq=qq.mean(),
                            sq=qq.std(ddof=1), r=rr)
            sa, sb = st(mask_i), st(mask_c)
            if sa and sb and sa["sp"] > 0 and sb["sp"] > 0:
                rs = [x["r"] for x in (sa, sb) if not np.isnan(x["r"])]
                rr = float(np.mean(rs)) if rs else r_default
                y, v, info = _did_from_prepost(sa["mp"], sa["sp"], sa["n"], sa["mq"], sa["sq"], sa["n"],
                                               sb["mp"], sb["sp"], sb["n"], sb["mq"], sb["sq"], sb["n"],
                                               rr if abs(rr) < 0.999 else r_default)
                if not np.isnan(y):
                    out[kkey] = (mult * y, v, f"harm:{uv_pre}->{uv_post}|{arm}|r={rr:.2f}")
                    continue
        g, v = hedges_g(a.mean(), a.std(ddof=1), len(a), b.mean(), b.std(ddof=1), len(b))
        if not np.isnan(g):
            out[kkey] = (mult * g, v, f"harm:{colq}|{arm}|{score:.2f}")
    return out


def _arm_masks_from(wide, hdr, idcols, dv):
    if not idcols:
        return None, None, ""
    cond = wide[idcols[0]].astype(str)
    vals = [v for v in cond.unique() if str(v) and str(v).lower() not in ("nan", "none", "", "<na>")]
    if len(vals) != 2:
        return None, None, ""
    cg = None
    for v in vals:
        if re.search(r"control|placebo|no_?intervention|no_?treatment|business_?as_?usual|"
                     r"assessment_?only|inactive", str(v), re.I):
            cg = v; break
    if cg is None and dv.get("group2_label"):
        cg = max(vals, key=lambda v: _match_group(v, dv.get("group2_label")))
    if cg is None:
        return None, None, ""
    ig = [v for v in vals if v != cg][0]
    return (cond == ig).to_numpy(), (cond == cg).to_numpy(), f"{ig}|{cg}"


# ------------------------------------------------------------------ adjusted F
_ADJUSTED_WORDS = re.compile(r"\bm?ancova\b|covariate|controlling for|covarying|adjusted (?:f\b|mean)",
                             re.I)


def is_unadjusted_conversion_of_adjusted_f(dv, y):
    """True when ``y`` is ``sqrt(F (1/n1 + 1/n2))`` of an F the coding calls adjusted.

    That formula holds for an F without covariates; with them it overstates the
    effect by ``1 / sqrt(1 - r^2)``.  The coding has no field for "adjusted", only
    its notes, and no r - so such rows are reported, not changed.
    """
    f = num(dv.get("F_val"))
    n1, n2 = arm_n(dv, 1), arm_n(dv, 2)
    if not (n1 > 0 and n2 > 0):
        n1 = n2 = num(dv.get("n_total")) / 2
    if not (f > 0 and n1 > 1 and n2 > 1 and np.isfinite(y)):
        return False
    text = " ".join(str(dv.get(k) or "") for k in
                    ("conversion_method", "conversion_inputs", "comparison_label", "source_quote"))
    d = math.sqrt(f * (1 / n1 + 1 / n2))
    g = d * (1 - 3 / (4 * (n1 + n2 - 2) - 1))
    return bool(_ADJUSTED_WORDS.search(text)
                and min(abs(abs(y) - d), abs(abs(y) - g)) <= max(0.005, 0.01 * d))


# ------------------------------------------------------------------ why a row is refused
def _given(v):
    return v is not None and not (isinstance(v, str) and not v.strip())


_NUMERIC_FIELDS = ("yi", "vi", "g_val", "d_val", "t_val", "r_val", "fisher_z",
                   "fisher_z_se", "n_total", "df",
                   "n1i", "n2i", "m1i", "m2i", "sd1i", "sd2i",
                   "n1i_pre", "n2i_pre", "m1i_pre", "m2i_pre", "sd1i_pre", "sd2i_pre",
                   "n1i_post", "n2i_post", "m1i_post", "m2i_post", "sd1i_post", "sd2i_post")
_UNCONVERTED = ("F_val", "chi2_val", "eta2_p", "beta_val", "odds_ratio", "z_val")


def why_no_effect(dv):
    """Why ``reported_effect`` finds nothing poolable in this row, as free text."""
    has = lambda k: not np.isnan(num(dv.get(k)))
    notes = []
    unreadable = [k for k in _NUMERIC_FIELDS if _given(dv.get(k)) and not has(k)]
    if unreadable:
        notes.append("unreadable value in " + ", ".join(unreadable))
    if has("yi"):
        notes.append("yi without a positive vi" if not num(dv.get("vi")) > 0 else
                     f"yi/vi not standardised (type '{dv.get('effect_size_type_reported')}')")
    sizes = not (np.isnan(arm_n(dv, 1)) or np.isnan(arm_n(dv, 2)))
    total = num(dv.get("n_total"))
    if np.isnan(total):
        total = num(dv.get("df")) + 2
    # named only when a statistic of the row needs the arm sizes
    needs = (has("d_val") or has("g_val") or has("t_val")
             or all(not np.isnan(first_num(dv, f"{a}{i}i_post", f"{a}{i}i"))
                    for a in ("m", "sd") for i in (1, 2))
             or (has("yi") and num(dv.get("vi")) > 0
                 and SC._sc.is_halved_larger_n(dv, num(dv.get("yi")), num(dv.get("vi")))))
    if needs and not sizes and total > 0 and np.isnan(SC._sc.split_arm_size(dv, total)):
        notes.append("arm sizes unknown: only the N of a multi-arm sample")
    if has("d_val") and not sizes:
        notes.append("d_val without arm sizes n1i/n2i"
                     + (" (only n_total)" if has("n_total") else ""))
    if has("g_val") and not sizes:
        notes.append("g_val without arm sizes or n_total")
    if has("t_val"):
        notes.append("t_val without arm sizes or df")
    if has("r_val"):
        notes.append("r_val without sample size, or |r| >= 1")
    if has("fisher_z"):
        notes.append("fisher_z without sample size or fisher_z_se")
    desc = {"m1i": first_num(dv, "m1i_post", "m1i"), "m2i": first_num(dv, "m2i_post", "m2i"),
            "sd1i": first_num(dv, "sd1i_post", "sd1i"),
            "sd2i": first_num(dv, "sd2i_post", "sd2i")}
    if any(not np.isnan(x) for x in desc.values()):
        desc.update(n1i=arm_n(dv, 1), n2i=arm_n(dv, 2))
        gone = [k for k, x in desc.items() if np.isnan(x)]
        notes.append("incomplete descriptives (missing " + ", ".join(gone) + ")" if gone
                     else "descriptives unusable (SD <= 0 or n1+n2 <= 2)")
    other = [k for k in _UNCONVERTED if _given(dv.get(k))]
    if other:
        notes.append("no conversion route for " + ", ".join(other))
    return "; ".join(notes) or "no effect statistic or descriptives coded"


_CATEGORIES = (
    ("unreadable value", "a coded value is not a number"),
    ("arm sizes unknown", "arm sizes unknown in a multi-arm study (not halved)"),
    ("yi/vi not standardised", "non-standardised effect type"),
    ("pre/post descriptives", "pre/post descriptives incomplete or unusable"),
    ("without arm sizes", "statistic without arm sizes or df"),
    ("incomplete descriptives", "incomplete descriptives"),
    ("no conversion route", "only F, chi2, beta or odds ratio (no conversion route)"),
    ("no effect statistic", "no effect statistic or descriptives coded"),
)


def _category(detail):
    """The countable reason behind a ``why_no_effect`` text."""
    return next((name for mark, name in _CATEGORIES if mark in detail), "no poolable effect")


def _has_pre_data(dv, spans):
    """Whether the row is meant for the pre->post question at all."""
    if spans or any(_given(dv.get(k)) for k in ("m1i_pre", "m2i_pre")):
        return True
    return any("pre" in c["tp"] or "baseline" in c["tp"] for c in _cells(dv))


def _row_ref(key, sid, contrast, dv):
    return {"study_key": key, "Study_ID": sid, "contrast": contrast,
            "dv_name": dv.get("dv_name"), "dv_domain": dv.get("dv_domain")}


def _refuse(reason, ref, question="all", detail=""):
    REFUSED.append({"question": question, "reason": reason, "detail": detail, **ref})


def _eligible_rows(o, key):
    for _iv, _eff, i, dv in SC.effective_dvs_unique(o, key):
        if isinstance(dv, dict) and dv.get("eligible_primary") == 1:
            yield i, dv


def refusals(coded):
    """Every eligible contrast that is missing from a question's pool, and why.

    The load-stage refusals plus, per question, each candidate row ``build_spec``
    does not keep.  Rows the family rule routes to the components strand are not
    refusals (they are listed in the non-redundancy log).
    """
    out = list(REFUSED)
    if coded is None or not len(coded):
        return out
    post_like = coded["is_post"] & ~coded["is_followup"]
    candidates = {"posttest": post_like, "persistence": coded["is_followup"],
                  "pre->post": post_like & coded["pre_data"]}

    def ref(r):
        return {k: r[k] for k in ("study_key", "Study_ID", "contrast", "dv_name",
                                  "dv_domain", "row_id")}

    def add(r, question, reason, detail=""):
        out.append({"question": question, "reason": reason, "detail": detail, **ref(r)})

    for _, r in coded[~coded["is_post"] & ~coded["is_followup"]].iterrows():
        add(r, "none", "timepoint maps to no question",
            f"timepoint_1={r['timepoint_1']!r}, timepoint_2={r['timepoint_2']!r}")
    for question, spec in QUESTION_SPECS:
        kept = build_spec(coded, spec)
        kept_y = dict(zip(kept["row_id"], kept["spec_yi"]))
        repeated = DUPLICATE_ROWS.get(spec, set())
        for _, r in coded[candidates[question]].iterrows():
            rid = r["row_id"]
            if rid in kept_y:
                if question == "pre->post" and abs(kept_y[rid]) > DID_ABS_MAX:
                    add(r, question, "pre->post guard: |effect| above the plausible range",
                        f"effect {kept_y[rid]:.3g}")
                continue
            if rid in repeated:
                add(r, question, "same cell already enters through the study's own row")
                continue
            col, vcol = {"posttest": ("post_yi", "post_vi"),
                         "persistence": ("followup_yi", "followup_vi"),
                         "pre->post": ("did_yi", "did_vi")}[question]
            usable = pd.notna(r[col]) and pd.notna(r[vcol]) and r[vcol] > 0
            if question == "pre->post" and not usable:
                usable = pd.notna(r["prepost_yi"]) and r["prepost_vi"] > 0
            if usable:
                add(r, question, "non-standardised effect type",
                    f"effect_size_type_reported='{r['reported_type']}'")
            elif question == "pre->post" and r["did_guard"]:
                add(r, question, "pre->post guard: |effect| above the plausible range",
                    "derived from the coded pre/post descriptives")
            elif question == "posttest" and r["spans_pre_post"]:
                add(r, question, "reported value is a pre->post change, not a posttest effect",
                    "no posttest cell")
            else:
                detail = r["why_did" if question == "pre->post" else "why_effect"]
                add(r, question, _category(detail), detail)
    return out


def note_standardiser(dv, y, spans, ref):
    """Remember what the raw-score rule did to one row (``y`` is the value used)."""
    coded = SC._sc._coded_effect(dv, spans)[0]
    converted = SC._sc.raw_scale_conversion(dv, coded)
    kind = CT.effect_standardiser(dv)
    if converted is not None:
        r, own = CT.prepost_r(dv)
        CONVERTED.append({**ref, "effect_standardiser": kind, "basis": converted[1], "r": r,
                          "r_source": "coded" if own else "project default",
                          "coded_value": coded, "value_used": y})
    elif kind == "unknown":
        STANDARDISER_UNKNOWN.append(ref)
    elif not kind and spans:
        STANDARDISER_NOT_STATED.append(ref)


def log_refusals(rows, where):
    """Count the refused rows per question and reason into the analysis log.

    Rows whose used value is an unadjusted conversion of an adjusted F, and what
    the raw-score standardiser rule did, are logged beside them.
    """
    for kind, found in (("standardiser_converted", CONVERTED),
                        ("standardiser_unknown", STANDARDISER_UNKNOWN),
                        ("standardiser_not_stated", STANDARDISER_NOT_STATED)):
        if found:
            AL.log(kind, where=where, count=len(found), records=list(found))
    if LATER_IMMEDIATE:
        AL.log("second_immediate_routed_to_followup", where=where, count=len(LATER_IMMEDIATE),
               records=list(LATER_IMMEDIATE))
    if ADJUSTED_F:
        AL.log("adjusted_f_converted_as_unadjusted", where=where, count=len(ADJUSTED_F),
               records=list(ADJUSTED_F))
    groups = {}
    for r in rows:
        groups.setdefault((r["question"], r["reason"]), []).append(r)
    for (question, reason), members in sorted(groups.items()):
        AL.log("rows_refused", where=where, question=question, reason=reason,
               count=len(members),
               records=[{k: v for k, v in m.items() if k not in ("question", "reason")}
                        for m in members])
    return {key: len(members) for key, members in sorted(groups.items())}


# ------------------------------------------------------------------ extraction loading
def load_contrasts(verbose=True, force=False, scope="core"):
    """The eligible contrasts of one pool.

    ``scope="core"`` (the default pools): ``eligible_primary == 1`` rows that are
    not coded as ``transfer`` or ``unrelated``.  ``scope="transfer"``: the rows
    coded ``outcome_scope = transfer``, whatever their ``eligible_primary``; every
    other guard applies to them as to core rows, except that confidence and
    metacognition rows are allowed and a desirable direction is required.
    """
    transfer = scope == "transfer"
    rows, skipped, did_excluded, missing_dropped = [], [], [], []
    fw_skipped = []
    METACOG_DROPPED.clear()
    STD_DROPPED.clear()
    FW_STUDY_KEYS.clear()
    OMNIBUS_SKIPPED.clear()
    REFUSED.clear()
    ADJUSTED_F.clear()
    LATER_IMMEDIATE.clear()
    CONVERTED.clear()
    STANDARDISER_UNKNOWN.clear()
    STANDARDISER_NOT_STATED.clear()
    for p in sorted(glob.glob(os.path.join(EXTRACT, "*.json"))):
        key = os.path.splitext(os.path.basename(p))[0]
        # Whole-study full-text exclusion agreed by coders in Coding Studio.  The
        # file is still read so its eligible rows are counted as refused.
        ft_excluded = SE.is_fulltext_excluded(key)
        # ``force`` bypasses the concurrent-writer freshness guard: the standalone
        # spec-table rebuild (``suite_common.build_meta_specs``) must always read
        # every extraction, exactly as the pre-unification builder did.
        if not ft_excluded and not force and fresh(p):
            skipped.append(key)
            _refuse("file skipped: modified in the last 15 minutes (rows not read)",
                    _row_ref(key, "", "", {}))
            continue
        try:
            data = json.load(open(p, encoding="utf-8"))
        except Exception as e:
            print("  skip (parse)", key, e)
            _refuse("file unreadable (rows not read)", _row_ref(key, "", "", {}),
                    detail=f"{type(e).__name__}: {e}")
            continue
        data = data if isinstance(data, list) else [data]
        for o in data:
            if not isinstance(o, dict):
                continue
            why_record = ""
            if ft_excluded:
                why_record = "study excluded at full text"
            elif SE.is_excluded(key, o.get("Study_ID")):
                why_record = "experiment on the exclusion list (study_exclusions)"
            else:
                # Fully-within (single-arm, no-control) experiments: excluded by default.
                is_fw = SC.is_fully_within(o)
                if is_fw:
                    FW_STUDY_KEYS.add(key)
                if not SC.include_fully_within() and is_fw:
                    fw_skipped.append({"study_key": key, "Study_ID": o.get("Study_ID")})
                    why_record = "fully-within (single-arm) experiment"
            if why_record:
                for i, dv in _eligible_rows(o, key):
                    _refuse(why_record, _row_ref(key, o.get("Study_ID"), i + 1, dv))
                continue
            explicit_iv = SC.record_has_interventions(o)
            if explicit_iv:
                known = {str(x.get("Intervention_ID") or "").strip()
                         for x in SC.record_interventions(o)}
                for i, dv in enumerate(o.get("DV_Metrics") or []):
                    if (isinstance(dv, dict) and dv.get("eligible_primary") == 1
                            and SC.intervention_id_of(dv)
                            and SC.intervention_id_of(dv) not in known):
                        _refuse("bound to an Intervention_ID the experiment does not define",
                                _row_ref(key, o.get("Study_ID"), i + 1, dv),
                                detail=SC.intervention_id_of(dv))
            later_rows = later_immediate_rows(o)
            aggregate_drop = CT.aggregate_rows(o.get("DV_Metrics"))[0]
            for iv, eff, i, dv in SC.effective_dvs_unique(o, key):
                _iid = str(iv.get("Intervention_ID") or "").strip() if explicit_iv else ""
                if not isinstance(dv, dict):
                    continue
                if transfer:
                    if CT.outcome_scope(dv) != "transfer":
                        continue
                    # eligible for this pool, so that the guards below apply
                    dv = {**dv, "eligible_primary": 1}
                elif dv.get("eligible_primary") != 1:
                    continue
                elif CT.outcome_scope(dv) in ("transfer", "unrelated"):
                    _refuse(f"outcome_scope {CT.outcome_scope(dv)}: not a core outcome",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                if transfer and str(dv.get("contrast_type")).strip() in CT.NOT_A_CONTROL_CONTRAST:
                    _refuse("not an intervention-vs-control comparison (contrast_type)",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                if transfer and dv.get("dv_polarity") not in (0, 1):
                    _refuse("no desirable direction coded (dv_polarity)",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                dv = SC.with_arm_context(dv, eff)
                if i in aggregate_drop:
                    _refuse(aggregate_drop[i], _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                if i in later_rows:
                    dv = mark_later(dv, i, later_rows)
                    LATER_IMMEDIATE.append(_row_ref(key, o.get("Study_ID"), i + 1, dv))
                uncontrolled = CT.is_uncontrolled_within(dv)
                if uncontrolled and not SC.include_fully_within():
                    _refuse("within-person change without a control contrast (fully-within switch)",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                # W7-STRUCT omnibus guard: never pool a multi-df omnibus (or a
                # contrast_type==11 model term) as an intervention-vs-control effect.
                if SC.is_omnibus_eligible(dv):
                    SC.log_omnibus_skip(key, o.get("Study_ID"), dv,
                                        where="analysis_multiverse_meta")
                    OMNIBUS_SKIPPED.append({
                        "study_key": key, "Study_ID": o.get("Study_ID"),
                        "dv_name": dv.get("dv_name"), "dv_domain": dv.get("dv_domain"),
                        "contrast_type": dv.get("contrast_type"),
                        "df_num": dv.get("df_num"), "df_den": dv.get("df_den"),
                        "F_val": dv.get("F_val"), "chi2_val": dv.get("chi2_val"),
                        "eta2_p": dv.get("eta2_p")})
                    _refuse("multi-df omnibus or model term (contrast_type 11)",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                # Contradictory rows (a numeric effect AND a non-empty missing_metrics_reason)
                # are excluded from pooling; the coder flagged the effect as unavailable.
                # Rows with a reason but no numeric effect are already unpoolable and are
                # simply counted separately.
                _reason = str(dv.get("missing_metrics_reason") or "").strip()
                _yi = num(dv.get("yi")); _vi = num(dv.get("vi"))
                if _reason and np.isfinite(_yi) and np.isfinite(_vi) and _vi > 0:
                    missing_dropped.append({"study_key": key, "Study_ID": o.get("Study_ID"),
                                            "dv_name": dv.get("dv_name"), "reason": _reason})
                    _refuse("yi/vi coded but missing_metrics_reason set",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv), detail=_reason)
                    continue
                dom = DR.resolve_domain(dv.get("dv_domain"), key, dv.get("dv_name"))
                # Confidence / metacognition is a SEPARATE strand and never a core
                # outcome.  It is what the coding says it is (the domain here,
                # outcome_scope above), never a word in the DV name.
                confidence = DR.is_non_outcome(dom)
                if confidence and not transfer:
                    METACOG_DROPPED.append({"study_key": key, "Study_ID": o.get("Study_ID"),
                                            "dv_name": dv.get("dv_name"), "dv_domain": dom})
                    _refuse("domain confidence (metacognition): not a core outcome",
                            _row_ref(key, o.get("Study_ID"), i + 1, dv))
                    continue
                is_post, is_follow, spans = timing(dv)
                # ---- posttest effect ----
                ry, rv, rh = reported_effect(dv, change=spans)
                if is_unadjusted_conversion_of_adjusted_f(dv, ry):
                    ADJUSTED_F.append(_row_ref(key, o.get("Study_ID"), i + 1, dv))
                if np.isfinite(ry) and rh != "means/sd":
                    note_standardiser(dv, ry, spans, _row_ref(key, o.get("Study_ID"), i + 1, dv))
                cy, cv, ch = cells_post(dv)
                pol_known = dv.get("dv_polarity") in (0, 1)
                if spans:
                    # A pre->post contrast is NEVER an immediate-posttest effect: only a
                    # genuine posttest cell may enter the post pool.  The reported change
                    # stays available for the DiD specs (prepost_* below).
                    # A within-person change without a control has no such cell: its two "post"
                    # cells are the same people after and before (Moravec 2020 Exp2, opt-in).
                    post_y, post_v, post_src = ((cy, cv, ch) if not np.isnan(cy) and not uncontrolled
                                                else (np.nan, np.nan, ""))
                elif not np.isnan(ry):
                    # orient reported effects so positive = more desirable (section E polarity rule);
                    # the unoriented value is kept in `reported_yi` for audit.
                    post_y, post_v, post_src = pol_mult(dv) * ry, rv, rh
                else:
                    post_y, post_v, post_src = cy, cv, ch
                post_reported = not np.isnan(ry)
                # ---- DiD effect ----
                did = {}
                for r in R_SENS:
                    dy, dvv, dsrc, dinfo = did_effect(dv, r)
                    did[r] = (dy, dvv, dsrc, dinfo)
                # Quality guard: a standardised pre-post change cannot plausibly reach
                # |DiD| > 3.  Extreme values trace to coded SDs that behave like standard
                # errors (e.g. Linegar et al. 2025: pre-SD 0.09 on a 1-10 scale, n>2000).
                # They are excluded from the DiD pools and listed in temp/meta_did_excluded.csv
                # rather than silently corrected.
                did_guard = bool(not np.isnan(did[R_PRIMARY][0])
                                 and abs(did[R_PRIMARY][0]) > DID_ABS_MAX)
                if did_guard:
                    did_excluded.append({
                        "study_key": key, "Study_ID": o.get("Study_ID"),
                        "dv_name": dv.get("dv_name"), "dv_domain": dom,
                        "effect_raw": did[R_PRIMARY][0], "source": did[R_PRIMARY][2],
                        "reason": f"|standardised DiD|>{DID_ABS_MAX} (implausible; coded SD likely a SE)"})
                    for r in R_SENS:
                        did[r] = (np.nan, np.nan, did[r][2], did[r][3])
                # ---- Reported pre-post contrast (the paper already reports the change/DiD) ----
                # Used by the DiD specs only when no DiD could be derived from means/SDs, so a
                # pre->post contrast with a reported effect is not silently dropped.
                # posttest descriptives are not a change, whatever the row's timepoints say
                if spans and not np.isnan(ry) and not np.isnan(rv) and rv > 0 and rh != "means/sd":
                    prepost_y, prepost_v, prepost_src = pol_mult(dv) * ry, rv, f"reported:prepost:{rh}"
                else:
                    prepost_y, prepost_v, prepost_src = np.nan, np.nan, ""
                # the same value under the sensitivity correlations (only converted
                # rows differ)
                prepost_at = {}
                for r in CT.PREPOST_R_SENSITIVITY:
                    if prepost_src:
                        y_r, v_r, _how = reported_effect(dv, change=True, r=r)
                        prepost_at[r] = (pol_mult(dv) * y_r, v_r)
                    else:
                        prepost_at[r] = (np.nan, np.nan)
                # Explicit follow-up (persistence) effect: the reported effect at the
                # follow-up timepoint.  The posttest cell helper is NOT used here (it would
                # pick up the immediate posttest), so a follow-up never borrows an immediate
                # posttest cell.
                if is_follow and not np.isnan(ry) and not np.isnan(rv) and rv > 0:
                    follow_y, follow_v, follow_src = pol_mult(dv) * ry, rv, f"reported:followup:{rh}"
                else:
                    follow_y, follow_v, follow_src = np.nan, np.nan, ""
                pre_data = _has_pre_data(dv, spans)
                why = ("" if not np.isnan(ry) else why_no_effect(dv))
                if why and str(dv.get("missing_metrics_reason") or "").strip():
                    why += "; coder set missing_metrics_reason"
                if why and is_follow and _cells(dv):
                    why += "; cell_descriptives are not used at follow-up"
                if why and is_withheld(dv):
                    why += "; coding withheld a large effect"
                why_did = ""
                if pre_data and np.isnan(did[R_PRIMARY][0]) and np.isnan(prepost_y):
                    need = {f"{a}{i_}i_{t}": first_num(dv, f"{a}{i_}i_{t}",
                                                       *([f"{a}{i_}i"] if t == "post" else []))
                            for a in ("m", "sd") for i_ in (1, 2) for t in ("pre", "post")}
                    gone = [k for k, x in need.items() if np.isnan(x)]
                    why_did = ("pre/post descriptives incomplete (missing " + ", ".join(gone) + ")"
                               if gone else "pre/post descriptives unusable (arm sizes or SD)")
                    why_did += ("; no reported pre->post effect" if spans
                                else "; the reported effect is not a pre->post change")
                row = {
                    "study_key": key, "Study_ID": o.get("Study_ID"), "contrast": i + 1,
                    "row_id": len(rows), "pre_data": pre_data, "did_guard": did_guard,
                    "why_effect": why, "why_did": why_did,
                    "dv_name": dv.get("dv_name"), "dv_domain": dom,
                    "outcome_scope": CT.outcome_scope(dv),
                    "randomisation": CT.randomisation(o),
                    "quality_concern": bool(CT.quality_concern(o)),
                    "paradigm": CT.paradigm(o),
                    "transfer_family": "metacognition/confidence" if confidence else dom,
                    "dv_polarity": dv.get("dv_polarity"),
                    "dv_family": SC.dv_family(dv),
                    "component_side": SC.dv_component_side(dv),
                    "cluster_id": SC.contrast_cluster_id(key, o.get("Study_ID"), dv),
                    "oriented": bool(pol_known),
                    "contrast_type": dv.get("contrast_type"),
                    "uncontrolled_within": uncontrolled,
                    "comparison": dv.get("comparison_label"),
                    "group1_label": dv.get("group1_label"), "group2_label": dv.get("group2_label"),
                    "timepoint_1": dv.get("timepoint_1"), "timepoint_2": dv.get("timepoint_2"),
                    "is_post": is_post, "is_followup": is_follow, "spans_pre_post": spans,
                    "reported_yi": ry, "reported_vi": rv, "reported_from": rh,
                    "reported_type": str(dv.get("effect_size_type_reported") or ""),
                    "conversion_text": SC.conversion_text(dv),
                    "post_yi": post_y, "post_vi": post_v, "post_src": post_src,
                    "followup_yi": follow_y, "followup_vi": follow_v, "followup_src": follow_src,
                    "prepost_yi": prepost_y, "prepost_vi": prepost_v, "prepost_src": prepost_src,
                    "did_yi": did[R_PRIMARY][0], "did_vi": did[R_PRIMARY][1],
                    "did_src": did[R_PRIMARY][2],
                    "did_yi_30": did[0.30][0], "did_vi_30": did[0.30][1],
                    "did_yi_70": did[0.70][0], "did_vi_70": did[0.70][1],
                    "prepost_yi_30": prepost_at[0.30][0], "prepost_vi_30": prepost_at[0.30][1],
                    "prepost_yi_70": prepost_at[0.70][0], "prepost_vi_70": prepost_at[0.70][1],
                    "did_inputs": json.dumps(did[R_PRIMARY][3], default=str)
                    if did[R_PRIMARY][3] else "",
                }
                if _iid:
                    row["Intervention_ID"] = _iid
                    row["Intervention_Type"] = eff.get("Intervention_Type")
                rows.append(row)
    df = pd.DataFrame(rows)
    for c in ("did_yi", "did_yi_30", "did_yi_70"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if verbose:
        print(f"  extraction: {len(df)} eligible contrasts"
              f" (skipped {len(skipped)} fresh files; DiD guard dropped {len(did_excluded)}; "
              f"missing_metrics_reason dropped {len(missing_dropped)})")
        print("  " + SC.fully_within_report(len(fw_skipped), "record(s)"))
    return df, skipped, did_excluded, missing_dropped


# ------------------------------------------------------------------ the transfer pool
#: First line of each question in the transfer table.
TRANSFER_ALL = "ALL (mixed constructs)"
TRANSFER_PRODUCT = "pb_transfer.csv"


@contextlib.contextmanager
def keeping_diagnostics():
    """Build another pool without overwriting what the core load recorded."""
    kept = (METACOG_DROPPED, STD_DROPPED, OMNIBUS_SKIPPED, REFUSED, ADJUSTED_F, LATER_IMMEDIATE,
            FW_STUDY_KEYS, DUPLICATE_ROWS, CONVERTED, STANDARDISER_UNKNOWN, STANDARDISER_NOT_STATED)
    saved = [type(store)(store) for store in kept]
    try:
        yield
    finally:
        for store, old in zip(kept, saved):
            store.clear()
            (store.extend if isinstance(store, list) else store.update)(old)


def r_sensitivity_results(coded=None):
    """The pre->post pools at the default r and at the sensitivity values.

    Rows with a coded ``prepost_r`` keep it; converted values and the variances
    of derived differences in differences move with the assumed one.
    """
    rows = []
    with keeping_diagnostics():
        if coded is None:
            coded = load_contrasts(verbose=False, force=True)[0]
        for spec in ("did_all", "did_cred") if len(coded) else ():
            for r in R_SENS:
                frame = coded
                if r != R_PRIMARY:
                    tag = int(round(r * 100))
                    frame = coded.assign(**{f"{c}": coded[f"{c}_{tag}"] for c in
                                            ("did_yi", "did_vi", "prepost_yi", "prepost_vi")})
                d = build_spec(frame, spec)
                if not len(d):
                    continue
                d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
                pool = primary_composite_frames(d)[0]
                pool = pool[pool["spec_yi"].abs() <= DID_ABS_MAX]
                if not len(pool):
                    continue
                dl = SC.dl_random(pool["spec_yi"], pool["spec_vi"])
                dep = SC.pool_dependence(pool["spec_yi"], pool["spec_vi"], pool["cluster_id"],
                                         pool["study_key"])
                rows.append({"layer": "meta", "spec": spec, "exclusions": "on", "r_used": r,
                             "k": dl["k"], "n_studies": pool["study_key"].nunique(),
                             **{c: dl[c] for c in ("est", "se", "lo", "hi", "tau2", "i2")},
                             **{c: dep[c] for c in ("three_est", "three_lo", "three_hi",
                                                    "rve_est", "rve_lo", "rve_hi")}})
    return rows


#: the two readings of the primary question in the stand-in sensitivity table
STAND_IN_WITH = "with one-sided stand-ins (primary)"
STAND_IN_WITHOUT = "without stand-ins"


def one_sided_sensitivity_results(coded=None):
    """Every pool with and without the one-sided stand-ins (owner decision 2026-12-09).

    A comparison whose only measure is of one veracity (true only / false only) stands
    in for the combined index in the primary pool; this is the same pool without those
    rows, per spec, for the exclusions-ON reading.
    """
    rows = []
    with keeping_diagnostics():
        if coded is None:
            coded = load_contrasts(verbose=False, force=True)[0]
        for spec in SPECS if len(coded) else ():
            d = build_spec(coded, spec)
            if not len(d):
                continue
            d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
            for scenario, keep in ((STAND_IN_WITH, True), (STAND_IN_WITHOUT, False)):
                pool = primary_composite_frames(d, stand_in=keep)[0]
                if spec.startswith("did") and len(pool):
                    pool = pool[pool["spec_yi"].abs() <= DID_ABS_MAX]
                if not len(pool):
                    continue
                dl = SC.dl_random(pool["spec_yi"], pool["spec_vi"])
                dep = SC.pool_dependence(pool["spec_yi"], pool["spec_vi"], pool["cluster_id"],
                                         pool["study_key"])
                stand = pool["one_sided"].astype(bool) if "one_sided" in pool else pool["spec_yi"] != pool["spec_yi"]
                rows.append({"layer": "meta", "spec": spec, "exclusions": "on", "scenario": scenario,
                             "k": dl["k"], "n_studies": pool["study_key"].nunique(),
                             "n_stand_in": int(stand.sum()),
                             "n_stand_in_studies": pool.loc[stand, "study_key"].nunique(),
                             **{c: dl[c] for c in ("est", "se", "lo", "hi", "tau2", "i2")},
                             **{c: dep[c] for c in ("three_est", "three_lo", "three_hi",
                                                    "rve_est", "rve_lo", "rve_hi")}})
    return rows


#: the two readings of every question in the non-randomised-designs sensitivity table
DESIGN_ALL = "all designs (primary)"
DESIGN_RANDOMISED = "without non-randomised designs"


def leave_out_sensitivity_results(coded, flagged, label_all, label_without, count_name, extra=None):
    """Every pool with and without the rows ``flagged`` marks (exclusions-ON reading, per spec).

    ``flagged(frame)`` returns a boolean mask over any contrast frame (a spec frame or a pool: the
    columns it reads travel with derived composite rows).  The row count and the study count of the
    flagged rows are written as ``n_<count_name>`` and ``n_<count_name>_studies``; with nothing
    flagged the two lines are identical.  ``extra`` is added to every row (a family name, ...).
    """
    rows = []
    with keeping_diagnostics():
        if coded is None:
            coded = load_contrasts(verbose=False, force=True)[0]
        for spec in SPECS if len(coded) else ():
            d = build_spec(coded, spec)
            if not len(d):
                continue
            d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
            mask = pd.Series(flagged(d)).fillna(False).astype(bool).to_numpy()
            for scenario, keep in ((label_all, True), (label_without, False)):
                frame = d if keep else d[~mask]
                if not len(frame):
                    continue
                pool = primary_composite_frames(frame)[0]
                if spec.startswith("did") and len(pool):
                    pool = pool[pool["spec_yi"].abs() <= DID_ABS_MAX]
                if not len(pool):
                    continue
                dl = SC.dl_random(pool["spec_yi"], pool["spec_vi"])
                dep = SC.pool_dependence(pool["spec_yi"], pool["spec_vi"], pool["cluster_id"],
                                         pool["study_key"])
                flag = pd.Series(flagged(pool), index=pool.index).fillna(False).astype(bool)
                rows.append({"layer": "meta", "spec": spec, "exclusions": "on", "scenario": scenario,
                             **(extra or {}),
                             "k": dl["k"], "n_studies": pool["study_key"].nunique(),
                             f"n_{count_name}": int(flag.sum()),
                             f"n_{count_name}_studies": pool.loc[flag, "study_key"].nunique(),
                             **{c: dl[c] for c in ("est", "se", "lo", "hi", "tau2", "i2")},
                             **{c: dep[c] for c in ("three_est", "three_lo", "three_hi",
                                                    "rve_est", "rve_lo", "rve_hi")}})
    return rows


def non_randomised_sensitivity_results(coded=None):
    """Every pool with and without the non-randomised designs (owner decision 2026-12-09).

    Non-randomised designs (``randomisation`` quasi_experimental or self_selected) are KEPT in
    the primary pools; this is the same pool without them, per spec, for the exclusions-ON
    reading.  Experiments coded individual, cluster, not_reported or not coded stay in both.
    With no coded value the two lines are identical.
    """
    def flagged(f):
        return (f["randomisation"].astype(str).isin(CT.NON_RANDOMISED) if "randomisation" in f
                else pd.Series(False, index=f.index))
    return leave_out_sensitivity_results(coded, flagged, DESIGN_ALL, DESIGN_RANDOMISED, "non_randomised")


#: the two readings of every question in the quality-concern sensitivity table
QUALITY_ALL = "all studies (primary)"
QUALITY_WITHOUT = "without studies with a quality concern"


def quality_sensitivity_results(coded=None):
    """Every pool with and without the studies marked with a ``quality_concern`` (owner Q-H2).

    A marked study is KEPT, coded as it is, in every primary pool; this is the same pool without
    it.  With no study marked the two lines are identical.
    """
    def flagged(f):
        return (f["quality_concern"].fillna(False).astype(bool) if "quality_concern" in f
                else pd.Series(False, index=f.index))
    return leave_out_sensitivity_results(coded, flagged, QUALITY_ALL, QUALITY_WITHOUT, "quality_concern")


def family_sensitivity_results(coded=None, families=None):
    """Every pool with and without a whole FAMILY of reports of one trial (owner Q-A5, 2026-12-10).

    The primary pools keep one report of the family (the other reports are on the exclusion list);
    the sensitivity analysis leaves the whole family out.  ``families`` is ``{name: (study keys)}``
    (default ``study_exclusions.SENSITIVITY_FAMILIES`` plus ``SENSITIVITY_STUDY_SETS``, the sets of
    studies left out together because their effects dominate a pool); one pair of lines per family
    and spec.
    """
    families = {**SE.SENSITIVITY_FAMILIES, **SE.SENSITIVITY_STUDY_SETS} if families is None else families
    if coded is None:
        with keeping_diagnostics():
            coded = load_contrasts(verbose=False, force=True)[0]
    rows = []
    for name, keys in families.items():
        keyset = {str(k) for k in keys}
        rows += leave_out_sensitivity_results(
            coded, lambda f, keyset=keyset: f["study_key"].astype(str).isin(keyset),
            "all studies (primary)", f"without the {name}", "family", extra={"family": name})
    return rows


def transfer_results(force=False):
    """``(pooled, rows)`` of the transfer pool, per question.

    A pool of its own: nothing here enters a core pool.  Its outcomes measure
    different things, so each question is pooled per family (metacognition/
    confidence, else the DV domain) beside the overall line.  The diagnostics of
    the preceding core load are left as they were.
    """
    pooled, rows = [], []
    with keeping_diagnostics():
        coded = load_contrasts(verbose=False, force=force, scope="transfer")[0]
        for question, spec in QUESTION_SPECS if len(coded) else ():
            d = build_spec(coded, spec)
            if not len(d):
                continue
            d = d.assign(off_yi=d["spec_yi"], off_vi=d["spec_vi"], off_src=d["spec_src"])
            pool = primary_composite_frames(d)[0]
            if spec.startswith("did") and len(pool):
                pool = pool[pool["spec_yi"].abs() <= DID_ABS_MAX]
            if not len(pool):
                continue
            rows.append(pool.assign(question=question))
            for group, g in [(TRANSFER_ALL, pool), *pool.groupby("transfer_family")]:
                pooled.append({"question": question, "group": group,
                               **SC.pool_dependence(g["spec_yi"], g["spec_vi"],
                                                    g["cluster_id"], g["study_key"])})
    return (pd.DataFrame(pooled),
            pd.concat(rows, ignore_index=True) if rows else pd.DataFrame())


def write_transfer_product(folder):
    """Write ``pb_transfer.csv`` when the switch is on; remove a stale one when off."""
    path = os.path.join(folder, TRANSFER_PRODUCT)
    if not CT.include_transfer():
        if os.path.exists(path):
            os.remove(path)
        return None
    pooled = transfer_results(force=True)[0]
    if not len(pooled):
        pooled = pd.DataFrame(columns=["question", "group", "dl_k", "n_studies"])
    pooled.to_csv(path, index=False, encoding="utf-8-sig")
    return pooled


# --------------------------------------------------- harmonized (exclusions OFF) support
def _tok(s):
    stop = {"the", "a", "an", "of", "to", "and", "or", "in", "for", "on", "with", "vs",
            "versus", "mean", "change", "score", "composite", "index", "total", "avg",
            "average", "pre", "post", "followup"}
    s = re.sub(r"[^a-z0-9]+", " ", str(s).lower())
    return {t for t in s.split() if t and t not in stop and len(t) > 1}


class Harm:
    """Lazily loaded harmonized dataset + sidecar for one study key."""

    def __init__(self, key):
        self.key = key
        self.folder = os.path.join(DATASETS, key)
        self.ok = False
        self.wide = None
        self.side = []
        self.rules = []
        self.armcache = {}
        f = CSVIO.resolve(os.path.join(self.folder, key + " - harmonized.csv"))
        side = os.path.join(self.folder, key + " - harmonized_variables.csv")
        if not (os.path.isfile(f) and os.path.isfile(side)):
            return
        try:
            self.wide = pd.read_csv(f, encoding="utf-8-sig", low_memory=False)
            s = pd.read_csv(side, encoding="utf-8-sig", low_memory=False)
        except Exception:
            return
        for _, r in s.iterrows():
            uv = str(r["uniform_variable"])
            if not uv.startswith("dv_"):
                continue
            blob = " ".join(str(x) for x in (uv, r.get("original_variable"), r.get("notes"))
                            if pd.notna(x))
            sdom = DR.resolve_sidecar_domain(r.get("dv_domain"), uv)
            if DR.is_non_outcome(sdom):
                continue              # confidence/certainty: separate metacognition strand
            self.side.append({
                "uv": uv, "domain": sdom,
                "veracity": str(r.get("veracity", "") or "").strip().lower(),
                "timepoint": norm_tp(r.get("timepoint")),
                "polarity": str(r.get("dv_polarity", "") or "").strip().lower(),
                "tokens": _tok(blob)})
        ex = os.path.join(self.folder, key + " - exclusions.csv")
        if os.path.isfile(ex):
            try:
                e = pd.read_csv(ex, encoding="utf-8-sig")
                self.rules = [dict(r) for _, r in e.iterrows()]
            except Exception:
                self.rules = []
        self.ok = True


_HARM_CACHE = {}


def harm(key):
    if key not in _HARM_CACHE:
        _HARM_CACHE[key] = Harm(key)
    return _HARM_CACHE[key]


_HAS_DATA = {}


def study_has_data(key):
    if key not in _HAS_DATA:
        _HAS_DATA[key] = CSVIO.exists(os.path.join(DATASETS, key, key + " - harmonized.csv"))
    return _HAS_DATA[key]


def _match_side(coded_dv, domain, tp):
    h = harm(coded_dv["study_key"])
    if not h.ok:
        return None
    ct = _tok(coded_dv["dv_name"])
    if not ct:
        return None
    best, bu = 0.0, None
    for v in h.side:
        if v["domain"] != domain:
            continue
        if tp and v["timepoint"] and v["timepoint"] != tp:
            continue
        ov = len(ct & v["tokens"]) / max(1, len(ct))
        if ov > best:
            best, bu = ov, v["uv"]
    return (bu, best) if best >= 0.5 else None


def _arm_masks(h, dv):
    wide = h.wide
    cache_key = str(dv.get("group2_label"))
    if cache_key in h.armcache:
        return h.armcache[cache_key]
    cols = [c for c in ("condition", "condition_raw", "group", "cond") if c in wide.columns]
    if not cols:
        h.armcache[cache_key] = (None, None, "")
        return h.armcache[cache_key]
    cond = wide[cols[0]].astype(str)
    vals = [v for v in cond.unique() if str(v) and str(v).lower() not in ("nan", "none", "", "<na>")]
    if len(vals) != 2:
        h.armcache[cache_key] = (None, None, "")
        return h.armcache[cache_key]
    g2_lab = str(dv.get("group2_label") or "")
    cg = None
    for v in vals:
        if re.search(r"control|placebo|no_?intervention|no_?treatment|business_?as_?usual|"
                     r"assessment_?only|inactive", v, re.I):
            cg = v
            break
    if cg is None and g2_lab:
        cg = max(vals, key=lambda v: _match_group(v, g2_lab))
    if cg is None:
        h.armcache[cache_key] = (None, None, "")
        return h.armcache[cache_key]
    ig = [v for v in vals if v != cg][0]
    h.armcache[cache_key] = ((cond == ig).to_numpy(), (cond == cg).to_numpy(), f"{ig}|{cg}")
    return h.armcache[cache_key]


def harm_post_effect(coded_dv, domain):
    """Re-derive the posttest g (IG vs CG) from harmonized data without exclusions."""
    h = harm(coded_dv["study_key"])
    if not h.ok:
        return np.nan, np.nan, ""
    m = _match_side(coded_dv, domain, "post")
    if not m:
        return np.nan, np.nan, ""
    uv, score = m
    col = uv + "_01" if uv + "_01" in h.wide.columns else uv
    if col not in h.wide.columns:
        return np.nan, np.nan, ""
    mask_i, mask_c, arm = _arm_masks(h, coded_dv)
    if mask_i is None:
        return np.nan, np.nan, ""
    x = pd.to_numeric(h.wide[col], errors="coerce")
    a, b = x[mask_i].dropna(), x[mask_c].dropna()
    if len(a) < 3 or len(b) < 3:
        return np.nan, np.nan, ""
    g, v = hedges_g(a.mean(), a.std(ddof=1), len(a), b.mean(), b.std(ddof=1), len(b))
    side = next((s for s in h.side if s["uv"] == uv), {})
    mult = -1.0 if side.get("polarity", "") in ("higher_is_worse", "lower_is_better") else 1.0
    return mult * g, v, f"harm:{uv}|{arm}|{score:.2f}"


def harm_did_effect(coded_dv, domain, r_default=0.5):
    """Re-derive the DiD from harmonized pre/post variables; actual within-person r if possible."""
    h = harm(coded_dv["study_key"])
    if not h.ok:
        return np.nan, np.nan, ""
    postm = _match_side(coded_dv, domain, "post")
    if not postm:
        return np.nan, np.nan, ""
    uv_post, score = postm
    base = re.sub(r"_(pre|post)$", "", uv_post)
    uv_pre = None
    for suff in ("_pre", "_Pre", "_PRE"):
        cand = base + suff
        if cand in h.wide.columns or cand + "_01" in h.wide.columns:
            uv_pre = cand
            break
    if uv_pre is None:
        return np.nan, np.nan, ""
    colq = uv_post + "_01" if uv_post + "_01" in h.wide.columns else uv_post
    colp = uv_pre + "_01" if uv_pre + "_01" in h.wide.columns else uv_pre
    if colp not in h.wide.columns or colq not in h.wide.columns:
        return np.nan, np.nan, ""
    mask_i, mask_c, arm = _arm_masks(h, coded_dv)
    if mask_i is None:
        return np.nan, np.nan, ""
    p = pd.to_numeric(h.wide[colp], errors="coerce")
    q = pd.to_numeric(h.wide[colq], errors="coerce")
    def stats(mask):
        pp, qq = p[mask], q[mask]
        ok = pp.notna() & qq.notna()
        pp, qq = pp[ok], qq[ok]
        if len(pp) < 3:
            return None
        r = np.corrcoef(pp, qq)[0, 1] if pp.std() > 0 and qq.std() > 0 else np.nan
        return dict(n=len(pp), mp=pp.mean(), sp=pp.std(ddof=1), mq=qq.mean(),
                    sq=qq.std(ddof=1), r=r)
    a, b = stats(mask_i), stats(mask_c)
    if not a or not b or a["sp"] <= 0 or b["sp"] <= 0:
        return np.nan, np.nan, ""
    rs = [x["r"] for x in (a, b) if not np.isnan(x["r"])]
    r = float(np.mean(rs)) if rs else r_default
    did, var, info = _did_from_prepost(a["mp"], a["sp"], a["n"], a["mq"], a["sq"], a["n"],
                                       b["mp"], b["sp"], b["n"], b["mq"], b["sq"], b["n"],
                                       r if abs(r) < 0.999 else r_default)
    if np.isnan(did):
        return np.nan, np.nan, ""
    side = next((s for s in h.side if s["uv"] == uv_post), {})
    mult = -1.0 if side.get("polarity", "") in ("higher_is_worse", "lower_is_better") else 1.0
    return mult * did, var, f"harm:{uv_pre}->{uv_post}|{arm}|r={r:.2f}"


# ------------------------------------------------------------------ pooling machinery
def dl_random(yi, vi):
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    k = len(yi)
    if k == 0:
        return dict(k=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan, tau2=np.nan, i2=np.nan)
    w = 1 / vi
    fe = np.sum(w * yi) / np.sum(w)
    q = np.sum(w * (yi - fe) ** 2)
    c = np.sum(w) - np.sum(w ** 2) / np.sum(w)
    tau2 = max(0.0, (q - (k - 1)) / c) if c > 0 else 0.0
    ws = 1 / (vi + tau2)
    est = np.sum(ws * yi) / np.sum(ws)
    se = math.sqrt(1 / np.sum(ws))
    i2 = max(0.0, (q - (k - 1)) / q) * 100 if q > 0 else 0.0
    return dict(k=k, est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se,
                tau2=tau2, i2=i2, _tau2=tau2)


def two_level(yi, vi, study):
    """Two-stage (within-study / between-study) random-effects model."""
    yi, vi, study = np.asarray(yi, float), np.asarray(vi, float), np.asarray(study)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi, study = yi[m], vi[m], study[m]
    if len(yi) == 0:
        return dict(k=0, est=np.nan, se=np.nan, lo=np.nan, hi=np.nan, tau_w=np.nan, tau_b=np.nan)
    # level-1 within-study variance component (moment estimator)
    wnum = wden = 0.0
    for g in set(study):
        idx = study == g
        if idx.sum() >= 2:
            yg, vg = yi[idx], vi[idx]
            wg = 1 / vg
            ybar = np.sum(wg * yg) / np.sum(wg)
            qg = np.sum(wg * (yg - ybar) ** 2)
            cg = np.sum(wg) - np.sum(wg ** 2) / np.sum(wg)
            tw = max(0.0, (qg - (idx.sum() - 1)) / cg) if cg > 0 else 0.0
            wnum += tw * (idx.sum() - 1)
            wden += (idx.sum() - 1)
    tau_w = wnum / wden if wden > 0 else 0.0
    # level-1 study means, then DL between-study component
    thetas, vars_, gs = [], [], []
    for g in set(study):
        idx = study == g
        w = 1 / (vi[idx] + tau_w)
        thetas.append(np.sum(w * yi[idx]) / np.sum(w))
        vars_.append(1 / np.sum(w))
        gs.append(g)
    thetas, vars_ = np.asarray(thetas), np.asarray(vars_)
    r = dl_random(thetas, vars_)
    tau_b = r["_tau2"]
    w = 1 / (vars_ + tau_b)
    est = np.sum(w * thetas) / np.sum(w)
    se = math.sqrt(1 / np.sum(w))
    return dict(k=len(yi), est=est, se=se, lo=est - 1.96 * se, hi=est + 1.96 * se,
                tau_w=tau_w, tau_b=tau_b)


def cluster_robust(yi, vi, study, tau2, est):
    yi, vi, study = np.asarray(yi, float), np.asarray(vi, float), np.asarray(study)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi, study = yi[m], vi[m], study[m]
    if len(yi) == 0:
        return np.nan
    w = 1 / (vi + tau2)
    e = yi - est
    G = len(set(study))
    num = 0.0
    for g in set(study):
        num += (np.sum(w[study == g] * e[study == g])) ** 2
    den = np.sum(w) ** 2
    if den <= 0 or G < 2:
        return np.nan
    se = math.sqrt(num / den) * math.sqrt(G / (G - 1))
    return se


def pool(yi, vi, study, scope_label, cluster=None):
    r = dl_random(yi, vi)
    out = {"scope": scope_label, **{k: v for k, v in r.items() if not k.startswith("_")}}
    tl = two_level(yi, vi, study)
    out.update({"two_level_est": tl["est"], "two_level_se": tl["se"],
                "two_level_lo": tl["lo"], "two_level_hi": tl["hi"],
                "tau_w": tl["tau_w"], "tau_b": tl["tau_b"]})
    cr = cluster_robust(yi, vi, study, r["_tau2"], r["est"])
    out.update({"cr_se": cr, "cr_lo": r["est"] - 1.96 * cr if not np.isnan(cr) else np.nan,
                "cr_hi": r["est"] + 1.96 * cr if not np.isnan(cr) else np.nan})
    # Dependence-aware pool (DEPENDENT_EFFECTS / Option C): 3-level model (contrasts
    # in cluster_id in studies) and RVE clustered by study, rho = 0.5 / 0.8.  The plain DL
    # estimate above is kept as the comparison column.
    if cluster is not None:
        dep = SC.pool_dependence(np.asarray(yi, float), np.asarray(vi, float),
                                 np.asarray(cluster), np.asarray(study))
        out.update(dep)
    return out


# ------------------------------------------------------------------ spec construction
def cred_assignments(df, mask):
    """Per contrast credibility role within a contrast subset: credibility or sharing fallback."""
    sub = df[mask]
    studies_with_cred = set(sub.loc[sub["dv_domain"] == "credibility", "study_key"])
    role = {}
    for _, r in sub.iterrows():
        if r["dv_domain"] == "credibility":
            role[(r["study_key"], r["Study_ID"], r["contrast"])] = "credibility"
        elif r["dv_domain"] == "sharing_intention" and r["study_key"] not in studies_with_cred:
            role[(r["study_key"], r["Study_ID"], r["contrast"])] = "sharing_fallback"
    return role, studies_with_cred


def build_spec(df, spec):
    """Return a contrast-level frame for one spec, with spec eligibility + cred role."""
    d = df.copy()
    key = list(zip(d["study_key"], d["Study_ID"], d["contrast"]))
    d["_key"] = key
    # A DiD contrast is eligible when a DiD can be derived from pre/post descriptives OR the
    # coded contrast already spans pre->post and reports the change/DiD effect.
    d["_did_any"] = ((d["did_vi"].notna() & (d["did_vi"] > 0) & d["did_yi"].notna())
                     | (d["prepost_vi"].notna() & (d["prepost_vi"] > 0) & d["prepost_yi"].notna()))
    if spec == "post_all":
        d = d[d["is_post"] & (~d["is_followup"])].copy()
        d["_elig"] = d["post_vi"].notna() & (d["post_vi"] > 0) & d["post_yi"].notna()
    elif spec == "persistence_all":
        # follow-up only: never the immediate posttest, never a baseline
        d = d[d["is_followup"]].copy()
        d["_elig"] = (d["followup_vi"].notna() & (d["followup_vi"] > 0)
                      & d["followup_yi"].notna())
    elif spec == "did_all":
        d = d[d["is_post"] & (~d["is_followup"])].copy()
        d["_elig"] = d["_did_any"]
    elif spec in ("post_cred", "did_cred", "persistence_cred"):
        if spec == "persistence_cred":
            d = d[d["is_followup"]].copy()
            d["_elig"] = (d["followup_vi"].notna() & (d["followup_vi"] > 0)
                          & d["followup_yi"].notna())
        else:
            d = d[d["is_post"] & (~d["is_followup"])].copy()
            d["_elig"] = (d["_did_any"] if spec == "did_cred"
                          else d["post_vi"].notna() & (d["post_vi"] > 0) & d["post_yi"].notna())
        role, _ = cred_assignments(d[d["_elig"]], pd.Series(True, index=d[d["_elig"]].index))
        d["cred_role"] = d["_key"].map(role)
        d = d[d["cred_role"].notna()].copy()
    d = d[d["_elig"]].copy()
    if spec.startswith("did"):
        use_derived = d["did_vi"].notna() & (d["did_vi"] > 0) & d["did_yi"].notna()
        d["spec_yi"] = np.where(use_derived, d["did_yi"], d["prepost_yi"])
        d["spec_vi"] = np.where(use_derived, d["did_vi"], d["prepost_vi"])
        d["spec_src"] = np.where(use_derived, d["did_src"], d["prepost_src"])
    elif spec.startswith("persistence"):
        d["spec_yi"], d["spec_vi"], d["spec_src"] = (d["followup_yi"], d["followup_vi"],
                                                     d["followup_src"])
    else:
        d["spec_yi"], d["spec_vi"], d["spec_src"] = d["post_yi"], d["post_vi"], d["post_src"]
    # Standardised effects only (effect-type audit): a raw beta / log-odds /
    # regression coefficient is NOT poolable with d/g/z.  Derived sources
    # (cells/fields/harm) are standardised by construction; a reported yi/vi effect
    # is checked against its coded `effect_size_type_reported`.
    rep = (d["reported_type"] if "reported_type" in d.columns
           else pd.Series([""] * len(d)))
    cv = (d["conversion_text"] if "conversion_text" in d.columns
          else pd.Series([""] * len(d)))
    # an explicit bool dtype: an empty list would not work as a row mask below
    d["_std"] = pd.Series([SC.source_is_standardised(s, r, c)
                           for s, r, c in zip(d["spec_src"], rep, cv)],
                          index=d.index, dtype=bool)
    for _, r in d[~d["_std"]].iterrows():
        STD_DROPPED.append({"study_key": r.get("study_key"), "Study_ID": r.get("Study_ID"),
                            "dv_name": r.get("dv_name"), "dv_domain": r.get("dv_domain"),
                            "spec": spec, "source": r.get("spec_src"),
                            "effect_type_reported": r.get("reported_type"),
                            "conversion_text": r.get("conversion_text")})
    d = d[d["_std"]].drop(columns=["_std"]).copy()
    # one cell feeds a question once (the study's own row for that question wins)
    native = d["spans_pre_post"].astype(bool)
    if not spec.startswith("did"):
        native = ~(native | SC.starts_at_pretest(d))
    repeated = SC.borrowed_duplicates(d, native)
    if "row_id" in d.columns:
        DUPLICATE_ROWS[spec] = set(d.loc[repeated, "row_id"])
    d = d[~repeated].copy()
    d["spec"] = spec
    if "cred_role" not in d:
        d["cred_role"] = ""
    return d


# ------------------------------------------------------------------ exclusions ON/OFF
def apply_exclusions_off(d, spec, r=R_PRIMARY):
    """For each contrast try a harmonized re-derivation (no exclusion filters)."""
    ys, vs, srcs = [], [], []
    for key, grp in d.groupby("study_key", sort=False):
        data_ok = study_has_data(key)
        res = harm_offsets_study(key, grp, spec) if data_ok else {}
        for _, row in grp.iterrows():
            r0 = res.get((row["Study_ID"], row["contrast"]))
            if r0 is not None and not np.isnan(r0[0]):
                ys.append(r0[0]); vs.append(r0[1]); srcs.append(r0[2] + "|no-exclusions")
                continue
            tag = "paper_only" if not data_ok else "harmonized_unmatched"
            ys.append(row["spec_yi"]); vs.append(row["spec_vi"]); srcs.append(tag)
    d = d.copy()
    d["off_yi"], d["off_vi"], d["off_src"] = ys, vs, srcs
    return d


def primary_composite_frames(d0, stand_in=True):
    """Canonical primary/secondary split for one spec frame (W2-parity2).

    ``build_spec`` returns the coded frame carrying ``Study_ID`` but **no**
    ``experiment_id``; ``SC.build_primary_composite``'s default grouping key is
    ``(study_key, experiment_id, dv_domain)``, so without the key the experiment
    dimension is silently dropped and a ``separate_true`` / ``separate_false``
    pair is matched ACROSS experiments of the same study.  Normalizing the key
    here (and only here) makes the spec table, the publication-bias tables and
    the ``Results/metaanalysis.xlsx`` workbook pool exactly the same contrasts.

    Returns ``(prim_on, sec_on, log_on, st_on, prim_off, sec_off, log_off, st_off)``
    for the exclusions-ON (coded) and exclusions-OFF (re-derived) effect columns.
    ``stand_in=False`` leaves the one-sided stand-ins out of the primary frame (the
    sensitivity analysis without them, :func:`one_sided_sensitivity_results`).
    """
    if d0 is None or not len(d0):
        e = pd.DataFrame()
        return e, e, [], {}, e, e, [], {}
    if "experiment_id" not in d0.columns:
        d0 = d0.copy()
        d0["experiment_id"] = d0["Study_ID"]
    prim_on, sec_on, log_on, st_on = SC.build_primary_composite(
        d0, effect_col="spec_yi", var_col="spec_vi", src_col="spec_src", stand_in=stand_in)
    prim_off, sec_off, log_off, st_off = SC.build_primary_composite(
        d0, effect_col="off_yi", var_col="off_vi", src_col="off_src", stand_in=stand_in)
    return prim_on, sec_on, log_on, st_on, prim_off, sec_off, log_off, st_off


def _metric_of(src):
    s = str(src)
    if s in ("g", "d"):
        return s
    if s.endswith("->g"):
        return "g"
    if s == "means/sd" or s.startswith("cells:post") or s.startswith("fields:did") \
            or s.startswith("cells:did") or s.startswith("reported:prepost"):
        return "g"
    return "reported"


def _did_basis_of(src):
    s = str(src)
    if s.startswith("fields"):
        return "did_independent_arms"
    if "cells:did" in s:
        return "did_cells"
    if s.startswith("reported:prepost"):
        return "reported_prepost"
    return ""


def _r_of(src):
    s = str(src)
    return R_PRIMARY if (s.startswith("fields") or "cells:did" in s) else np.nan


def _pval(y, v):
    if not (np.isfinite(y) and np.isfinite(v) and v > 0):
        return np.nan
    return math.erfc(abs(y) / math.sqrt(v) / math.sqrt(2.0))


def tidy_long(df, spec, excl_mode, yi_col, vi_col, src_col):
    df = df.reset_index(drop=True)
    out = pd.DataFrame({
        "layer": "meta", "spec": spec, "exclusions": excl_mode,
        "study_key": df["study_key"], "experiment_id": df["Study_ID"],
        "contrast_id": df["study_key"].astype(str) + "|" + df["Study_ID"].astype(str)
        + "|" + df["contrast"].astype(str),
        "contrast": df["contrast"],
        "dv_name": df["dv_name"], "dv_domain": df["dv_domain"], "cred_role": df["cred_role"],
        "dv_polarity": df["dv_polarity"], "oriented": df["oriented"],
        "dv_family": df.get("dv_family", pd.Series([""] * len(df))),
        "component_side": df.get("component_side", pd.Series([""] * len(df))),
        "cluster_id": df.get("cluster_id", pd.Series([""] * len(df))),
        # a one-sided set standing in for the combined index of its comparison
        "one_sided": df.get("one_sided", pd.Series(False, index=df.index)).fillna(False).astype(bool),
        # how participants were assigned (record level; empty = not coded)
        "randomisation": df.get("randomisation", pd.Series("", index=df.index)).fillna("").astype(str),
        # a quality concern was noted on the record (a doubt the coding cannot express)
        "quality_concern": df.get("quality_concern", pd.Series(False, index=df.index)).fillna(False).astype(bool),
        # the research paradigm of the record (empty = not coded)
        "paradigm": df.get("paradigm", pd.Series("", index=df.index)).fillna("").astype(str),
        "derived_from_true": df.get("derived_from_true", pd.Series([""] * len(df))),
        "derived_from_false": df.get("derived_from_false", pd.Series([""] * len(df))),
        "effect_type_reported": df.get("reported_type", pd.Series([""] * len(df))),
        "timepoint_1": df["timepoint_1"], "timepoint": df["timepoint_1"],
        "reported_yi": df["reported_yi"], "reported_vi": df["reported_vi"],
        "yi": df[yi_col], "vi": df[vi_col], "var": df[vi_col], "sei": np.sqrt(df[vi_col]),
        "se": np.sqrt(df[vi_col]),
        "metric": df[src_col].map(_metric_of),
        "p_value": [_pval(y, v) for y, v in zip(df[yi_col], df[vi_col])],
        "fallback": np.where(df["cred_role"].astype(str) == "sharing_fallback",
                             "sharing_intention", ""),
        "did_basis": df[src_col].map(_did_basis_of),
        "source": df[src_col],
        "did_r_used": df[src_col].map(_r_of) if spec.startswith("did") else np.nan,
        # ``r_used`` is the canonical selector column (specs_api.select_spec_rows /
        # validate_fully_within read it).  Writing it here (W2-parity2) means both
        # the suite writer and the standalone ``build_meta_specs`` emit the unified
        # schema, and ``ensure_specs`` can detect a pre-unification file.
        "r_used": df[src_col].map(_r_of) if spec.startswith("did") else np.nan,
        "spans_pre_post": df["spans_pre_post"],
        "uncontrolled_within": df.get("uncontrolled_within", pd.Series(False, index=df.index)),
        "data_available": df["study_key"].map(study_has_data).astype(int),
        "restricted": df["dv_domain"].isin(DR.SUSCEPTIBILITY_DOMAINS),
        "exclusions_embedded": (~df[src_col].astype(str).str.contains("no-exclusions|harm:")).astype(int),
    })
    # Derived composite rows carry their own contrast_id (original id + |Dk); keep
    # it so a derived row never collides with the component it was built from.
    if "contrast_id" in df.columns:
        out["contrast_id"] = df["contrast_id"].where(
            df["contrast_id"].notna(), out["contrast_id"])
    return out


def iter_spec_frames(coded):
    """Yield the canonical spec frames, one per entry of ``SPECS`` (W2-parity2).

    Each item is ``(spec, d0, prim_on, sec_on, log_on, st_on, on, off,
    sec_off, log_off, st_off)`` where ``on``/``off`` are the tidy spec rows for
    exclusions ON/OFF.  This is the ONE meta-contrast derivation; ``main()``,
    :func:`write_meta_spec_table` and (through ``primary_composite_frames``) the
    ``Results/metaanalysis.xlsx`` workbook all read it, so the spec-based pool
    and the workbook can never drift apart again.
    """
    for spec in SPECS:
        d0 = build_spec(coded, spec)
        if len(d0) == 0:
            continue
        d0 = apply_exclusions_off(d0, spec)
        (prim_on, sec_on, log_on, st_on,
         prim_off, sec_off, log_off, st_off) = primary_composite_frames(d0)
        on = tidy_long(prim_on, spec, "ON", "spec_yi", "spec_vi", "spec_src")
        off = tidy_long(prim_off, spec, "OFF", "off_yi", "off_vi", "off_src")
        yield (spec, d0, prim_on, sec_on, log_on, st_on, on, off,
               sec_off, log_off, st_off)


def write_meta_spec_table(out=None, coded=None):
    """Write the canonical meta spec table to ``out`` (default ``temp/meta_specs.csv``).

    Shared by ``analysis_multiverse_meta.main()`` (same :func:`iter_spec_frames`
    derivation) and ``suite_common.build_meta_specs`` (the standalone
    ``ensure_specs`` rebuild).  Unlike ``main()`` it builds no figures/battery, so
    it is cheap enough to run from ``publication_bias.py``.

    Compatibility (fully-within switch contract): a coded pre->post change is the
    paper's reported DiD, so its ``source`` is labelled ``did:reported`` (the
    same label ``metaanalysis.py``'s fallback uses) and its ``r_used`` is set to
    the primary r; both are recorded in an extra ``r_used`` column alongside
    ``did_r_used``.  This does not touch any effect or variance.
    """
    out = out or TIDY_CSV
    did_excluded, missing_dropped = [], []
    if coded is None:
        coded, _sk, did_excluded, missing_dropped = load_contrasts(verbose=False, force=True)
    tidy_all, components_all, nondep_log, family_stats = [], [], [], []
    for (spec, d0, prim_on, sec_on, log_on, st_on, on, off,
         sec_off, log_off, st_off) in iter_spec_frames(coded):
        for c, mode, ecol, vcol, scol in ((sec_on, "ON", "spec_yi", "spec_vi", "spec_src"),
                                          (sec_off, "OFF", "off_yi", "off_vi", "off_src")):
            if len(c):
                components_all.append(tidy_long(c, spec, mode, ecol, vcol, scol))
        nondep_log += log_on + log_off
        family_stats.append({"spec": spec, **st_on})
        tidy_all += [on, off]
    tidy = pd.concat(tidy_all, ignore_index=True) if tidy_all else pd.DataFrame()
    if len(tidy):
        tidy["r_used"] = tidy.get("did_r_used", pd.Series(np.nan, index=tidy.index))
        rep = tidy["source"].astype(str).str.startswith("reported:prepost")
        tidy.loc[rep, "source"] = "did:reported"
        tidy.loc[rep, "r_used"] = R_PRIMARY
        tidy.loc[rep, "did_r_used"] = R_PRIMARY
        # Fully-within DiD rows: a single-arm record has no control arm, so the
        # exclusions-OFF path cannot re-derive and keeps the same reported pre->post
        # change (tagged harmonized_unmatched/paper_only).  Label it identically so
        # the fully-within switch contract holds on both ON and OFF rows.
        fw_did = (tidy["study_key"].astype(str).isin(FW_STUDY_KEYS)
                  & tidy["spec"].astype(str).str.startswith("did"))
        tidy.loc[fw_did, "source"] = "did:reported"
        tidy.loc[fw_did, "r_used"] = R_PRIMARY
        tidy.loc[fw_did, "did_r_used"] = R_PRIMARY
        # Carry a fully-within marker so select_spec_rows / publication_bias can
        # honour the switch on read (the builder skips fully-within studies only
        # under the default switch, but the specs are sometimes rebuilt under
        # opt-in; the column makes the filter robust to that).
        tidy["fully_within"] = False
        tidy.loc[fw_did | tidy["uncontrolled_within"].fillna(False).astype(bool),
                 "fully_within"] = True
        tidy = SC.derive_specs(tidy, "meta")
    comp = (pd.concat(components_all, ignore_index=True) if components_all
            else pd.DataFrame())
    if len(comp):
        comp.to_csv(os.path.join(TEMP, "meta_specs_components.csv"),
                    index=False, encoding="utf-8-sig")
    SC.write_nonredundancy_log(nondep_log)
    pd.DataFrame(family_stats).to_csv(
        os.path.join(TEMP, "meta_family_stats.csv"), index=False, encoding="utf-8-sig")
    # Diagnostic artifacts (mirror main()), so a standalone rebuild leaves the
    # same audit trail behind.
    if did_excluded:
        pd.DataFrame(did_excluded, columns=[
            "study_key", "Study_ID", "dv_name", "dv_domain", "effect_raw", "source", "reason"]
        ).to_csv(os.path.join(TEMP, "meta_did_excluded.csv"),
                 index=False, encoding="utf-8-sig")
    if missing_dropped:
        pd.DataFrame(missing_dropped).to_csv(
            os.path.join(TEMP, "meta_missing_reason_dropped.csv"),
            index=False, encoding="utf-8-sig")
    if METACOG_DROPPED:
        pd.DataFrame(METACOG_DROPPED).to_csv(
            os.path.join(TEMP, "meta_metacognition_strand.csv"),
            index=False, encoding="utf-8-sig")
    if STD_DROPPED:
        _sd = pd.DataFrame(STD_DROPPED).drop_duplicates(
            subset=["study_key", "Study_ID", "dv_name", "dv_domain"])
        _sd.to_csv(os.path.join(TEMP, "meta_nonstandardised_dropped.csv"),
                   index=False, encoding="utf-8-sig")
    if len(tidy):
        tidy.to_csv(out, index=False, encoding="utf-8-sig")
        SC.write_fully_within_marker(out)
    return tidy


# ------------------------------------------------------------------ moderator
def moderator_contrast(yi, vi, study, x, cluster=None):
    """Slope of a one-moderator meta-regression (owner decision 2026-12-20: three-level).

    Three-level REML meta-regression on the contrasts - contrasts in experiments
    (``cluster``, the study when omitted) in studies, the dependence structure of the
    multilevel headline (``three_level_re``) - with model-based SE, z test and normal 95% CI
    (``stat_core.three_level_difference``)."""
    yi, vi, study, x = map(np.asarray, (yi, vi, study, x))
    cluster = study if cluster is None else np.asarray(cluster)
    m = np.isfinite(yi.astype(float)) & np.isfinite(vi.astype(float)) & (vi.astype(float) > 0) \
        & np.isfinite(x.astype(float))
    yi, vi, study, x, cluster = yi[m], vi[m], study[m], x[m], cluster[m]
    if len(yi) < 4 or len(set(x)) < 2:
        return None
    r = SC._sc.three_level_difference(yi.astype(float), vi.astype(float),
                                  [str(c) for c in cluster], [str(s) for s in study],
                                  x.astype(float))
    if r is None:
        return None
    return dict(coef=r["est"], se=r["se"], lo=r["lo"], hi=r["hi"], p=r["p"], z=r["z"],
                k=int(r["k"]), n_studies=int(r["n_studies"]), model=r["model"],
                tau2_study=r["tau2_study"], tau2_experiment=r["tau2_cluster"],
                tau2_contrast=r["tau2_effect"])


def subgroup(yi, vi, study, cluster, mask):
    yi, vi, study = np.asarray(yi)[mask], np.asarray(vi)[mask], np.asarray(study)[mask]
    cluster = np.asarray(cluster)[mask]
    return pool(yi, vi, study, "subgroup", cluster)


# ------------------------------------------------------------------ publication bias
def egger(yi, vi):
    import statsmodels.api as sm
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    if len(yi) < 3:
        return None
    se = np.sqrt(vi)
    snd = yi / se
    prec = 1 / se
    try:
        fit = sm.WLS(snd, sm.add_constant(prec), weights=1 / vi).fit()
        return dict(k=len(yi), intercept=fit.params[0], se=fit.bse[0],
                    t=fit.tvalues[0], p=fit.pvalues[0],
                    slope=fit.params[1])
    except Exception:
        return None


def pet_peese(yi, vi):
    import statsmodels.api as sm
    yi, vi = np.asarray(yi, float), np.asarray(vi, float)
    m = np.isfinite(yi) & np.isfinite(vi) & (vi > 0)
    yi, vi = yi[m], vi[m]
    if len(yi) < 3:
        return None
    se = np.sqrt(vi)
    pet = sm.WLS(yi, sm.add_constant(se), weights=1 / vi).fit()
    peese = sm.WLS(yi, sm.add_constant(vi), weights=1 / vi).fit()
    return dict(k=len(yi),
                pet_int=pet.params[0], pet_se=pet.bse[0], pet_p=pet.pvalues[0], pet_slope=pet.params[1],
                peese_int=peese.params[0], peese_se=peese.bse[0], peese_p=peese.pvalues[0],
                peese_slope=peese.params[1],
                prefer="PEESE" if pet.pvalues[0] < 0.05 else "PET")


def trim_fill(yi, vi, max_iter=200):
    """Trim-and-fill with the L0-style linear rank estimator (Duval & Tweedie 2000).

    Direction: reflect the effect sizes so the potentially suppressed side is the left
    (missing studies are assumed on the side opposite the pooled estimate).  At each
    iteration the ``k0`` largest effects are trimmed, the random-effects estimate ``theta``
    of the remainder is recomputed, and the linear rank count
    ``L0 = #{kept : y < theta} - (n - k0)/2`` gives the next ``k0``.  On convergence the
    ``k0`` largest observed studies are mirrored about ``theta`` (``y' = 2*theta - y``) and
    the augmented set is re-pooled.  Validated on symmetric (k0 = 0) and truncated
    simulated funnels; a sensitivity analysis, not a definitive correction.
    """
    y = np.asarray(yi, float)
    v = np.asarray(vi, float)
    m = np.isfinite(y) & np.isfinite(v) & (v > 0)
    y, v = y[m], v[m]
    n = len(y)
    if n < 4:
        return None

    orig = dl_random(y, v)["est"]
    reflect = bool(orig < 0)
    z = -y if reflect else y.copy()
    order = np.argsort(z)
    z, vz = z[order], v[order]
    k0 = 0
    for _ in range(max_iter):
        kept = z[:n - k0] if 0 < k0 < n else z
        theta = dl_random(kept, vz[:n - k0] if 0 < k0 < n else vz)["est"]
        if not np.isfinite(theta):
            break
        Ln = int(np.sum(kept < theta))
        k0_new = int(round(Ln - (n - k0) / 2.0))
        k0_new = max(0, min(k0_new, n - 2))
        if k0_new == k0:
            break
        k0 = k0_new
    if k0 > 0:
        theta = dl_random(z[:n - k0], vz[:n - k0])["est"]
        mirror = z[n - k0:]
        zf = np.concatenate([z, 2 * theta - mirror])
        vf = np.concatenate([vz, vz[n - k0:]])
    else:
        theta = dl_random(z, vz)["est"]
        zf, vf = z, vz
    adj_y = -zf if reflect else zf
    return dict(k_obs=int(n), k0=int(k0), orig_est=orig,
                adj_est=dl_random(adj_y, vf)["est"],
                side=("right" if reflect else "left"),
                fill_y=list((-zf if reflect else zf)[n:].astype(float)),
                fill_v=list(np.asarray(vf)[n:].astype(float)),
                all_y=list(np.asarray(adj_y, float)), all_v=list(np.asarray(vf, float)))


def leave_one_out(df, col_y="yi", col_v="vi", by="contrast"):
    """Pooled estimate omitting each contrast (and each study) in turn."""
    rows = []
    y, v, s = df[col_y].to_numpy(float), df[col_v].to_numpy(float), df["study_key"].to_numpy()
    full = dl_random(y, v)
    n = len(df)
    for i in range(n):
        idx = np.arange(n) != i
        r = dl_random(y[idx], v[idx])
        rows.append({"unit": f"{df['study_key'].iloc[i]} #{df['contrast'].iloc[i]}",
                     "study_key": df["study_key"].iloc[i], "omitted_est": r["est"],
                     "omitted_lo": r["lo"], "omitted_hi": r["hi"],
                     "delta": r["est"] - full["est"]})
    st = []
    for g in sorted(set(s)):
        idx = s != g
        r = dl_random(y[idx], v[idx])
        st.append({"unit": g, "omitted_est": r["est"], "omitted_lo": r["lo"],
                   "omitted_hi": r["hi"], "delta": r["est"] - full["est"]})
    loo = pd.DataFrame(rows + st)
    if len(loo):
        lim = 2 * full["se"] if np.isfinite(full["se"]) else np.inf
        loo["influential"] = np.abs(loo["delta"]) > lim
    return full, loo


# ------------------------------------------------------------------ graphics
def _save(fig, name):
    import matplotlib
    matplotlib.use("Agg")
    png = os.path.join(FIG, name + ".png")
    pdf = os.path.join(FIG, name + ".pdf")
    fig.savefig(png, dpi=300, bbox_inches="tight")
    fig.savefig(pdf, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)


def forest_plot(res, per_domain, title, name, spec=None):
    """Overall + per-domain forest.  ``per_domain`` keys may be ``domain:<token>`` (read as
    the domain's table label); ``title`` is the human question, ``spec`` adds its wording."""
    items = sorted(((FS.domain_label(k), r["est"], r["lo"], r["hi"], r.get("k"))
                    for k, r in per_domain.items()), key=lambda t: t[1])
    ov = {**res, "label": "All contrasts"}
    sub = FS.title_line("meta", spec or "", res.get("k"), res.get("est"), res.get("lo"),
                        res.get("hi"), estimator="single-level (DL)")[1]
    fig = FS.forest_figure(items, ov, title, sub, "Effect (95% CI; higher = more desirable)",
                           panel_title="By outcome domain")
    _save(fig, name)


def funnel_plot(yi, vi, egg, title, name):
    import matplotlib.pyplot as plt
    yi, se = np.asarray(yi, float), np.sqrt(np.asarray(vi, float))
    m = np.isfinite(yi) & np.isfinite(se)
    yi, se = yi[m], se[m]
    r = dl_random(yi, se ** 2)
    fig, ax = plt.subplots(figsize=(6, 5))
    ax.scatter(yi, se, s=14, alpha=0.5, color="#2166ac")
    ax.axvline(r["est"], color="#b2182b", lw=1)
    if len(yi) > 2:
        lo_se = np.linspace(0, max(se) if len(se) else 1, 50)
        ax.plot(r["est"] - 1.96 * np.sqrt(lo_se ** 2 + r["tau2"]), lo_se, color="grey", ls="--", lw=0.8)
        ax.plot(r["est"] + 1.96 * np.sqrt(lo_se ** 2 + r["tau2"]), lo_se, color="grey", ls="--", lw=0.8)
    if egg:
        xs = np.linspace(min(yi), max(yi), 10)
        # Egger line in y/SE space is not directly plottable; draw PET-style line instead
        ax.set_title(f"{title}\nEgger intercept {egg['intercept']:.2f} (p = {egg['p']:.3f}) · "
                     f"{r['k']:,} contrasts", fontsize=9)
    else:
        ax.set_title(f"{title}\n{r['k']:,} contrasts", fontsize=9)
    ax.invert_yaxis()
    ax.set_xlabel("effect"); ax.set_ylabel("SE")
    ax.grid(alpha=0.25)
    _save(fig, name)


def petpeese_plot(yi, vi, title, name):
    import matplotlib.pyplot as plt
    yi, se = np.asarray(yi, float), np.sqrt(np.asarray(vi, float))
    m = np.isfinite(yi) & np.isfinite(se)
    yi, se = yi[m], se[m]
    fig, ax = plt.subplots(figsize=(6, 5))
    ax.scatter(se, yi, s=14, alpha=0.5, color="#2166ac")
    if len(se) > 2:
        xs = np.linspace(0, max(se), 50)
        pp = pet_peese(yi, se ** 2)
        if pp:
            ax.plot(xs, pp["pet_int"] + pp["pet_slope"] * xs, color="#d95f02", lw=1.2, label="PET")
            ax.plot(xs, pp["peese_int"] + pp["peese_slope"] * xs ** 2, color="#1b9e77", lw=1.2, label="PEESE")
            ax.legend(fontsize=8)
    ax.axhline(0, color="grey", lw=0.8, ls="--")
    ax.set_xlabel("SE"); ax.set_ylabel("effect")
    ax.set_title(title, fontsize=10)
    ax.grid(alpha=0.25)
    _save(fig, name)


def loo_plot(loo, full, title, name):
    import matplotlib.pyplot as plt
    d = loo.copy()
    if len(d):
        # study-level rows only, capped to the 40 most influential (readability)
        d = d[d["unit"] == d["study_key"]].copy()
        d = d.reindex(d["delta"].abs().sort_values(ascending=False).index).head(40)
        d = d.sort_values("delta")
    fig, ax = plt.subplots(figsize=(7, max(3, 0.25 * len(d) + 1)))
    yy = np.arange(len(d))
    ax.errorbar(d["omitted_est"], yy,
                xerr=[d["omitted_est"] - d["omitted_lo"], d["omitted_hi"] - d["omitted_est"]],
                fmt="o", ms=3, color="#2166ac", ecolor="#bbb")
    ax.axvline(full["est"], color="#b2182b", lw=1, label="full")
    ax.set_yticks([]); ax.set_xlabel("leave-one-study-out pooled estimate")
    ax.set_title(title + " (top-40 studies by |change|)", fontsize=10)
    ax.grid(axis="x", alpha=0.25)
    _save(fig, name)


def moderator_plot(mod, sub_avail, sub_paper, title, name):
    import matplotlib.pyplot as plt
    items = [(FS.human(lab), r["est"], r["lo"], r["hi"], r.get("k"))
             for lab, r in (("data_available", sub_avail), ("paper_only", sub_paper))
             if r]
    txt = (f"difference, primary data minus paper only: {mod['coef']:.2f} "
           f"[{mod['lo']:.2f}, {mod['hi']:.2f}], p = {mod['p']:.3f}"
           if mod else "moderator not estimable")
    fig = FS.forest_figure(items, None, f"Primary data available vs paper only · {title}", txt,
                           "Effect (95% CI)")
    _save(fig, name)


# ------------------------------------------------------------------ outputs
def _nonempty(df, col="note"):
    if df is None or (hasattr(df, "empty") and df.empty):
        return pd.DataFrame({col: ["(none)"]})
    return df


def write_suite_workbook(sheets):
    """Merge our meta sheets into analysis_suite.xlsx, preserving any other session's sheets."""
    existing = {}
    if os.path.isfile(SUITE_XLSX):
        try:
            xl = pd.ExcelFile(SUITE_XLSX)
            for name in xl.sheet_names:
                if name not in sheets:
                    existing[name] = xl.parse(name)
        except Exception:
            existing = {}
    merged = {**existing, **sheets}
    with pd.ExcelWriter(SUITE_XLSX, engine="openpyxl") as xl:
        for name, df in merged.items():
            _nonempty(df).to_excel(xl, sheet_name=name[:31], index=False)
    print(f"  wrote {SUITE_XLSX} ({len(merged)} sheets)")


def append_meta_workbook(sheets):
    """Add/replace our `Suite_*` sheets in metaanalysis.xlsx, preserving every other sheet.

    We own only the `Suite_*` sheets, so they are always refreshed (the 15-minute guard would
    otherwise pin them to a stale run); the write is skipped if the workbook cannot be opened.
    """
    from openpyxl import load_workbook
    from openpyxl.utils.dataframe import dataframe_to_rows
    if not os.path.isfile(META_XLSX):
        print("  (metaanalysis.xlsx absent; skipped suite sheets)")
        return
    try:
        wb = load_workbook(META_XLSX)
    except Exception as e:
        print("  (metaanalysis.xlsx busy/unreadable; skipped suite sheets:", e, ")")
        return
    for name, df in sheets.items():
        nm = name[:31]
        if nm in wb.sheetnames:
            del wb[nm]
        ws = wb.create_sheet(nm)
        for row in dataframe_to_rows(_nonempty(df), index=False, header=True):
            ws.append(row)
    try:
        wb.save(META_XLSX)
        print("  refreshed suite sheets in", META_XLSX)
    except Exception as e:
        print("  (metaanalysis.xlsx not writable; skipped suite sheets:", e, ")")


def md_table(df):
    """Markdown pipe table without a tabulate dependency."""
    if df is None or df.empty:
        return "_(none)_"
    d = df.copy()
    for c in d.columns:
        d[c] = d[c].map(lambda v: f"{v:.4f}" if isinstance(v, (float, np.floating))
                        and np.isfinite(v) else str(v))
    cols = [str(c) for c in d.columns]
    lines = ["| " + " | ".join(cols) + " |",
             "| " + " | ".join("---" for _ in cols) + " |"]
    for _, r in d.iterrows():
        lines.append("| " + " | ".join(str(r[c]) for c in d.columns) + " |")
    return "\n".join(lines)


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: F401

    SC.include_fully_within_cli()
    CT.include_transfer_cli()
    CT.prefer_parts_cli()
    SC.announce_fully_within("meta-layer multiverse")
    print("== meta-layer multiverse ==")
    coded, skipped, did_excluded, missing_dropped = load_contrasts()
    AL.reset("analysis_multiverse_meta")
    _refused = refusals(coded)
    log_refusals(_refused, "analysis_multiverse_meta")
    print(f"  refused rows: {len(_refused)} (question x row) -> Results/analysis_log.jsonl "
          f"kind=rows_refused")
    if len(coded) == 0:
        print("no coded contrasts; aborting")
        return 1
    if did_excluded:
        pd.DataFrame(did_excluded, columns=[
            "study_key", "Study_ID", "dv_name", "dv_domain", "effect_raw", "source", "reason"]
        ).to_csv(os.path.join(TEMP, "meta_did_excluded.csv"), index=False, encoding="utf-8-sig")
        print(f"  DiD guard: {len(did_excluded)} contrasts excluded -> temp/meta_did_excluded.csv")
    if missing_dropped:
        pd.DataFrame(missing_dropped).to_csv(
            os.path.join(TEMP, "meta_missing_reason_dropped.csv"),
            index=False, encoding="utf-8-sig")
        print(f"  missing_metrics_reason: {len(missing_dropped)} eligible contrasts excluded from pooling")
    if METACOG_DROPPED:
        pd.DataFrame(METACOG_DROPPED).to_csv(
            os.path.join(TEMP, "meta_metacognition_strand.csv"),
            index=False, encoding="utf-8-sig")
        print(f"  confidence/metacognition: {len(METACOG_DROPPED)} eligible contrasts "
              f"routed to the separate strand")

    results_rows, moderator_rows, egger_rows, pp_rows, tf_rows, cov_rows = [], [], [], [], [], []
    tidy_all, loo_all = [], []
    components_all, nondep_log, family_stats = [], [], []
    spec_frames = {}

    # PI-corrected family rule (DEPENDENT_EFFECTS / Option C): PRIMARY = the
    # composite (constructed from the coded separate_true/separate_false pair
    # whenever both are available, else the directly reported composite);
    # SECONDARY = the separate true/false strand.  A composite is never pooled
    # with its components.  ON and OFF are built separately because they use
    # different effect columns.  ``iter_spec_frames`` is the shared canonical
    # derivation (W2-parity2).
    for (spec, d0, prim_on, sec_on, log_on, st_on, on, off,
         sec_off, log_off, st_off) in iter_spec_frames(coded):
        for c, mode, ecol, vcol, scol in ((sec_on, "ON", "spec_yi", "spec_vi", "spec_src"),
                                          (sec_off, "OFF", "off_yi", "off_vi", "off_src")):
            if len(c):
                components_all.append(tidy_long(c, spec, mode, ecol, vcol, scol))
        nondep_log += log_on + log_off
        family_stats.append({"spec": spec, **st_on})
        spec_frames[spec] = (d0, on, off)
        tidy_all += [on, off]

        for mode, tab, ycol, vcol in (("ON", on, "yi", "vi"), ("OFF", off, "yi", "vi")):
            for scope, mask in (("unrestricted", pd.Series(True, index=tab.index)),
                                ("restricted", tab["restricted"])):
                sub = tab[mask]
                if len(sub) == 0:
                    continue
                r = pool(sub[ycol], sub[vcol], sub["study_key"], scope, sub.get("cluster_id"))
                row = {"layer": "meta", "spec": spec, "exclusions": mode, "scope": scope,
                       **r}
                results_rows.append(row)
            # moderator + publication bias on the spec's full (unrestricted) set
            tab2 = tab.copy()
            tab2["moderator"] = tab2["data_available"].astype(int)
            if tab2["moderator"].nunique() > 1:
                mod = moderator_contrast(tab2[ycol], tab2[vcol], tab2["study_key"], tab2["moderator"],
                                         tab2.get("cluster_id"))
                sa = subgroup(tab2[ycol], tab2[vcol], tab2["study_key"], tab2["cluster_id"],
                              tab2["moderator"].to_numpy() == 1)
                sp = subgroup(tab2[ycol], tab2[vcol], tab2["study_key"], tab2["cluster_id"],
                              tab2["moderator"].to_numpy() == 0)
                if mod:
                    moderator_rows.append({"layer": "meta", "spec": spec, "exclusions": mode, **mod,
                                           "data_available_est": sa["est"], "data_available_k": sa["k"],
                                           "paper_only_est": sp["est"], "paper_only_k": sp["k"]})
                if mode == "ON":
                    moderator_plot(mod, sa, sp, FS.spec_label(spec), f"moderator_{spec}")
            yv = pd.to_numeric(tab2[ycol], errors="coerce")
            vv = pd.to_numeric(tab2[vcol], errors="coerce")
            eg = egger(yv, vv)
            if eg:
                egger_rows.append({"layer": "meta", "spec": spec, "exclusions": mode, **eg})
            pp = pet_peese(yv, vv)
            if pp:
                pp_rows.append({"layer": "meta", "spec": spec, "exclusions": mode, **pp})
                if mode == "ON":
                    petpeese_plot(yv, vv, f"PET and PEESE · {FS.spec_label(spec)}", f"petpeese_{spec}")
            if mode == "ON":
                try:
                    tf = trim_fill(yv, vv)
                except Exception as e:
                    print("    trim-fill failed", spec, e)
                    tf = None
                if tf:
                    tf_rows.append({"layer": "meta", "spec": spec, "exclusions": mode,
                                    "k_obs": tf["k_obs"], "k0_missing": tf["k0"],
                                    "side": tf["side"], "orig_est": tf["orig_est"],
                                    "adjusted_est": tf["adj_est"]})
                full, loo = leave_one_out(tab2)
                loo.insert(0, "spec", spec)
                loo.insert(0, "exclusions", mode)
                loo.insert(0, "layer", "meta")
                loo_all.append(loo)
                loo_plot(loo, full, f"Leave-one-study-out · {FS.spec_label(spec)}", f"loo_{spec}")
                # per-domain forest
                per_dom = {}
                for dom, g in tab2.groupby("dv_domain"):
                    if len(g):
                        per_dom[f"domain:{dom}"] = dl_random(pd.to_numeric(g[ycol], errors="coerce"),
                                                             pd.to_numeric(g[vcol], errors="coerce"))
                fullr = dl_random(yv, vv)
                forest_plot(fullr, per_dom, FS.spec_label(spec), f"forest_{spec}", spec=spec)
                funnel_plot(yv, vv, eg, f"Funnel plot · {FS.spec_label(spec)}", f"funnel_{spec}")
            if mode == "OFF":
                # exclusions ON vs OFF forest
                pass

        # exclusions ON vs OFF forest
        ex_items = []
        for lab, tab, yc, vc in (("on", on, "yi", "vi"), ("off", off, "yi", "vi")):
            yy = pd.to_numeric(tab[yc], errors="coerce")
            vv_ = pd.to_numeric(tab[vc], errors="coerce")
            r = dl_random(yy, vv_)
            ex_items.append((FS.EXCLUSIONS_LABEL[lab], r["est"], r["lo"], r["hi"], r["k"]))
        fig = FS.forest_figure(ex_items, None, f"Author exclusions applied vs ignored · {FS.spec_label(spec)}",
                               "single-level random effects (DL)", "Effect (95% CI)")
        _save(fig, f"exclusions_onoff_{spec}")

        # exclusions coverage
        cov = off.groupby("source").size().reset_index(name="n")
        cov.insert(0, "exclusions", "OFF"); cov.insert(0, "spec", spec); cov.insert(0, "layer", "meta")
        cov_rows.append(cov)

    # Components sensitivity/specificity strand (never pooled with the primary
    # composites) and the suppressed-contrast audit.
    components = (pd.concat(components_all, ignore_index=True) if components_all
                  else pd.DataFrame())
    if len(components):
        components.to_csv(os.path.join(TEMP, "meta_specs_components.csv"),
                          index=False, encoding="utf-8-sig")
    SC.write_nonredundancy_log(nondep_log)
    pd.DataFrame(family_stats).to_csv(os.path.join(TEMP, "meta_family_stats.csv"),
                                      index=False, encoding="utf-8-sig")
    print(f"  family rule: {sum(s.get('derived_composite_pairs', 0) for s in family_stats)} "
          f"derived composites; components strand rows: {len(components)}")
    if STD_DROPPED:
        _sd = pd.DataFrame(STD_DROPPED).drop_duplicates(
            subset=["study_key", "Study_ID", "dv_name", "dv_domain"])
        _sd.to_csv(os.path.join(TEMP, "meta_nonstandardised_dropped.csv"),
                   index=False, encoding="utf-8-sig")
        print(f"  standardised-effects guard: {len(_sd)} distinct contrasts dropped "
              f"(raw beta/log-odds/non-standardised)")

    tidy = pd.concat(tidy_all, ignore_index=True)
    # Materialise the derived `all` specifications (didpost_* / fupost_*) so the
    # consolidated workbook / figures have them (same rule as the coding app).
    tidy = SC.derive_specs(tidy, "meta")
    tidy.to_csv(TIDY_CSV, index=False, encoding="utf-8-sig")
    SC.write_fully_within_marker(TIDY_CSV)
    print(f"  wrote {TIDY_CSV} ({len(tidy)} rows)")

    results = pd.DataFrame(results_rows)
    moderator = pd.DataFrame(moderator_rows)
    egger_df = pd.DataFrame(egger_rows)
    pp_df = pd.DataFrame(pp_rows)
    tf_df = pd.DataFrame(tf_rows)
    cov_df = pd.concat(cov_rows, ignore_index=True) if cov_rows else pd.DataFrame()
    loo_df = pd.concat(loo_all, ignore_index=True) if loo_all else pd.DataFrame()

    # side-by-side forest of all specs (immediate posttest, persistence, DiD)
    specs_present = [s for s in SPECS if s in spec_frames]
    spec_items = []
    for spec in specs_present:
        on = spec_frames[spec][1]
        r = dl_random(on["yi"], on["vi"])
        spec_items.append((FS.spec_label(spec), r["est"], r["lo"], r["hi"], r["k"]))
    fig = FS.forest_figure(spec_items, None, "Every specification (reported effects)",
                           "author exclusions applied · single-level random effects (DL)",
                           "Effect (95% CI)", wrap_width=40)
    _save(fig, "forest_four_specs")

    # domain forest (susceptibility domains)
    post = spec_frames.get("post_all", (None, None, None))[1]
    dom_items = []
    if post is not None:
        for dom in DR.SUSCEPTIBILITY_DOMAINS:
            g = post[post["dv_domain"] == dom]
            if len(g):
                r = dl_random(g["yi"], g["vi"])
                dom_items.append((FS.domain_label(dom), r["est"], r["lo"], r["hi"], r["k"]))
    fig = FS.forest_figure(dom_items, None, f"Susceptibility domains · {FS.spec_label('post_all')}",
                           "author exclusions applied · single-level random effects (DL)",
                           "Effect (95% CI)")
    _save(fig, "forest_domains")

    sheets = {
        "Specs_Summary": results,
        "Effects": tidy,
        "Moderator": moderator,
        "Egger": egger_df,
        "PET_PEESE": pp_df,
        "TrimFill": tf_df,
        "LeaveOneOut": loo_df[loo_df.get("influential", False) == True]
        if len(loo_df) and "influential" in loo_df else loo_df,
        "Exclusions_Coverage": cov_df,
        "Components_Strand": components,
        "Family_Stats": pd.DataFrame(family_stats),
        "Metacognition_Strand": pd.DataFrame(METACOG_DROPPED),
        "Nonstandardised_Dropped": pd.DataFrame(STD_DROPPED),
    }
    # r sensitivity (did specs)
    r_rows = []
    for spec in ("did_all", "did_cred"):
        if spec not in spec_frames:
            continue
        d0 = spec_frames[spec][0]
        for r in R_SENS:
            ycol = f"did_yi_{int(r*100)}" if r != R_PRIMARY else "did_yi"
            vcol = f"did_vi_{int(r*100)}" if r != R_PRIMARY else "did_vi"
            # derived DiD at this r, else the reported pre-post effect (r-independent)
            dy = d0[ycol].where(d0[ycol].notna(), d0["prepost_yi"])
            dv = d0[vcol].where(d0[vcol].notna(), d0["prepost_vi"])
            dd = d0[(dy.notna()) & (dv > 0)].copy()
            dd["_y"], dd["_v"] = dy[(dy.notna()) & (dv > 0)], dv[(dy.notna()) & (dv > 0)]
            if "cred_role" in dd:
                dd = dd[dd["cred_role"].notna()]
            if len(dd):
                # same family rule as the main pool: composite primary, components secondary
                dd, _, _, _ = SC.build_primary_composite(dd, effect_col="_y", var_col="_v")
            if len(dd):
                rr = pool(dd["_y"], dd["_v"], dd["study_key"], "unrestricted",
                          dd.get("cluster_id"))
                r_rows.append({"layer": "meta", "spec": spec, "r": r,
                               "k": rr["k"], "est": rr["est"], "lo": rr["lo"], "hi": rr["hi"],
                               "tau2": rr["tau2"], "i2": rr["i2"]})
    sheets["r_sensitivity"] = pd.DataFrame(r_rows)
    sheets["one_sided_sensitivity"] = pd.DataFrame(one_sided_sensitivity_results(coded))
    sheets["non_randomised_sensitivity"] = pd.DataFrame(non_randomised_sensitivity_results(coded))
    sheets["quality_sensitivity"] = pd.DataFrame(quality_sensitivity_results(coded))
    sheets["family_sensitivity"] = pd.DataFrame(family_sensitivity_results(coded))

    # credibility fallbacks table
    fb = []
    for spec in SPECS:
        if spec not in spec_frames:
            continue
        on = spec_frames[spec][1]
        if "cred_role" not in on or not on["cred_role"].isin(["sharing_fallback"]).any():
            continue
        for _, r in on[on["cred_role"] == "sharing_fallback"].iterrows():
            fb.append({"spec": spec, "study_key": r["study_key"], "Study_ID": r["experiment_id"],
                       "contrast": r["contrast"], "dv_name": r["dv_name"],
                       "dv_domain": r["dv_domain"], "role": "sharing_fallback"})
    sheets["Credibility_Fallbacks"] = pd.DataFrame(fb)

    write_suite_workbook(sheets)
    append_meta_workbook({f"Suite_{k}": v for k, v in sheets.items()
                          if k in ("Specs_Summary", "Effects")})

    write_note(results, moderator, egger_df, pp_df, tf_df, cov_df, tidy, skipped, did_excluded)
    print("\n== results (meta) ==")
    print(results.to_string(index=False))
    print("\nmoderator:")
    print(moderator.to_string(index=False) if len(moderator) else "  (none)")
    print("\nnote:", NOTE_MD)
    return 0


META_START = "<!-- META-SECTION:START -->"
META_END = "<!-- META-SECTION:END -->"


def write_note(results, moderator, egger_df, pp_df, tf_df, cov_df, tidy, skipped, did_excluded):
    lines = []
    lines.append(f"_Generated {time.strftime('%Y-%m-%d %H:%M')} by "
                 "`Scripts/analysis_multiverse_meta.py`._\n")
    lines.append("This is the **meta (reported-effects)** section of `ANALYSIS_SUITE_SPEC.md`; the "
                 "signal-detection (SDT) section is produced by the SDT-layer session.\n")
    lines.append("## Definitions\n")
    lines.append("- **Unit**: one eligible coded contrast (`eligible_primary == 1`); contrasts are "
                 "nested in studies.\n")
    lines.append("- **post_all / post_cred**: the immediate-post contrast (follow-ups excluded). "
                 "The effect is the coded/reported effect, or a Hedges' g derived from posttest "
                 "cell means when the coded effect is missing.\n")
    lines.append("- **persistence_all / persistence_cred**: follow-up only. The same effect rule "
                 "as the posttest, applied at the follow-up timepoint. Never pooled with the "
                 "immediate posttest.\n")
    lines.append(f"- **did_all / did_cred**: `(post_IG - pre_IG) - (post_CG - pre_CG)`, "
                 f"standardised by the pooled pretest SD, requiring a pretest and an immediate "
                 f"posttest. Pre-post correlation r = {R_PRIMARY:.2f} primary; "
                 f"r = 0.30 / 0.70 sensitivity (see `r_sensitivity`).\n")
    lines.append("- **Baselines**: pretest rows are never outcomes; they enter only the DiD.\n")
    lines.append("- **Polarity**: every effect is oriented so positive = more desirable, using the "
                 "coded `dv_polarity` (1 = higher is better, 0 = higher is worse); reported effects "
                 "are multiplied by the sign and derived-from-descriptives effects are already "
                 "oriented. The unoriented reported value is kept in `reported_yi`; contrasts with "
                 "unknown polarity are flagged `oriented = 0`.\n")
    lines.append("- **Models (dependence-aware, Option C)**: every pooled cell reports the "
                 "plain one-level DerSimonian–Laird estimate (`dl_*`, the previous model, kept as "
                 "the comparison column), a **multilevel** random-effects model (`three_*`: effects "
                 "within experiments within studies, REML, with `tau2_study`, `tau2_cluster` "
                 "(experiments of one study) and `tau2_effect` (contrasts of one experiment)), "
                 "and **robust variance estimation** (`rve_*`, correlated-effects weights, CR2 with "
                 "Satterthwaite df) clustered by **study**, at rho = 0.5 and rho = 0.8 "
                 "(`rve_rho80_*`); rho enters only the between-study tau2. The multilevel model's "
                 "experiment level is `cluster_id` (study x experiment x shared control arm). "
                 "`max_weight_share_dl` is the weight share of the largest experiment cluster and "
                 "`max_weight_share_rve` that of the largest study, per spec x domain, so a single "
                 "large source (e.g. Biddlestone et al. 2026) can be shown not to dominate.\n")
    lines.append("- **Family rule (primary composite / secondary components)**: the meta layer and "
                 "the SDT re-analysis are separate products and are never mixed. In the meta layer "
                 "the primary pool is the **composite**: when a cell codes both `separate_true` and "
                 "`separate_false` effects the composite is constructed from them as "
                 "`effect_true_oriented + effect_false_oriented` (variance = sum of the two "
                 "variances; the positive within-person covariance is unavailable, so this is "
                 "conservative), and a directly reported composite in the same cell is demoted; "
                 "when the pair is unavailable the directly reported composite is used; `other` "
                 "DVs always stay primary. Every `separate_*` effect is routed to the "
                 "`Components_Strand` sheet (sensitivity/specificity), where the Biddlestone "
                 "non-manipulative backfire stays visible, and is never pooled with a composite. "
                 "The suppressed-contrast audit is `Scripts/NONREDUNDANCY_SUPPRESSED.csv`.\n")
    lines.append(f"- **Skipped** {len(skipped)} extraction files changed in the last 15 min.\n")
    lines.append(f"- **DiD quality guard**: {len(did_excluded)} contrasts with "
                 f"|standardised DiD| > {DID_ABS_MAX} were dropped (coded SDs behaving like SEs) "
                 f"and listed in `temp/meta_did_excluded.csv`.\n")
    lines.append("## Effects per spec (meta layer)\n")
    if len(results):
        cols = ["spec", "exclusions", "scope", "k", "est", "lo", "hi", "i2",
                "two_level_est", "two_level_lo", "two_level_hi", "cr_se", "cr_lo", "cr_hi"]
        lines.append(md_table(results[[c for c in cols if c in results]]))
    lines.append("\n## Credibility fallbacks (sharing_intention used where no credibility contrast)\n")
    fb = [r for r in tidy.to_dict("records") if r.get("cred_role") == "sharing_fallback"]
    lines.append(f"Fallback contrasts: **{len(fb)}** across "
                 f"{len(set(r['study_key'] for r in fb))} studies.\n")
    lines.append("## Exclusions ON vs OFF\n")
    if len(cov_df):
        cov = cov_df.copy()
        cov["category"] = cov["source"].astype(str).map(
            lambda s: "harmonized_rederived" if s.startswith("harm:") else s)
        cov_agg = (cov.groupby(["spec", "exclusions", "category"], as_index=False)["n"].sum())
        red = int(cov.loc[cov["category"] == "harmonized_rederived", "n"].sum())
        lines.append(f"- Harmonized re-derivations (no exclusion filters): **{red}** contrast-runs.\n"
                     f"- `paper_only`: no usable data, coded effect retained (author sample embedded).\n"
                     f"- `harmonized_unmatched`: data exist but no confident DV match, coded effect "
                     f"retained.\n")
        lines.append(md_table(cov_agg))
    lines.append("\n## Moderator: data_available vs paper_only\n")
    lines.append(md_table(moderator) if len(moderator) else "(not estimable)")
    lines.append("\n## Publication bias\n")
    lines.append("Egger:\n")
    lines.append(md_table(egger_df) if len(egger_df) else "(none)")
    lines.append("\nPET-PEESE:\n")
    lines.append(md_table(pp_df) if len(pp_df) else "(none)")
    lines.append("\nTrim-and-fill (L0-style linear rank estimator):\n")
    lines.append(md_table(tf_df) if len(tf_df) else "(none)")
    lines.append("\n## Limitations (meta layer)\n")
    lines.append("- **did_cred** is near-empty: credibility judgements are usually measured "
                 "post-exposure only, so very few contrasts have a pretest + immediate posttest. "
                 "The spec is reported with its actual k and the sharing_intention fallback.\n")
    lines.append("- **Exclusions OFF** only changes effects that could be confidently matched to "
                 "a harmonized participant-level variable; all other effects keep the coded value "
                 "and are flagged `paper_only`/`harmonized_unmatched`.\n")
    lines.append("- The publication-bias tests inherit the mixed effect-metric pool of "
                 "`metaanalysis.py` (Hedges g, Fisher z, log-odds, raw betas); on `did_all` the "
                 "derived DiD values can be extreme because some papers report implausibly small "
                 "pretest SDs. PET-PEESE/VOC per-metric is left as a future refinement.\n")
    lines.append("- Trim-and-fill uses an L0-style linear rank estimator (validated on simulated "
                 "symmetric/truncated funnels), not a specific software build; k0 is reported as a "
                 "sensitivity.\n")
    lines.append("\n## Outputs\n")
    lines.append("- `temp/meta_specs.csv` — tidy per-effect table (spec x exclusions x contrast).\n"
                 "- `temp/meta_did_excluded.csv` — contrasts dropped by the DiD quality guard.\n"
                 "- `analysis_suite.xlsx` — Specs_Summary, Effects, Moderator, Egger, PET_PEESE, "
                 "TrimFill, LeaveOneOut, Exclusions_Coverage, r_sensitivity, Credibility_Fallbacks.\n"
                 "- `metaanalysis.xlsx` — `Suite_*` sheets (existing sheets untouched).\n"
                 "- `figures/*.png|pdf` — forest / funnel / LOO / moderator / PET-PEESE / "
                 "exclusions-on-off / four-spec / domains.\n")
    lines.append("## Reproduce\n```\npython Scripts/analysis_multiverse_meta.py\n```\n")
    body = META_START + "\n## Meta (reported-effects) layer\n\n" + "\n".join(lines) + "\n" + META_END
    if os.path.isfile(NOTE_MD):
        old = open(NOTE_MD, encoding="utf-8").read()
        if META_START in old and META_END in old:
            pre, rest = old.split(META_START, 1)
            _, post = rest.split(META_END, 1)
            if "analysis_multiverse_meta.py" in pre or "Meta (reported-effects) layer" in pre:
                pre = ""                       # drop an earlier unmarked meta duplicate
            new = ((pre.rstrip() + "\n\n") if pre.strip() else "") + body + post
        elif re.search(r"signal.?detection|\bsdt\b", old, re.I) \
                and "analysis_multiverse_meta.py" not in old:
            new = old.rstrip() + "\n\n" + body + "\n"   # keep another session's SDT section
        else:
            new = "# ANALYSIS SUITE NOTE\n\n" + body + "\n"
    else:
        new = "# ANALYSIS SUITE NOTE\n\n" + body + "\n"
    open(NOTE_MD, "w", encoding="utf-8").write(new)
    print("  wrote", NOTE_MD)


if __name__ == "__main__":
    sys.exit(main())
