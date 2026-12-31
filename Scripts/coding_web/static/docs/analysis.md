# The analysis

The analysis tab pools the codings into one estimate per question, and shows you
what it is made of. It is the last step, and the only one that needs the coding to
be finished.

## What is being pooled

Every *eligible* contrast — intervention arm versus a control arm that received no
intervention — contributes one **effect size**. The effect size is expressed on a
standardised scale so that studies with different measures can sit together:

* **d** — the difference between arms in standard-deviation units;
* **g** — the same, corrected for small samples (Hedges' g). This is what gets
  pooled most of the time;
* a correlation **r**, converted to the same scale.

The sign is always *intervention minus control, positive = better*. A study coded
backwards pulls the pooled estimate the wrong way, which is why the direction of
each measure is recorded during harmonization.

## Random effects, and why

A fixed-effect model assumes every study estimates the same true effect. That is
never true here: the interventions differ (a tip, a game, a warning), the
populations differ, the outcomes differ. So the model is **random effects**
(DerSimonian–Laird): it estimates the average effect *and* how much the true
effect varies between studies (τ²). The confidence interval is wider than a
fixed-effect model would give — that is the honest answer, not a penalty.

**Heterogeneity** is reported as τ² and I²:

| I² | Read it as |
|---|---|
| below 25% | the studies broadly agree |
| 25 – 75% | moderate; look for moderators |
| above 75% | the studies disagree a lot; a single average is a poor summary |

A large I² is not a bug. It means the *question* has no single answer, and the
moderator models matter more than the pooled number.

## Three questions, never pooled together

| Question | What it answers | Which rows |
|---|---|---|
| **Immediate posttest** | did the intervention work, right after it? | post-test outcomes |
| **Follow-up** | did it last? | delayed posttest only |
| **Pretest-corrected (DiD)** | did the change from before to after differ between arms? | studies with a baseline |

Mixing them is the classic error: pooling a follow-up with an immediate posttest
answers a question nobody asked, and pooling a baseline row as an outcome does
the same. The controls above the results (*Pretest*, *Follow-up*) decide which of
the three you are looking at, and the app never merges them into one number.

## The discrimination re-analysis

The second layer uses the participant data of studies with true and false items.
For each participant it takes the belief in true items minus the belief in false
items, on a 0–1 scale. Then it compares the arms:

* **g** (the headline): Hedges' g of this difference, intervention versus control.
  It has the same unit as the Meta-Analysis layer, but fewer studies have the
  data for it;
* **the 0–1 difference** (additional): the same comparison without
  standardising. 0.05 means five points on a 100-point scale;
* **d′** = z(HR) − z(FAR) (additional): the signal-detection measure of the same
  ability. HR is the hit rate (calling true items true). FAR is the false-alarm
  rate (calling false items true);
* **response bias c** (additional): a positive value means that people believe
  fewer items of either kind.

d′ and c need a small correction when a rate is 0 or 1. The correction depends on
the number of items. Where this number is not known, 10 items are assumed.

This is the sharper test whenever an arm could plausibly change *willingness*
rather than *ability*: "did less of the bad thing" is ambiguous — it can mean
"recognised it as bad" or "did less of everything".

## Moderators and subgroups

Right of the results you can add moderators: study-level (intervention type,
setting, sample) and, in the re-analysis layer, participant-level ones (age,
education, political leaning). The output is a coefficient per moderator:
whether the effect is larger in one group than another, with its interval.

Moderators are hypotheses. With few studies, a moderator model will fit something
to any split. Prefer few, pre-specified ones; treat exploratory splits as
descriptive.

## Controls that change the answer

| Control | Effect |
|---|---|
| **Frequentist / Bayes** | Frequentist is the multilevel REML model (the default). Bayes is a three-level model with the same dependence structure (contrasts in experiments in studies): a posterior mean and credible interval, one standard deviation per level, and Bayes factors; the priors are shown and can be changed. The old single-level Bayesian model (every contrast independent) survives only as a labelled line in the prior-sensitivity panel |
| **Credibility outcomes only** | restricts the pool to outcomes in the credibility domain (how accurate or credible participants judge the items); a study without a credibility outcome contributes its sharing-intention outcome instead. It is an outcome filter, not a study-quality filter |
| **Apply author exclusions** | applies the studies' own attention checks (recommended on) |
| **Include fully-within studies** | studies in which no group went without the intervention, but the same people were measured before and after it. They are left out by default; this switch brings them in. It changes the pre-to-post pool, and the follow-up pool for changes measured later; the immediate-posttest pool stays the same |
| **Subgroup** | restricts the pool to a subgroup, e.g. lateral-reading studies |
| **Layer** | Meta-Analysis (coded effects) or Re-Analysis (Hedges' g of discrimination from participant data) |

## Reading the output

* The **pooled estimate** with its interval: the number you report.
* The **forest plot**: each study's effect and its weight. A single study with a
  huge weight means the pool is really that study.
* **k** (number of contrasts) and the number of studies behind them: k is not the
  number of papers. One paper can contribute five contrasts, and those five are
  not independent — tighter intervals than reality if you forget it.
* The **funnel plot / publication bias** view: with fewer than ten studies per
  question, it cannot tell you much, and its absence of asymmetry proves nothing.

## Running the analysis in a shared online project

In a project on a studio server, in Nextcloud or in Sync+Share, the analysis runs on
**your own computer**, and only for people the project admin has allowed to:

* The **owner** may always. Everybody else needs the **Run analyses** right. New people
  get it automatically; the admin can untick it in the project settings (the person's
  "May do" list). Without it the Analysis tab is hidden; if you reach the analysis
  anyway (a link, an old window), a run is refused and says to ask the project admin
  to grant the analysis right.
* A run first **downloads** the dataset files it reads (the tab shows how many files and
  how many MB are still missing), then computes. The results stay on your computer;
  they are never sent to the project.
* The right adds no access to other people's codings: while a stage is blinded, the
  analysis cannot see the full-text decisions that are hidden from you, so a coder's
  pools may differ slightly from the owner's.

## What the analysis will not tell you

* Is the literature biased? Not really — it can only hint.
* Which intervention is best? Only for the moderators that were coded, and only
  in terms of the outcomes that were measured.
* Whether an effect matters in the world. That is a judgement about the outcome,
  not about its standardised size.
