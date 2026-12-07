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
        "dv_name", "dv_domain", "score_types", "discernment_defined_as",
        "dv_polarity", "scale_type", "scale_points", "scale_min", "scale_max",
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
        "n_total", "t_val", "F_val", "df_num", "df_den", "r_val", "yi", "vi",
        "sei", "d_val", "g_val", "d_ci_low", "d_ci_high", "g_ci_low",
        "g_ci_high", "d_se", "g_se", "log_odds", "odds_ratio", "or_ci_low",
        "or_ci_high", "risk_ratio", "beta_val", "beta_se", "z_val", "eta2_p",
        "eta2_p_ci_low", "eta2_p_ci_high", "chi2_val", "p_val", "p_censored",
        "missing_metrics_reason",
    ),
    # everything else that documents the row
    "detail": (
        "effect_size_type_reported", "effect_favors", "effect_direction_meaning",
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
    "discernment_defined_as",
    "n1i_pre", "m1i_pre", "sd1i_pre", "n2i_pre", "m2i_pre", "sd2i_pre",
    "sd1i_post", "m2i_post", "sd2i_post",
    "z_val", "chi2_val", "r_val", "log_odds", "odds_ratio",
    "or_ci_low", "or_ci_high", "risk_ratio",
    "eta2_p_ci_low", "eta2_p_ci_high",
    "d_ci_low", "d_ci_high", "g_ci_low", "g_ci_high", "d_se", "g_se",
})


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
