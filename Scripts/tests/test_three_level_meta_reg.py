"""The frequentist three-level moderator model (owner decision 2026-12-20, C).

``stat_core.three_level_meta_reg`` is ``metafor::rma.mv(yi, vi, mods = X,
random = ~ 1 | study/cluster/effect)`` with the dependence structure of ``three_level_re``.
Checks: the intercept-only model IS ``three_level_re`` (1e-6), the moderator fit against
metafor 5.2-1 reference numbers (R 4.6.2, rel.tol 1e-10), the REML score is zero at the
optimum, the SEs are the inverse Fisher information, degenerate designs.
"""
import math

import numpy as np
import pytest

import stat_core as SC


def _sim(seed, n_studies=30, mu=0.3, ts=0.3, te=0.15, tc=0.1):
    rng = np.random.default_rng(seed)
    y, v, cl, st, x1, x2 = [], [], [], [], [], []
    for s in range(n_studies):
        u = rng.normal(0, ts)
        xs = float(rng.integers(0, 2))
        for e in range(int(rng.integers(1, 4))):
            w = rng.normal(0, te)
            for _ in range(int(rng.integers(1, 4))):
                vi = float(rng.uniform(0.01, 0.1))
                xc = float(rng.normal())
                y.append(mu + 0.25 * xs + 0.1 * xc + u + w + rng.normal(0, tc)
                         + rng.normal(0, math.sqrt(vi)))
                v.append(vi); cl.append(f"e{e}"); st.append(f"s{s}"); x1.append(xs); x2.append(xc)
    return np.array(y), np.array(v), cl, st, np.array(x1), np.array(x2)


# metafor::rma.mv(y, v, mods = cbind(1, x1, x2), intercept = FALSE,
#                 random = ~ 1 | st/cl/id, method = "REML")   (sigma2: study, experiment, contrast)
METAFOR = {
    3: dict(b=[0.345875763098683, 0.376537791638367, 0.148588283689837],
            se=[0.080945819760713, 0.11934093335883, 0.0263389302253726],
            s2=[0.0685072738350555, 0.0333428164620661, 1.53359650671995e-11], qm=41.0480018220293),
    19: dict(b=[0.348362534889418, 0.141172866945659, 0.106097131904479],
             se=[0.0630796566053467, 0.0916144572800569, 0.0252421684487886],
             s2=[0.0247015559885493, 0.0463521953036325, 0.00931629459379454], qm=20.427184477681),
}


@pytest.mark.parametrize("seed", range(1, 11))
def test_the_intercept_only_model_is_three_level_re(seed):
    y, v, cl, st, _, _ = _sim(seed)
    a = SC.three_level_re(y, v, cl, st)
    b = SC.three_level_meta_reg(y, np.ones((len(y), 1)), v, cl, st)
    assert b["beta"][0] == pytest.approx(a["est"], abs=1e-6)
    assert b["se"][0] == pytest.approx(a["se"], abs=1e-6)
    for key in ("tau2_study", "tau2_cluster", "tau2_effect"):
        assert b[key] == pytest.approx(a[key], abs=1e-6), key


@pytest.mark.parametrize("seed", sorted(METAFOR))
def test_the_moderator_model_matches_metafor(seed):
    y, v, cl, st, x1, x2 = _sim(seed)
    fit = SC.three_level_meta_reg(y, np.column_stack([np.ones(len(y)), x1, x2]), v, cl, st)
    ref = METAFOR[seed]
    assert fit["beta"] == pytest.approx(ref["b"], abs=1e-6)
    assert fit["se"] == pytest.approx(ref["se"], abs=1e-6)
    assert [fit["tau2_study"], fit["tau2_cluster"], fit["tau2_effect"]] == pytest.approx(ref["s2"], abs=1e-6)
    assert fit["qm"] == pytest.approx(ref["qm"], abs=1e-4)
    assert fit["qm_df"] == 2 and fit["converged"]


def _codes(cl, st):
    studies = SC._cluster_seq(np.array(st))
    sc = {x: i for i, x in enumerate(studies)}
    stc = np.array([sc[x] for x in st])
    pairs = {}
    clc = np.array([pairs.setdefault(k, len(pairs)) for k in zip(st, cl)])
    return clc, stc, np.array([sc[k[0]] for k in pairs])


def test_the_reml_score_is_zero_and_the_ses_are_the_inverse_information():
    y, v, cl, st, x1, x2 = _sim(19)
    X = np.column_stack([np.ones(len(y)), x1, x2])
    fit = SC.three_level_meta_reg(y, X, v, cl, st)
    clc, stc, cls = _codes(cl, st)
    theta = np.array([fit["tau2_effect"], fit["tau2_cluster"], fit["tau2_study"]])
    ev = SC._nested_eval_x(theta, y, X, v, clc, stc, cls, derivs=True)
    assert np.max(np.abs(ev["grad"])) < 1e-8
    # every direction away from the optimum lowers the REML likelihood
    for j in range(3):
        for h in (1e-4, -1e-4):
            t = theta.copy(); t[j] = max(t[j] + h, 0.0)
            assert SC._nested_eval_x(t, y, X, v, clc, stc, cls)["ll"] <= ev["ll"] + 1e-12
    # SE = sqrt(diag((X' V^-1 X)^-1)) with the dense V
    n = len(y)
    V = np.diag(v + theta[0])
    for i in range(n):
        for k in range(n):
            if st[i] == st[k]:
                V[i, k] += theta[2]
                if cl[i] == cl[k]:
                    V[i, k] += theta[1]
    info = X.T @ np.linalg.solve(V, X)
    assert fit["se"] == pytest.approx(np.sqrt(np.diag(np.linalg.inv(info))), rel=1e-9)


def test_degenerate_designs():
    y, v, cl, st, x1, _ = _sim(4)
    assert SC.three_level_meta_reg(y, np.column_stack([np.ones(len(y)), x1, 2 * x1]), v, cl, st) is None
    assert SC.three_level_meta_reg(y[:2], np.column_stack([np.ones(2), x1[:2]]), v[:2], cl[:2], st[:2]) is None
    # one contrast per study: only the between-study level is free, as in three_level_re
    yy, vv = y[:12], v[:12]
    ss = [f"s{i}" for i in range(12)]
    fit = SC.three_level_meta_reg(yy, np.column_stack([np.ones(12), x1[:12]]), vv, ss, ss)
    assert fit["free_levels"] == {"contrast": False, "experiment": False, "study": True}
    assert fit["tau2_cluster"] == 0.0 and fit["tau2_effect"] == 0.0


def test_the_moderator_statistics_and_the_difference_row():
    y, v, cl, st, x1, x2 = _sim(19)
    m = SC.three_level_moderator(y, np.column_stack([np.ones(len(y)), x1]), v, cl, st)
    null = SC.three_level_re(y, v, cl, st)
    assert m["tau2_null_study"] == pytest.approx(null["tau2_study"])
    assert 0.0 <= m["r2_tau"] <= 1.0
    d = SC.three_level_difference(y, v, cl, st, x1)
    assert d["est"] == pytest.approx(m["terms"][1]["estimate"], abs=1e-12)
    assert d["p"] == pytest.approx(math.erfc(abs(d["est"] / d["se"]) / math.sqrt(2)), rel=1e-12)
