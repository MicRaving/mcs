# Transfer outcomes: pool them with core outcomes, or separately? (2026-12-09)

**Answer: separately. They are never mixed into the core pools.** A switch adds
their own pool, per question, broken down by outcome family.

## Why not with the core outcomes

* **It changes the question.** The core estimand is misinformation susceptibility.
  The preregistration (`MR_Preregistration_AD`) lists the dependent variables as
  credibility judgements, sharing intention, technique recognition and
  search/verification behaviour. Vaccination intention, self-efficacy or knowledge
  are other constructs.
* **Guidance.** The Cochrane Handbook (ch. 3, section 3.2.4) groups outcomes for
  synthesis by the construct measured, wants that fixed in advance, and warns that
  combining diverse outcomes can produce unexplained heterogeneity. Methods for
  several effects per study (aggregate, multilevel, RVE; see López-López et al.,
  2018, *Res. Synth. Methods* 9, 336-351) handle statistical dependence; whether
  two constructs belong in one average is decided by the question first.
* **Transfer is where pooling misleads.** Training meta-analyses report near and
  far transfer apart: Melby-Lervåg, Redick and Hulme (2016, *Perspect. Psychol.
  Sci.* 11, 512-534) found gains on near measures and no convincing far transfer.
  One average would have hidden that.
* **Weights and selection.** A study reporting ten peripheral measures would pull
  a merged estimate towards them, and peripheral measures are the ones most freely
  chosen for reporting.
* **Direction.** Every pool reads "higher = better". Mean confidence has no such
  direction (more confidence is not better unless accuracy follows). The transfer
  pool therefore requires `dv_polarity`; a row without one is refused.

## What the pipeline did before with confidence / metacognition

*(Changed on 2026-12-09: pooling now goes by the domain and `outcome_scope` only,
never by words in the name.)*

Any row whose domain is `confidence`, or whose **name** contains "confidence",
"certainty" or "metacog", is left out of every pool (reported effects and SDT).
Today that is 168 eligible rows in 52 studies. The name match is too wide: at
least 22 of them are belief outcomes ("Truth discernment with certainty",
"Confidence in assigned election rumor is true") and about 10 are trust or
attitude items ("vaccine confidence", "confidence in elections").

Metacognition proper (confidence in relation to accuracy, item level) has its own
preregistered strand in `metacognition/`. The transfer pool is **not** a
substitute: it pools reported scores, not metacognitive sensitivity.

## What is already in the core pools

The default ("unrestricted") pools **do** contain peripheral domains today
(attitude/policy, trust, media-literacy attitudes, critical thinking, other):
1,052 of 2,835 posttest effects, 178 of 486 at follow-up, 142 of 287 pre→post.
They leave when codings mark them `eligible_primary` 0 (owner policy P-scope), not
through this change. Preview, susceptibility plus search domains only (RVE):
posttest .292 (all: .282), follow-up .214 (.215), pre→post .437 (.445).

Note also that the "restricted" pool omits `search_behavior`, which the
preregistration includes.

## What was built

* DV field `outcome_scope`: `core`, `transfer`, `unrelated`; empty = as before.
* Core pools never take `transfer` or `unrelated` rows, whatever their
  `eligible_primary`.
* `outcome_scope = core` lifts the name-based confidence rule for that row (not
  the `confidence` domain), so belief measures can be brought back by coding.
* `INCLUDE_TRANSFER=1` / `--include-transfer` / the app checkbox: the transfer
  pool per question, overall (labelled "mixed constructs") and per family.
  Intervention-vs-control comparisons only; all other guards as for core rows.
  Reported effects only; the SDT re-analysis is unaffected.
* Gate `Scripts/validate_transfer.py`.
