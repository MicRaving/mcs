# Change effects: raw-score SD or "as the paper reports it"? (2026-12-09)

## Bottom line

* The raw-score SD (owner choice) is the right metric. Its one important
  downside: **half of the pooled pre→post rows have only change-score or model
  statistics, so they need a pre-post correlation r that the paper does not give.**
* For the **headline** this matters moderately: RVE .46 to .40 over r = .3 to .7
  (today .45; the 95% interval is about ±.12).
* For **single effects** it matters a lot: the same row is 18% larger at r = .3 and
  23% smaller at r = .7.
* **The choice is not in effect yet.** The pipeline uses the raw-score SD only
  where it computes the effect itself from pre/post means (122 of 305 rows).
  Reported values are pooled as the paper has them, which for change statistics
  amounts to assuming r = .5.

## The two options

| | Raw-score SD (pretest, else pooled posttest) | As the paper reports it |
|---|---|---|
| Metric | Same as posttest d; comparable across studies | Often d on the change-score SD = raw d / sqrt(2(1 − r)): 0.85× at r = .3, 1× at .5, 1.16× at .63, 1.58× at .8 |
| Bias | None from r in the metric; Morris (2008) favours the pooled pretest SD | Size depends on each study's r and analysis; part of the heterogeneity is artefact |
| Variance | 2(1 − r)(1/n1 + 1/n2) + d²/2N: r needed here too | Follows from the paper's t or F; no r needed |
| Needs | Pre (or post) SD, or r to convert | Nothing |
| Weak points | Imputed r; its uncertainty is not in the variance; conversion assumes equal pre/post SDs and is only approximate for model-based t/F (mixed models, regressions with covariates); values no longer match the paper | Mixing metrics breaks the requirement of a common metric (Morris & DeShon, 2002) |

Conversion from change statistics: d_raw = d_change · sqrt(2(1 − r)), variance
× 2(1 − r). From an ANCOVA F with the pretest as covariate: × sqrt(1 − r²).

## The corpus (pre→post, before composites: 305 rows, 71 studies)

| What the value rests on | Rows | Studies |
|---|---:|---:|
| Computed by the pipeline from pre/post descriptives (raw-score SD) | 122 | 27 |
| **Change-score or model statistic** | 117 | 29 |
| **ANCOVA F** | 18 | 2 |
| **Notes do not say which SD** | 18 | 6 |
| Raw-score SD already (reported) | 18 | 5 |
| Binary outcome (log odds; no SD choice) | 12 | 4 |

So 153 rows need an r. The classification of reported rows was read from each
study's conversion notes; no coding field records it.

**r in this project's own participant data:** 157 pre/post variable pairs in 45
studies; median per study **.63** (middle half .48 to .80; 10th to 90th
percentile .33 to .85). For the affected studies, 22 have participant data (102
rows), but an automatic name match finds a pre/post pair in only 6 (31 rows).

## Pre→post headline (k = 286-287, 68 studies)

| Scenario | DL | Multilevel | RVE |
|---|---:|---:|---:|
| Today (reported rows as the paper) | .445 | .453 | .445 |
| All raw-score SD, r = .3 | .454 | .468 | .463 |
| All raw-score SD, r = .5 | .442 | .452 | .444 |
| All raw-score SD, r = .63 | .427 | .429 | .420 |
| All raw-score SD, r = .7 | .414 | .413 | .403 |

Counting the 18 unclear rows as change rows too: RVE .467 (r = .3), .398 (r = .7).
Dropping the affected rows is no way out: without them the estimate is DL .64,
RVE .51 (k = 151), because those studies report much smaller effects.

## Recommendation (implemented 2026-12-09)

Implemented as the fields `effect_standardiser` and `prepost_r` and one default,
r = .6 (`contract.DEFAULT_PREPOST_R`), used for conversions and for the variance of
derived differences in differences; r = .3 / .7 are in the sensitivity table. Rows
are converted once their coding states the SD. What was recommended:

1. Convert reported change statistics with the study's own r where data allow,
   otherwise r = .6, and report r = .3 and .7 beside it.
2. Record per row which SD a reported value uses (a coding field); the notes are
   the only source now.

## Two smaller points in the current formula

* The pipeline has no pooled-posttest fallback when pretest SDs are missing. No
  row would use it today.
* Derived pre→post effects have no small-sample correction and omit the d²/2N
  variance term (Morris, 2008). Adding both: DL .434, multilevel .449, RVE .442.

Estimates are read-only recomputations on the codings of 2026-12-09; at r = .63
the variance of the derived rows is approximated assuming equal pre/post SDs.

## Which SD the conversion uses (2026-12-09)

The equal-SD formula (`sqrt(2(1 - r))`, `sqrt(1 - r^2)`) is the last resort. When the row carries
the arms' pretest SDs the pretest SD is the standardiser (policy `raw_pre`), by the first of:

1. **pretest SD, change SD**: `k = SD_change / SD_pre`, both from the row (cells with a change
   timepoint);
2. **pretest SD, mean change** (change scores): the coded difference in mean change over the
   pretest SD, accepted only when it is within 0.2-2 times the coded effect, of the same sign, and
   the coded effect is at least 0.1;
3. **pretest SD, posttest SD**: `SD_change = sqrt(s_pre^2 + s_post^2 - 2 r s_pre s_post)` (residual
   SD `s_post sqrt(1 - r^2)` for a model), from `sd*_pre` / `sd*_post` or cells.

A plain `sd1i` is never read as a posttest SD on such a row (it is often the change SD), and
`m1i` / `m2i` that equal the cells' mean change are not read as posttest means by the derived
difference in differences.  Basol et al. (2020), pretest SD 0.844 from the data: 0.598 on the
change-score SD, 0.427 on the pretest SD, 0.36 under equal SDs.
