"""The multilevel model and RVE of ``stat_core`` against R.

Reference values: metafor 5.2.1 ``rma.mv(..., method="REML")`` and, for RVE, the
correlated-effects moment tau2 of Hedges, Tipton & Johnson (2010) built from
dense matrices in R, then clubSandwich 0.7.0 ``vcovCR(type="CR2",
inverse_var=TRUE)`` + ``coef_test(test="Satterthwaite")``.
"""
import numpy as np
import pytest

import stat_core as SC


def _data(text):
    rows = [line.split(",") for line in text.split()]
    study, cluster, yi, vi = zip(*rows)
    return (np.array(yi, float), np.array(vi, float), np.array(cluster), np.array(study))


NESTED = _data("""
A,A1,0.61,0.020 A,A1,0.48,0.025 A,A1,0.55,0.030 A,A2,0.12,0.015 A,A2,0.30,0.018
B,B1,0.05,0.040 B,B1,-0.10,0.050 C,C1,0.90,0.060 C,C2,0.55,0.045 C,C2,0.70,0.050
C,C3,0.35,0.035 D,D1,0.22,0.010 D,D1,0.18,0.012 D,D1,0.41,0.011 D,D1,0.02,0.013
E,E1,0.33,0.0004 E,E1,0.31,0.0005 F,F1,-0.15,0.080 F,F2,0.20,0.070 G,G1,0.75,0.025
""")

# experiments of one study agree: tau2_cluster sits on the boundary
BOUNDARY = _data("""
A,A1,0.50,0.010 A,A2,0.52,0.012 B,B1,0.10,0.020 B,B2,0.09,0.015
C,C1,0.80,0.030 C,C2,0.78,0.025 D,D1,0.30,0.010 D,D2,0.31,0.010
""")


@pytest.mark.parametrize("effect_level", [True, False])
def test_multilevel_matches_rma_mv(effect_level):
    # here the contrast-level component is 0, so both R models coincide
    r = SC.three_level_re(*NESTED, effect_level=effect_level)
    assert r["converged"]
    assert r["est"] == pytest.approx(0.3440518, abs=1e-5)
    assert r["se"] == pytest.approx(0.0913134, abs=1e-5)
    assert r["tau2_study"] == pytest.approx(0.022797, abs=1e-5)
    assert r["tau2_cluster"] == pytest.approx(0.031642, abs=1e-5)
    assert r["tau2_effect"] == pytest.approx(0.0, abs=1e-6)
    assert r["lo"] == pytest.approx(r["est"] - 1.96 * r["se"])
    assert (r["k"], r["n_clusters"], r["n_studies"]) == (20, 11, 7)


def test_multilevel_boundary_component():
    r = SC.three_level_re(*BOUNDARY)
    assert r["est"] == pytest.approx(0.4186345, abs=1e-5)
    assert r["se"] == pytest.approx(0.1434309, abs=1e-5)
    assert r["tau2_study"] == pytest.approx(0.074264, abs=1e-5)
    assert r["tau2_cluster"] == pytest.approx(0.0, abs=1e-6)
    # one contrast per experiment: no contrast-level variance can be separated
    assert r["tau2_effect"] == 0.0


def test_multilevel_with_all_three_components_is_the_dense_gls_fit():
    rng = np.random.default_rng(3)
    study = np.repeat(np.arange(12), 6)
    cluster = np.repeat(np.arange(24), 3)
    v = rng.uniform(0.005, 0.05, 72)
    y = (0.3 + rng.normal(0, np.sqrt(v + 0.04)) + rng.normal(0, 0.2, 24)[cluster]
         + rng.normal(0, 0.3, 12)[study])
    r = SC.three_level_re(y, v, cluster, study)
    assert min(r["tau2_effect"], r["tau2_cluster"], r["tau2_study"]) > 0

    def dense(theta):
        V = (np.diag(v + theta[0]) + theta[1] * (cluster[:, None] == cluster[None, :])
             + theta[2] * (study[:, None] == study[None, :]))
        Vi = np.linalg.inv(V)
        x = Vi.sum(1)
        mu = x @ y / x.sum()
        ll = -0.5 * (np.linalg.slogdet(V)[1] + np.log(x.sum()) + (y - mu) @ Vi @ (y - mu))
        return ll, mu, np.sqrt(1 / x.sum())

    theta = np.array([r["tau2_effect"], r["tau2_cluster"], r["tau2_study"]])
    ll, mu, se = dense(theta)
    assert (r["est"], r["se"]) == (pytest.approx(mu), pytest.approx(se))
    for i in range(3):                      # a maximum in every direction
        for factor in (0.98, 1.02):
            moved = theta.copy()
            moved[i] *= factor
            assert dense(moved)[0] < ll


def test_multilevel_interval_is_wider_than_independence_weights():
    y, v, g, s = NESTED
    r = SC.three_level_re(y, v, g, s)
    w = 1.0 / (v + r["tau2_effect"] + r["tau2_cluster"] + r["tau2_study"])
    assert r["se"] > np.sqrt(1.0 / w.sum())


def test_multilevel_degenerate_inputs():
    assert SC.three_level_re([], [], [], [])["k"] == 0
    one = SC.three_level_re([0.4], [0.02], ["a"], ["s"])
    assert one["est"] == pytest.approx(0.4)
    assert one["se"] == pytest.approx(np.sqrt(0.02))
    same_study = SC.three_level_re([0.2, 0.4], [0.02, 0.02], ["a", "b"], ["s", "s"])
    assert same_study["tau2_study"] == 0.0
    assert same_study["est"] == pytest.approx(0.3)


@pytest.mark.parametrize("data, rho, est, se, df, tau2", [
    (NESTED, 0.5, 0.3602605, 0.0750939, 8.32639, 0.0267418),
    (NESTED, 0.8, 0.3603109, 0.0751811, 8.34121, 0.0269736),
    (BOUNDARY, 0.5, 0.4096270, 0.0874575, 6.88666, 0.0385331),
])
def test_rve_matches_clubsandwich_cr2(data, rho, est, se, df, tau2):
    y, v, g, _ = data
    r = SC.rve_intercept(y, v, g, rho=rho)
    assert r["est"] == pytest.approx(est, abs=1e-6)
    assert r["se"] == pytest.approx(se, abs=1e-6)
    assert r["df"] == pytest.approx(df, abs=1e-4)
    assert r["tau2"] == pytest.approx(tau2, abs=1e-6)
    assert r["hi"] - r["est"] > 1.96 * r["se"]


def test_rve_tiny_sampling_variance_does_not_take_over():
    y = [0.0, 0.0, 0.0, 0.4, 0.5, 0.6, 0.3, 0.7]
    v = [1e-6, 1e-6, 1e-6, 0.02, 0.03, 0.02, 0.04, 0.03]
    g = ["big", "big", "big", "a", "b", "c", "d", "e"]
    r = SC.rve_intercept(y, v, g)
    assert r["tau2"] > 0
    assert r["max_weight_share"] < 0.4
    assert r["est"] > 0.3


def test_rve_equal_clusters_give_g_minus_one_df():
    r = SC.rve_intercept([0.1, 0.5, 0.3, 0.7], [0.02] * 4, list("abcd"))
    assert r["df"] == pytest.approx(3.0)
    assert r["est"] == pytest.approx(0.4)


def test_pool_dependence_carries_the_new_components():
    out = SC.pool_dependence(*NESTED)
    for key in ("tau2_effect", "tau2_cluster", "tau2_study", "rve_tau2",
                "rve_rho80_tau2", "rve_df", "three_converged"):
        assert key in out


def test_results_can_be_spread_next_to_a_method_column():
    # analysis_multiverse_sdt.run_spec builds dict(spec=..., method=..., **result)
    y, v, g, s = NESTED
    for result in (SC.three_level_re(y, v, g, s), SC.rve_intercept(y, v, g),
                   SC.three_level_re([], [], [], []), SC.rve_intercept([0.1], [0.1], ["a"])):
        dict(spec="x", exclusions="on", group="ALL", method="m", **result)


# --------------------------------------------------------------- RVE clusters by study
def _study_rows():
    y, v, g, s = NESTED
    return y, v, g, s


@pytest.mark.parametrize("tag, est, se, df, tau2, lo, hi", [
    ("rve", 0.3462242, 0.0880336, 5.10933, 0.0303729, 0.1213754, 0.5710729),
    ("rve_rho80", 0.3462209, 0.0881873, 5.12026, 0.0307252, 0.1211204, 0.5713214),
])
def test_the_shared_pool_clusters_rve_by_study(tag, est, se, df, tau2, lo, hi):
    out = SC.pool_dependence(*_study_rows())
    assert out[f"{tag}_n_clusters"] == 7 and out["n_clusters"] == 11
    assert out[f"{tag}_est"] == pytest.approx(est, abs=1e-6)
    assert out[f"{tag}_se"] == pytest.approx(se, abs=1e-6)
    assert out[f"{tag}_df"] == pytest.approx(df, abs=1e-4)
    assert out[f"{tag}_tau2"] == pytest.approx(tau2, abs=1e-6)
    assert (out[f"{tag}_lo"], out[f"{tag}_hi"]) == (
        pytest.approx(lo, abs=1e-5), pytest.approx(hi, abs=1e-5))
    assert out[f"max_weight_cluster_{tag}"] in set("ABCDEFG")


def test_the_sdt_multiverse_and_the_live_app_pool_cluster_rve_by_study():
    import pandas as pd

    import analysis_lib
    import analysis_multiverse_sdt as SDT
    y, v, g, s = _study_rows()
    frame = pd.DataFrame({"spec": "post_all", "exclusions": "on", "effect": y, "vi": v,
                          "study_key": s, "cluster_id": g, "domain": "credibility"})
    res = SDT.run_spec(frame, "post_all", "on")[0]
    res = res[res.group == "ALL"].set_index("method")
    assert res.loc["rve_rho50", "n_clusters"] == 7
    assert res.loc["rve_rho50", "est"] == pytest.approx(0.3462242, abs=1e-6)
    assert res.loc["three_level", "n_clusters"] == 11

    rows = [{"effect": a, "var": b, "cluster_id": c, "study_key": d}
            for a, b, c, d in zip(y, v, g, s)]
    live = analysis_lib._pool_rows(rows, "meta")
    assert live["rve_n_clusters"] == 7
    assert live["rve_est"] == pytest.approx(0.3462242, abs=1e-6)
