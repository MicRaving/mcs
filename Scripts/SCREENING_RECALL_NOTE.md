# Screening recall check

`Scripts/screening_recall_audit.py` estimates how many eligible records the abstract screener
(tag `OG`, a language model) excluded.  Nearly all abstract verdicts are the model's; a person
decided about 40.

## Run

```
python Scripts/screening_recall_audit.py                    # 200 top-ranked + 300 sampled
python Scripts/screening_recall_audit.py --also-check C2    # + every C2-only exclusion (recommended)
python Scripts/screening_recall_audit.py --evaluate         # after the verdicts are filled in
```

Fill `human_verdict` in `Results/screening_recall_check.csv` with `include`, `unsure` or `exclude`,
judging title and abstract against the abstract criteria (open the full text where the abstract
cannot decide).  The list is in random order and shows no rank, score, stratum or screener verdict;
those are in `screening_recall_key.csv`, which the person checking should not open.  A partly
filled list can be evaluated; a list with verdicts is never overwritten.  While abstract screening
is blinded, these files are hidden from coders in the online project.  The list itself consists of
exclusions only, so the person knows that much.

## What the classifier learns, and what it cannot

It learns **the screener's own decisions**: a high score means "looks like what the screener let
through".  It finds exclusions that are inconsistent with the screener's other decisions, and not
the records the screener misses systematically, since those look excluded to the classifier too.
The top-ranked list is therefore a targeted search, not an estimate; **the random sample is what
makes the miss rate valid**, and it must not be dropped or replaced by more top-ranked records.

Observed on the corpus of December 2026:

* 12 records the screener excluded are included in the master; all 12 had failed **only C2**
  (no control group visible in the abstract).  This is a known blind spot: an abstract often does
  not mention the comparison group.  129 further works were excluded on C2 alone and never looked
  at again, and only a few of them rank high, so list them all with `--also-check C2`.
* The strongest terms for exclusion include "social norms", "stress inoculation" and "drinking":
  other literatures that share vocabulary with misinformation research.
* The search export holds many repeated records; each work is listed once.

## Estimate

* Top list (and any one-criterion list): checked in full, so its misses are a count.
* The other exclusions: random sample in proportion from three score bands (10 / 20 / 70 %).
  Miss rate = band rates weighted by band size; upper bound = one-sided 95 % Clopper-Pearson on
  the pooled sample (proportional allocation).
* All exclusions: the counts plus the sampled rate times the size of the sampled part.
  Screening recall = works passed / (works passed + estimated misses).

With 300 sampled records and no miss among them, the upper bound for the sampled part is 1.0 %,
which is still about 260 works.  A tighter statement needs a larger `--sample`
(1,000 records: 0.3 %).

## Reporting it

> Abstract screening was performed by a language model.  To estimate its miss rate, a classifier
> (TF-IDF, logistic regression; 5-fold cross-validated AUC = [auc]) trained on the screening
> decisions ranked the excluded records.  A human rater, blind to the ranking, re-screened the
> [200] highest-ranked exclusions and a random sample of [300] of the remaining [N] excluded
> works, stratified by score.  [k] and [m] of them respectively should have passed to full text,
> giving an estimated miss rate of [x] % of exclusions (one-sided 95 % upper bound [u] %) and an
> estimated screening recall of [r] % (lower bound [l] %).

Also report: the model and prompt used for screening, the seed, the software versions
(`screening_recall_model.json`), what was done with the misses found, and that the estimate rests
on one rater unless a second one checks part of the list.  The cross-validated AUC says how well
the classifier reproduces the screener, **not** how accurate the screener is.
