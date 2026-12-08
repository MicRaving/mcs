"""Which number of a row is the effect: one order, never a raw coefficient."""
import math

import pytest

import analysis_multiverse_meta as AM
import metaanalysis as MA
import suite_common as SC

ARMS = {"n1i": 50, "n2i": 50}
MEANS = {"m1i": 3.5, "sd1i": 1.0, "m2i": 3.0, "sd2i": 1.0, **ARMS}
G_MEANS = 0.5 * (1 - 3 / (4 * 100 - 9))
BETA = {"beta_val": -0.94, "beta_se": 0.19, "yi": -0.94, "vi": 0.0361,
        "effect_size_type_reported": "beta"}


def both(dv, change=False):
    pooled = AM.reported_effect(dv, change)
    workbook = SC.meta_effect(dv, change)
    assert (workbook[3], workbook[0]) == (pooled[2], pytest.approx(pooled[0], nan_ok=True))
    return pooled


def test_a_raw_coefficient_is_never_an_effect():
    assert both({**BETA, **ARMS})[2] == "none"
    assert both({"beta_val": 0.3, "vi": 0.01, **ARMS})[2] == "none"


@pytest.mark.parametrize("stat, how", [({"d_val": 0.4}, "d"), ({"g_val": 0.4}, "g"),
                                       ({"t_val": 2.0}, "t->g"), ({"r_val": 0.2}, "r->g"),
                                       ({k: MEANS[k] for k in ("m1i", "sd1i", "m2i", "sd2i")},
                                        "means/sd")])
def test_a_standardised_route_beats_the_raw_coefficient(stat, how):
    assert both({**BETA, **ARMS, **stat})[2] == how


def test_descriptives_come_before_test_statistics():
    y, _v, how = both({**MEANS, "t_val": 9.0, "r_val": 0.7})
    assert (how, y) == ("means/sd", pytest.approx(G_MEANS))


def test_a_coded_effect_comes_before_the_descriptives():
    assert both({**MEANS, "d_val": 0.2})[2] == "d"
    assert both({**MEANS, "yi": 0.2, "vi": 0.04, "effect_size_type_reported": "d"})[2] == "yi/vi"


def test_for_a_change_the_change_statistic_beats_posttest_descriptives():
    assert both({**MEANS, "t_val": 3.0}, change=True)[2] == "t->g"
    assert both(MEANS, change=True)[2] == "means/sd"


def test_the_workbook_change_effect_takes_neither_posttest_means_nor_raw_values():
    assert MA.did_effect(MEANS)[2] == ""
    assert MA.did_effect({**BETA, **ARMS})[2] == ""
    y, v, how = MA.did_effect({**BETA, **ARMS, "t_val": 2.0})
    assert how == "did:reported"
    assert (y, v) == pytest.approx(AM.reported_effect({**ARMS, "t_val": 2.0})[:2])
    assert math.isfinite(y)
