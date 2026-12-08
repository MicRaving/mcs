"""Fisher z is a statistic of its own, converted to g by the shared converter."""
import json
import math
import os
import re
import shutil
import subprocess

import pytest

import analysis_multiverse_meta as AM
import contract as CT
import stat_core as SC

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "coding_web")
J = lambda n: 1 - 3 / (4 * (n - 2) - 1)          # small-sample correction for n people


def both(dv):
    pooled = AM.reported_effect(dv)
    workbook = SC.meta_effect(dv)
    assert pooled[:2] == pytest.approx(workbook[:2])
    assert pooled[2] == workbook[3]
    return pooled


def test_z_with_equal_arms():
    # r = .3 -> z = atanh(.3); d = r * sqrt(98 * 0.04) / sqrt(1 - r^2) = 0.6226
    dv = {"fisher_z": math.atanh(0.3), "n1i": 50, "n2i": 50}
    g, v, how = both(dv)
    d = 0.3 * math.sqrt(98 * 0.04) / math.sqrt(0.91)
    assert how == "z->g"
    assert g == pytest.approx(d * J(100))
    assert v == pytest.approx(0.04 + g * g / 200)


def test_z_with_only_a_total_n_keeps_the_sign():
    # d = 2 * -.3 / sqrt(.91) = -0.6289709
    g, v, _ = both({"fisher_z": -math.atanh(0.3), "n_total": 100})
    assert g == pytest.approx(-0.6289709 * J(100), abs=1e-6)
    assert v == pytest.approx(4 / (99 * 0.91) * J(100) ** 2)


def test_z_equals_the_r_it_came_from():
    z = {"fisher_z": math.atanh(0.226306), "n1i": 33, "n2i": 47, "n_total": 80}
    r = {"r_val": 0.226306, "n1i": 33, "n2i": 47, "n_total": 80}
    assert both(z)[:2] == pytest.approx(both(r)[:2])


def test_the_standard_error_stands_in_for_a_missing_sample_size():
    from_se = both({"fisher_z": math.atanh(0.3), "fisher_z_se": 1 / math.sqrt(97)})
    from_n = both({"fisher_z": math.atanh(0.3), "n_total": 100})
    assert from_se[:2] == pytest.approx(from_n[:2])
    with_n = both({"fisher_z": math.atanh(0.3), "n_total": 100, "fisher_z_se": 0.5})
    assert with_n[:2] == pytest.approx(from_n[:2])           # the sample size wins


def test_z_ranks_after_d_and_before_the_statistics_it_came_from():
    base = {"fisher_z": math.atanh(0.3), "n1i": 50, "n2i": 50}
    assert both({**base, "t_val": -3.9, "r_val": 0.9})[2] == "z->g"
    assert both({**base, "d_val": 0.5})[2] == "d"
    assert both({**base, "yi": 0.5, "vi": 0.04})[2] == "yi/vi"


def test_a_z_without_n_or_se_is_refused_and_explained():
    dv = {"fisher_z": 0.3}
    assert AM.reported_effect(dv)[2] == "none"
    assert "fisher_z without sample size" in AM.why_no_effect(dv)
    assert not CT.dv_has_effect(dv)
    assert CT.dv_has_effect({"fisher_z": 0.3, "fisher_z_se": 0.1})
    assert CT.dv_has_effect({"fisher_z": 0.3, "n1i": 20, "n2i": 20})


@pytest.mark.parametrize("source", ["z->g", "reported:followup:z->g", "reported:prepost:z->g"])
def test_the_standardisation_guard_accepts_it(source):
    for reported_type in ("fisher_z", "beta", "none"):
        assert SC.source_is_standardised(source, reported_type)


def test_the_scheme_offers_the_fields_and_the_type():
    scheme = json.load(open(os.path.join(APP, "schema.json"), encoding="utf-8"))
    fields = {f["name"]: f for f in scheme["dv_fields"]}
    for name in ("fisher_z", "fisher_z_se"):
        assert fields[name]["layer"] == "numbers" and fields[name]["type"] == "number|null"
    options = [o["value"] for o in fields["effect_size_type_reported"]["options"]]
    assert "fisher_z" in options


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_app_infers_the_fisher_z_family(tmp_path):
    source = open(os.path.join(APP, "static", "app.js"), encoding="utf-8").read()
    function = re.search(r"\n  function inferFamily\(dv\) \{.*?\n  \}\n", source, re.S).group(0)
    assert 'fisher_z: { label: "Fisher z"' in source
    script = tmp_path / "infer.js"
    script.write_text(
        "const isNum = (v) => typeof v === 'number' && isFinite(v);\n" + function +
        "console.log(JSON.stringify([inferFamily({fisher_z: 0.2, t_val: 2, n1i: 5, n2i: 5}),"
        " inferFamily({r_val: 0.2}), inferFamily({m1i:1,sd1i:1,n1i:5,m2i:1,sd2i:1,n2i:5,"
        " fisher_z: 0.2})]));\n", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == ["fisher_z", "r", "descriptives"]
