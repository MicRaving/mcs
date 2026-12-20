"""The Analysis tab's top strip, option panel and right bar (owner requests 2026-12-19).

Source-level checks of static/index.html, analysis.js and analysis.css: they pin the
structure the owner asked for, so a later edit cannot quietly undo it.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "analysis.js").read_text(encoding="utf-8")
CSS = (STATIC / "analysis.css").read_text(encoding="utf-8")


def _section(start, end):
    a = HTML.index(start)
    return HTML[a:HTML.index(end, a)]


# ------------------------------------------------------------------ 1. one strip of small cards
def test_question_and_estimate_cards_share_one_container():
    top = _section('<div class="an-topcards"', '<div class="an-head">')
    for host in ('id="an-questions"', 'id="an-strip"', 'id="an-kpis"'):
        assert host in top, host
    # the estimate cards are no longer a second block further down the page
    main = _section('<div class="an-main">', '<section class="an-card">')
    assert 'id="an-strip"' not in main and 'id="an-kpis"' not in main


def test_the_cards_flow_as_one_wrapping_line_and_are_small():
    assert re.search(r"\.an-topcards\s*\{[^}]*display:\s*flex[^}]*flex-wrap:\s*wrap", CSS)
    assert re.search(r"\.an-topcards\s*>\s*\.an-questions[^{]*\{\s*display:\s*contents", CSS)
    q_val = re.search(r"\.an-q-val\s*\{[^}]*font-size:\s*(\d+)px", CSS)
    assert q_val and int(q_val.group(1)) <= 22            # was 26


def test_the_time_explanations_under_the_question_titles_are_gone():
    for text in ("Right after the intervention", "At a later follow-up",
                 "Change from the pretest, against control"):
        # still available, but only as a tooltip
        assert f'tip: "{text}"' in JS
    assert "an-q-sub" not in JS and "an-q-sub" not in CSS
    assert 'title="${esc(q.tip)}"' in JS


# ------------------------------------------------------------------ 2. the estimation panel
def test_the_option_panel_is_grouped_in_the_order_of_the_decisions():
    more = _section('<div class="an-more"', 'id="an-stale-note"')
    heads = re.findall(r"<h4>([^<]+)</h4>", more)
    assert heads == ["Estimation", "Outcomes", "Studies", "Totals and parts", "Sensitivity analysis"]
    order = [more.index(i) for i in ('id="an-model-switch"', 'id="an-cred"', 'id="an-transfer"',
                                       'id="an-excl-on"', 'id="an-fully-within"',
                                       'id="an-prefer-parts"', 'id="an-sens-spec"')]
    assert order == sorted(order)


def test_every_option_has_a_hint_line_and_every_existing_control_survives():
    more = _section('<div class="an-more"', 'id="an-stale-note"')
    for ident in ("an-cred", "an-transfer", "an-excl-on", "an-fully-within", "an-prefer-parts"):
        assert f'id="{ident}"' in more
    for hint in ("an-cred-hint", "an-transfer-hint", "an-excl-hint", "an-fw-hint", "an-parts-hint"):
        assert f'id="{hint}"' in more and f'"#{hint}"' in JS
    for ident in ("an-mu-prior", "an-tau-prior", "an-sens", "an-sens-spec", "an-model-note"):
        assert f'id="{ident}"' in more


def test_three_level_bayes_is_the_default_and_only_an_explicit_choice_is_remembered():
    """Owner decision 2026-12-19: Frequentist until the Bayesian model is three-level,
    then Bayes (three-level) is the default again."""
    assert re.search(r'model:\s*"bayes"', JS)
    assert 'const MODEL_PREF = "cs.an.model"' in JS
    # reading: only the two known values are accepted from storage
    assert 'if (m === "freq" || m === "bayes") state.model = m;' in JS
    # writing: Bayes (the default) clears the key, an explicit Frequentist is stored
    assert 'savePref(MODEL_PREF, state.model === "bayes" ? null : state.model)' in JS
    sw = _section('id="an-model-switch"', "</div>")
    assert 'data-model="bayes" class="active"' in sw
    assert 'data-model="freq" class="active"' not in sw
    assert "Bayes (three-level)" in sw
    assert "Bayes (single-level)" not in sw


def test_chips_name_every_non_default_setting_and_frequentist_is_one_of_them():
    for chip in ('"Frequentist"', '"Credibility outcomes only"', '"Author exclusions ignored"',
                 '"Fully-within studies included"', '"Transfer outcomes shown"',
                 '"Parts instead of totals"'):
        assert chip in JS, chip
    assert 'state.model === "freq"' in JS[JS.index("function changedSettings"):]


def test_the_transfer_pool_is_computed_from_its_own_card_without_a_recompute():
    assert 'run("transfer")' in JS
    assert 'id="an-transfer-run"' in JS or "an-transfer-run" in JS
    assert "does not change the estimates above" in JS
    assert "askRecompute" in JS and "run(\"full\")" in JS            # the full Recompute is unchanged


# ------------------------------------------------------------------ 3./4. the right bar
def test_the_right_bar_draws_forest_plots_in_the_page_from_the_live_endpoint():
    rail = _section('<aside class="an-side">', "<!-- Run window/panel")
    assert 'id="an-side-plots"' in rail and "<img" not in rail
    assert "api/analysis/forest?" in JS
    assert "renderModFigures" not in JS and "an-side-img" not in JS


def test_a_ticked_moderator_replaces_the_domain_plot_with_one_plot_per_moderator():
    body = JS[JS.index("async function drawForestRail"):]
    body = body[:body.index("\n  }\n")]
    assert 'by: byMod ? "moderators" : "domain"' in body
    assert 'p.set("moderators", mods.join(","))' in body
    assert "plots.map((pl) => forestFigure(pl, crI))" in body
    # the selection (question, estimation, scope, filters) is the request
    for key in ("layer: state.layer", "spec: state.spec", "exclusions: state.exclusions",
                'scope: state.cred ? "restricted" : "unrestricted"', "model: state.model"):
        assert key in body, key
    assert "priorParams(p)" in body and "filterParams(p)" in body


def test_ticking_a_moderator_and_every_selection_change_redraw_the_right_bar():
    sel = JS[JS.index("function selectionChanged"):]
    assert "renderEffectsFigure()" in sel[:sel.index("\n  }\n")]
    assert re.search(r"scheduleModeratorFit\(\);\s*renderEffectsFigure\(250\);", JS)
    assert 'if (name === "moderator") { loadModerators(); renderEffectsFigure(); }' in JS


def test_forest_rows_are_wrapped_cut_and_laid_out_without_overlap():
    svg = JS[JS.index("function forestSvg"):JS.index("function forestFigure")]
    assert "wrapText(" in svg and "<title>" in svg            # two lines at most, full name as tooltip
    # name column, plot and estimate column are separate x ranges (no text over the plot)
    assert re.search(r"labelW:\s*\d+,\s*plotX:\s*\d+,\s*plotW:\s*\d+,\s*valX:\s*\d+", JS)
    f = dict(re.findall(r"(labelW|plotX|plotW|valX|w):\s*(\d+)", JS[JS.index("const FOREST"):][:200]))
    assert int(f["labelW"]) < int(f["plotX"]) < int(f["plotX"]) + int(f["plotW"]) < int(f["valX"]) < int(f["w"])
    assert "esc(plot.label" in svg and "r.label" in svg


def test_every_bayesian_surface_says_three_level_and_single_level_is_only_a_labelled_sensitivity():
    # model note, chip, strip card, forest caption and moderator card all name the three-level model
    assert "THREE-LEVEL model" in JS
    assert "SINGLE-LEVEL model" not in JS
    assert 'kpi("Bayesian (three-level)"' in JS and 'kpi("Bayesian (single-level)"' not in JS
    assert "Posterior mean and 95% credible interval (three-level)." in JS
    assert 'kpi("Model", "Bayes · three-level"' in JS and "Bayes · two-level" not in JS
    # the three heterogeneity levels have cards, and the old model is a labelled line
    for card in ('"τ total (posterior)"', '"τ study / experiment / contrast"',
                 '"BF₀₁ (τ study = 0)"', '"τ experiment"', '"τ contrast"'):
        assert card in JS, card
    sens = JS[JS.index("async function showSensitivity"):]
    assert "Single-level sensitivity (every contrast independent; NOT the estimate above)" in sens


# ------------------------------------------------------------------ owner 2026-12-20 (B)
def _fn(name):
    a = JS.index(f"function {name}(")
    return JS[a:JS.index("\n  function ", a + 10)]


def test_bayes_mode_hides_the_frequentist_only_strip_cards():
    strip = _fn("renderStrip")
    assert 'const freq = state.model !== "bayes";' in strip
    guard = strip.index("if (freq) {")
    for label in ('"Single-level (DL)"', '"Robust variance (RVE)"', '"Heterogeneity"'):
        assert strip.index(label) > guard, label
    assert strip.index('kpi("Multilevel"') > strip.index("if (state.sens && freq)")


def test_bayes_mode_hides_the_frequentist_bias_and_sdt_cards():
    kpis = _fn("renderKpis")
    gate = kpis.index('if (state.model === "bayes") {\n      // nothing more')
    for label in ('"Egger’s test"', '"PET-PEESE"', '"Trim-and-fill"', '"True items"'):
        assert kpis.index(label) > gate, label
