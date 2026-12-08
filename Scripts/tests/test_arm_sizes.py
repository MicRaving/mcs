"""Arm sizes: the row's own; never half of an N that other arms share."""
import math

import pytest

import analysis_multiverse_meta as AM
import metaanalysis as MA
import suite_common as SC

K4 = {"n_arms": 4, "N_Analyzed": 1000, "N_Inference_Method": 3}
EQUAL = {**K4, "N_Inference_Method": 2}


def eff(dv, record):
    y, v, _metric, how = SC.meta_effect(SC.with_arm_context(dv, record))
    return y, v, how


def g_of(t, n):
    g = t * math.sqrt(2 / n) * (1 - 3 / (4 * (2 * n - 2) - 1))
    return g, 2 / n + g * g / (4 * n)


def halved(t, total, **fields):
    y = t * 2 / math.sqrt(total)
    return {"yi": y, "vi": 4 / total + y * y / (2 * total), "n_total": total,
            "effect_size_type_reported": "d", **fields}


def test_the_rows_arm_sizes_are_used():
    assert eff({"t_val": 3.0, "n1i": 250, "n2i": 250, "n_total": 1000}, K4)[:2] == pytest.approx(
        g_of(3.0, 250))


@pytest.mark.parametrize("stat", [{"t_val": 3.0}, {"d_val": 0.3},
                                  {"m1i": 1.0, "sd1i": 1.0, "m2i": 0.5, "sd2i": 1.0}])
def test_a_whole_sample_n_of_a_four_arm_study_is_not_halved(stat):
    assert eff({**stat, "n_total": 1000}, K4)[2] == "none"
    assert eff({**stat, "n_total": 1000}, EQUAL)[2] != "none"


def test_equal_arms_share_the_sample_over_all_arms():
    assert eff({"t_val": 3.0, "n_total": 1000}, EQUAL)[:2] == pytest.approx(g_of(3.0, 250))
    assert eff({"t_val": 3.0, "df": 998}, EQUAL)[:2] == pytest.approx(g_of(3.0, 250))


@pytest.mark.parametrize("record, row", [
    ({"n_arms": 2, "N_Analyzed": 1000}, {"n_total": 1000}),          # two arms
    (K4, {"n_total": 500}),                                         # the two arms' own N
    (K4, {"n_total": 1000, "contrast_type": 5}),                    # factorial main effect
])
def test_half_is_right_when_the_n_is_the_two_compared_arms(record, row):
    assert eff({"t_val": 3.0, **row}, record)[:2] == pytest.approx(g_of(3.0, row["n_total"] / 2))


def test_a_stored_half_split_of_the_whole_sample_is_not_used():
    assert eff(halved(3.0, 1000), K4)[2] == "none"
    assert eff(halved(3.0, 1000, d_val=halved(3.0, 1000)["yi"]), K4)[2] == "none"
    assert eff(halved(3.0, 1000), {"n_arms": 2})[2] == "yi/vi"


def test_a_stored_half_split_is_redone_when_the_arms_are_equal():
    for stat in ({"t_val": 3.0}, {"beta_val": 0.6, "beta_se": 0.2}):
        y, v, how = eff(halved(3.0, 1000, **stat), EQUAL)
        assert (y, v) == pytest.approx(g_of(3.0, 250)) and how == "t->g"


def test_redoing_does_not_admit_a_value_that_was_refused_for_its_type():
    assert eff(halved(3.0, 1000, t_val=3.0, effect_size_type_reported="odds_ratio"),
               {"n_arms": 2})[2] == "t->g"          # two arms: the t itself is a route
    dv = halved(3.0, 1000, beta_val=0.6, beta_se=0.2, effect_size_type_reported="beta")
    assert eff(dv, EQUAL)[2] == "none"


def test_a_stored_effect_with_its_own_variance_is_kept():
    assert eff({"yi": 0.3, "vi": 0.02, "n_total": 1000, "effect_size_type_reported": "d"},
               K4)[:2] == (0.3, 0.02)


def test_the_refusal_names_the_unknown_arm_sizes():
    for dv in ({"t_val": 3.0, "n_total": 1000}, halved(3.0, 1000)):
        why = AM.why_no_effect(SC.with_arm_context(dv, K4))
        assert AM._category(why).startswith("arm sizes unknown"), why


def test_a_row_without_any_statistic_is_not_blamed_on_arm_sizes():
    why = AM.why_no_effect(SC.with_arm_context({"beta_val": 0.2, "n_total": 1000}, K4))
    assert not AM._category(why).startswith("arm sizes unknown"), why


def test_the_workbook_change_effect_follows_the_same_rule():
    dv = SC.with_arm_context({"t_val": 3.0, "n_total": 1000}, K4)
    assert MA.did_effect(dv)[2] == ""
