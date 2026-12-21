"""Canonical, **stdlib-only** coding contracts shared by the pipeline, the
analysis suite and the CodingStudio app (frozen exe bundles this module).

This module is the single home of the rules that were previously mirrored in
``suite_common``, ``studio_lib``, ``analysis_lib``, ``agreement_lib`` and
``B_validate``:

* the fully-within (single-arm, no-control) switch and marker rule;
* the DV-completeness rule (``dv_has_effect``) and the contradiction rule;
* stimulus-veracity / dependence-family / component-side decoders;
* the metacognition (confidence) predicate;
* the canonical timepoint classifier (``classify_timepoint``);
* the polarity sign;
* the per-intervention record resolution (``record_interventions`` /
  ``effective_record``);
* the domain vocabulary (imported from ``domain_restriction``) and the guard
  constants (``DID_ABS_MAX``, ``MIN_K_POOL``).

No numpy / pandas here: the packaged ``CodingStudio.exe`` imports this module
directly.  ``suite_common`` re-exports these names (with dict-taking adapters)
so no existing caller changes.
"""

from __future__ import annotations

import os
import re
import sys

# ---------------------------------------------------------------------------
# fully-within switch (kept byte-for-byte compatible with suite_common)
# ---------------------------------------------------------------------------
FULLY_WITHIN_ENV = "INCLUDE_FULLY_WITHIN"
INCLUDE_FULLY_WITHIN_ENV = FULLY_WITHIN_ENV
FULLY_WITHIN_MARKER_SUFFIX = ".fullywithin"

#: |standardised DiD| implausible above this (coded SD likely a SE) -- quality guard.
DID_ABS_MAX = 3.0
#: Minimum number of effects for a pooled estimate to be reported.
MIN_K_POOL = 2


def _env_truthy(value):
    """True for the conventional affirmative values (1/true/yes/on)."""
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "0", "false", "no", "off", "none")


def include_fully_within():
    """True when fully-within studies are explicitly opted in."""
    return _env_truthy(os.environ.get(FULLY_WITHIN_ENV))


def include_fully_within_cli(argv=None):
    """Honour ``--include-fully-within`` on the command line, then report the switch."""
    argv = sys.argv if argv is None else argv
    if "--include-fully-within" in argv:
        os.environ[FULLY_WITHIN_ENV] = "1"
    return include_fully_within()


def is_fully_within(record):
    """True when one experiment record is a fully-within (no-control) study.

    Primary marker: the explicit boolean field ``Fully_Within`` is ``True``.  A
    documented fallback applies ONLY when that field is absent: the record has a
    single arm (``n_arms == 1``) and EVERY eligible primary DV is a within-person
    pre->post contrast (``contrast_type == 4`` AND a measurement before the
    intervention on one side, :func:`is_pre_post_contrast`).  A single group that sees
    every condition (a within-subject design: fact-checked vs control trials) has a
    within-subject CONTROL cell; it is not a no-control study and is never caught
    here, whatever its ``contrast_type``.  ``Title`` is never consulted.
    """
    if not isinstance(record, dict):
        return False
    if "Fully_Within" in record:
        return record.get("Fully_Within") is True
    try:
        if int(record.get("n_arms")) != 1:
            return False
    except (TypeError, ValueError):
        return False
    eligible = [dv for dv in (record.get("DV_Metrics") or [])
                if isinstance(dv, dict) and dv.get("eligible_primary") == 1]
    if not eligible:
        return False
    return all(str(dv.get("contrast_type")).strip() == "4" and is_pre_post_contrast(dv) for dv in eligible)


# a contrast side that is the same people before the intervention ("Pre fact-check",
# "Baseline (pre-intervention)", "own pretest"); not "Pre-bunking", and not a
# within-subject control condition such as "Test-only baseline"
_PRE_SIDE = re.compile(
    r"(?<![a-z])(?:pre(?![a-z-])|pre[\s_-]?(?:intervention|test|correction|fact|treatment|exposure))"
    r"|^\s*before(?![a-z])", re.I)


def is_pre_post_contrast(dv):
    """True when a row compares the same people before and after the intervention.

    The coded timepoints say so (one of them is ``pre`` or a ``change``), or one side of the
    contrast is named as the measurement before the intervention (:data:`_PRE_SIDE`).
    A comparison of conditions measured at ONE time (``timepoint_1`` post, no
    ``timepoint_2``) is not a pre->post contrast, even when the same people are in every
    condition.
    """
    for k in ("timepoint_1", "timepoint_2"):
        if classify_timepoint(dv.get(k), dv=dv) in ("pre", "change"):
            return True
    return any(_PRE_SIDE.search(str(dv.get(k) or "")) for k in ("group1_label", "group2_label"))


def is_uncontrolled_within(dv):
    """True when one row is a within-person change with no control contrast.

    ``contrast_type`` 4 (within-person) and one side of the contrast is the
    measurement before the intervention.  The experiment may have other,
    between-subject arms (so :func:`is_fully_within` does not catch it); such a
    row follows the same switch.  A within-subject comparison with a control
    condition is not affected.
    """
    if str(dv.get("contrast_type")).strip() not in ("4", "4.0"):
        return False
    # the pretest side is named by a label OR by a coded ``pre`` / ``change`` timepoint, exactly as
    # in :func:`is_pre_post_contrast` (a label-only test let timepoint-coded rows into the pools)
    return is_pre_post_contrast(dv)


# ---------------------------------------------------------------------------
# change effects: raw-score standardiser and the pre-post correlation
# ---------------------------------------------------------------------------
#: Pre-post correlation assumed where a study's own is not coded - THE one place.
#: Median of the per-study correlations in this project's participant data (157
#: pre/post pairs, 45 studies): .63; see Scripts/CHANGE_STANDARDISER_NOTE.md.
DEFAULT_PREPOST_R = 0.6
#: The values the sensitivity tables set instead of the default.
PREPOST_R_SENSITIVITY = (0.3, 0.7)
EFFECT_STANDARDISERS = ("raw_pre", "raw_post_pooled", "change_score", "model_residual",
                        "unknown")


def effect_standardiser(dv):
    """The row's coded ``effect_standardiser``, or ``""``."""
    value = str(dv.get("effect_standardiser") or "").strip().lower()
    return value if value in EFFECT_STANDARDISERS else ""


def prepost_r(dv, default=None):
    """``(r, own)``: the study's coded pre-post correlation, else the default."""
    try:
        r = float(dv.get("prepost_r"))
    except (TypeError, ValueError):
        r = None
    if r is not None and -1 < r < 1:
        return r, True
    return DEFAULT_PREPOST_R if default is None else default, False


def raw_scale_variance_factor(dv, default_r=None):
    """What converting this row's coded effect to the raw-score SD multiplies its
    variance by (the effect by the square root), or None when it stays as it is.

    A change-score SD is ``SD * sqrt(2 (1 - r))``, the residual SD of a model
    with the pretest as covariate ``SD * sqrt(1 - r^2)`` (equal pretest and
    posttest SDs; Morris & DeShon, 2002).
    """
    kind = effect_standardiser(dv)
    if kind not in ("change_score", "model_residual"):
        return None
    r = prepost_r(dv, default_r)[0]
    return 2 * (1 - r) if kind == "change_score" else 1 - r * r


# ---------------------------------------------------------------------------
# totals and their parts / the "prefer parts" switch
# ---------------------------------------------------------------------------
#: Owner decision 2026-12-09 (policy P-double, "keep the total, drop the parts"), with a
#: switch: depending on the question either reading can be the better one.  A row says
#: ``aggregate_role = part`` and names its total in ``part_of`` (the total's ``dv_name``,
#: or a group id the total carries in its own ``part_of`` with ``aggregate_role = total``);
#: both stay ``eligible_primary = 1``.  By default the TOTAL is pooled and every part is
#: left out; with ``PREFER_PARTS=1`` / ``--prefer-parts`` the parts are pooled and the
#: totals they name are left out.  Never both.
PREFER_PARTS_ENV = "PREFER_PARTS"
AGGREGATE_ROLES = ("total", "part")
PART_REASON = "part of a total (the default pools the total)"
TOTAL_REASON = "total replaced by its parts (prefer parts)"


def prefer_parts():
    """True when the parts are pooled instead of their totals (opt-in)."""
    return _env_truthy(os.environ.get(PREFER_PARTS_ENV))


def prefer_parts_cli(argv=None):
    """Honour ``--prefer-parts`` on the command line, then report the switch."""
    argv = sys.argv if argv is None else argv
    if "--prefer-parts" in argv:
        os.environ[PREFER_PARTS_ENV] = "1"
    return prefer_parts()


def aggregate_role(dv):
    """The row's coded ``aggregate_role`` (``total`` / ``part``), or ``""``."""
    value = str((dv or {}).get("aggregate_role") or "").strip().lower()
    return value if value in AGGREGATE_ROLES else ""


def _aggregate_name(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _aggregate_cell(dv):
    return (str(dv.get("Intervention_ID") or ""), _aggregate_name(dv.get("group1_label")),
            _aggregate_name(dv.get("group2_label")), _aggregate_name(dv.get("timepoint_1")))


def aggregate_rows(dvs, prefer=None):
    """``({index: reason}, [unresolved parts])`` for the DV rows of ONE experiment.

    Only ``eligible_primary == 1`` rows take part.  Default: every part is left out.
    ``prefer`` (default: the switch): the totals the parts name are left out and the
    parts stay.  A part names its total by ``part_of``; among the rows of that name (or
    carrying that group id as a total) those of the part's own comparison (intervention,
    arms, timepoint) are taken, else all of that intervention.  A part whose total cannot
    be found is listed as unresolved and drops nothing: its total, if any, stays.
    """
    prefer = prefer_parts() if prefer is None else bool(prefer)
    rows = [(i, dv) for i, dv in enumerate(dvs or [])
            if isinstance(dv, dict) and dv.get("eligible_primary") == 1]
    parts = [(i, dv) for i, dv in rows if aggregate_role(dv) == "part"]
    if not parts:
        return {}, []
    if not prefer:
        return {i: PART_REASON for i, _ in parts}, []
    part_index = {i for i, _ in parts}
    others = [(i, dv) for i, dv in rows if i not in part_index]
    dropped, unresolved = {}, []
    for i, part in parts:
        target = _aggregate_name(part.get("part_of"))
        named = [(j, dv) for j, dv in others if target and (
            _aggregate_name(dv.get("dv_name")) == target
            or (aggregate_role(dv) == "total" and _aggregate_name(dv.get("part_of")) == target))
            and str(dv.get("Intervention_ID") or "") == str(part.get("Intervention_ID") or "")]
        if not named:
            unresolved.append(i)
            continue
        same = [(j, dv) for j, dv in named if _aggregate_cell(dv) == _aggregate_cell(part)]
        for j, _dv in same or named:
            dropped[j] = TOTAL_REASON
    return dropped, unresolved


# ---------------------------------------------------------------------------
# outcome scope / the transfer switch
# ---------------------------------------------------------------------------
#: ``outcome_scope`` of a DV row; empty means "not judged", which counts as before.
OUTCOME_SCOPES = ("core", "transfer", "unrelated")
TRANSFER_ENV = "INCLUDE_TRANSFER"
#: ``contrast_type`` values that never compare an intervention with a control.
NOT_A_CONTROL_CONTRAST = ("3", "8", "10", "11", "12", "13")


def outcome_scope(dv):
    """The row's coded ``outcome_scope``, or ``""``."""
    scope = str(dv.get("outcome_scope") or "").strip().lower()
    return scope if scope in OUTCOME_SCOPES else ""


# ---------------------------------------------------------------------------
# how participants were assigned (owner decision 2026-12-09: non-randomised designs are KEPT,
# coded as a moderator and left out of one sensitivity analysis)
# ---------------------------------------------------------------------------
#: ``randomisation`` of an experiment record; empty means "not coded", which counts as before.
RANDOMISATION_VALUES = ("individual", "cluster", "quasi_experimental", "self_selected", "not_reported")
#: the values the sensitivity analysis "without non-randomised designs" leaves out.
NON_RANDOMISED = ("quasi_experimental", "self_selected")


def randomisation(rec):
    """The experiment record's coded ``randomisation``, or ``""`` (never guessed)."""
    value = str((rec or {}).get("randomisation") or "").strip().lower()
    return value if value in RANDOMISATION_VALUES else ""


#: ``paradigm`` of an experiment record: the kind of misinformation research it belongs to; empty = not
#: coded, which is its OWN level (never read as "news").
PARADIGM_VALUES = ("news_misinformation", "eyewitness_misinformation", "health_misinformation", "other")


def paradigm(rec):
    """The experiment record's coded ``paradigm``, or ``""`` (never guessed)."""
    value = str((rec or {}).get("paradigm") or "").strip().lower()
    return value if value in PARADIGM_VALUES else ""


def quality_concern(rec):
    """The record's ``quality_concern`` text, or ``""`` (any non-empty text is a concern)."""
    return str((rec or {}).get("quality_concern") or "").strip()


def is_non_randomised(rec):
    """True when the record is coded quasi-experimental or self-selected."""
    return randomisation(rec) in NON_RANDOMISED


def include_transfer():
    """True when the transfer pool is asked for (it never changes the core pools)."""
    return _env_truthy(os.environ.get(TRANSFER_ENV))


def include_transfer_cli(argv=None):
    """Honour ``--include-transfer`` on the command line, then report the switch."""
    argv = sys.argv if argv is None else argv
    if "--include-transfer" in argv:
        os.environ[TRANSFER_ENV] = "1"
    return include_transfer()


def switch_state():
    """The state of the switches that change a pooled table, as a marker text.

    ``1`` / ``0`` for the fully-within switch, followed by ``p`` when "prefer parts"
    is on (a table built under the default carries the same ``0`` / ``1`` as before).
    """
    return ("1" if include_fully_within() else "0") + ("p" if prefer_parts() else "")


def write_fully_within_marker(path):
    """Record the switch state beside a spec table (cache correctness)."""
    try:
        with open(str(path) + FULLY_WITHIN_MARKER_SUFFIX, "w", encoding="utf-8") as fh:
            fh.write(switch_state())
    except OSError:
        pass


def fully_within_marker_matches(path):
    """True when ``path`` was last written under the current switches."""
    want = switch_state()
    try:
        with open(str(path) + FULLY_WITHIN_MARKER_SUFFIX, encoding="utf-8") as fh:
            return fh.read().strip() == want
    except OSError:
        return False


def fully_within_report(n_skipped, what="record(s)"):
    """One consistent transparency line for the fully-within filter."""
    state = "included (opt-in)" if include_fully_within() else "excluded"
    switch = ("INCLUDE_FULLY_WITHIN=1" if include_fully_within()
              else "INCLUDE_FULLY_WITHIN unset")
    return (f"fully-within: {n_skipped} {what} {state} "
            f"[{switch}; pass --include-fully-within to include]")


# ---------------------------------------------------------------------------
# DV completeness (ONE rule shared by B_validate and studio_lib)
# ---------------------------------------------------------------------------
#: The six-descriptives route (n1i,m1i,sd1i,n2i,m2i,sd2i).
_DESCRIPTIVE_FIELDS = ("n1i", "m1i", "sd1i", "n2i", "m2i", "sd2i")


def _present(dv, *keys):
    return all(dv.get(k) is not None for k in keys)


def dv_has_effect(dv):
    """True when one coded ``DV_Metric`` carries a usable numeric effect.

    The ONE completeness rule: descriptives, or any coded fallback route
    (t / F / r / yi+vi / d or g with arm n's / beta with its SE / odds-ratio with
    its CI).  This is the union of ``B_validate.has_fallback`` and the app's
    ``studio_lib.dv_metrics_state`` routes, so the save-time validator and the
    pipeline gate can never disagree again.

    Arm sizes: a route that needs ``n1i``/``n2i`` also accepts a bare ``n_total``
    for a balanced two-arm design (``n1 = n2 = n_total / 2``), matching
    ``stat_core.meta_effect``.  A standardised regression coefficient is usable
    from ``beta_val`` together with its ``beta_se`` (or ``sei``/``vi``/``n_total``).
    """
    if not isinstance(dv, dict):
        return False
    if _present(dv, *_DESCRIPTIVE_FIELDS):
        return True
    n1, n2, nt = dv.get("n1i"), dv.get("n2i"), dv.get("n_total")
    arms = n1 is not None and n2 is not None
    arms_or_total = arms or nt is not None      # balanced design: n1 = n2 = n_total / 2
    if dv.get("t_val") is not None and arms_or_total:
        return True
    if _present(dv, "F_val", "df_num", "df_den", "n1i", "n2i"):
        return True
    if dv.get("F_val") is not None and dv.get("df_num") == 1 and arms_or_total:
        return True
    if _present(dv, "r_val", "n_total"):
        return True
    if dv.get("fisher_z") is not None and (arms_or_total or dv.get("fisher_z_se") is not None):
        return True
    if dv.get("yi") is not None and (dv.get("vi") is not None or dv.get("sei") is not None):
        return True
    if (dv.get("d_val") is not None or dv.get("g_val") is not None) and arms_or_total:
        return True
    if dv.get("beta_val") is not None and (
            dv.get("beta_se") is not None or dv.get("sei") is not None
            or dv.get("vi") is not None or nt is not None):
        return True
    if _present(dv, "odds_ratio", "or_ci_low", "or_ci_high"):
        return True
    return False


_PREPOST_CELLS = ("m1i_pre", "sd1i_pre", "m2i_pre", "sd2i_pre", "m1i_post", "sd1i_post", "m2i_post", "sd2i_post")


def dv_has_prepost_cells(dv):
    """True when a DV carries the pre AND post mean / SD of both arms (and the arm sizes): the
    pipeline derives the difference in differences from them (``did_effect``), although the
    row has no ``m1i`` / ``sd1i`` of its own."""
    if not isinstance(dv, dict) or not _present(dv, *_PREPOST_CELLS):
        return False
    n1 = dv.get("n1i") if dv.get("n1i") is not None else dv.get("n1i_post", dv.get("n1i_pre"))
    n2 = dv.get("n2i") if dv.get("n2i") is not None else dv.get("n2i_post", dv.get("n2i_pre"))
    return n1 is not None and n2 is not None


def dv_is_complete(dv):
    """The completeness rule of the save-time validator and the app: a usable effect
    (``dv_has_effect``) or the pre / post cells of both arms.  The contradiction rule below stays
    on ``dv_has_effect``: a row with cells AND a reason is not called contradictory."""
    return bool(dv_has_effect(dv) or dv_has_prepost_cells(dv))


def dv_missing_reason_contradiction(dv):
    """True when a coded DV carries BOTH a numeric effect and a stated absence.

    An eligible contrast with a computable effect *and* a non-empty
    ``missing_metrics_reason`` is contradictory: the coder flagged the effect as
    unavailable while supplying one.  Such rows are excluded from pooling but
    stay visible in the export.
    """
    if not isinstance(dv, dict):
        return False
    reason = str(dv.get("missing_metrics_reason") or "").strip()
    return bool(reason) and dv_has_effect(dv)


# ---------------------------------------------------------------------------
# controlled dv_domain vocabulary (single source: domain_restriction)
# ---------------------------------------------------------------------------
try:  # domain_restriction is stdlib-only, so it bundles with the exe too
    import domain_restriction as _DR  # noqa: E402
    DV_DOMAINS = list(_DR.DV_DOMAINS)
    SUSCEPTIBILITY_DOMAINS = list(_DR.SUSCEPTIBILITY_DOMAINS)
    NON_OUTCOME_DOMAINS = list(_DR.NON_OUTCOME_DOMAINS)
except Exception:  # pragma: no cover - fallback snapshot (kept in sync manually)
    DV_DOMAINS = ["technique_recognition", "credibility", "sharing_intention",
                  "search_behavior", "attitude_policy", "trust",
                  "media_literacy_attitudes", "critical_thinking", "other"]
    SUSCEPTIBILITY_DOMAINS = ["credibility", "sharing_intention", "technique_recognition"]
    NON_OUTCOME_DOMAINS = ["confidence"]


# ---------------------------------------------------------------------------
# stimulus veracity / dependence family / component side
# ---------------------------------------------------------------------------
_TRUE_TOKENS = re.compile(
    r"non[-_ ]?manipulat|nonmanipulat|non[-_ ]?misinformation|"
    r"\btrue\b|\breal\b|\bfactual\b|\baccurate\b|legitimate|genuine", re.I)
_FALSE_TOKENS = re.compile(
    r"\bmanipulat|misinformation|\bfalse\b|\bfake\b|misleading|inaccurate", re.I)
_DIFF_TOKENS = re.compile(r"discern|_diff\b|difference|signal_detection", re.I)

_DIFFERENCE_SCORE_TYPES = {
    "discernment_difference", "proportion_difference", "signal_detection_auc",
    "signal_detection_d_prime", "signal_detection_other", "composite",
}
_COMPONENT_SCORE_TYPES = {
    "separate_true", "separate_false", "separate_manipulative", "separate_nonmanipulative",
}
_COMPONENT_TRUE_TYPES = {"separate_true", "separate_nonmanipulative"}
_COMPONENT_FALSE_TYPES = {"separate_false", "separate_manipulative"}
_DIFFERENCE_DEFINED_RE = re.compile(
    r"discern|\bdiff\b|difference|minus|non[-_ ]?manipulat.*[-−]\s*manipulat|"
    r"true.*[-−]\s*false|d['\u2032]?\b|auc", re.I)

DV_FAMILY_DIFFERENCE = "difference"
DV_FAMILY_COMPONENT = "separate_component"
DV_FAMILY_OTHER = "other"


def _as_token_set(value):
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        return {str(v).strip().lower() for v in value if v is not None and str(v).strip()}
    s = str(value).strip().lower()
    return {s} if s else set()


#: What a DV's score is based on, as the coder says it (owner decision 2026-12-09):
#: ``combined`` - true and false items together (a discernment difference, d', an
#: overall accuracy over both veracities); ``true_only`` / ``false_only`` - one
#: veracity; ``not_veracity`` - a scale or a behaviour that does not depend on it.
VERACITY_BASES = ("combined", "true_only", "false_only", "not_veracity")


def veracity_basis(dv_or_value):
    """The coded ``veracity_basis`` of a DV row (or of a bare value), or ``""``."""
    value = dv_or_value.get("veracity_basis") if isinstance(dv_or_value, dict) else dv_or_value
    value = str(value or "").strip().lower()
    return value if value in VERACITY_BASES else ""


def dv_veracity(name, score_types=None, notes="", domains=None, basis=""):
    """Canonical true/false/'' stimulus-veracity label.

    A coded ``basis`` (``veracity_basis``) decides: ``true_only`` -> ``"true"``,
    ``false_only`` -> ``"false"``, the other two -> ``""``.  Without it:

    Mapping (see AGENTS.md / harmonizer_template.py):
      * ``separate_true`` / ``separate_nonmanipulative`` -> ``"true"``;
      * ``separate_false`` / ``separate_manipulative``   -> ``"false"``;
      * difference / composite / signal-detection scores -> ``""`` (no veracity);
      * confidence/certainty DVs -> ``""``;
      * otherwise decode the DV-name tokens.
    """
    basis = veracity_basis(basis)
    if basis:
        return {"true_only": "true", "false_only": "false"}.get(basis, "")
    st = _as_token_set(score_types)
    nm = str(name or "")
    doms = _as_token_set(domains)
    if st & {"discernment_difference", "signal_detection_auc",
             "signal_detection_d_prime", "signal_detection_other"}:
        return ""
    if "confidence" in doms or re.search(r"confidence", nm, re.I):
        return ""
    if _DIFF_TOKENS.search(nm):
        return ""
    if st & _COMPONENT_TRUE_TYPES:
        return "true"
    if st & _COMPONENT_FALSE_TYPES:
        return "false"
    if _TRUE_TOKENS.search(nm):
        return "true"
    if _FALSE_TOKENS.search(nm):
        return "false"
    return ""


def dv_family(name, score_types=None, defined="", basis=""):
    """Classify a DV into a dependence family (difference / component / other).

    The coded ``basis`` (``veracity_basis``) decides when it is set: ``combined`` is
    the difference family, ``true_only`` / ``false_only`` a component, ``not_veracity``
    neither.  Without it the ``score_types`` tokens (then ``defined``) decide, as before.
    """
    basis = veracity_basis(basis)
    if basis:
        return {"combined": DV_FAMILY_DIFFERENCE, "true_only": DV_FAMILY_COMPONENT,
                "false_only": DV_FAMILY_COMPONENT}.get(basis, DV_FAMILY_OTHER)
    st = _as_token_set(score_types)
    if st & _DIFFERENCE_SCORE_TYPES:
        return DV_FAMILY_DIFFERENCE
    if st & _COMPONENT_SCORE_TYPES:
        return DV_FAMILY_COMPONENT
    if _DIFFERENCE_DEFINED_RE.search(str(defined or "")):
        return DV_FAMILY_DIFFERENCE
    return DV_FAMILY_OTHER


def dv_component_side(name, score_types=None, basis=""):
    """Return ``'true'``/``'false'`` for a per-veracity component DV, else ``''``."""
    basis = veracity_basis(basis)
    if basis:
        return {"true_only": "true", "false_only": "false"}.get(basis, "")
    st = _as_token_set(score_types)
    if st & _COMPONENT_TRUE_TYPES:
        return "true"
    if st & _COMPONENT_FALSE_TYPES:
        return "false"
    return ""


_METACOG_RE = re.compile(r"metacog|confidence|certainty", re.I)


def is_metacognition(domain, name=""):
    """True when a DV is a confidence/certainty/metacognition rating.

    ``uncertainty`` is a distinct construct and is not treated as confidence.
    """
    for s in (str(domain or ""), str(name or "")):
        if not s:
            continue
        if re.search(r"uncertain", s, re.I):
            continue
        if _METACOG_RE.search(s):
            return True
    return False


# ---------------------------------------------------------------------------
# canonical timepoint classifier
# ---------------------------------------------------------------------------
POST_EXACT = {
    "post", "posttest", "post_test", "post_decision", "post_training", "post_w2",
    "post_intervention", "post_0_to_7h", "post_verification", "post_intervention_1",
    "post_t4", "post_7h_window", "post (time 2)", "lecture1_post", "immediate",
    "first_endline_immediate", "t1_immediate", "time 1 (immediate)", "endline",
    "post_video", "post_treatment", "post_message",
    "post_intervention_2", "post_attack", "posttreatment", "postpartum_hospital",
    "after_labeling", "label_removed", "endline (3-5 months)", "pei",
}
FOLLOWUP_EXACT = {
    "time 2 (7-day)", "peii", "peiii", "t2_2weeks",
}
PRE_EXACT = {
    "cross_sectional", "cross-sectional", "label_present", "predifference",
}
T_LABEL_EXACT = {
    "T0": "pre", "T1": "pre", "T2": "post", "T3": "followup", "T4": "followup",
    "t0": "pre", "t1": "pre", "t2": "post", "t3": "post", "t4": "post",
}
TIMEPOINT_STUDY_OVERRIDES = {}

# Timepoint terms are matched as WORDS ("_", "-" and digits separate words), so
# "followers" or "unfollow" is not a follow-up and "expressed" is not a pretest.
_FOLLOWUP_TERM = re.compile(r"(?<![a-z])(?:follow[\s_-]?ups?|fu)(?![a-z])", re.I)
_PRE_TERM = re.compile(
    r"(?<![a-z])(?:pre(?![a-z])|pre[\s_-]?(?:test|treat[a-z]*|training|intervention|exposure)"
    r"|baseline|before(?![a-z]))", re.I)
_POST_TERM = re.compile(r"(?<![a-z])post", re.I)


def says_followup(text):
    """True when ``text`` names a follow-up measurement ("follow-up", "followup_2w")."""
    return bool(_FOLLOWUP_TERM.search(str(text or "")))


def says_pre(text):
    """True when ``text`` names a pretest / baseline measurement."""
    return bool(_PRE_TERM.search(str(text or "")))


def says_post(text):
    """True when a word of ``text`` starts with "post" (posttest, post_w2, ...)."""
    return bool(_POST_TERM.search(str(text or "")))


#: ``posttest_type`` values that mean "measured after a delay".
DELAYED_POSTTEST = ("2", "2.0", "delayed")


def is_delayed_posttest(dv):
    """True when the coding says this posttest was a delayed one.

    Owner decision (2026-12-08): such a row answers the follow-up question even
    when its timepoint says "post".  ``posttest_type`` 3 ("both") is not listed:
    there the timepoint text decides.  A row that only names a pretest or a
    change between later measurements is not a delayed posttest.
    """
    if str(dv.get("posttest_type")).strip().lower() not in DELAYED_POSTTEST:
        return False
    named = [str(dv.get(k)).strip() for k in ("timepoint_1", "timepoint_2")
             if str(dv.get(k) or "").strip().lower() not in ("", "none", "nan")]
    return not named or any(says_post(s) or classify_timepoint(s, dv=dv) == "post"
                            for s in named)


_BASELINE_NAME = re.compile(
    r"^(?:pre|pre[\s_-]?test|pre[\s_-]?intervention|pre[\s_-]?treatment|baseline|t0)"
    r"(?:[\s_-]*(?:w|wave)?\d+)?(?:\s*\(.*\))?$", re.I)


def pretest_only_kind(dv):
    """What a row means whose every named timepoint reads as "pre".

    ``"baseline"``: a pretest, never an outcome.  ``"step"``: measured before a
    later step of the study ("pre_verification", "pre_training"), so after the
    contrasted intervention - a posttest.  ``""``: the row names another
    measurement too, or none.
    """
    named = [str(dv.get(k)).strip() for k in ("timepoint_1", "timepoint_2")
             if str(dv.get(k) or "").strip().lower()
             not in ("", "none", "nan", "cross_sectional", "cross-sectional")]
    if not named or not all(classify_timepoint(s, dv=dv) == "pre" and not says_post(s.lower())
                            for s in named):
        return ""
    return "baseline" if any(_BASELINE_NAME.match(s) for s in named) else "step"


def _wave_bucket(dv, label):
    """Resolve a ``wave*`` label for the study that emitted it (posttest_type)."""
    pt = dv.get("posttest_type") if isinstance(dv, dict) else None
    try:
        pti = int(pt)
    except (TypeError, ValueError):
        pti = None
    if pti == 1:
        return "post"
    if pti in (2, 3):
        return "followup"
    if pti == 4:
        return "pre"
    m = re.search(r"wave\s*([0-9]+)", str(label or ""))
    if m and int(m.group(1)) <= 2:
        return "post"
    return "followup"


def classify_timepoint(label, dv=None, study_key=None):
    """Map a coded ``timepoint_1``/``timepoint_2`` to a routing bucket.

    Returns ``post`` / ``pre`` / ``followup`` / ``change`` / ``post_assumed`` /
    ``other`` (the vocabulary consumed by ``metaanalysis.py`` and the suite).
    ``dv`` (the coded contrast) and ``study_key`` only refine genuinely
    ambiguous labels -- currently the ``wave*`` family via ``posttest_type``.
    """
    if label is None:
        return "post_assumed"
    raw = str(label).strip()
    if raw == "" or raw.lower() in ("none", "nan", "nat", "<na>"):
        return "post_assumed"
    s = raw.lower()
    if raw in T_LABEL_EXACT:
        return T_LABEL_EXACT[raw]
    if study_key is not None:
        ov = TIMEPOINT_STUDY_OVERRIDES.get((str(study_key), raw))
        if ov:
            return ov
    if s in POST_EXACT:
        return "post"
    if s in FOLLOWUP_EXACT:
        return "followup"
    if s in PRE_EXACT:
        return "pre"
    if "wave" in s:
        return _wave_bucket(dv, s)
    if says_followup(s):
        return "followup"
    if says_pre(s) or s in ("base", "cross_sectional"):
        return "pre"
    if "change" in s or "minus" in s:
        return "change"
    return "other"


# ---------------------------------------------------------------------------
# polarity sign (0 / "0" / False / 0.0 => higher is worse)
# ---------------------------------------------------------------------------
def polarity_sign(dv):
    """-1 when higher scores are worse, else +1."""
    if isinstance(dv, dict):
        p = dv.get("dv_polarity")
    else:
        p = dv
    if p in (0, "0", False, 0.0):
        return -1.0
    return 1.0


# ---------------------------------------------------------------------------
# per-intervention record resolution (PER_INTERVENTION_MODEL.md)
# ---------------------------------------------------------------------------
INTERVENTIONS_KEY = "Interventions"


def _intervention_entries(record):
    if not isinstance(record, dict):
        return []
    ivs = record.get(INTERVENTIONS_KEY)
    if isinstance(ivs, list):
        return [iv for iv in ivs if isinstance(iv, dict)]
    return []


def record_has_interventions(record):
    """True when the record carries an explicit (non-empty) ``Interventions`` list."""
    return bool(_intervention_entries(record))


def record_interventions(record):
    """One entry per intervention of an experiment record.

    Explicit ``Interventions`` entries are returned as-is.  Otherwise a single
    implicit intervention is synthesised from the record's own parent coding, so
    a record with no ``Interventions`` key stays one analysis unit.
    """
    entries = _intervention_entries(record)
    if entries:
        return entries
    return [{
        "Intervention_ID": "",
        "Intervention_Type": (record.get("Intervention_Type")
                              if isinstance(record, dict) else None),
        "label": "",
        "overrides": {},
        "implicit": True,
    }]


def effective_record(record, intervention_id=None):
    """Parent coding of ``record`` deep-merged with one intervention's overrides.

    ``intervention_id`` may be an intervention dict, an ``Intervention_ID``
    string, or ``None``.  ``None`` (or an undeclared id) returns the parent
    record unchanged.
    """
    if not isinstance(record, dict):
        return {}
    iv = intervention_id
    if isinstance(iv, str):
        iv = next((x for x in _intervention_entries(record)
                   if str(x.get("Intervention_ID")) == iv), None)
    if not isinstance(iv, dict):
        return dict(record)
    eff = dict(record)
    iid = iv.get("Intervention_ID")
    if iid not in (None, ""):
        eff["Intervention_ID"] = iid
    if iv.get("Intervention_Type") is not None:
        eff["Intervention_Type"] = iv.get("Intervention_Type")
    if iv.get("label") not in (None, ""):
        eff["_intervention_label"] = iv.get("label")
    ov = iv.get("overrides")
    if isinstance(ov, dict):
        for key, val in ov.items():
            eff[key] = val
    return eff
