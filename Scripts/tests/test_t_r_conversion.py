"""t and r become Hedges' g, in one place, for both effect builders."""
import math

import pytest

import analysis_multiverse_meta as AM
import stat_core as SC

J98 = 1 - 3 / 391          # small-sample correction for 100 participants (df = 98)


def both(dv):
    pooled = AM.reported_effect(dv)
    workbook = SC.meta_effect(dv)
    assert pooled[:2] == pytest.approx(workbook[:2])
    assert pooled[2] == workbook[3]
    return pooled


def test_t_with_equal_arms_is_g_not_fisher_z():
    # d = 2.5 * sqrt(1/50 + 1/50) = 0.5
    g, v, how = both({"t_val": 2.5, "n1i": 50, "n2i": 50})
    assert how == "t->g"
    assert g == pytest.approx(0.5 * J98)                     # 0.49616, not z = 0.2485
    assert v == pytest.approx(0.04 + g * g / 200)


def test_t_with_unequal_arms():
    # d = 3 * sqrt(1/40 + 1/60) = 0.6123724
    g, v, _ = both({"t_val": 3.0, "n1i": 40, "n2i": 60})
    assert g == pytest.approx(0.6123724 * J98, abs=1e-6)
    assert v == pytest.approx(100 / 2400 + g * g / 200)


@pytest.mark.parametrize("size", [{"n_total": 100}, {"df": 98}])
def test_t_without_arm_sizes_assumes_equal_arms(size):
    g, _, how = both({"t_val": 2.5, **size})
    assert how == "t->g" and g == pytest.approx(0.5 * J98)


def test_r_with_only_a_total_n():
    # d = 2 * .3 / sqrt(.91) = 0.6289709; var(d) = 4 / (99 * .91)
    g, v, how = both({"r_val": 0.3, "n_total": 100})
    assert how == "r->g"
    assert g == pytest.approx(0.6289709 * J98, abs=1e-6)
    assert v == pytest.approx(4 / (99 * 0.91) * J98 ** 2)


def test_r_from_a_t_gives_the_same_g_as_the_t():
    t, n1, n2 = 3.0, 40, 60
    r = t / math.sqrt(t * t + n1 + n2 - 2)
    from_t = both({"t_val": t, "n1i": n1, "n2i": n2})
    from_r = both({"r_val": r, "n1i": n1, "n2i": n2})
    assert from_r[:2] == pytest.approx(from_t[:2])
    negative = both({"r_val": -r, "n1i": n1, "n2i": n2})
    assert negative[0] == pytest.approx(-from_r[0])


def test_r_of_a_within_design_does_not_count_people_twice():
    twice = both({"r_val": 0.4, "n_total": 42, "n1i": 42, "n2i": 42})
    once = both({"r_val": 0.4, "n_total": 42})
    assert twice[:2] == pytest.approx(once[:2])


@pytest.mark.parametrize("source", ["t->g", "r->g", "reported:followup:t->g",
                                    "reported:prepost:r->g"])
def test_converted_effects_pass_the_standardisation_guard(source):
    for reported_type in ("beta", "none", "other"):
        assert SC.source_is_standardised(source, reported_type)


# ------------------------------------------------- a coded yi that is a Fisher z
Z = {"yi": math.atanh(0.226306), "vi": 1 / 77, "r_val": 0.226306, "n1i": 33, "n2i": 47,
     "n_total": 80, "conversion_method": "yi = Fisher z = atanh(phi), vi = 1/(N-3)."}


def test_a_stored_fisher_z_is_converted_to_g():
    g, v, how = both(Z)
    assert how == "z->g"
    assert (g, v) == pytest.approx(SC.r_to_g(Z)[:2])
    assert g == pytest.approx(0.466 * (1 - 3 / 311), abs=2e-3)       # about twice z


def test_the_coded_sign_wins_and_a_missing_n_comes_from_the_variance():
    flipped = both({**Z, "yi": -Z["yi"]})
    assert flipped[0] == pytest.approx(-both(Z)[0])
    bare = {"yi": math.atanh(0.3), "vi": 1 / 97, "r_val": 0.3,
            "conversion_method": "converted via Fisher z"}
    assert both(bare)[:2] == pytest.approx(SC.r_to_g({"r_val": 0.3, "n_total": 100})[:2])


def test_a_stored_fisher_z_from_a_t():
    t, df = 4.606, 17140
    dv = {"yi": math.atanh(t / math.sqrt(t * t + df)), "vi": 1 / 17139, "t_val": t,
          "n1i": 8571, "n2i": 8571, "effect_size_type_reported": "meta-analytic b with z",
          "conversion_method": "converts to Fisher z, vi=1/(n1+n2-3)"}
    g, _, how = both(dv)
    assert how == "z->g" and g == pytest.approx(t * math.sqrt(2 / 8571), rel=1e-4)


@pytest.mark.parametrize("change", [
    {"conversion_method": "Reported simple-slope b and Cohen's d"},   # no Fisher note
    {"yi": 0.5},                                                      # not atanh(r)
])
def test_other_coded_effects_stay_as_they_are(change):
    dv = {**Z, **change}
    assert both(dv) == (dv["yi"], dv["vi"], "yi/vi")
