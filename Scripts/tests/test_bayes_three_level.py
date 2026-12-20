"""The three-level Bayesian random-effects model of ``stat_core``.

Contrasts in experiments in studies, the dependence structure of ``three_level_re``.  The
checks: the closed-form marginal likelihood against dense linear algebra, the conditional
posterior of the mean against GLS, agreement with the REML fit, the degenerate structures
(one contrast per study, one study, k < 3), the single-level model as the one-level
special case, Savage-Dickey Bayes factors, determinism and a seeded simulation.
"""
import math

import numpy as np
import pytest

import stat_core as SC


def _sim(seed, n_studies=40, mu=0.3, t_study=0.3, t_exp=0.1, t_contrast=0.15, max_exp=3,
         max_contrasts=4):
    rng = np.random.default_rng(seed)
    y, v, cluster, study = [], [], [], []
    for s in range(n_studies):
        u = rng.normal(0, t_study)
        for e in range(int(rng.integers(1, max_exp + 1))):
            w = rng.normal(0, t_exp)
            for _ in range(int(rng.integers(1, max_contrasts + 1))):
                vi = float(rng.uniform(0.01, 0.1))
                y.append(mu + u + w + rng.normal(0, t_contrast) + rng.normal(0, math.sqrt(vi)))
                v.append(vi)
                cluster.append(f"e{e}")             # labels repeat across studies on purpose
                study.append(f"s{s}")
    return y, v, cluster, study


def _dense_cov(v, cluster, study, sds):
    """Dense V = diag(v + t_contrast) + t_exp * same experiment + t_study * same study."""
    s_sd, c_sd, e_sd = sds
    n = len(v)
    V = np.diag(np.asarray(v) + e_sd ** 2)
    for i in range(n):
        for j in range(n):
            if study[i] == study[j]:
                V[i, j] += s_sd ** 2
                if cluster[i] == cluster[j]:
                    V[i, j] += c_sd ** 2
    return V


def _tensor_ll(y, X, v, cluster, study, sds, mu_sd, want_beta=False):
    D = SC._B3Data(y, X, v, cluster, study)
    ll, be, bv = SC._b3_tensor(D, [sds[0]], [sds[1]], [sds[2]], mu_sd ** 2, want_beta)
    return D, float(ll[0]), be, bv


# ------------------------------------------------------------------ closed forms

@pytest.mark.parametrize("p", [1, 3])
def test_the_closed_form_marginal_likelihood_is_the_dense_one(p):
    y, v, cl, st = _sim(5, n_studies=8, max_contrasts=3)
    rng = np.random.default_rng(1)
    X = np.column_stack([np.ones(len(y))] + [rng.normal(size=len(y)) for _ in range(p - 1)])
    sds, mu_sd = (0.31, 0.12, 0.17), 2.0
    D, ll, _, _ = _tensor_ll(y, X, v, cl, st, sds, mu_sd)
    # the data are re-sorted by study then experiment: build the dense model on D's order
    assert D.k == len(y)
    V = _dense_cov(D.v, _labels(D, cl, st)[0], _labels(D, cl, st)[1], sds)
    S = V + mu_sd ** 2 * (D.X @ D.X.T)
    sign, logdet = np.linalg.slogdet(S)
    dense = -0.5 * (logdet + D.y @ np.linalg.solve(S, D.y) + D.k * math.log(2 * math.pi))
    assert sign > 0
    assert ll - 0.5 * D.k * math.log(2 * math.pi) == pytest.approx(dense, abs=1e-8)


def _labels(D, cluster, study):
    """(cluster, study) labels of D's sorted rows, recovered from the block starts."""
    n_cl = np.diff(np.r_[D.cl_starts, D.k])
    n_st_cl = np.diff(np.r_[D.st_starts, D.n_experiments])
    st_lab, cl_lab, c = [], [], 0
    for s, m in enumerate(n_st_cl):
        for _ in range(m):
            cl_lab += [c] * int(n_cl[c])
            st_lab += [s] * int(n_cl[c])
            c += 1
    return cl_lab, st_lab


def test_with_the_sds_fixed_the_posterior_mean_is_the_gls_estimate():
    y, v, cl, st = _sim(7, n_studies=15)
    sds = (0.3, 0.1, 0.15)
    D, _, beta, bvar = _tensor_ll(y, np.ones((len(y), 1)), v, cl, st, sds, 1e5, want_beta=True)
    cl_l, st_l = _labels(D, cl, st)
    V = _dense_cov(D.v, cl_l, st_l, sds)
    Vi = np.linalg.inv(V)
    one = np.ones(D.k)
    gls = float(one @ Vi @ D.y / (one @ Vi @ one))
    var = float(1.0 / (one @ Vi @ one))
    assert beta[0, 0] == pytest.approx(gls, abs=1e-8)
    assert bvar[0, 0] == pytest.approx(var, rel=1e-6)


def test_the_gls_estimate_matches_the_nested_reml_evaluator():
    y, v, cl, st = _sim(8, n_studies=20)
    reml = SC.three_level_re(y, v, cl, st)
    sds = (math.sqrt(reml["tau2_study"]), math.sqrt(reml["tau2_cluster"]),
           math.sqrt(reml["tau2_effect"]))
    _, _, beta, bvar = _tensor_ll(y, np.ones((len(y), 1)), v, cl, st, sds, 1e6, want_beta=True)
    assert beta[0, 0] == pytest.approx(reml["est"], abs=1e-5)
    assert math.sqrt(bvar[0, 0]) == pytest.approx(reml["se"], abs=1e-5)


def test_the_tensor_grid_orders_study_experiment_contrast():
    y, v, cl, st = _sim(9, n_studies=10)
    D = SC._B3Data(y, np.ones((len(y), 1)), v, cl, st)
    a, b, c = [0.1, 0.3], [0.0, 0.2, 0.4], [0.05, 0.2]
    ll, _, _ = SC._b3_tensor(D, a, b, c, 100.0, False)
    k = 0
    for sa in a:
        for sb in b:
            for sc in c:
                one, _, _ = SC._b3_tensor(D, [sa], [sb], [sc], 100.0, False)
                assert ll[k] == pytest.approx(one[0], abs=1e-9)
                k += 1


# ------------------------------------------------------------------ against REML

def test_the_posterior_agrees_with_the_multilevel_reml_fit():
    y, v, cl, st = _sim(11, n_studies=120, t_study=0.33, t_exp=0.1, t_contrast=0.18)
    reml = SC.three_level_re(y, v, cl, st)
    bay = SC.bayes_three_level(y, v, cl, st)
    assert bay["model"] == "bayes3"
    # experiments are nested in studies: count (study, cluster) pairs, not cluster labels
    assert (bay["k"], bay["n_studies"], bay["n_experiments"]) == (
        reml["k"], reml["n_studies"], len(set(zip(st, cl))))
    assert bay["est"] == pytest.approx(reml["est"], abs=0.01)
    width_reml, width_bayes = reml["hi"] - reml["lo"], bay["hi"] - bay["lo"]
    assert width_bayes == pytest.approx(width_reml, rel=0.12)
    assert bay["lo"] < bay["est"] < bay["hi"]
    assert bay["tau_study"] == pytest.approx(math.sqrt(reml["tau2_study"]), abs=0.05)
    assert bay["tau_contrast"] == pytest.approx(math.sqrt(reml["tau2_effect"]), abs=0.03)
    tot = math.sqrt(sum(reml[k] for k in ("tau2_study", "tau2_cluster", "tau2_effect")))
    assert bay["tau"] == pytest.approx(tot, abs=0.06)


def test_the_interval_is_wider_than_the_single_level_one_for_dependent_contrasts():
    y, v, cl, st = _sim(12, n_studies=60, t_study=0.35)
    single = SC.bayes_pool(y, v)
    three = SC.bayes_three_level(y, v, cl, st)
    assert (three["hi"] - three["lo"]) > 1.4 * (single["hi"] - single["lo"])
    assert three["bf10"] <= single["bf10"] or math.isinf(single["bf10"])


def test_the_sd_posteriors_are_ordered_and_near_the_simulated_levels():
    # one replicate: coverage is checked over many in the simulation tests below
    y, v, cl, st = _sim(13, n_studies=100, t_study=0.3, t_exp=0.15, t_contrast=0.2)
    r = SC.bayes_three_level(y, v, cl, st, bf=False)
    reml = SC.three_level_re(y, v, cl, st)       # this sample's study SD is 0.24, not 0.3
    for level, key in (("study", "tau2_study"), ("contrast", "tau2_effect")):
        assert r[f"tau_{level}_lo"] < r[f"tau_{level}"] < r[f"tau_{level}_hi"]
        assert abs(r[f"tau_{level}"] - math.sqrt(reml[key])) < 0.03, level
        assert r[f"tau_{level}_lo"] <= math.sqrt(reml[key]) <= r[f"tau_{level}_hi"], level


# ------------------------------------------------------------------ degenerate structures

def test_empty_and_unusable_input():
    assert SC.bayes_three_level([], [], [], []) is None
    assert SC.bayes_three_level([float("nan")], [0.1], ["a"], ["s"]) is None
    assert SC.bayes_three_level([0.2], [0.0], ["a"], ["s"]) is None       # v must be > 0
    assert SC.bayes_three_level_meta([], [], [], [], []) is None


def test_one_contrast_is_the_observation_itself():
    r = SC.bayes_three_level([0.4], [0.02], ["a"], ["s"], mu_sd=10.0)
    assert r["k"] == 1 and r["grid_dims"] == 0
    assert r["est"] == pytest.approx(0.4, abs=1e-3)
    assert r["sd"] == pytest.approx(math.sqrt(0.02), rel=1e-3)
    assert r["tau"] == 0.0 and r["tau_study"] is None
    assert r["bf01_tau0"] is None


def test_two_contrasts_of_one_experiment_have_only_the_contrast_level():
    r = SC.bayes_three_level([0.2, 0.5], [0.02, 0.03], ["a", "a"], ["s", "s"])
    assert r["free_levels"] == {"study": False, "experiment": False, "contrast": True}
    assert r["tau_study"] is None and r["tau_experiment"] is None
    assert r["tau_contrast"] is not None and r["tau"] == pytest.approx(r["tau_contrast"], abs=1e-9)
    assert math.isfinite(r["est"]) and r["lo"] < r["est"] < r["hi"]


def test_one_study_has_no_study_level():
    y = [0.1, 0.4, 0.3, 0.6, 0.2, 0.5]
    v = [0.02] * 6
    r = SC.bayes_three_level(y, v, ["a", "a", "b", "b", "c", "c"], ["s"] * 6)
    assert r["n_studies"] == 1 and r["n_experiments"] == 3
    assert r["free_levels"]["study"] is False and r["tau_study"] is None
    assert r["free_levels"]["experiment"] and r["free_levels"]["contrast"]


def test_one_contrast_per_study_leaves_the_study_level_and_matches_the_single_level_model():
    rng = np.random.default_rng(3)
    n = 60
    v = rng.uniform(0.01, 0.08, n)
    y = 0.3 + rng.normal(0, 0.25, n) + rng.normal(0, np.sqrt(v))
    study = [f"s{i}" for i in range(n)]
    three = SC.bayes_three_level(y, v, study, study)
    single = SC.bayes_pool(list(y), list(v))
    assert three["free_levels"] == {"study": True, "experiment": False, "contrast": False}
    assert three["tau_experiment"] is None and three["tau_contrast"] is None
    assert three["est"] == pytest.approx(single["est"], abs=2e-3)
    assert three["lo"] == pytest.approx(single["lo"], abs=3e-3)
    assert three["hi"] == pytest.approx(single["hi"], abs=3e-3)
    assert three["tau"] == pytest.approx(single["tau"], abs=5e-3)
    assert three["p_gt0"] == pytest.approx(single["p_gt0"], abs=1e-3)


def test_k_below_three_is_a_sensible_result():
    r = SC.bayes_three_level([0.1, 0.5], [0.05, 0.05], ["a", "b"], ["s1", "s2"])
    assert r["k"] == 2 and math.isfinite(r["est"]) and r["lo"] < r["est"] < r["hi"]
    assert 0.0 < r["p_gt0"] < 1.0


def test_identical_effects_have_no_heterogeneity_and_the_bayes_factor_says_so():
    r = SC.bayes_three_level([0.3] * 12, [0.02] * 12,
                             [f"e{i % 6}" for i in range(12)], [f"s{i // 4}" for i in range(12)])
    assert r["est"] == pytest.approx(0.3, abs=0.01)
    assert r["tau"] < 0.15
    assert r["bf01_tau0"] > 3.0


def test_heterogeneous_data_reject_no_heterogeneity():
    y, v, cl, st = _sim(21, n_studies=40, t_study=0.4)
    r = SC.bayes_three_level(y, v, cl, st)
    assert r["bf01_study"] < 1e-3 and r["bf01_tau0"] < 1e-3
    assert r["bf10"] > 100.0 and r["log10_bf10"] == pytest.approx(math.log10(r["bf10"]), rel=1e-6)


def test_non_finite_and_non_positive_rows_are_dropped_not_fatal():
    y, v, cl, st = _sim(2, n_studies=12)
    ok = SC.bayes_three_level(y, v, cl, st, bf=False)
    y2, v2 = list(y) + [float("nan"), 0.3], list(v) + [0.02, -1.0]
    bad = SC.bayes_three_level(y2, v2, cl + ["x", "x"], st + ["new", "new"], bf=False)
    assert bad["k"] == ok["k"] and bad["est"] == pytest.approx(ok["est"], abs=1e-9)


# ------------------------------------------------------------------ properties

def test_row_order_does_not_matter_and_experiment_labels_are_nested_in_studies():
    y, v, cl, st = _sim(4, n_studies=25)
    base = SC.bayes_three_level(y, v, cl, st, bf=False)
    order = np.random.default_rng(0).permutation(len(y))
    shuffled = SC.bayes_three_level([y[i] for i in order], [v[i] for i in order],
                                    [cl[i] for i in order], [st[i] for i in order], bf=False)
    assert shuffled["est"] == pytest.approx(base["est"], abs=1e-9)
    assert shuffled["lo"] == pytest.approx(base["lo"], abs=1e-9)
    assert shuffled["tau_study"] == pytest.approx(base["tau_study"], abs=1e-9)
    # "e0" of study s1 is not "e0" of study s2
    assert base["n_experiments"] > len(set(cl))


def test_the_result_is_deterministic_and_the_cache_hands_out_independent_copies():
    y, v, cl, st = _sim(6, n_studies=15)
    SC._B3_CACHE.clear()
    a = SC.bayes_three_level(y, v, cl, st)
    a["est"] = 99.0                                  # callers mutate (n_studies, labels ...)
    SC._B3_CACHE.clear()
    b = SC.bayes_three_level(y, v, cl, st)
    c = SC.bayes_three_level(y, v, cl, st)           # from the cache
    assert b["est"] != 99.0 and c == b and c is not b


def test_the_grid_is_converged():
    y, v, cl, st = _sim(14, n_studies=50)
    coarse = SC.bayes_three_level(y, v, cl, st, bf=False)
    fine = SC.bayes_three_level(y, v, cl, st, grid_n=33, bf=False)
    for key in ("est", "lo", "hi", "tau_study", "tau_experiment", "tau_contrast", "tau"):
        assert coarse[key] == pytest.approx(fine[key], abs=2e-3), key


def test_priors_move_the_posterior_in_the_expected_direction():
    y, v, cl, st = _sim(15, n_studies=10, t_study=0.3)
    wide = SC.bayes_three_level(y, v, cl, st, tau_sd=1.0, bf=False)
    narrow = SC.bayes_three_level(y, v, cl, st, tau_sd=0.25, bf=False)
    assert narrow["tau"] < wide["tau"]
    cauchy = SC.bayes_three_level(y, v, cl, st, tau_prior="half-cauchy", tau_sd=0.5, bf=False)
    assert math.isfinite(cauchy["est"])
    tight_mu = SC.bayes_three_level(y, v, cl, st, mu_sd=1.0, bf=False)
    assert abs(tight_mu["est"]) <= abs(SC.bayes_three_level(y, v, cl, st, mu_sd=100.0,
                                                          bf=False)["est"]) + 1e-9


def test_bf10_equals_the_normal_density_ratio_when_no_level_is_free():
    # one experiment: the model has no heterogeneity; mu | y is exactly normal
    y, v = [0.3], [0.04]
    r = SC.bayes_three_level(y, v, ["a"], ["s"], mu_sd=2.0)
    prec = 1 / 0.04 + 1 / 4.0
    post_mean, post_sd = (0.3 / 0.04) / prec, math.sqrt(1 / prec)
    post0 = math.exp(-0.5 * (post_mean / post_sd) ** 2) / (post_sd * math.sqrt(2 * math.pi))
    prior0 = 1 / (2.0 * math.sqrt(2 * math.pi))
    assert r["bf10"] == pytest.approx(prior0 / post0, rel=1e-6)


def test_the_all_sds_zero_bayes_factor_is_the_marginal_likelihood_ratio():
    # Savage-Dickey vs brute force: BF01 = p(y | no random effects) / p(y), by quadrature
    y, v, cl, st = _sim(17, n_studies=5, max_exp=2, max_contrasts=2)
    r = SC.bayes_three_level(y, v, cl, st, mu_sd=3.0, tau_sd=0.5, grid_n=41)
    D = SC._B3Data(y, np.ones((len(y), 1)), v, cl, st)
    s2 = 9.0
    ll0, _, _ = SC._b3_tensor(D, [0.0], [0.0], [0.0], s2, False)
    free = [i for i in range(3) if D.free_levels[i]]
    assert free == [0, 1, 2]
    ax = np.linspace(0.0, 3.0, 61)
    ll, _, _ = SC._b3_tensor(D, ax, ax, ax, s2, False)
    X, Y, Z = np.meshgrid(ax, ax, ax, indexing="ij")
    kern = -0.5 * ((X / 0.5) ** 2 + (Y / 0.5) ** 2 + (Z / 0.5) ** 2).ravel()
    dens = 2.0 / (0.5 * math.sqrt(2 * math.pi))
    trap = SC._b3_trap(61)
    w = np.einsum("i,j,k->ijk", trap, trap, trap).ravel() * (ax[1] - ax[0]) ** 3
    mx = (ll + kern).max()
    log_marg = mx + math.log(float(np.sum(w * np.exp(ll + kern - mx)))) + 3 * math.log(dens)
    expected = float(ll0[0]) - log_marg
    assert math.log(r["bf01_tau0"]) == pytest.approx(expected, abs=0.05)


# ------------------------------------------------------------------ meta-regression

def test_meta_regression_recovers_a_moderator_effect():
    rng = np.random.default_rng(31)
    y, v, cl, st, x = [], [], [], [], []
    for s in range(60):
        u, flag = rng.normal(0, 0.2), float(s % 2)
        for e in range(int(rng.integers(1, 3))):
            w = rng.normal(0, 0.08)
            for _ in range(int(rng.integers(1, 4))):
                vi = float(rng.uniform(0.01, 0.06))
                y.append(0.2 + 0.25 * flag + u + w + rng.normal(0, 0.1) + rng.normal(0, math.sqrt(vi)))
                v.append(vi); cl.append(f"e{e}"); st.append(f"s{s}"); x.append(flag)
    X = [[1.0, f] for f in x]
    r = SC.bayes_three_level_meta(y, X, v, cl, st, bf=False)
    assert r["p"] == 2 and len(r["terms"]) == 2
    t0, t1 = r["terms"]
    assert t1["lo"] < 0.25 < t1["hi"]
    assert t1["prob_gt0"] > 0.95 and t0["lo"] < 0.2 < t0["hi"]
    assert set(("estimate", "se", "lo", "hi", "prob_gt0", "p", "bf10")) <= set(t1)


def test_the_intercept_of_the_regression_is_the_pooled_mean_for_a_constant_column():
    y, v, cl, st = _sim(41, n_studies=20)
    pooled = SC.bayes_three_level(y, v, cl, st, bf=False)
    reg = SC.bayes_three_level_meta(y, [[1.0] for _ in y], v, cl, st, bf=False)
    assert reg["terms"][0]["estimate"] == pytest.approx(pooled["est"], abs=1e-9)
    assert reg["terms"][0]["lo"] == pytest.approx(pooled["lo"], abs=1e-9)


def test_the_egger_design_runs_and_flags_an_asymmetry():
    rng = np.random.default_rng(51)
    y, v, cl, st = [], [], [], []
    for s in range(80):
        vi = float(rng.uniform(0.005, 0.12))
        y.append(0.1 + 1.5 * math.sqrt(vi) + rng.normal(0, 0.1) + rng.normal(0, math.sqrt(vi)))
        v.append(vi); cl.append(f"e{s}"); st.append(f"s{s}")
    X = [[1.0, math.sqrt(vi)] for vi in v]
    r = SC.bayes_three_level_meta(y, X, v, cl, st, bf=False)
    pet, egger = r["terms"]
    assert egger["prob_gt0"] > 0.95 and egger["lo"] > 0.0
    assert pet["lo"] < 0.1 < pet["hi"]


# ------------------------------------------------------------------ simulation

def test_simulation_recovery_and_coverage():
    truth = dict(mu=0.3, t_study=0.3, t_exp=0.12, t_contrast=0.15)
    n_rep, covered = 24, 0
    est, ts, tc = [], [], []
    for seed in range(100, 100 + n_rep):
        y, v, cl, st = _sim(seed, n_studies=45, **truth)
        r = SC.bayes_three_level(y, v, cl, st, bf=False)
        covered += r["lo"] <= truth["mu"] <= r["hi"]
        est.append(r["est"]); ts.append(r["tau_study"]); tc.append(r["tau_contrast"])
    assert covered / n_rep >= 0.8                        # nominal 95%, 24 replications
    assert np.mean(est) == pytest.approx(truth["mu"], abs=0.03)
    assert np.mean(ts) == pytest.approx(truth["t_study"], abs=0.06)
    assert np.mean(tc) == pytest.approx(truth["t_contrast"], abs=0.05)


def test_the_single_level_interval_undercovers_the_same_data():
    # the reason for the model: independent-contrast intervals miss the true mean too often
    truth = dict(mu=0.3, t_study=0.35, t_exp=0.05, t_contrast=0.05)
    n_rep, cover3, cover1 = 24, 0, 0
    for seed in range(300, 300 + n_rep):
        y, v, cl, st = _sim(seed, n_studies=40, max_contrasts=6, **truth)
        r3 = SC.bayes_three_level(y, v, cl, st, bf=False)
        r1 = SC.bayes_pool(y, v)
        cover3 += r3["lo"] <= truth["mu"] <= r3["hi"]
        cover1 += r1["lo"] <= truth["mu"] <= r1["hi"]
    assert cover3 > cover1
    assert cover3 / n_rep >= 0.8


def test_a_realistic_pool_runs_in_a_few_seconds():
    import time
    y, v, cl, st = _sim(61, n_studies=330, max_exp=3, max_contrasts=4)
    assert len(y) > 1000
    t = time.perf_counter()
    r = SC.bayes_three_level(y, v, cl, st)
    assert time.perf_counter() - t < 8.0
    assert r["grid_points"] == 21 ** 3

# ------------------------------------------------------------------ the pipeline product

def test_the_pipeline_bayes_product_is_the_same_three_level_model(monkeypatch):
    import pandas as pd
    import publication_bias as PB

    y, v, cl, st = _sim(71, n_studies=30)
    frame = pd.DataFrame({"effect": y, "var": v, "cluster_id": [f"{s}|{c}" for s, c in zip(st, cl)],
                          "study_key": st})
    monkeypatch.setattr(PB, "select", lambda specs, layer, spec, excl: frame)
    monkeypatch.setattr(PB, "LAYERS", ("meta",))
    monkeypatch.setattr(PB, "SPECS", ("post_all",))
    monkeypatch.setattr(PB, "EXCL", ("on",))
    row = PB.bayes_rows(None)[0]
    direct = SC.bayes_three_level(y, v, [f"{s}|{c}" for s, c in zip(st, cl)], st)
    assert row["model"] == "bayes3" and row["est"] == pytest.approx(direct["est"], abs=1e-12)
    assert row["lo"] == pytest.approx(direct["lo"], abs=1e-12)
    assert row["tau_study"] == pytest.approx(direct["tau_study"], abs=1e-12)
    assert row["bf01_study"] == pytest.approx(direct["bf01_study"], rel=1e-9)
    assert math.isfinite(row["bayes_pet_intercept"]) and math.isfinite(row["bayes_egger_slope"])


def test_the_study_only_bf_mode_matches_the_full_between_study_factor():
    # owner 2026-12-20: the headline heterogeneity BF is bf01_study; the prior-sensitivity
    # table asks for it alone (bf="study") and must get the same number as bf=True
    y, v, cl, st = _sim(11, n_studies=12)
    full = SC.bayes_three_level(y, v, cl, st, bf=True)
    only = SC.bayes_three_level(y, v, cl, st, bf="study")
    assert only["bf01_study"] == pytest.approx(full["bf01_study"], rel=1e-9)
    assert only["bf01_tau0"] == pytest.approx(full["bf01_tau0"], rel=1e-9)
    assert only["bf01_experiment"] is None and only["bf01_contrast"] is None
