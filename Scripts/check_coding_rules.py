"""Deterministic rule checks for coding errors.  Flags only: no coding is edited.

Every ``eligible_primary == 1`` row of a study that is not excluded is checked;
``pooled_in`` says which questions' primary pools the row feeds.

Checks
------
a  recompute  the effect recomputed from the row's own statistics (``stat_core``)
b  sign       sign against the means, ``dv_polarity`` and ``effect_favors``
c  n          arm sizes against ``N_Analyzed`` / ``n_arms`` and the variance
d  double     the same cell pooled twice in one question (policy P-double / P-control)
e  stat       wrong statistic type, implausible descriptives
f  routes     the coding routes disagree on an effect-bearing field
g  existing   the older checkers' findings on eligible rows
              (contrast/control, omnibus, identical contrasts, duplicate trials)

Products (in ``--out``, default ``<root>/Results``)
--------------------------------------------------
``coding_rule_flags.csv``       one line per flag
``coding_rule_summary.csv``     flags, rows and studies per rule
``coding_rule_calibration.csv`` precision and recall against an audit (``--audit``)

Usage::

    python Scripts/check_coding_rules.py                     # check this project
    python Scripts/check_coding_rules.py --root DIR --out DIR
    python Scripts/check_coding_rules.py --key "Surname (Year)"   # read one study's flags
    python Scripts/check_coding_rules.py --audit DIR         # + precision / recall
"""
import argparse
import contextlib
import csv
import glob
import io
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "analysis"))
import contract as CT  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

FLAG_COLS = ["key", "experiment", "record", "row", "dv_name", "check", "rule",
             "severity", "pooled_in", "detail", "suggested_action"]
FLAGS_NAME = "coding_rule_flags.csv"

#: Absolute difference of two standardised effects that counts as a disagreement.
TOLERANCE = 0.1

#: rule -> (check, severity, suggested action)
RULES = {
    "effect_not_reproduced": ("a", "high", "recompute the effect from the paper's statistics"),
    "statistics_disagree": ("a", "low", "check which of the row's statistics is the right one"),
    "paired_d_unmarked": ("a", "low", "set effect_standardiser = change_score: the effect is a paired d"),
    "sign_vs_means": ("b", "high", "check arm order and sign against the cell means"),
    "sign_vs_favors": ("b", "high", "check yi sign, dv_polarity and effect_favors in the paper"),
    "unsigned_statistic": ("b", "medium", "confirm the direction in the paper: the source statistic has no sign"),
    "n_above_study": ("c", "high", "check the arm sizes against the analysed sample"),
    "arms_hold_whole_sample": ("c", "medium", "check the arm sizes: two of several arms hold the whole sample"),
    "subgroup_with_full_n": ("c", "high", "use the subgroup's own arm sizes"),
    "variance_vs_n": ("c", "medium", "check vi against the arm sizes and the design"),
    "same_cells_twice": ("d", "high", "keep one of the identical rows (the other: aggregate_role part, or eligible 0 if no total)"),
    "same_outcome_twice": ("d", "high",
                           "keep one row per sample: mark the subgroups / variants aggregate_role part and name the total in part_of (P-double)"),
    "subgroup_beside_total": ("d", "high", "mark the subgroup rows aggregate_role part, part_of = the total (P-double)"),
    "items_beside_total": ("d", "high", "mark the item/subscale rows aggregate_role part, part_of = the total (P-double)"),
    "simple_beside_main": ("d", "medium", "mark the simple effect aggregate_role part, part_of = the main contrast (P-double)"),
    "components_not_marked": ("d", "medium",
                              "set veracity_basis on the true/false rows (true_only / false_only) and "
                              "on the total (combined); parts of a total: aggregate_role part + part_of (P-double)"),
    "one_sided_stand_in": ("d", "low",
                           "the row stands in for the combined index of its comparison: check the "
                           "paper has no combined or true/false pair, else code veracity_basis"),
    "component_unpaired": ("d", "low",
                           "the composite pairs one true with one false set; code one total row "
                           "(the sets aggregate_role part, P-double) or accept that the other set is not pooled"),
    "two_controls": ("d", "medium", "keep the exposure-matched control (P-control)"),
    "odds_or_coefficient_as_effect": ("e", "high", "convert the coefficient/odds ratio, or leave the effect empty"),
    "adjusted_f": ("e", "medium", "use unadjusted descriptives, or mark the standardiser"),
    "model_term": ("e", "medium", "a model coefficient or interaction term: check it is this contrast"),
    "sd_looks_like_se": ("e", "high", "check whether the coded SD is a standard error"),
    "descriptives_impossible": ("e", "high", "check means/SDs against the scale"),
    "effect_implausibly_large": ("e", "high", "check the statistic type and the SD"),
    "second_immediate": ("h", "medium",
                         "a later measurement of the same participants is follow-up (timepoint / "
                         "posttest_type 2, delay_weeks); keep one immediate row per comparison"),
    "route_two_against": ("f", "high", "both other routes differ from the canonical value: check the paper"),
    "route_one_against": ("f", "low", "one other route differs from the canonical value"),
    "contrast_vs_control": ("g", "low", "contrast_type contradicts control_group_type"),
    "omnibus": ("g", "high", "omnibus statistic coded as an eligible contrast"),
    "identical_contrast_rows": ("g", "high", "the same contrast is coded twice"),
    "duplicate_trial_candidate": ("g", "low", "study level: check for the same trial under another key"),
}

SUBGROUP_RE = re.compile(
    r"\bsubgroup|\bsubsample|\bamong\b|\b(?:high|low|medium|moderate)[- ](?!quality|credib|reliab)\w+"
    r"|\bmales?\b|\bfemales?\b|\bmen\b|\bwomen\b|\bboys\b|\bgirls\b|\bliberals?\b|\bconservatives?\b"
    r"|\bdemocrats?\b|\brepublicans?\b|\bsupporters?\b|\bbelievers?\b|\bsupportive\b|\bopposed\b"
    r"|\bsk?ceptics?\b|\btertile|\bquartile|\bmedian split|\bolder\b|\byounger\b|\bgrade \d", re.I)
ITEM_RE = re.compile(
    r"\bitem\s*#?\d|\bq\d+\b|#\s*\d|\bsubscale\b|\b(?:headline|post|posting|claim|scenario|story|video|"
    r"article|tweet)\s*#?\d+\b|\bsingle item\b", re.I)
TOTAL_RE = re.compile(r"\boverall\b|\btotal\b|\bcomposite\b|\bindex\b|\baverage[d]?\b|\bmean of\b"
                      r"|\baggregate|\bcombined\b|\bacross\b|\bscale score\b", re.I)
TWIN_RE = re.compile(
    r"difference[- ]in[- ]differences?|\bdid\b|pre[- ]?(?:to[- ]?)?post(?:test)?(?: change)?"
    r"|\bchange(?: score)?\b|\bgain(?: score)?\b|\bpost[- ]?test\b|\bimmediate(?:ly)?\b"
    r"|\b(?:un)?adjusted\b|\bancova\b|\bpost\b", re.I)
MODEL_RE = re.compile(r"mediat|direct effect|\binteraction\b|moderat|simple slope|\b\w+\s*[x×]\s*\w+ term",
                      re.I)
ODDS_NOTE_RE = re.compile(r"chinn|sqrt\(3\)|√3|/\s*1\.8|logit method|\bcox\b|probit", re.I)
STD_NOTE_RE = re.compile(r"already standardi|SD units|standardi[sz]ed (?:beta|coefficient|estimate|DV|"
                         r"outcome|variable)|z-?scored|\bz-?scores?\b", re.I)


# --------------------------------------------------------------- the modules
def _load(root):
    """Import the pipeline and point every reader at ``root``."""
    import analysis_multiverse_meta as AM
    import study_exclusions as SE
    import analysis_log as AL
    import stat_core as ST
    import suite_common as SC
    AM.EXTRACT = os.path.join(root, "Extraction")
    AM.DATASETS = os.path.join(root, "Datasets")
    SC.EXTRACT = AM.EXTRACT
    SE._EXTRACTION_DIR = AM.EXTRACT
    SE._FULLTEXT_PATH = os.path.join(root, "Screening", "fulltext_agreed.json")
    SE._FIELD_MEMO.clear()
    SE._FULLTEXT_CACHE.update(mtime=None, keys=set())
    AL.log = lambda *a, **k: None          # a check leaves no trace in the analysis log
    return AM, SE, SC, ST


def read_rows(root, AM, SE, SC):
    """``({(key, record, row): info}, siblings)`` for the eligible rows of included studies.

    ``siblings`` maps ``(key, dv_name)`` to every coded row of that name, eligible or
    not (the route check needs them to tell a misaligned value from a different one).
    """
    rows = {}
    siblings = defaultdict(list)
    for path in sorted(glob.glob(os.path.join(root, "Extraction", "*.json"))):
        key = os.path.basename(path)[:-5]
        if SE.is_fulltext_excluded(key):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        for ri, rec in enumerate(data if isinstance(data, list) else [data]):
            if not isinstance(rec, dict) or SE.is_excluded(key, rec.get("Study_ID")):
                continue
            for j, dv in enumerate(rec.get("DV_Metrics") or []):
                if isinstance(dv, dict):
                    siblings[(key, str(dv.get("dv_name")))].append((ri, j, dv))
                if isinstance(dv, dict) and dv.get("eligible_primary") == 1:
                    rows[(key, ri, j)] = {"key": key, "record": ri, "row": j, "rec": rec,
                                          "sid": str(rec.get("Study_ID") or ""),
                                          "dv": SC.with_arm_context(dv, rec), "pooled": {}}
    return rows, siblings


def attach_pooled(rows, AM, SC):
    """Mark which rows feed each question's primary pool, with their effect."""
    coded = AM.load_contrasts(verbose=False, force=True)[0]
    where = defaultdict(list)
    for uid, r in rows.items():
        where[(r["key"], r["sid"], r["row"] + 1, str(r["dv"].get("dv_name")))].append(uid)
    if not len(coded):
        return
    for question, spec in AM.QUESTION_SPECS:
        kept = AM.build_spec(coded, spec)
        if not len(kept):
            continue
        kept = kept.copy()
        kept["experiment_id"] = kept["Study_ID"]
        kept["contrast_id"] = [f"row{i}" for i in kept["row_id"]]
        primary = SC.build_primary_composite(kept, effect_col="spec_yi", var_col="spec_vi",
                                             src_col="spec_src")[0]
        inside, stand_in = set(), set()
        for _, p in primary.iterrows():
            if str(p.get("spec_src")) == "derived:components":
                inside.update((str(p["derived_from_true"]), str(p["derived_from_false"])))
            else:
                inside.add(str(p["contrast_id"]))
                if bool(p.get("one_sided")):
                    stand_in.add(str(p["contrast_id"]))
        left_out = {}
        cell = [c for c in ("study_key", "experiment_id", "dv_domain", "Intervention_ID",
                            "group1_label", "group2_label", "timepoint_1") if c in kept.columns]
        for _key, g in kept.groupby(cell, dropna=False, sort=False):
            parts = g[g["dv_family"] == "separate_component"]
            sides = parts["component_side"]
            if (sides == "true").any() and (sides == "false").any():
                for _, k in parts[~parts["contrast_id"].isin(inside)].iterrows():
                    left_out[k["contrast_id"]] = (int((sides == "true").sum()), int((sides == "false").sum()))
        for _, k in kept.iterrows():
            ids = where.get((k["study_key"], str(k["Study_ID"] or ""), int(k["contrast"]),
                             str(k["dv_name"])), [])
            for uid in ids:
                rows[uid]["pooled"][question] = {
                    "y": float(k["spec_yi"]), "v": float(k["spec_vi"]), "src": str(k["spec_src"]),
                    "primary": k["contrast_id"] in inside,
                    "one_sided": k["contrast_id"] in stand_in,
                    "left_out": left_out.get(k["contrast_id"])}


# --------------------------------------------------------------- helpers
def _num(ST, x):
    v = ST.num(x)
    return None if v != v else float(v)


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _label_role(text):
    low = str(text or "").lower()
    treated = re.search(r"intervention|treatment|experimental|inoculat|correct|fact.?check|prebunk|debunk"
                        r"|warning|training|nudge|prompt", low)
    control = re.search(r"control|placebo|wait.?list|no.?treat|untreated|baseline|no.?(warning|prompt)", low)
    if control and not re.search(r"^(intervention|treatment)", low):
        return -1
    return 1 if treated else 0


def favored_sign(dv):
    """+1 when the coding says group 1 is favored, -1 for group 2, else None."""
    f = str(dv.get("effect_favors") or "").strip().lower()
    if f in ("group1", "group 1"):
        return 1
    if f in ("group2", "group 2"):
        return -1
    role = _label_role(dv.get("group1_label"))
    if f in ("treatment", "intervention") and role:
        return role
    if f == "control" and role:
        return -role
    return None


def estimates(r, AM, ST):
    """Every effect the row's own statistics give, as group 1 minus group 2."""
    dv = r["dv"]
    out = {}
    change = AM.timing(dv)[2]
    n1, n2 = ST._split_sizes(dv)
    means = ST._means_to_g(dv)
    if means:
        out["means"] = means[0]
    else:
        cells = AM.cells_post(dv)
        if cells[0] == cells[0]:
            out["means"] = cells[0] * AM.pol_mult(dv)
    did = ST.meta_did(dv, 0.5)
    if did:
        out["change"] = did["effect"]
    for name, conv in (("t", ST.t_to_g), ("r", ST.r_to_g), ("z", ST.fisher_z_to_g)):
        got = conv(dv)
        if got:
            out[name] = got[0]
    f, dfn = _num(ST, dv.get("F_val")), _num(ST, dv.get("df_num"))
    if f is not None and f >= 0 and dfn == 1 and n1 > 0 and n2 > 0:
        got = ST.t_to_g({**dv, "t_val": math.sqrt(f)})
        if got:
            out["F"] = got[0]          # magnitude only
    coded = None
    yi = _num(ST, dv.get("yi"))
    if yi is not None and ST.source_is_standardised(
            "yi/vi", str(dv.get("effect_size_type_reported") or "").lower(), ST.conversion_text(dv)):
        coded = ("yi", yi)
    for field in ("g_val", "d_val"):
        v = _num(ST, dv.get(field))
        if coded is None and v is not None:
            coded = (field, v)
    return coded, out, change


def paired_t_g(dv, ST):
    """d_z = t / sqrt(pairs) of a paired t, with the pairs from the df or the arm size."""
    t, df = _num(ST, dv.get("t_val")), _num(ST, dv.get("df_den") or dv.get("df"))
    n1, n2 = ST.arm_n(dv, 1), ST.arm_n(dv, 2)
    pairs = df + 1 if df and df > 1 else (n1 if n1 == n2 and n1 > 1 else None)
    return t / math.sqrt(pairs) if t is not None and pairs else None


def check_recompute(r, AM, ST, add):
    coded, est, change = estimates(r, AM, ST)
    if change:
        order = [k for k in ("change", "t", "F", "r", "z") if k in est]
    else:
        order = [k for k in ("means", "t", "F", "r", "z") if k in est]
    if coded:
        name, value = coded
        others = order + (["change"] if not change and "change" in est else [])
    else:
        if len(order) < 2:
            return
        name, value, others = order[0], est[order[0]], order[1:]
    if not others:
        return
    gaps = {k: abs(abs(value) - abs(est[k])) for k in others}
    paired = paired_t_g(r["dv"], ST)
    if paired is not None and "t" in gaps and gaps["t"] > TOLERANCE:
        # a paired t is standardised by the pairs, not by 1/n1 + 1/n2: not a wrong number, but
        # an effect on the change-score SD, which the row has to say
        if abs(abs(value) - abs(paired)) <= TOLERANCE:
            gaps["t"] = 0.0
            if not CT.effect_standardiser(r["dv"]):
                add("paired_d_unmarked", f"{name} {value:+.3f} is the paired d of t "
                                         f"({paired:+.3f}); the between-groups d is {est['t']:+.3f}")
    listed = ", ".join(f"{k} {est[k]:+.3f}" for k in others)
    if all(g > TOLERANCE for g in gaps.values()):
        add("effect_not_reproduced", f"{name} {value:+.3f} against {listed}")
    # r and z may be a rank-test or a partial coefficient: only the tests of the contrast itself
    elif any(g > TOLERANCE for k, g in gaps.items() if k in ("means", "t", "F")):
        add("statistics_disagree", f"{name} {value:+.3f} against {listed}")


def check_sign(r, AM, ST, add):
    dv = r["dv"]
    coded, est, change = estimates(r, AM, ST)
    shown = est.get("change") if change else est.get("means")
    if coded and shown is not None and abs(coded[1]) >= 0.05 and abs(shown) >= TOLERANCE \
            and coded[1] * shown < 0:
        add("sign_vs_means", f"{coded[0]} {coded[1]:+.3f} but the cells give {shown:+.3f}")
    said = favored_sign(dv)
    if said:
        seen = [(q, p["y"]) for q, p in r["pooled"].items()]
        if not seen and coded:
            seen = [("coded", coded[1] * AM.pol_mult(dv))]
        for q, y in seen:
            if abs(y) >= 0.05 and (y > 0) != (said * 1 > 0):
                add("sign_vs_favors", f"{q} effect {y:+.3f} (oriented, positive = group 1 better) "
                                      f"but effect_favors={dv.get('effect_favors')!r}, "
                                      f"dv_polarity={dv.get('dv_polarity')}")
                break
    if r["pooled"] and dv.get("dv_polarity") == 0 and not ({"means", "change"} & set(est)):
        stat = _num(ST, dv.get("t_val"))
        beta = _num(ST, dv.get("beta_val"))
        value = coded[1] if coded else None
        unsigned = (value is not None and value > 0 and (beta is None or beta > 0)
                    and (stat is None or stat > 0))
        if unsigned and (dv.get("F_val") not in (None, "") or (stat or 0) > 0
                         or str(dv.get("effect_size_type_reported")).lower() in ("d", "g", "eta2p", "f")):
            add("unsigned_statistic", f"positive {coded[0]} {value:+.3f} on a higher-is-worse outcome, "
                                      "no means to confirm the direction")


def check_n(r, AM, ST, add):
    dv, rec = r["dv"], r["rec"]
    analysed, arms = _num(ST, rec.get("N_Analyzed")), _num(ST, rec.get("n_arms"))
    n1, n2 = ST.arm_n(dv, 1), ST.arm_n(dv, 2)
    have = n1 == n1 and n2 == n2
    total = n1 + n2 if have else _num(ST, dv.get("n_total"))
    contrast = str(dv.get("contrast_type")).strip()
    design = str(rec.get("within_between")).strip()          # 1 between, 2 within, 3 mixed
    if analysed and total:
        # with a within-subject factor both cells may hold the same people
        largest = max(n1, n2) if have else total / 2
        repeated = (design in ("2", "3") or contrast == "4") and largest <= 1.02 * analysed
        if total > 1.05 * analysed and not repeated:
            add("n_above_study", f"compared sample {total:g} but N_Analyzed {analysed:g}")
        elif (arms or 0) >= 3 and contrast not in ("4", "5") and design != "2" \
                and 0.95 * analysed <= total <= 1.05 * analysed:
            add("arms_hold_whole_sample",
                f"compared sample {total:g} of N_Analyzed {analysed:g} with {arms:g} arms")
    if have and n1 > 1 and n2 > 1:
        for q, p in r["pooled"].items():
            floor = 1 / n1 + 1 / n2
            expected = floor + p["y"] ** 2 / (2 * (n1 + n2))
            if q != "pre->post" and (p["v"] < 0.6 * floor or p["v"] > 2.5 * expected):
                add("variance_vs_n", f"{q} vi {p['v']:.5f}, arm sizes {n1:g}/{n2:g} give {expected:.5f}")
                break


def _later(dv):
    return "|".join(sorted({_norm(t) for t in (dv.get("timepoint_1"), dv.get("timepoint_2"))
                            if t and not re.search(r"^pre|baseline", str(t), re.I)})) or "post"


def _cells_key(ST, dv):
    vals = [ST.first_num(dv, f"{a}{i}i_post", f"{a}{i}i") for i in (1, 2) for a in ("m", "sd")]
    if any(v != v for v in vals):
        return None
    pre = [_num(ST, dv.get(f"{a}{i}i_pre")) for i in (1, 2) for a in ("m", "sd")]
    return tuple(vals) + tuple(pre)


def check_double(rows, ST, add_for):
    """Rows of one study that enter the same question's primary pool."""
    groups = defaultdict(list)
    for uid, r in rows.items():
        for q, p in r["pooled"].items():
            if p["primary"]:
                groups[(r["key"], r["record"], q)].append((uid, r, p))
    for (_key, _record, q), members in groups.items():
        info = []
        for uid, r, p in members:
            dv = r["dv"]
            text = " ".join(str(dv.get(k) or "") for k in ("dv_name", "comparison_label",
                                                           "group1_label", "group2_label"))
            g1, g2 = _norm(dv.get("group1_label")), _norm(dv.get("group2_label"))
            iv = str(dv.get("Intervention_ID") or "")
            info.append(dict(
                uid=uid, r=r, p=p, text=text, g1=g1, g2=g2, tp=_later(dv), iv=iv,
                domain=str(dv.get("dv_domain")), name=_norm(dv.get("dv_name")),
                stripped=_norm(TWIN_RE.sub(" ", str(dv.get("dv_name")))),
                bare=_norm(SUBGROUP_RE.sub(" ", TWIN_RE.sub(" ", re.sub(r"\([^)]*\)", " ",
                                                                        str(dv.get("dv_name")))))),
                cells=_cells_key(ST, dv), contrast=str(dv.get("contrast_type")).strip(),
                subgroup=bool(SUBGROUP_RE.search(text)),
                item=bool(ITEM_RE.search(str(dv.get("dv_name")))),
                total=bool(TOTAL_RE.search(str(dv.get("dv_name"))))))

        def others(a, rule, label):
            return add_for(a["uid"], rule, f"{q}: {label}")

        def partners(keyfunc, rule, say):
            found = defaultdict(list)
            for a in info:
                k = keyfunc(a)
                if k is not None:
                    found[k].append(a)
            for same in found.values():
                if len(same) > 1:
                    for a in same:
                        rest = [str(b["r"]["row"]) for b in same if b is not a]
                        others(a, rule, f"{say} row(s) {', '.join(rest[:6])}")

        partners(lambda a: (a["cells"], a["r"]["dv"].get("n1i"), a["r"]["dv"].get("n2i"), a["tp"])
                 if a["cells"] else None, "same_cells_twice", "identical cell statistics as")
        partners(lambda a: (a["iv"], a["g1"], a["g2"], a["tp"], a["domain"], a["stripped"]),
                 "same_outcome_twice", "same outcome, arms and time as")
        for a in info:
            same_arms = [b for b in info if b is not a and b["tp"] == a["tp"] and b["domain"] == a["domain"]]
            if a["subgroup"]:
                whole = [b for b in same_arms if not b["subgroup"] and b["bare"] == a["bare"]]
                if whole:
                    others(a, "subgroup_beside_total",
                           f"looks like a subgroup of row {whole[0]['r']['row']}")
                    if (a["r"]["dv"].get("n1i") not in (None, "") and
                            a["r"]["dv"].get("n1i") == whole[0]["r"]["dv"].get("n1i") and
                            a["r"]["dv"].get("n2i") == whole[0]["r"]["dv"].get("n2i")):
                        others(a, "subgroup_with_full_n",
                               f"subgroup row has the arm sizes of row {whole[0]['r']['row']}")
            if a["item"] and not a["total"]:
                whole = [b for b in same_arms if b["total"] and not b["item"]
                         and b["g1"] == a["g1"] and b["g2"] == a["g2"]]
                if whole:
                    others(a, "items_beside_total", f"item beside the total in row {whole[0]['r']['row']}")
            if a["contrast"] == "6":
                main = [b for b in info if b["contrast"] in ("1", "2", "5") and b["tp"] == a["tp"]
                        and b["name"] == a["name"]]
                if main:
                    others(a, "simple_beside_main", f"simple effect beside row {main[0]['r']['row']}")
            twice = [b for b in same_arms if b["name"] == a["name"] and b["g1"] == a["g1"]
                     and b["g2"] != a["g2"] and b["iv"] == a["iv"]]
            if twice:
                others(a, "two_controls", f"also compared with another control in row "
                                          f"{twice[0]['r']['row']}")


def check_components(rows, add_for):
    """True and false rows of one contrast that no score type marks as components.

    The family rule reads ``veracity_basis`` (else ``score_types``); names are not read.  Rows named as the true and the false side of one contrast but marked
    as neither never form a composite, and a total beside them is pooled with them.
    """
    cells = defaultdict(list)
    for uid, r in rows.items():
        dv = r["dv"]
        basis = dv.get("veracity_basis")
        family = CT.dv_family(dv.get("dv_name"), dv.get("score_types"), dv.get("discernment_defined_as"),
                              basis)
        side = CT.dv_veracity(dv.get("dv_name"), dv.get("score_types"), "", dv.get("dv_domain"), basis)
        if family == "other" and side in ("true", "false"):
            cells[(r["key"], r["record"], str(dv.get("Intervention_ID") or ""), _norm(dv.get("group1_label")),
                   _norm(dv.get("group2_label")), _later(dv), str(dv.get("dv_domain")))].append((uid, side))
    for members in cells.values():
        if {s for _u, s in members} == {"true", "false"}:
            for uid, side in members:
                add_for(uid, "components_not_marked",
                        f"named as the {side} side of a true/false pair, neither veracity_basis nor "
                        "score_types marks it")


def check_second_immediate(rows, add_for):
    """Two immediate rows of one comparison and outcome that are different measurements.

    Only the first measurement after the intervention is immediate; a later one of the same
    participants, even within a week, is follow-up.  The pipeline moves such a row itself when
    ``delay_weeks`` orders them (``analysis_multiverse_meta.later_immediate_rows``); what is left
    here differs in its timepoint label or has no coded delay, which the fields cannot settle.
    """
    groups = defaultdict(list)
    for uid, r in rows.items():
        p = r["pooled"].get("posttest")
        if not p or not p.get("primary"):
            continue
        dv = r["dv"]
        groups[(r["key"], r["record"], str(dv.get("Intervention_ID") or ""), _norm(dv.get("dv_name")),
                _norm(dv.get("group1_label")), _norm(dv.get("group2_label")),
                str(dv.get("contrast_type")))].append((uid, dv))
    for members in groups.values():
        identity = {(_norm(dv.get("timepoint_1")), str(dv.get("delay_weeks") or ""),
                     str(dv.get("posttest_type"))) for _u, dv in members}
        if len(members) < 2 or len(identity) < 2:
            continue
        for uid, dv in members:
            others = sorted({(_norm(o.get("timepoint_1")) or "-") + "/" + (str(o.get("delay_weeks")) or "-")
                             + "/type " + str(o.get("posttest_type")) for _u, o in members if _u != uid})
            add_for(uid, "second_immediate",
                    f"{len(members)} immediate rows of this comparison and outcome differ in their "
                    f"measurement; this one is {_norm(dv.get('timepoint_1')) or '-'}/"
                    f"{dv.get('delay_weeks')}/type {dv.get('posttest_type')}, the others "
                    + ", ".join(others[:4]))


def check_statistic(r, AM, ST, add):
    dv = r["dv"]
    coded, est, change = estimates(r, AM, ST)
    note = ST.conversion_text(dv) + " " + str(dv.get("missing_metrics_reason") or "")
    yi = _num(ST, dv.get("yi"))
    beta, log_odds, ratio = (_num(ST, dv.get(k)) for k in ("beta_val", "log_odds", "odds_ratio"))
    kind = str(dv.get("effect_size_type_reported") or "").lower()
    if r["pooled"] and yi:
        if beta and abs(yi - beta) < 1e-9 and not STD_NOTE_RE.search(note):
            add("odds_or_coefficient_as_effect", f"yi equals beta_val {beta:g} and no standardisation is noted")
        elif (log_odds and abs(abs(yi) - abs(log_odds)) < 2e-3) or (
                ratio and ratio > 0 and abs(abs(yi) - abs(math.log(ratio))) < 2e-3):
            add("odds_or_coefficient_as_effect", f"yi {yi:g} is a log odds ratio")
        elif re.search(r"odds|log_or|logit|risk.?ratio", kind) and not ODDS_NOTE_RE.search(note):
            add("odds_or_coefficient_as_effect", f"type {kind!r} with no odds-to-d conversion noted")
    t = _num(ST, dv.get("t_val"))
    if r["pooled"] and t is not None and beta is not None and abs(t - beta) < 1e-9:
        add("odds_or_coefficient_as_effect", f"t_val equals beta_val {beta:g}")
    if r["pooled"] and any(AM.is_unadjusted_conversion_of_adjusted_f(dv, p["y"] * AM.pol_mult(dv))
                           for p in r["pooled"].values()):
        add("adjusted_f", "an adjusted (ANCOVA) F converted as an unadjusted one")
    label = " ".join(str(dv.get(k) or "") for k in ("comparison_label", "dv_name"))
    if r["pooled"] and (str(dv.get("contrast_type")).strip() in ("10", "11", "12", "13")
                        or MODEL_RE.search(label)):
        add("model_term", f"contrast_type {dv.get('contrast_type')}: {label[:90]}")
    # descriptives
    low, high = _num(ST, dv.get("scale_min")), _num(ST, dv.get("scale_max"))
    stats = []
    for arm in (1, 2):
        for t_ in ("", "_pre", "_post"):
            stats.append((_num(ST, dv.get(f"m{arm}i{t_}")), _num(ST, dv.get(f"sd{arm}i{t_}")),
                          _num(ST, dv.get(f"n{arm}i{t_}") or dv.get(f"n{arm}i"))))
    for c in dv.get("cell_descriptives") or []:
        if isinstance(c, dict):
            stats.append((_num(ST, c.get("mean", c.get("m"))), _num(ST, c.get("sd")), _num(ST, c.get("n"))))
    width = high - low if low is not None and high is not None and high > low else None
    changed = re.search(r"change|gain|difference", str(dv.get("dv_name")) + note, re.I)
    for mean, sd, n in stats:
        if width:
            if sd is not None and sd > 0.53 * width and not changed:
                add("descriptives_impossible", f"SD {sd:g} on a {low:g}-{high:g} scale")
                break
            if mean is not None and not changed and not (low - 0.005 * width <= mean <= high + 0.005 * width):
                add("descriptives_impossible", f"mean {mean:g} outside the {low:g}-{high:g} scale")
                break
    for mean, sd, n in stats:
        if sd is None or sd <= 0 or not n or n < 30:
            continue
        # a scale reaching below zero is a difference score, whose SD may well be small
        if (width and low >= 0 and sd < 0.03 * width) or (
                not width and mean and abs(mean) > 1 and sd < abs(mean) / 20):
            add("sd_looks_like_se", f"SD {sd:g} with mean {mean} and n {n:g}"
                                    + (f" on a {low:g}-{high:g} scale" if width else ""))
            break
    biggest = max([abs(p["y"]) for p in r["pooled"].values()] or [0])
    if biggest > 2:
        add("effect_implausibly_large", f"pooled |effect| {biggest:.2f}")


# --------------------------------------------------------------- routes
#: the arm statistics: a route that mixes up two rows may put one into another's field
ARM_FIELDS = ("m1i", "m2i", "sd1i", "sd2i", "n1i", "n2i")
EFFECT_FIELDS = ("yi", "vi", "d_val", "g_val", "m1i", "m2i", "sd1i", "sd2i", "n1i", "n2i",
                 "t_val", "F_val", "r_val", "dv_polarity")


def _same(a, b):
    try:
        x, y = float(a), float(b)
        return abs(x - y) <= max(1e-9, 0.005 * max(abs(x), abs(y)))
    except (TypeError, ValueError):
        return _norm(a) == _norm(b)


def check_routes(root, rows, siblings, add_for):
    path = os.path.join(root, "Results", "dv_route_alignment_conflicts.csv")
    if not os.path.isfile(path):
        return False
    by_name = defaultdict(list)
    for uid, r in rows.items():
        by_name[(r["key"], str(r["dv"].get("dv_name")))].append(uid)
    found = defaultdict(dict)
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for line in csv.DictReader(fh):
            if line["route_a"] != "canonical" or line["field"] not in EFFECT_FIELDS:
                continue
            field = line["field"]
            for uid in by_name.get((line["study_key"], line["dv_name_a"]), []):
                value = rows[uid]["dv"].get(field)
                # a value that no longer matches was corrected since the file was written
                if value in (None, "") or not _same(value, line["value_a"]):
                    continue
                # the other route's value is another row's, or the other arm's of this one: its
                # rows or arms are not aligned with the canonical ones, which is no disagreement
                mine = (rows[uid]["record"], rows[uid]["row"])
                shared = ARM_FIELDS if field in ARM_FIELDS else (field,)
                if any(_same(other.get(f), line["value_b"])
                       for ri, j, other in siblings[(line["study_key"], line["dv_name_a"])]
                       for f in shared if (ri, j, f) != (*mine, field) and other.get(f) not in (None, "")):
                    continue
                found[(uid, field)][line["route_b"]] = line["value_b"]
    per_row = defaultdict(lambda: ([], []))
    for (uid, field), other in found.items():
        values = list(other.values())
        two = len(values) >= 2 and _same(values[0], values[1])
        text = f"{field}={rows[uid]['dv'].get(field)} (" + ", ".join(
            f"{k}: {v}" for k, v in sorted(other.items())) + ")"
        per_row[uid][0 if two else 1].append(text)
    for uid, (two, one) in per_row.items():
        if two:
            add_for(uid, "route_two_against", "; ".join(two))
        if one:
            add_for(uid, "route_one_against", "; ".join(one))
    return True


# --------------------------------------------------------------- the older checkers
def run_existing(root, out, rows, add_for, study_flag):
    """Run the existing checkers on ``root`` and take their findings on eligible rows."""
    import check_contrast_control_consistency as CC
    import check_effect_sign_consistency as ES
    import find_duplicate_trials as DT
    import validate_extraction as VE
    for module, product in ((CC, "contrast_control_consistency.csv"),
                            (ES, "effect_sign_consistency.csv"),
                            (DT, "possible_duplicate_trials.csv")):
        module.ROOT, module.RESULTS = root, out
        module.OUT = os.path.join(out, product)
        with contextlib.redirect_stdout(io.StringIO()):
            module.main()

    def table(name):
        with open(os.path.join(out, name), encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))

    for line in table("contrast_control_consistency.csv"):
        uid = (line["study_key"], int(line["record"]), int(line["dv_index"]))
        add_for(uid, "contrast_vs_control",
                f"contrast_type {line['contrast_type']} but the record's control is {line['control_is']}")
    for line in table("effect_sign_consistency.csv"):
        uid = (line["study_key"], int(line["record"]), int(line["dv_index"]))
        add_for(uid, "sign_vs_favors", f"yi {line['yi']} x polarity against effect_favors="
                                       f"{line['effect_favors']!r}")
    for line in table("possible_duplicate_trials.csv"):
        for mine, other in (("a", "b"), ("b", "a")):
            study_flag(line[f"key_{mine}"], "duplicate_trial_candidate",
                       f"same N={line['n_analyzed']} and similar title as {line[f'key_{other}']}")
    VE.EXTRACT, VE.TEXT = os.path.join(root, "Extraction"), os.path.join(root, "Text")
    names = defaultdict(list)
    for uid, r in rows.items():
        names[(r["key"], r["sid"], str(r["dv"].get("dv_name") or ""))].append(uid)
    wanted = {"OMNIBUS_AS_ELIGIBLE": "omnibus", "OMNIBUS_ONLY_ELIGIBLE": "omnibus",
              "DUPLICATE_DV_NAME": "identical_contrast_rows"}
    with contextlib.redirect_stdout(io.StringIO()):
        collected = VE.scan()
    collector = next((x for x in (collected if isinstance(collected, tuple) else (collected,))
                      if hasattr(x, "validation")), None)
    for line in (collector.validation if collector else []):
        rule = wanted.get(line["problem_code"])
        if rule:
            for uid in names.get((line["key"], line["experiment_id"], line["dv_name"]), []):
                add_for(uid, rule, line["detail"])


# --------------------------------------------------------------- run
def collect(root, out):
    """All flags of the project at ``root``; the older checkers write into ``out``."""
    AM, SE, SC, ST = _load(root)
    os.makedirs(out, exist_ok=True)
    rows, siblings = read_rows(root, AM, SE, SC)
    attach_pooled(rows, AM, SC)
    flags = {}

    def add_for(uid, rule, detail):
        r = rows.get(uid)
        if r is None or (uid, rule) in flags:
            return
        check, severity, action = RULES[rule]
        flags[(uid, rule)] = {
            "key": r["key"], "experiment": r["sid"], "record": r["record"], "row": r["row"],
            "dv_name": r["dv"].get("dv_name"), "check": check, "rule": rule, "severity": severity,
            "pooled_in": ";".join(q for q, p in r["pooled"].items() if p["primary"]),
            "detail": detail, "suggested_action": action}

    def study_flag(key, rule, detail):
        if not any(uid[0] == key for uid in rows) or ((key, detail), rule) in flags:
            return
        check, severity, action = RULES[rule]
        flags[((key, detail), rule)] = {
            "key": key, "experiment": "", "record": "", "row": "", "dv_name": "", "check": check,
            "rule": rule, "severity": severity, "pooled_in": "", "detail": detail,
            "suggested_action": action}

    for uid, r in rows.items():
        def add(rule, detail, uid=uid):
            add_for(uid, rule, detail)
        check_recompute(r, AM, ST, add)
        check_sign(r, AM, ST, add)
        check_n(r, AM, ST, add)
        check_statistic(r, AM, ST, add)
    check_double(rows, ST, add_for)
    check_components(rows, add_for)
    check_second_immediate(rows, add_for)
    for uid, r in rows.items():
        for q, p in r["pooled"].items():
            if p.get("one_sided") and p.get("primary"):
                add_for(uid, "one_sided_stand_in",
                        f"{q}: one veracity only ({r['dv'].get('veracity_basis') or 'from score_types'}), "
                        "stands in for the combined index")
            if p.get("left_out"):
                t, f = p["left_out"]
                add_for(uid, "component_unpaired",
                        f"{q}: the cell has {t} true and {f} false component rows, a composite pairs "
                        "them one to one, this row is in none")
    routes = check_routes(root, rows, siblings, add_for)
    run_existing(root, out, rows, add_for, study_flag)
    order = {"high": 0, "medium": 1, "low": 2}
    listed = sorted(flags.values(), key=lambda f: (f["key"], str(f["record"]).zfill(3),
                                                  str(f["row"]).zfill(4), order[f["severity"]],
                                                  f["rule"]))
    return listed, rows, routes


def write_csv(path, fieldnames, lines):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(lines)


def summarise(flags, rows):
    out = []
    for rule, (check, severity, _a) in sorted(RULES.items(), key=lambda kv: (kv[1][0], kv[0])):
        mine = [f for f in flags if f["rule"] == rule]
        out.append({"check": check, "rule": rule, "severity": severity, "flags": len(mine),
                    "rows": len({(f["key"], f["record"], f["row"]) for f in mine if f["row"] != ""}),
                    "pooled_rows": len({(f["key"], f["record"], f["row"]) for f in mine if f["pooled_in"]}),
                    "studies": len({f["key"] for f in mine})})
    return out


# --------------------------------------------------------------- calibration
#: error classes of the audit (DQ brief) each check is meant to find
TARGETS = {"h": {"E6", "E8"}, "a": {"E1", "E2", "E4"}, "b": {"E4"}, "c": {"E3"}, "d": {"E8"}, "e": {"E2", "E5"},
           "f": {"E1", "E2", "E3", "E4"}, "g": {"E5", "E6", "E8"}}


def read_audit(folder):
    lines = []
    for path in sorted(glob.glob(os.path.join(folder, "batch*_result.csv"))):
        with open(path, encoding="utf-8-sig", newline="") as fh:
            lines += list(csv.DictReader(fh))
    return lines


def calibrate(flags, audit, rows):
    """Precision and recall of each rule against the audited rows (``unclear`` left out)."""
    truth = {}
    for a in audit:
        uid = (a["key"], int(a["record"]), int(a["row"]))
        if a["verdict"] in ("error", "correct") and uid in rows:
            truth[uid] = {"error": a["verdict"] == "error",
                          "classes": set(re.findall(r"E\d", a.get("classes") or "")),
                          "severity": a.get("severity"), "stratum": a.get("stratum")}
    by_rule = defaultdict(set)
    for f in flags:
        if f["row"] == "":
            by_rule[f["rule"]].update(u for u in truth if u[0] == f["key"])
            continue
        uid = (f["key"], f["record"], f["row"])
        if uid in truth:
            by_rule[f["rule"]].add(uid)
            by_rule[f"check {f['check']}"].add(uid)
            by_rule[f"any {f['severity']}"].add(uid)
            by_rule["any flag"].add(uid)

    def line(name, found, check):
        errors = [u for u, t in truth.items() if t["error"]]
        target = [u for u in errors if truth[u]["classes"] & TARGETS.get(check, set())]
        hit = [u for u in found if truth[u]["error"]]
        random_sample = [u for u in found if truth[u]["stratum"] == "R"]
        return {
            "rule": name, "flagged": len(found), "errors": len(hit),
            "precision": round(len(hit) / len(found), 2) if found else "",
            "precision_effect_changing": round(sum(truth[u]["severity"] in ("S3", "S4") for u in found)
                                               / len(found), 2) if found else "",
            "precision_random_stratum": round(sum(truth[u]["error"] for u in random_sample)
                                              / len(random_sample), 2) if random_sample else "",
            "recall_all_errors": round(len(hit) / len(errors), 2) if errors else "",
            "target_errors": len(target) if target else "",
            "recall_target": round(len(set(found) & set(target)) / len(target), 2) if target else ""}

    out = [line("(audited rows)", set(truth), "")]
    for rule, (check, _s, _a) in RULES.items():
        out.append(line(rule, by_rule.get(rule, set()), check))
    for check in sorted(TARGETS):
        out.append(line(f"check {check}", by_rule.get(f"check {check}", set()), check))
    for name in ("any high", "any medium", "any low", "any flag"):
        out.append(line(name, by_rule.get(name, set()), ""))
    return out


def show_key(out, key):
    path = os.path.join(out, FLAGS_NAME)
    if not os.path.isfile(path):
        print(f"no {path}: run the check first")
        return 1
    with open(path, encoding="utf-8-sig", newline="") as fh:
        mine = [f for f in csv.DictReader(fh) if f["key"] == key]
    print(f"{key}: {len(mine)} flag(s)")
    order = {"high": 0, "medium": 1, "low": 2}
    for f in sorted(mine, key=lambda f: (order[f["severity"]], f["record"], f["row"].zfill(4))):
        where = f"record {f['record']} row {f['row']}" if f["row"] else "study"
        print(f"  [{f['severity']:6s}] {where:18s} {f['check']}:{f['rule']} - {f['detail']}")
        if f["row"]:
            print(f"           {str(f['dv_name'])[:100]}  (pooled: {f['pooled_in'] or 'no'})")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT, help="project folder to check (read only)")
    ap.add_argument("--out", default=None, help="folder for the products (default <root>/Results)")
    ap.add_argument("--key", default=None, help="print one study's flags from the last run")
    ap.add_argument("--audit", default=None, help="folder with batch*_result.csv audit labels")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out or os.path.join(root, "Results"))
    if args.key:
        return show_key(out, args.key)
    flags, rows, routes = collect(root, out)
    write_csv(os.path.join(out, FLAGS_NAME), FLAG_COLS, flags)
    summary = summarise(flags, rows)
    write_csv(os.path.join(out, "coding_rule_summary.csv"), list(summary[0]), summary)
    pooled = {u for u, r in rows.items() if any(p["primary"] for p in r["pooled"].values())}
    print(f"eligible rows checked: {len(rows)} ({len(pooled)} in a primary pool)")
    if not routes:
        print("no dv_route_alignment_conflicts.csv: check f skipped")
    print(f"{'check':6s}{'rule':32s}{'severity':9s}{'flags':>6s}{'pooled':>7s}{'studies':>8s}")
    for s in summary:
        print(f"{s['check']:6s}{s['rule']:32s}{s['severity']:9s}{s['flags']:6d}"
              f"{s['pooled_rows']:7d}{s['studies']:8d}")
    high = {(f["key"], f["record"], f["row"]) for f in flags if f["severity"] == "high" and f["row"] != ""}
    print(f"rows with a high-severity flag: {len(high)} ({len(high & pooled)} pooled)")
    if args.audit:
        table = calibrate(flags, read_audit(args.audit), rows)
        write_csv(os.path.join(out, "coding_rule_calibration.csv"), list(table[0]), table)
        for t in table:
            print("  ".join(f"{str(v):32s}" if i == 0 else f"{str(v):>6s}" for i, v in enumerate(t.values())))
    print("wrote", os.path.join(out, FLAGS_NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())
