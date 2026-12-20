"""The forest plots of the Analysis tab: human labels, no overlap, live data per selection.

* ``forest_style`` (the shared matplotlib layout of every saved figure) never writes a raw key
  (``domain:attitude_policy``, ``post_all``, ``warning_labels``) as a row name, wraps long names,
  puts the estimates in a column of their own and keeps the title off the axes;
* ``/api/analysis/forest`` pools the right bar's rows live: outcome domains, or ONE forest per
  moderator (levels + the overall pool), each moderator on its own rows;
* the transfer pool has a light run kind of its own.
"""

from __future__ import annotations

import csv
import os

import pytest
from flask import Flask

import analysis_forest as AF
import analysis_lib as AL
import forest_style as FS
import routes_analysis
from studio_state import S, configure, refresh_keys


# ---------------------------------------------------------------- labels (forest_style)
@pytest.mark.parametrize("token, label", [
    ("credibility", "Credibility"),
    ("sharing_intention", "Sharing intention"),
    ("domain:attitude_policy", "Attitude / policy"),
    ("domain:search_behavior", "Search behavior"),
    ("warning_labels", "Warning labels"),
    ("post_all", "Posttest - all outcomes"),
    ("did_cred", "DiD - credibility"),
    ("data_available", "Primary data available"),
    ("never_mapped_token", "Never mapped token"),
])
def test_a_token_is_written_as_the_tables_write_it(token, label):
    assert FS.human(token) == label


def test_group_labels_of_the_pooled_tables_are_words():
    assert FS.group_label("overall") == "All contrasts"
    assert FS.group_label("ON | domain:trust") == "Author exclusions applied · Trust"
    assert FS.group_label("OFF | overall") == "Author exclusions ignored · All contrasts"


def test_intervention_types_read_like_the_tables_also_when_combined():
    assert FS.intervention_label("lateral_reading") == "Lateral reading"
    assert FS.intervention_label("warning_labels") == "Warning labels"
    assert FS.intervention_label(["inoculation", "friction"]) == "Inoculation / prebunking, Friction"
    assert FS.intervention_label("friction, social_norms") == "Friction, Social norms"
    assert FS.intervention_label("") == "Unclassified"


def test_long_names_are_wrapped_then_cut_with_an_ellipsis():
    text = "Inoculation / prebunking, Media-literacy tips, Fact-checking training, Other"
    wrapped = FS.wrap_label(text, 34, 2)
    assert wrapped.count("\n") == 1 and wrapped.endswith("…")
    assert all(len(line) <= 34 for line in wrapped.split("\n"))
    assert FS.wrap_label("Credibility", 34, 2) == "Credibility"


def test_title_line_is_prose_not_a_code_string():
    title, sub = FS.title_line("meta", "post_all", 1373, 0.313, 0.297, 0.328, n_studies=338,
                               estimator="multilevel")
    assert title == "Posttest, all outcomes · Reported effects"
    assert "|" not in title + sub and "k=" not in sub and "pooled=" not in sub
    assert "1,373 contrasts" in sub and "338 studies" in sub and "multilevel 0.31 [0.30, 0.33]" in sub


# ---------------------------------------------------------------- layout (forest_style)
def _texts_overlap(fig):
    """Pairs of visible text artists whose boxes overlap (the figure is drawn first)."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    boxes = []
    for text in fig.findobj(lambda a: hasattr(a, "get_window_extent") and hasattr(a, "get_text")):
        if not text.get_visible() or not text.get_text().strip():
            continue
        boxes.append((text.get_text(), text.get_window_extent(renderer)))
    bad = []
    for i, (a, ba) in enumerate(boxes):
        for b, bb in boxes[i + 1:]:
            if ba.overlaps(bb) and ba.width > 1 and bb.width > 1:
                bad.append((a, b))
    return bad


def _figure(items, **kw):
    pytest.importorskip("matplotlib")
    title, sub = FS.title_line("meta", "post_all", 1373, 0.313, 0.297, 0.328, estimator="pooled (DL)")
    return FS.forest_figure(items, {"est": 0.31, "lo": 0.3, "hi": 0.33, "k": 1373,
                                    "label": "All contrasts"}, title, sub, "Effect (95% CI)", **kw)


def test_no_text_overlaps_with_long_names_and_many_rows():
    items = [(FS.domain_label(d), 0.1 + i * 0.02, 0.0 + i * 0.01, 0.3 + i * 0.03, 10 + i)
             for i, d in enumerate(["credibility", "sharing_intention", "technique_recognition",
                                    "attitude_policy", "search_behavior", "trust"])]
    items.append(("Inoculation / prebunking, Media-literacy tips, Fact-checking training, Other",
                  0.5, 0.2, 0.8, 1))
    fig = _figure(items)
    assert _texts_overlap(fig) == []
    texts = [t.get_text() for t in fig.findobj(lambda a: hasattr(a, "get_text"))]
    blob = "\n".join(texts)
    for raw in ("domain:", "_", "post_all", "k=", "OVERALL"):
        assert raw not in blob, raw


def test_the_figure_grows_with_the_number_of_rows():
    small = FS.figure_size([("a", 0, 0, 0, 1)] * 3)[1]
    big = FS.figure_size([("a b c d e f g h i j k l m n o p q r s t u v w x y z", 0, 0, 0, 1)] * 40)[1]
    assert big > 3 * small


def test_a_row_without_an_estimate_is_skipped_not_drawn():
    fig = _figure([("Credibility", 0.3, 0.2, 0.4, 5), ("Empty", float("nan"), None, None, 0)])
    blob = "\n".join(t.get_text() for t in fig.findobj(lambda a: hasattr(a, "get_text")))
    assert "Credibility" in blob and "Empty" not in blob


# ---------------------------------------------------------------- the pipeline figures use it
def test_the_pipeline_figure_scripts_use_the_shared_layout():
    root = os.path.dirname(os.path.dirname(__file__))
    for name in ("figures.py", "analysis_multiverse_meta.py", "analysis_multiverse_sdt.py"):
        with open(os.path.join(root, name), encoding="utf-8") as fh:
            text = fh.read()
        assert "import forest_style as FS" in text, name
    with open(os.path.join(root, "analysis_multiverse_meta.py"), encoding="utf-8") as fh:
        meta = fh.read()
    # the raw names the owner saw
    assert 'f"domain:{dom}"' in meta            # still the key of the dict ...
    assert "FS.domain_label(k)" in meta          # ... but never a row name
    assert "forest: {spec}" not in meta and "(meta, exclusions ON)" not in meta
    assert 'yticklabels(specs_present)' not in meta


def _words(fig):
    return "\n".join(t.get_text() for t in fig.findobj(lambda a: hasattr(a, "get_text")))


def test_the_meta_suite_forests_write_words_not_keys(monkeypatch):
    pytest.importorskip("matplotlib")
    import sys
    scripts = os.path.dirname(os.path.dirname(__file__))
    for extra in (scripts, os.path.join(scripts, "analysis")):
        if extra not in sys.path:
            sys.path.insert(0, extra)
    import analysis_multiverse_meta as AM
    seen = {}
    monkeypatch.setattr(AM, "_save", lambda fig, name: seen.update({name: fig}))
    res = {"est": 0.313, "lo": 0.297, "hi": 0.328, "k": 1373}
    per = {"domain:attitude_policy": {"est": 0.27, "lo": 0.16, "hi": 0.38, "k": 25},
           "domain:credibility": {"est": 0.35, "lo": 0.33, "hi": 0.37, "k": 902}}
    AM.forest_plot(res, per, FS.spec_label("post_all"), "forest_post_all", spec="post_all")
    AM.moderator_plot({"coef": 0.05, "lo": -0.02, "hi": 0.12, "p": 0.16},
                      {"est": 0.33, "lo": 0.3, "hi": 0.36, "k": 500},
                      {"est": 0.28, "lo": 0.25, "hi": 0.31, "k": 800}, "Posttest, all outcomes",
                      "moderator_post_all")
    forest, moderator = _words(seen["forest_post_all"]), _words(seen["moderator_post_all"])
    assert "Attitude / policy" in forest and "Credibility" in forest and "All contrasts" in forest
    for raw in ("domain:", "attitude_policy", "post_all", "overall", "k="):
        assert raw not in forest, raw
    assert "Primary data available" in moderator and "Paper only" in moderator
    for raw in ("data_available", "paper_only", "k="):
        assert raw not in moderator, raw
    assert _texts_overlap(seen["forest_post_all"]) == []
    assert _texts_overlap(seen["moderator_post_all"]) == []


def test_the_signal_detection_forests_write_words_not_keys():
    pytest.importorskip("matplotlib")
    import sys
    scripts = os.path.dirname(os.path.dirname(__file__))
    for extra in (scripts, os.path.join(scripts, "analysis")):
        if extra not in sys.path:
            sys.path.insert(0, extra)
    import pandas as pd
    import matplotlib.pyplot as plt
    import analysis_multiverse_sdt as SDT
    df = pd.DataFrame({"group": ["overall", "ON | domain:credibility", "domain:technique_recognition"],
                       "est": [.3, .35, .28], "lo": [.28, .31, .2], "hi": [.32, .39, .36],
                       "k": [900, 500, 60]})
    fig, ax = plt.subplots(figsize=(7.4, 3.0), constrained_layout=True)
    SDT.forest(ax, df, "group", title="Outcome domains")
    words = _words(fig)
    assert "All contrasts" in words and "Technique recognition" in words
    assert "Author exclusions applied · Credibility" in " ".join(words.split())   # wrapped name
    for raw in ("domain:", "_", "overall", " | "):
        assert raw not in words, raw
    assert _texts_overlap(fig) == []
    plt.close(fig)


# ---------------------------------------------------------------- /api/analysis/forest
def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    for name in ("Papers", "Text", "Extraction", "Codings", "Screening", "temp"):
        (root / name).mkdir(parents=True, exist_ok=True)
    temp = root / "temp"
    specs = []
    for spec in ("post_all", "post_cred"):
        for i in range(24):
            domain = "credibility" if i % 3 else "sharing_intention"
            if spec == "post_cred" and domain != "credibility":
                continue
            specs.append({"layer": "meta", "spec": spec, "exclusions": "on",
                          "study_key": f"Study {i // 2}", "experiment_id": f"E{i}",
                          "contrast_id": f"c{i}", "cluster_id": f"Study {i // 2}|E{i}",
                          "dv_domain": domain, "dv_name": f"d{i}",
                          "effect": 0.1 + 0.02 * (i % 7) + (0.1 if domain == "credibility" else 0),
                          "var": 0.01 + 0.001 * (i % 5), "r_used": 0.5})
    _write(temp / "meta_specs.csv", specs)
    (temp / "meta_specs.csv.fullywithin").write_text("0", encoding="utf-8")
    previous = S.ROOT
    configure(str(root))
    refresh_keys()
    AL._invalidate_analysis_caches()
    AL._HEADLINE_CACHE.clear()
    yield root
    AL._invalidate_analysis_caches()
    if previous:
        configure(previous)
        refresh_keys()


@pytest.fixture
def client(project, monkeypatch):
    # the moderators come from the codings; here study 0-5 are "young", 6-11 "old", study 11
    # also carries a second value (membership), and nothing is coded for "Country"
    def mods(row):
        n = int(str(row["study_key"]).split()[-1])
        return {"Age_Group": ["young"] if n < 6 else (["old", "mixed"] if n == 11 else ["old"]),
                "Years": str(20 + n * 3)}

    cat = {"kinds": {"Age_Group": "categorical", "Years": "continuous", "Country": "categorical"},
           "moderators": [{"name": "Age_Group", "label": "Age"},
                          {"name": "Years", "label": "Mean age"},
                          {"name": "Country", "label": "Country"}]}
    monkeypatch.setattr(AF, "_mods_for_row", mods)
    monkeypatch.setattr(AF, "_moderator_catalog", lambda: cat)
    monkeypatch.setattr(AF, "_participant_cov_names", lambda: set())
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    return app.test_client()


def _forest(client, **q):
    base = {"layer": "meta", "spec": "post_all", "exclusions": "on"}
    res = client.get("/api/analysis/forest", query_string={**base, **q})
    assert res.status_code == 200
    return res.get_json()


def test_the_domain_forest_has_human_labels_and_the_overall_pool(client):
    d = _forest(client)
    assert d["ok"] and d["by"] == "domain"
    assert [r["label"] for r in d["rows"]] and {r["label"] for r in d["rows"]} == {
        "Credibility", "Sharing intention"}
    assert not any("_" in r["label"] or ":" in r["label"] for r in d["rows"])
    assert d["overall"]["label"] == "All contrasts" and d["overall"]["k"] == 24
    assert sum(r["k"] for r in d["rows"]) == d["overall"]["k"]
    est = [r["est"] for r in d["rows"]]
    assert est == sorted(est)


def test_a_repeated_request_is_answered_from_the_cache_until_the_tables_change(client, project,
                                                                               monkeypatch):
    calls = []
    real = routes_analysis.domain_forest
    monkeypatch.setattr(routes_analysis, "domain_forest",
                        lambda *a, **k: calls.append(a) or real(*a, **k))
    first = _forest(client, model="bayes")
    again = _forest(client, model="bayes")
    assert first == again and len(calls) == 1
    _forest(client, model="freq")                       # another estimation is another request
    assert len(calls) == 2
    later = os.path.getmtime(project / "temp" / "meta_specs.csv") + 60
    os.utime(project / "temp" / "meta_specs.csv", (later, later))      # a rebuild of the tables
    _forest(client, model="bayes")
    assert len(calls) == 3


def test_the_forest_follows_the_credibility_selection(client):
    everything = _forest(client)
    cred = _forest(client, spec="post_cred", scope="restricted")
    assert cred["overall"]["k"] < everything["overall"]["k"]
    assert [r["label"] for r in cred["rows"]] == ["Credibility"]


def test_the_forest_follows_the_estimation(client):
    freq = _forest(client)
    bayes = _forest(client, model="bayes")
    assert freq["model"] == "freq" and bayes["model"] == "bayes"
    assert bayes["overall"]["estimator"] == "bayes"
    assert freq["overall"]["estimator"] in ("multilevel", "dl")
    assert bayes["overall"]["est"] != pytest.approx(freq["overall"]["est"], abs=1e-12)
    assert bayes["overall"]["lo"] < bayes["overall"]["est"] < bayes["overall"]["hi"]


def test_one_forest_per_moderator_each_on_its_own_levels(client):
    d = _forest(client, by="moderators", moderators="Age_Group,Years,Country")
    assert d["ok"] and d["by"] == "moderators"
    plots = {p["name"]: p for p in d["plots"]}
    assert list(plots) == ["Age_Group", "Years", "Country"]           # the order asked, one each
    assert {r["key"] for r in plots["Age_Group"]["rows"]} == {"young", "old", "mixed"}
    assert all(p["overall"] and p["overall"]["label"] == "All contrasts" for p in plots.values()
               if p["rows"])
    # a continuous moderator is split into thirds
    assert [r["label"].split(" (")[0] for r in plots["Years"]["rows"]] and len(plots["Years"]["rows"]) == 3
    assert "thirds" in plots["Years"]["note"]
    # a moderator nobody coded has no levels, and says nothing it cannot say
    assert plots["Country"]["rows"] == []
    # no joint filtering: ticking another moderator never changes the levels of this one
    alone = _forest(client, by="moderators", moderators="Age_Group")["plots"][0]
    assert [(r["key"], r["k"]) for r in alone["rows"]] == [(r["key"], r["k"])
                                                           for r in plots["Age_Group"]["rows"]]


def test_a_moderator_forest_follows_the_question_and_the_filters(client):
    post = _forest(client, by="moderators", moderators="Age_Group")["plots"][0]
    cred = _forest(client, by="moderators", moderators="Age_Group", spec="post_cred",
                   scope="restricted")["plots"][0]
    assert sum(r["k"] for r in cred["rows"]) < sum(r["k"] for r in post["rows"])
    bayes = _forest(client, by="moderators", moderators="Age_Group", model="bayes")["plots"][0]
    assert {r["estimator"] for r in bayes["rows"]} == {"bayes"}


def test_an_unknown_moderator_is_reported_not_guessed(client):
    p = _forest(client, by="moderators", moderators="Nonsense")["plots"][0]
    assert p["rows"] == [] and p["error"] == "unknown moderator"


# ---------------------------------------------------------------- the three-level Bayesian model
def _bayes(client, **q):
    base = {"layer": "meta", "spec": "post_all", "exclusions": "on"}
    res = client.get("/api/analysis/bayes", query_string={**base, **q})
    assert res.status_code == 200
    return res.get_json()


def test_the_bayesian_pool_is_three_level_and_names_its_levels(client):
    d = _bayes(client)
    p = d["pooled"]
    assert d["ok"] and p["model"] == "bayes3"
    # 24 contrasts, 12 studies; every contrast is its own experiment (`cluster_id` differs)
    assert (p["k"], p["n_studies"], p["n_experiments"]) == (24, 12, 24)
    assert p["free_levels"] == {"study": True, "experiment": True, "contrast": False}
    assert p["tau_experiment"] is not None and p["tau_contrast"] is None   # one contrast each
    assert p["tau_study"] is not None and p["tau_study_lo"] <= p["tau_study"] <= p["tau_study_hi"]
    assert p["lo"] < p["est"] < p["hi"] and 0.0 < p["p_gt0"] <= 1.0
    for key in ("bf10_present", "bf01_tau0_present", "bf01_study_present"):
        assert "display" in p[key]
    assert "three levels" in p["bf10_present"]["note"]
    assert d["prior"]["tau_prior"] == "half-normal"
    assert d["bias"]["k"] == 24 and d["bias"]["pet_lo"] < d["bias"]["pet_hi"]
    assert {x["dv_domain"] for x in d["domain"]} == {"credibility", "sharing_intention"}


def test_the_forest_and_the_cards_show_the_same_bayesian_number(client):
    card = _bayes(client)["pooled"]
    overall = _forest(client, model="bayes")["overall"]
    assert (overall["est"], overall["lo"], overall["hi"]) == (card["est"], card["lo"], card["hi"])


def test_a_repeated_bayes_request_is_cached_and_sensitivity_keeps_the_single_level_line(
        client, monkeypatch):
    calls = []
    real = routes_analysis._bayes_pool_rows
    monkeypatch.setattr(routes_analysis, "_bayes_pool_rows",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    first, again = _bayes(client), _bayes(client)
    assert first == again and len(calls) == 1
    sens = _bayes(client, sensitivity="1")["sensitivity"]        # another request
    single = sens["single_level"]
    assert single is not None and single["lo"] < single["est"] < single["hi"]
    three = first["pooled"]
    assert (single["hi"] - single["lo"]) <= (three["hi"] - three["lo"]) + 1e-9
    assert len(sens["mu"]) == 4 and len(sens["tau"]) == 5


def test_the_subgroup_route_pools_the_bayesian_levels_with_three_levels(client, monkeypatch):
    seen = []
    real = AL._bayes_three_level
    monkeypatch.setattr(AL, "_bayes_three_level", lambda *a, **k: seen.append(a[2:4]) or real(*a, **k))
    res = client.get("/api/analysis/subgroup", query_string={
        "by": "dv_domain", "layer": "meta", "spec": "post_all", "model": "bayes"})
    rows = res.get_json()["rows"]
    assert {r["level"] for r in rows} == {"credibility", "sharing_intention"} and seen
    assert all(len(cluster) == len(study) for cluster, study in seen)

def test_the_forest_route_is_read_only_and_classified():
    from browser_policy import CLASSIFICATION, ALLOW
    assert CLASSIFICATION["analysis.api_analysis_forest"] == ALLOW


# ---------------------------------------------------------------- the transfer pool's own run
def test_the_transfer_pool_has_a_light_run_kind():
    assert AL.ANALYSIS_RUN_KINDS["transfer"] == ["transfer_pool.py"]
    root = os.path.dirname(os.path.dirname(__file__))
    assert os.path.isfile(os.path.join(root, "transfer_pool.py"))
    assert "transfer_pool.py" not in AL.ANALYSIS_RUN_KINDS["full"]    # a full run is unchanged


def test_asking_for_the_transfer_pool_is_never_answered_from_the_cache(project, monkeypatch):
    got = []
    monkeypatch.setattr(routes_analysis, "start_background_run",
                        lambda *a, **k: got.append(a) or "started")
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    c = app.test_client()
    c.post("/api/analysis/run", json={"kind": "transfer", "transfer": True})
    c.post("/api/analysis/run", json={"kind": "full"})
    assert got[0][1] is True and got[1][1] is False            # (kind, force, ...)


def test_the_transfer_table_says_when_it_was_computed(project):
    app = Flask(__name__)
    app.register_blueprint(routes_analysis.bp)
    c = app.test_client()
    assert c.get("/api/analysis/transfer").get_json() == {"built": False, "rows": []}
    _write(project / "temp" / "pb_transfer.csv", [{"question": "posttest", "group": "trust",
                                                   "dl_k": 3}])
    body = c.get("/api/analysis/transfer").get_json()
    assert body["built"] is True and body["built_at"]


# ---------------------------------------------------------------- owner 2026-12-20 (C)
def test_the_frequentist_moderator_model_is_three_level(client, monkeypatch):
    import stat_core as SCX

    def mods(row):
        n = int(str(row["study_key"]).split()[-1])
        return {"Age_Group": ["young"] if n < 6 else ["old"]}

    monkeypatch.setattr(routes_analysis, "_mods_for_row", mods)
    monkeypatch.setattr(routes_analysis, "_moderator_catalog",
                        lambda: {"kinds": {"Age_Group": "categorical"},
                                 "moderators": [{"name": "Age_Group", "label": "Age"}]})
    monkeypatch.setattr(routes_analysis, "_participant_cov_names", lambda: set())
    res = client.post("/api/analysis/moderate", json={
        "layer": "meta", "spec": "post_all", "exclusions": "on", "moderators": ["Age_Group"],
        "model": "freq"})
    d = res.get_json()
    assert d["ok"] and d["model"] == "freq" and d["three_level"] and not d["two_level"]
    rows = AL._spec_rows_for("meta", "post_all", "on")
    ref_level = d["terms"][1]["term"].split("= ")[-1].strip()
    x = [1.0 if mods(r)["Age_Group"][0] == ref_level else 0.0 for r in rows]
    cl = [r.get("cluster_id") or r["study_key"] for r in rows]
    st = [r["study_key"] for r in rows]
    ref = SCX.three_level_meta_reg([r["effect"] for r in rows], [[1.0, a] for a in x],
                                   [r["var"] for r in rows], cl, st)
    assert d["terms"][1]["estimate"] == pytest.approx(ref["beta"][1], abs=1e-9)
    assert d["terms"][1]["se"] == pytest.approx(ref["se"][1], abs=1e-9)
    assert d["tau2_study"] == pytest.approx(ref["tau2_study"], abs=1e-9)
    assert d["qm"] == pytest.approx(ref["qm"], rel=1e-9) and d["qm_df"] == 1
