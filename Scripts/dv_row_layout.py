"""Where a result (DV) field appears in the coding form's result row.

The coding form shows one row per result (a coded contrast).  A row carries
about thirty fields, and the form must not keep that layout as a list of field
names in its own code: every field declares its own place in the row, and the
rarely used ones are folded away behind "More".  Both are OPTIONAL DISPLAY
PROPERTIES of a scheme field (see ``scheme_lib``):

``layer``    - ``"outcome"`` | ``"contrast"`` | ``"numbers"`` | ``"detail"``.
               ``outcome`` is what was measured, ``contrast`` is which arms and
               timepoints the row compares, ``numbers`` is the statistics and
               cell values, ``detail`` is everything else that documents the
               row.  Absent means "no layer": a field outside the result-row
               scope never carries one, and a scheme written before this
               property existed stays valid.
``advanced`` - true when the form folds the field away behind "More" by
               default (it is used in under 10 % of rows).

Neither property changes a stored coding: field names, types and values are
untouched.  They only tell the form how to lay the row out.

This module is the single source of the CAMPAIGN's assignment.  The legacy
converter (``scheme_legacy``) puts it on every metric field of the scheme it
produces, and the materialised ``schema.json`` build
(``build_coding_schema``) puts it on the DV fields it writes, so the scheme,
the app's schema and the legacy view can never disagree.
"""

from __future__ import annotations

#: The layers of a result row, in the order the form lays them out.
ROW_LAYERS = ("outcome", "contrast", "numbers", "detail")

#: Human labels for the layers (the scheme editor and the coding form).
ROW_LAYER_LABELS = {
    "outcome": "Outcome",
    "contrast": "Comparison",
    "numbers": "Numbers",
    "detail": "Details",
}

# The campaign's assignment of the DV fields of the misinformation scheme.
# Every DV field of the scheme carries exactly one layer; a field added later
# carries none until someone says where it belongs.
_NAMES_BY_LAYER = {
    # what was measured
    "outcome": (
        "dv_name", "dv_domain", "score_types", "veracity_basis",
        "discernment_defined_as", "dv_polarity", "outcome_scope", "scale_type", "scale_points", "scale_min",
        "scale_max",
    ),
    # which arms and timepoints the row compares
    "contrast": (
        "comparison_label", "group1_label", "group2_label", "contrast_type",
        "eligible_primary", "timepoint_1", "timepoint_2", "posttest_type",
        "delay_weeks",
    ),
    # the statistics and the cell values they are computed from
    "numbers": (
        "n1i", "m1i", "sd1i", "n2i", "m2i", "sd2i",
        "n1i_pre", "m1i_pre", "sd1i_pre", "n2i_pre", "m2i_pre", "sd2i_pre",
        "n1i_post", "m1i_post", "sd1i_post", "n2i_post", "m2i_post", "sd2i_post",
        "n_total", "t_val", "F_val", "df_num", "df_den", "r_val",
        "fisher_z", "fisher_z_se", "prepost_r", "yi", "vi",
        "sei", "d_val", "g_val", "d_ci_low", "d_ci_high", "g_ci_low",
        "g_ci_high", "d_se", "g_se", "log_odds", "odds_ratio", "or_ci_low",
        "or_ci_high", "risk_ratio", "beta_val", "beta_se", "z_val", "eta2_p",
        "eta2_p_ci_low", "eta2_p_ci_high", "chi2_val", "p_val", "p_censored",
        "missing_metrics_reason",
    ),
    # everything else that documents the row
    "detail": (
        "effect_size_type_reported", "effect_standardiser", "aggregate_role", "part_of",
        "effect_favors",
        "effect_direction_meaning",
        "conversion_method", "conversion_inputs", "cell_descriptives",
        "source_location", "source_quote", "source_span",
    ),
}

#: ``{field name: layer}`` for every DV field of the campaign's scheme.
LAYER_BY_NAME = {
    name: layer
    for layer, names in _NAMES_BY_LAYER.items()
    for name in names
}

#: The DV fields used in under 10 % of rows: the form folds them away.
ADVANCED = frozenset({
    "aggregate_role", "part_of",
    "prepost_r",
    "discernment_defined_as",
    "n1i_pre", "m1i_pre", "sd1i_pre", "n2i_pre", "m2i_pre", "sd2i_pre",
    "sd1i_post", "m2i_post", "sd2i_post",
    "z_val", "chi2_val", "r_val", "fisher_z", "fisher_z_se", "log_odds", "odds_ratio",
    "or_ci_low", "or_ci_high", "risk_ratio",
    "eta2_p_ci_low", "eta2_p_ci_high",
    "d_ci_low", "d_ci_high", "g_ci_low", "g_ci_high", "d_se", "g_se",
})

# What a coder reads for each result field: plain words, sentence case.  The
# stored names stay as they are.
FIELD_LABELS = {
    "dv_name": "Outcome name",
    "dv_domain": "Domains",
    "score_types": "Score types",
    "veracity_basis": "Based on veracity",
    "discernment_defined_as": "How discernment is defined",
    "dv_polarity": "Better if",
    "scale_type": "Scale type",
    "scale_points": "Scale points",
    "scale_min": "Scale minimum",
    "scale_max": "Scale maximum",
    "comparison_label": "Comparison",
    "group1_label": "Group 1",
    "group2_label": "Group 2",
    "contrast_type": "Type of comparison",
    "eligible_primary": "Primary result",
    "outcome_scope": "Outcome scope",
    "effect_standardiser": "Standardised by",
    "aggregate_role": "Total or part",
    "part_of": "Part of",
    "prepost_r": "Pre-post correlation",
    "timepoint_1": "Time",
    "timepoint_2": "Second time",
    "posttest_type": "Posttest timing",
    "delay_weeks": "Delay (weeks)",
    "n1i": "N, group 1",
    "m1i": "Mean, group 1",
    "sd1i": "SD, group 1",
    "n2i": "N, group 2",
    "m2i": "Mean, group 2",
    "sd2i": "SD, group 2",
    "n1i_pre": "N before, group 1",
    "m1i_pre": "Mean before, group 1",
    "sd1i_pre": "SD before, group 1",
    "n2i_pre": "N before, group 2",
    "m2i_pre": "Mean before, group 2",
    "sd2i_pre": "SD before, group 2",
    "n1i_post": "N after, group 1",
    "m1i_post": "Mean after, group 1",
    "sd1i_post": "SD after, group 1",
    "n2i_post": "N after, group 2",
    "m2i_post": "Mean after, group 2",
    "sd2i_post": "SD after, group 2",
    "n_total": "Total N",
    "t_val": "t statistic",
    "F_val": "F statistic",
    "df_num": "df numerator",
    "df_den": "df denominator",
    "z_val": "z statistic",
    "chi2_val": "Chi-square statistic",
    "r_val": "Correlation r",
    "fisher_z": "Fisher z",
    "fisher_z_se": "Fisher z, standard error",
    "beta_val": "Regression beta",
    "beta_se": "Regression beta, standard error",
    "log_odds": "Log odds",
    "odds_ratio": "Odds ratio",
    "or_ci_low": "Odds ratio CI, lower",
    "or_ci_high": "Odds ratio CI, upper",
    "risk_ratio": "Risk ratio",
    "p_val": "p value",
    "p_censored": "p value given as",
    "eta2_p": "Partial eta squared",
    "eta2_p_ci_low": "Partial eta squared CI, lower",
    "eta2_p_ci_high": "Partial eta squared CI, upper",
    "d_val": "Cohen's d",
    "g_val": "Hedges' g",
    "d_ci_low": "d CI, lower",
    "d_ci_high": "d CI, upper",
    "g_ci_low": "g CI, lower",
    "g_ci_high": "g CI, upper",
    "d_se": "d, standard error",
    "g_se": "g, standard error",
    "yi": "Effect size",
    "vi": "Effect size variance",
    "sei": "Effect size standard error",
    "missing_metrics_reason": "Why numbers are missing",
    "effect_size_type_reported": "Reported effect size",
    "effect_favors": "Effect favors",
    "effect_direction_meaning": "What the direction means",
    "conversion_method": "Conversion method",
    "conversion_inputs": "Conversion inputs",
    "cell_descriptives": "Descriptives per group and time",
    "source_location": "Source location",
    "source_quote": "Source quote",
    "source_span": "Source position in the PDF",
}

# Display names of the levels where the schema's own wording does not read with
# the field's label ("Better if: lower score / higher score").
OPTION_LABELS = {
    "dv_polarity": {0: "Lower score", 1: "Higher score"},
}


def layer_of(name):
    """The result-row layer of a DV field, or ``None``."""
    return LAYER_BY_NAME.get(str(name or ""))


def is_advanced(name):
    """Whether the form folds this DV field away by default."""
    return str(name or "") in ADVANCED


def problems():
    """Structural problems with the table itself (empty when it is sound).

    Used by the scheme self-tests: the table must name each field once, every
    advanced field must also carry a layer, and both must be real layer ids.
    """
    found = []
    seen = {}
    for layer, names in _NAMES_BY_LAYER.items():
        if layer not in ROW_LAYERS:
            found.append(f"unknown layer id {layer!r}")
        for name in names:
            if name in seen:
                found.append(f"{name!r} is in {seen[name]!r} and {layer!r}")
            seen[name] = layer
    for name in sorted(ADVANCED - set(seen)):
        found.append(f"advanced field {name!r} carries no layer")
    return found
