# ANALYSIS SUITE NOTE

<!-- META-SECTION:START -->
## Meta (reported-effects) layer

_Generated 2026-12-13 14:33 by `Scripts/analysis_multiverse_meta.py`._

This is the **meta (reported-effects)** section of `ANALYSIS_SUITE_SPEC.md`; the signal-detection (SDT) section is produced by the SDT-layer session.

## Definitions

- **Unit**: one eligible coded contrast (`eligible_primary == 1`); contrasts are nested in studies.

- **post_all / post_cred**: the immediate-post contrast (follow-ups excluded). The effect is the coded/reported effect, or a Hedges' g derived from posttest cell means when the coded effect is missing.

- **persistence_all / persistence_cred**: follow-up only. The same effect rule as the posttest, applied at the follow-up timepoint. Never pooled with the immediate posttest.

- **did_all / did_cred**: `(post_IG - pre_IG) - (post_CG - pre_CG)`, standardised by the pooled pretest SD, requiring a pretest and an immediate posttest. Pre-post correlation r = 0.60 primary; r = 0.30 / 0.70 sensitivity (see `r_sensitivity`).

- **Baselines**: pretest rows are never outcomes; they enter only the DiD.

- **Polarity**: every effect is oriented so positive = more desirable, using the coded `dv_polarity` (1 = higher is better, 0 = higher is worse); reported effects are multiplied by the sign and derived-from-descriptives effects are already oriented. The unoriented reported value is kept in `reported_yi`; contrasts with unknown polarity are flagged `oriented = 0`.

- **Models (dependence-aware, Option C)**: every pooled cell reports the plain one-level DerSimonian–Laird estimate (`dl_*`, the previous model, kept as the comparison column), a **multilevel** random-effects model (`three_*`: effects within experiments within studies, REML, with `tau2_study`, `tau2_cluster` (experiments of one study) and `tau2_effect` (contrasts of one experiment)), and **robust variance estimation** (`rve_*`, correlated-effects weights, CR2 with Satterthwaite df) clustered by **study**, at rho = 0.5 and rho = 0.8 (`rve_rho80_*`); rho enters only the between-study tau2. The multilevel model's experiment level is `cluster_id` (study x experiment x shared control arm). `max_weight_share_dl` is the weight share of the largest experiment cluster and `max_weight_share_rve` that of the largest study, per spec x domain, so a single large source (e.g. Biddlestone et al. 2026) can be shown not to dominate.

- **Family rule (primary composite / secondary components)**: the meta layer and the SDT re-analysis are separate products and are never mixed. In the meta layer the primary pool is the **composite**: when a cell codes both `separate_true` and `separate_false` effects the composite is constructed from them as `effect_true_oriented + effect_false_oriented` (variance = sum of the two variances; the positive within-person covariance is unavailable, so this is conservative), and a directly reported composite in the same cell is demoted; when the pair is unavailable the directly reported composite is used; `other` DVs always stay primary. Every `separate_*` effect is routed to the `Components_Strand` sheet (sensitivity/specificity), where the Biddlestone non-manipulative backfire stays visible, and is never pooled with a composite. The suppressed-contrast audit is `Scripts/NONREDUNDANCY_SUPPRESSED.csv`.

- **Skipped** 0 extraction files changed in the last 15 min.

- **DiD quality guard**: 0 contrasts with |standardised DiD| > 3.0 were dropped (coded SDs behaving like SEs) and listed in `temp/meta_did_excluded.csv`.

## Effects per spec (meta layer)

| spec | exclusions | scope | k | est | lo | hi | i2 | two_level_est | two_level_lo | two_level_hi | cr_se | cr_lo | cr_hi |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| did_all | ON | unrestricted | 156 | 0.3830 | 0.3382 | 0.4278 | 95.7738 | 0.3811 | 0.2663 | 0.4958 | 0.0769 | 0.2322 | 0.5338 |
| did_all | ON | restricted | 134 | 0.3249 | 0.2858 | 0.3640 | 93.4143 | 0.3709 | 0.2729 | 0.4689 | 0.0551 | 0.2169 | 0.4329 |
| did_all | OFF | unrestricted | 156 | 0.3373 | 0.2935 | 0.3812 | 95.7961 | 0.3339 | 0.2118 | 0.4560 | 0.0788 | 0.1828 | 0.4918 |
| did_all | OFF | restricted | 134 | 0.2811 | 0.2431 | 0.3191 | 93.4499 | 0.3192 | 0.2180 | 0.4204 | 0.0535 | 0.1762 | 0.3860 |
| did_cred | ON | unrestricted | 115 | 0.3662 | 0.3217 | 0.4106 | 94.1784 | 0.3875 | 0.2856 | 0.4894 | 0.0527 | 0.2628 | 0.4695 |
| did_cred | ON | restricted | 115 | 0.3662 | 0.3217 | 0.4106 | 94.1784 | 0.3875 | 0.2856 | 0.4894 | 0.0527 | 0.2628 | 0.4695 |
| did_cred | OFF | unrestricted | 115 | 0.3288 | 0.2851 | 0.3724 | 94.1612 | 0.3349 | 0.2295 | 0.4404 | 0.0532 | 0.2245 | 0.4330 |
| did_cred | OFF | restricted | 115 | 0.3288 | 0.2851 | 0.3724 | 94.1612 | 0.3349 | 0.2295 | 0.4404 | 0.0532 | 0.2245 | 0.4330 |
| post_all | ON | unrestricted | 1288 | 0.3255 | 0.3094 | 0.3416 | 92.5245 | 0.3582 | 0.3198 | 0.3967 | 0.0216 | 0.2831 | 0.3679 |
| post_all | ON | restricted | 1157 | 0.3254 | 0.3086 | 0.3422 | 92.1397 | 0.3538 | 0.3142 | 0.3935 | 0.0229 | 0.2805 | 0.3703 |
| post_all | OFF | unrestricted | 1288 | 0.3165 | 0.2993 | 0.3338 | 93.7940 | 0.3442 | 0.3049 | 0.3835 | 0.0221 | 0.2731 | 0.3599 |
| post_all | OFF | restricted | 1157 | 0.3164 | 0.2982 | 0.3347 | 93.6458 | 0.3384 | 0.2979 | 0.3789 | 0.0235 | 0.2704 | 0.3624 |
| post_cred | ON | unrestricted | 984 | 0.3434 | 0.3237 | 0.3631 | 92.7540 | 0.3572 | 0.3144 | 0.4001 | 0.0264 | 0.2916 | 0.3951 |
| post_cred | ON | restricted | 984 | 0.3434 | 0.3237 | 0.3631 | 92.7540 | 0.3572 | 0.3144 | 0.4001 | 0.0264 | 0.2916 | 0.3951 |
| post_cred | OFF | unrestricted | 984 | 0.3332 | 0.3116 | 0.3547 | 94.2667 | 0.3405 | 0.2965 | 0.3844 | 0.0272 | 0.2800 | 0.3864 |
| post_cred | OFF | restricted | 984 | 0.3332 | 0.3116 | 0.3547 | 94.2667 | 0.3405 | 0.2965 | 0.3844 | 0.0272 | 0.2800 | 0.3864 |
| persistence_all | ON | unrestricted | 238 | 0.2817 | 0.2456 | 0.3178 | 86.1230 | 0.2738 | 0.2011 | 0.3464 | 0.0416 | 0.2001 | 0.3632 |
| persistence_all | ON | restricted | 223 | 0.2873 | 0.2496 | 0.3249 | 86.1481 | 0.2712 | 0.1953 | 0.3470 | 0.0439 | 0.2012 | 0.3733 |
| persistence_all | OFF | unrestricted | 238 | 0.2828 | 0.2480 | 0.3176 | 86.1141 | 0.2761 | 0.2040 | 0.3482 | 0.0410 | 0.2024 | 0.3632 |
| persistence_all | OFF | restricted | 223 | 0.2881 | 0.2520 | 0.3243 | 86.1589 | 0.2723 | 0.1970 | 0.3476 | 0.0432 | 0.2035 | 0.3728 |
| persistence_cred | ON | unrestricted | 189 | 0.2964 | 0.2522 | 0.3406 | 87.8033 | 0.2718 | 0.1885 | 0.3550 | 0.0521 | 0.1943 | 0.3985 |
| persistence_cred | ON | restricted | 189 | 0.2964 | 0.2522 | 0.3406 | 87.8033 | 0.2718 | 0.1885 | 0.3550 | 0.0521 | 0.1943 | 0.3985 |
| persistence_cred | OFF | unrestricted | 189 | 0.2977 | 0.2556 | 0.3399 | 87.8131 | 0.2730 | 0.1903 | 0.3556 | 0.0511 | 0.1975 | 0.3979 |
| persistence_cred | OFF | restricted | 189 | 0.2977 | 0.2556 | 0.3399 | 87.8131 | 0.2730 | 0.1903 | 0.3556 | 0.0511 | 0.1975 | 0.3979 |

## Credibility fallbacks (sharing_intention used where no credibility contrast)

Fallback contrasts: **794** across 43 studies.

## Exclusions ON vs OFF

- Harmonized re-derivations (no exclusion filters): **205** contrast-runs.
- `paper_only`: no usable data, coded effect retained (author sample embedded).
- `harmonized_unmatched`: data exist but no confident DV match, coded effect retained.

| spec | exclusions | category | n |
| --- | --- | --- | --- |
| did_all | OFF | derived:components | 17 |
| did_all | OFF | harmonized_rederived | 21 |
| did_all | OFF | harmonized_unmatched | 77 |
| did_all | OFF | paper_only | 41 |
| did_cred | OFF | derived:components | 11 |
| did_cred | OFF | harmonized_rederived | 13 |
| did_cred | OFF | harmonized_unmatched | 59 |
| did_cred | OFF | paper_only | 32 |
| persistence_all | OFF | derived:components | 57 |
| persistence_all | OFF | harmonized_rederived | 30 |
| persistence_all | OFF | harmonized_unmatched | 129 |
| persistence_all | OFF | paper_only | 22 |
| persistence_cred | OFF | derived:components | 51 |
| persistence_cred | OFF | harmonized_rederived | 29 |
| persistence_cred | OFF | harmonized_unmatched | 89 |
| persistence_cred | OFF | paper_only | 20 |
| post_all | OFF | derived:components | 235 |
| post_all | OFF | harmonized_rederived | 62 |
| post_all | OFF | harmonized_unmatched | 671 |
| post_all | OFF | paper_only | 320 |
| post_cred | OFF | derived:components | 184 |
| post_cred | OFF | harmonized_rederived | 50 |
| post_cred | OFF | harmonized_unmatched | 501 |
| post_cred | OFF | paper_only | 249 |

## Moderator: data_available vs paper_only

| layer | spec | exclusions | coef | se | lo | hi | p | k | n_studies | data_available_est | data_available_k | paper_only_est | paper_only_k |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| meta | did_all | ON | -0.2826 | 0.2217 | -0.7172 | 0.1519 | 0.2024 | 156 | 55 | 0.2947 | 111 | 0.5811 | 45 |
| meta | did_all | OFF | -0.3417 | 0.2227 | -0.7782 | 0.0948 | 0.1249 | 156 | 55 | 0.2401 | 111 | 0.5811 | 45 |
| meta | did_cred | ON | -0.1730 | 0.1483 | -0.4637 | 0.1178 | 0.2436 | 115 | 52 | 0.3168 | 80 | 0.5043 | 35 |
| meta | did_cred | OFF | -0.2204 | 0.1487 | -0.5119 | 0.0711 | 0.1383 | 115 | 52 | 0.2709 | 80 | 0.5043 | 35 |
| meta | post_all | ON | -0.0117 | 0.0420 | -0.0940 | 0.0705 | 0.7799 | 1288 | 326 | 0.3216 | 914 | 0.3357 | 374 |
| meta | post_all | OFF | -0.0253 | 0.0425 | -0.1087 | 0.0580 | 0.5512 | 1288 | 326 | 0.3095 | 914 | 0.3357 | 374 |
| meta | post_cred | ON | -0.0035 | 0.0474 | -0.0964 | 0.0894 | 0.9412 | 984 | 305 | 0.3421 | 688 | 0.3460 | 296 |
| meta | post_cred | OFF | -0.0191 | 0.0483 | -0.1138 | 0.0756 | 0.6925 | 984 | 305 | 0.3280 | 688 | 0.3460 | 296 |
| meta | persistence_all | ON | 0.0271 | 0.1017 | -0.1722 | 0.2264 | 0.7898 | 238 | 74 | 0.2857 | 202 | 0.2472 | 36 |
| meta | persistence_all | OFF | 0.0309 | 0.1010 | -0.1671 | 0.2288 | 0.7598 | 238 | 74 | 0.2874 | 202 | 0.2472 | 36 |
| meta | persistence_cred | ON | 0.0601 | 0.1130 | -0.1614 | 0.2817 | 0.5948 | 189 | 67 | 0.3064 | 157 | 0.2331 | 32 |
| meta | persistence_cred | OFF | 0.0639 | 0.1120 | -0.1557 | 0.2835 | 0.5684 | 189 | 67 | 0.3084 | 157 | 0.2331 | 32 |

## Publication bias

Egger:

| layer | spec | exclusions | k | intercept | se | t | p | slope |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| meta | did_all | ON | 156 | 3.9082 | 0.4599 | 8.4974 | 0.0000 | 0.0026 |
| meta | did_all | OFF | 156 | 3.7414 | 0.4529 | 8.2613 | 0.0000 | 0.0035 |
| meta | did_cred | ON | 115 | 4.9593 | 0.5209 | 9.5199 | 0.0000 | -0.0029 |
| meta | did_cred | OFF | 115 | 4.7878 | 0.5202 | 9.2037 | 0.0000 | -0.0019 |
| meta | post_all | ON | 1288 | 2.3471 | 0.2050 | 11.4505 | 0.0000 | 0.0660 |
| meta | post_all | OFF | 1288 | 2.5892 | 0.2684 | 9.6453 | 0.0000 | 0.0185 |
| meta | post_cred | ON | 984 | 2.5017 | 0.2563 | 9.7612 | 0.0000 | 0.0582 |
| meta | post_cred | OFF | 984 | 3.8925 | 0.3423 | 11.3712 | 0.0000 | -0.0596 |
| meta | persistence_all | ON | 238 | 2.0452 | 0.3843 | 5.3217 | 0.0000 | 0.0308 |
| meta | persistence_all | OFF | 238 | 2.1029 | 0.3963 | 5.3059 | 0.0000 | 0.0363 |
| meta | persistence_cred | ON | 189 | 1.8856 | 0.4450 | 4.2371 | 0.0000 | 0.0492 |
| meta | persistence_cred | OFF | 189 | 1.9893 | 0.4600 | 4.3247 | 0.0000 | 0.0528 |

PET-PEESE:

| layer | spec | exclusions | k | pet_int | pet_se | pet_p | pet_slope | peese_int | peese_se | peese_p | peese_slope | prefer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| meta | did_all | ON | 156 | 0.0082 | 0.0165 | 0.6191 | 3.2246 | 0.0595 | 0.0162 | 0.0003 | 11.8699 | PET |
| meta | did_all | OFF | 156 | 0.0109 | 0.0173 | 0.5306 | 2.9544 | 0.0594 | 0.0164 | 0.0004 | 10.9285 | PET |
| meta | did_cred | ON | 115 | 0.0141 | 0.0134 | 0.2936 | 3.0128 | 0.0546 | 0.0141 | 0.0002 | 10.2758 | PET |
| meta | did_cred | OFF | 115 | 0.0163 | 0.0141 | 0.2488 | 2.7775 | 0.0547 | 0.0143 | 0.0002 | 9.3856 | PET |
| meta | post_all | ON | 1288 | 0.0792 | 0.0116 | 0.0000 | 2.1331 | 0.1680 | 0.0082 | 0.0000 | 6.6921 | PEESE |
| meta | post_all | OFF | 1288 | 0.0306 | 0.0126 | 0.0153 | 2.5073 | 0.1362 | 0.0089 | 0.0000 | 7.6304 | PEESE |
| meta | post_cred | ON | 984 | 0.0753 | 0.0146 | 0.0000 | 2.2320 | 0.1750 | 0.0102 | 0.0000 | 6.7008 | PEESE |
| meta | post_cred | OFF | 984 | 0.0000 | 0.0160 | 0.9980 | 2.8237 | 0.1282 | 0.0112 | 0.0000 | 8.0729 | PET |
| meta | persistence_all | ON | 238 | 0.0571 | 0.0345 | 0.0986 | 1.7473 | 0.1569 | 0.0219 | 0.0000 | 5.3348 | PET |
| meta | persistence_all | OFF | 238 | 0.0660 | 0.0326 | 0.0438 | 1.7313 | 0.1609 | 0.0206 | 0.0000 | 5.4334 | PEESE |
| meta | persistence_cred | ON | 189 | 0.0649 | 0.0425 | 0.1289 | 1.7462 | 0.1690 | 0.0272 | 0.0000 | 5.0110 | PET |
| meta | persistence_cred | OFF | 189 | 0.0751 | 0.0394 | 0.0582 | 1.7302 | 0.1728 | 0.0251 | 0.0000 | 5.1407 | PET |

Trim-and-fill (L0-style linear rank estimator):

| layer | spec | exclusions | k_obs | k0_missing | side | orig_est | adjusted_est |
| --- | --- | --- | --- | --- | --- | --- | --- |
| meta | did_all | ON | 156 | 0 | left | 0.3830 | 0.3830 |
| meta | did_cred | ON | 115 | 0 | left | 0.3662 | 0.3662 |
| meta | post_all | ON | 1288 | 36 | left | 0.3255 | 0.2900 |
| meta | post_cred | ON | 984 | 11 | left | 0.3434 | 0.3251 |
| meta | persistence_all | ON | 238 | 11 | left | 0.2817 | 0.2433 |
| meta | persistence_cred | ON | 189 | 12 | left | 0.2964 | 0.2420 |

## Limitations (meta layer)

- **did_cred** is near-empty: credibility judgements are usually measured post-exposure only, so very few contrasts have a pretest + immediate posttest. The spec is reported with its actual k and the sharing_intention fallback.

- **Exclusions OFF** only changes effects that could be confidently matched to a harmonized participant-level variable; all other effects keep the coded value and are flagged `paper_only`/`harmonized_unmatched`.

- The publication-bias tests inherit the mixed effect-metric pool of `metaanalysis.py` (Hedges g, Fisher z, log-odds, raw betas); on `did_all` the derived DiD values can be extreme because some papers report implausibly small pretest SDs. PET-PEESE/VOC per-metric is left as a future refinement.

- Trim-and-fill uses an L0-style linear rank estimator (validated on simulated symmetric/truncated funnels), not a specific software build; k0 is reported as a sensitivity.


## Outputs

- `temp/meta_specs.csv` — tidy per-effect table (spec x exclusions x contrast).
- `temp/meta_did_excluded.csv` — contrasts dropped by the DiD quality guard.
- `analysis_suite.xlsx` — Specs_Summary, Effects, Moderator, Egger, PET_PEESE, TrimFill, LeaveOneOut, Exclusions_Coverage, r_sensitivity, Credibility_Fallbacks.
- `metaanalysis.xlsx` — `Suite_*` sheets (existing sheets untouched).
- `figures/*.png|pdf` — forest / funnel / LOO / moderator / PET-PEESE / exclusions-on-off / four-spec / domains.

## Reproduce
```
python Scripts/analysis_multiverse_meta.py
```

<!-- META-SECTION:END -->

<!-- SDT-SUITE:START -->

## SDT layer — multiverse analysis suite

_Generated by `Scripts/analysis_multiverse_sdt.py`._

### Contrast definition

Arm-based intervention effect on discrimination. A participant's discrimination is the
linear twin of the signal-detection index,
`d_i = mean(oriented DV | veracity=true) + mean(oriented DV | veracity=false) - 1`
`= HR - FAR` within the study x artifact x domain x timepoint cell (polarity rule
applied: `higher_is_worse` -> `1 - x`, so the false-veracity mean is the correct-
rejection rate `CR` and `FAR = 1 - CR`). Arm means `d_arm = mean(d_i)`. Then

* `post = d_IG,post - d_CG,post`
* `did  = (d_IG,post - d_IG,pre) - (d_CG,post - d_CG,pre)`, change scores on
  participants matched by `pid` (so the empirical within-person pre-post correlation
  enters the variance; the value is recorded per contrast as `r_used`).

Effects are standardised by the pooled SD of the analysis sample (`sd_pool` of the
participant-level `d_i` for post, of the participant-level change for did). This is
deliberately different from `reanalysis.py`'s pooled all-arm discrimination, which is
a discrimination level rather than a treatment effect.

The 2026-09-17 decision was arm-based (Definition A); the earlier `PUBBIAS-GRAPHICS`
section's SDT rows used a pooled-over-arms `post` and should be regenerated from
`temp/sdt_specs.csv`, which this script now writes in the shared `suite_common`
schema.

### Arms and coverage

Arms are read first from the study's explicit `Datasets/<Key>/<Key> - conditions.csv`
mapping (columns `code, role, label, evidence, artifact`; role in
control|active_control|intervention|other). That mapping is authoritative and never
flagged: `control`/`active_control` form the comparison arm, `intervention` the
treatment arm, `other`/unmapped codes are dropped. Only when a study has no mapping
does the legacy label heuristic run (explicit control labels containing
control/ctrl/kontrol/placebo/baseline/no_*/assessment_only/...; a secondary set
`misinformation`, `misinformation_only`, `2048game`); a purely numeric two-level
`0/1` set then uses the documented 0=control/1=intervention convention, and every
such contrast carries `cond_ambiguous = 1`. Single-arm designs are skipped and
listed in `temp/sdt_skips.csv`.

Studies/artifacts skipped: **309** rows in `temp/sdt_skips.csv`.

| reason | rows |
|---|---:|
| no true/false veracity DVs | 129 |
| no identifiable control arm | 96 |
| no participant with both veracities | 32 |
| no condition column | 14 |
| error: KeyError: 'artifact' | 5 |
| 25 rows with unassignable condition dropped | 3 |
| non-independent experiment | 2 |
| 217 rows with unassignable condition dropped | 2 |
| 1 rows with unassignable condition dropped | 2 |
| 81 rows with unassignable condition dropped | 1 |
| 1096 rows with unassignable condition dropped | 1 |
| 186 rows with unassignable condition dropped | 1 |
| 3 rows with unassignable condition dropped | 1 |
| 132 rows with unassignable condition dropped | 1 |
| 117 rows with unassignable condition dropped | 1 |
| 214 rows with unassignable condition dropped | 1 |
| 113 rows with unassignable condition dropped | 1 |
| empty after exclusions | 1 |
| 1968 rows with unassignable condition dropped | 1 |
| 22 rows with unassignable condition dropped | 1 |
| 525 rows with unassignable condition dropped | 1 |
| 1812 confidence/metacognition rows routed out | 1 |
| 2235 confidence/metacognition rows routed out | 1 |
| 12 rows with unassignable condition dropped | 1 |
| 240 rows with unassignable condition dropped | 1 |
| 55 rows with unassignable condition dropped | 1 |
| 38 rows with unassignable condition dropped | 1 |
| 43 rows with unassignable condition dropped | 1 |
| 65 rows with unassignable condition dropped | 1 |
| 52 rows with unassignable condition dropped | 1 |
| 31 rows with unassignable condition dropped | 1 |
| 194 rows with unassignable condition dropped | 1 |
| 39120 rows with unassignable condition dropped | 1 |

### Contrasts per specification (exclusions ON)

| spec | contrasts | studies | median r_used | fallbacks |
|---|---:|---:|---:|---:|
| post_all | 251 | 117 | – | 0 |
| post_cred | 178 | 112 | – | 41 |
| persistence_all | 43 | 23 | – | 0 |
| persistence_cred | 30 | 23 | – | 2 |
| did_all | 50 | 30 | 0.432 | 0 |
| did_cred | 37 | 29 | 0.448 | 4 |

### Pooled results (two-level RE, exclusions ON vs OFF)

| spec | excl | group | k | k studies | est | 95% CI | tau2_between |
|---|---|---|---:|---:|---:|---|---:|
| post_all | ON | ALL | 251 | 117 | 0.146 | [0.104, 0.188] | 0.0450 |
| post_all | ON | domain: credibility | 137 | 92 | 0.127 | [0.068, 0.187] | 0.0767 |
| post_all | ON | domain: sharing_intention | 85 | 54 | 0.160 | [0.113, 0.207] | 0.0242 |
| post_all | ON | domain: technique_recognition | 29 | 15 | 0.190 | [0.096, 0.285] | 0.0296 |
| post_all | OFF | ALL | 254 | 118 | 0.143 | [0.101, 0.184] | 0.0442 |
| post_all | OFF | domain: credibility | 138 | 92 | 0.122 | [0.063, 0.181] | 0.0743 |
| post_all | OFF | domain: sharing_intention | 86 | 54 | 0.156 | [0.108, 0.204] | 0.0244 |
| post_all | OFF | domain: technique_recognition | 30 | 16 | 0.239 | [0.080, 0.398] | 0.0948 |
| post_cred | ON | ALL | 178 | 112 | 0.150 | [0.098, 0.202] | 0.0693 |
| post_cred | ON | domain: credibility | 137 | 92 | 0.127 | [0.068, 0.187] | 0.0767 |
| post_cred | ON | domain: sharing_intention | 41 | 23 | 0.258 | [0.181, 0.334] | 0.0282 |
| post_cred | OFF | ALL | 179 | 112 | 0.145 | [0.094, 0.197] | 0.0672 |
| post_cred | OFF | domain: credibility | 138 | 92 | 0.122 | [0.063, 0.181] | 0.0743 |
| post_cred | OFF | domain: sharing_intention | 41 | 23 | 0.255 | [0.179, 0.331] | 0.0282 |
| persistence_all | ON | ALL | 43 | 23 | 0.181 | [0.080, 0.281] | 0.0518 |
| persistence_all | ON | domain: credibility | 28 | 22 | 0.179 | [0.073, 0.286] | 0.0542 |
| persistence_all | ON | domain: sharing_intention | 9 | 7 | 0.100 | [0.011, 0.188] | 0.0055 |
| persistence_all | ON | domain: technique_recognition | 6 | 3 | 0.067 | [-0.211, 0.345] | 0.0556 |
| persistence_all | OFF | ALL | 43 | 23 | 0.178 | [0.078, 0.278] | 0.0515 |
| persistence_all | OFF | domain: credibility | 28 | 22 | 0.177 | [0.072, 0.283] | 0.0536 |
| persistence_all | OFF | domain: sharing_intention | 9 | 7 | 0.095 | [0.003, 0.187] | 0.0066 |
| persistence_all | OFF | domain: technique_recognition | 6 | 3 | 0.059 | [-0.213, 0.331] | 0.0524 |
| persistence_cred | ON | ALL | 30 | 23 | 0.185 | [0.083, 0.288] | 0.0524 |
| persistence_cred | ON | domain: credibility | 28 | 22 | 0.179 | [0.073, 0.286] | 0.0542 |
| persistence_cred | ON | domain: sharing_intention | 2 | 2 | 0.165 | [0.053, 0.277] | 0.0000 |
| persistence_cred | OFF | ALL | 30 | 23 | 0.183 | [0.081, 0.285] | 0.0519 |
| persistence_cred | OFF | domain: credibility | 28 | 22 | 0.177 | [0.072, 0.283] | 0.0536 |
| persistence_cred | OFF | domain: sharing_intention | 2 | 2 | 0.165 | [0.053, 0.277] | 0.0000 |
| did_all | ON | ALL | 50 | 30 | 0.116 | [0.044, 0.189] | 0.0299 |
| did_all | ON | domain: credibility | 33 | 25 | 0.094 | [-0.002, 0.191] | 0.0455 |
| did_all | ON | domain: sharing_intention | 15 | 13 | 0.109 | [0.027, 0.191] | 0.0121 |
| did_all | ON | domain: technique_recognition | 2 | 2 | 0.325 | [-0.182, 0.832] | 0.1255 |
| did_all | OFF | ALL | 52 | 30 | 0.109 | [0.034, 0.184] | 0.0317 |
| did_all | OFF | domain: credibility | 34 | 25 | 0.089 | [-0.012, 0.189] | 0.0483 |
| did_all | OFF | domain: sharing_intention | 16 | 13 | 0.097 | [0.013, 0.182] | 0.0118 |
| did_all | OFF | domain: technique_recognition | 2 | 2 | 0.325 | [-0.182, 0.832] | 0.1255 |
| did_cred | ON | ALL | 37 | 29 | 0.103 | [0.024, 0.181] | 0.0328 |
| did_cred | ON | domain: credibility | 33 | 25 | 0.094 | [-0.002, 0.191] | 0.0455 |
| did_cred | ON | domain: sharing_intention | 4 | 4 | 0.164 | [0.004, 0.325] | 0.0200 |
| did_cred | OFF | ALL | 38 | 29 | 0.096 | [0.016, 0.176] | 0.0337 |
| did_cred | OFF | domain: credibility | 34 | 25 | 0.089 | [-0.012, 0.189] | 0.0483 |
| did_cred | OFF | domain: sharing_intention | 4 | 4 | 0.156 | [0.000, 0.313] | 0.0190 |

### Publication bias (study-level, exclusions ON)

| spec | method | est | 95% CI | p | added k |
|---|---|---:|---|---:|---:|
| post_all | egger | 0.483 | [-1.266, 2.231] | 0.589 |  |
| post_all | pet | 0.128 | [0.055, 0.202] | 0.001 |  |
| post_all | peese | 0.132 | [0.088, 0.176] | 0.000 |  |
| post_all | trimfill | 0.146 | [0.104, 0.188] |  | 0 |
| post_cred | egger | 2.921 | [0.338, 5.504] | 0.027 |  |
| post_cred | pet | 0.063 | [-0.033, 0.158] | 0.198 |  |
| post_cred | peese | 0.107 | [0.052, 0.163] | 0.000 |  |
| post_cred | trimfill | 0.133 | [0.080, 0.187] |  | 2 |
| persistence_all | egger | 2.334 | [-3.912, 8.579] | 0.464 |  |
| persistence_all | pet | 0.025 | [-0.144, 0.195] | 0.768 |  |
| persistence_all | peese | 0.088 | [-0.014, 0.189] | 0.092 |  |
| persistence_all | trimfill | 0.012 | [-0.100, 0.125] |  | 10 |
| persistence_cred | egger | -0.680 | [-6.199, 4.839] | 0.809 |  |
| persistence_cred | pet | 0.145 | [-0.029, 0.318] | 0.102 |  |
| persistence_cred | peese | 0.155 | [0.048, 0.261] | 0.004 |  |
| persistence_cred | trimfill | 0.185 | [0.083, 0.288] |  | 0 |
| did_all | egger | 0.690 | [-1.348, 2.728] | 0.507 |  |
| did_all | pet | 0.031 | [-0.084, 0.146] | 0.600 |  |
| did_all | peese | 0.064 | [-0.007, 0.136] | 0.077 |  |
| did_all | trimfill | 0.070 | [-0.006, 0.146] |  | 3 |
| did_cred | egger | 0.565 | [-1.299, 2.429] | 0.552 |  |
| did_cred | pet | 0.027 | [-0.095, 0.148] | 0.665 |  |
| did_cred | peese | 0.055 | [-0.021, 0.132] | 0.156 |  |
| did_cred | trimfill | 0.069 | [-0.013, 0.150] |  | 2 |

**Small-study caveat (SDT).** Discrimination is variance-dependent by construction
(it subtracts two condition means), so funnel asymmetry / Egger intercepts are
expected to be partly mechanical; PET-PEESE and trim-and-fill are reported as
sensitivity checks, not as clean tests of publication bias.

### Sensitivity and omitted methods

* **Cluster-robust SE (study clusters)** is reported in `Suite_SDT_Results`
  (`method = cluster_robust`) alongside the two-level estimate. It is wider because
  contrasts within a study share a sample; for `post_all` the cluster-robust CI
  includes 0 while the two-level CI does not, so the study-level evidence is weaker
  than the nominal contrast-level precision suggests.
* **Leave-one-study-out** is in `Suite_SDT_LOO`; under exclusions ON no omitted
  study's LOO CI excluded the full-sample estimate for any spec (no single
  influential study), consistent with the wide between-study heterogeneity.
* **Pre-post r**: the SDT DiD uses each study's actual within-person correlation,
  recorded per contrast (`r_used`; medians in the table above). The r = 0.30 / 0.70
  sensitivity is not applicable to this layer (it is a meta-layer device for studies
  without raw data).
* **p-curve / p-uniform** (optional in the spec) is skipped: the discrimination index
  is a variance-dependent composite and only a subset of contrasts has a meaningful
  p-value; it is not reported as a bias test here.
* **Immediate post vs follow-up**: the three questions are separate and are never
  pooled. `post_*` uses the immediate posttest (follow-ups excluded); `persistence_*`
  uses follow-up only; `did_*` needs `pre` and `post`. Pretest rows are used only as
  the DiD baseline and are never outcomes.

**Moderator.** `data_available` vs `paper_only` is NOT estimated in the SDT layer:
every SDT contrast necessarily comes from a study with usable participant data, so
the subgroup contrast is degenerate here. By the 2026-09-17 decision the moderator
belongs to the reported-effects / paper layer only.

### Fallback notes (credibility -> sharing_intention)

- Appel et al. (2025) / Study2 / post_cred: sharing_intention fallback (no credibility DV)
- Appel et al. (2025) / Study3 / post_cred: sharing_intention fallback (no credibility DV)
- Appel et al. (2025) / main / post_cred: sharing_intention fallback (no credibility DV)
- Basol et al. (2021) / study2 / post_cred: sharing_intention fallback (no credibility DV)
- Basol et al. (2021) / study2 / persistence_cred: sharing_intention fallback (no credibility DV)
- Basol et al. (2021) / study2 / did_cred: sharing_intention fallback (no credibility DV)
- Biddlestone et al. (2025 a) / study1 / post_cred: sharing_intention fallback (no credibility DV)
- Biddlestone et al. (2025 a) / study2 / post_cred: sharing_intention fallback (no credibility DV)
- Capewell et al. (2024) / study2 / post_cred: sharing_intention fallback (no credibility DV)
- Capewell et al. (2024) / study2 / persistence_cred: sharing_intention fallback (no credibility DV)
- Capraro & Celadin (2023) / Experiment1 / post_cred: sharing_intention fallback (no credibility DV)
- Capraro & Celadin (2023) / Experiment2 / post_cred: sharing_intention fallback (no credibility DV)
- Capraro & Celadin (2023) / Experiment3 / post_cred: sharing_intention fallback (no credibility DV)
- Capraro & Celadin (2023) / Experiment4 / post_cred: sharing_intention fallback (no credibility DV)
- Fazio (2020) / main / post_cred: sharing_intention fallback (no credibility DV)
- Fendt & Müller (2026) / main / post_cred: sharing_intention fallback (no credibility DV)
- Fendt & Müller (2026) / main / did_cred: sharing_intention fallback (no credibility DV)
- Fujimoto et al. (2026) / main / post_cred: sharing_intention fallback (no credibility DV)
- Globig et al. (2023) / main / post_cred: sharing_intention fallback (no credibility DV)
- Gollwitzer et al. (2026) / main / post_cred: sharing_intention fallback (no credibility DV)
- Gollwitzer et al. (2026) / main / did_cred: sharing_intention fallback (no credibility DV)
- Hirshleifer et al. (2026) / main / post_cred: sharing_intention fallback (no credibility DV)
- Howe et al. (2024) / main / post_cred: sharing_intention fallback (no credibility DV)
- Lin et al. (2022) / main / post_cred: sharing_intention fallback (no credibility DV)
- Marie et al. (2023) / Exp10 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 11 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 12 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 13 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 14 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 15 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 16 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 17 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 18 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 19 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 20 / post_cred: sharing_intention fallback (no credibility DV)
- Martel & Rand (2024) / 21 / post_cred: sharing_intention fallback (no credibility DV)
- McPhedran et al. (2023) / main / post_cred: sharing_intention fallback (no credibility DV)
- Offer-Westort et al. (2024) / 2 / post_cred: sharing_intention fallback (no credibility DV)
- Offer-Westort et al. (2024) / 2 / did_cred: sharing_intention fallback (no credibility DV)
- Pennycook et al. (2020 a) / 2 / post_cred: sharing_intention fallback (no credibility DV)
- Pennycook et al. (2020) / main / post_cred: sharing_intention fallback (no credibility DV)
- Pennycook et al. (2021) / Study3 / post_cred: sharing_intention fallback (no credibility DV)
- Pennycook et al. (2021) / Study4 / post_cred: sharing_intention fallback (no credibility DV)
- Pennycook et al. (2021) / Study5 / post_cred: sharing_intention fallback (no credibility DV)
- Pillai & Fazio (2023) / main / post_cred: sharing_intention fallback (no credibility DV)
- Rentschler & Samad (2025) / main / post_cred: sharing_intention fallback (no credibility DV)
- Roozenbeek et al. (2021) / Stage2 / post_cred: sharing_intention fallback (no credibility DV)

Total fallback contrasts: 47 (recorded per contrast in `temp/sdt_specs.csv` via `fallback = sharing_intention`).

### Outputs

* `temp/sdt_specs.csv` — contrast-level table in the shared `suite_common`
  vocabulary (`layer`, `effect`/`var`, `on`/`off`) plus the audit columns
  (`d_ig`, `d_cg`, `sd_pool`, `r_used`, `fallback`).
* `temp/sdt_specs_multiverse.csv` — the same rows in the native SDT vocabulary.
* `reanalysis.xlsx` — sheets `Suite_SDT_Contrasts`, `Suite_SDT_Results`,
  `Suite_SDT_PubBias`, `Suite_SDT_LOO` (existing sheets untouched).
* `figures/forest_sdt_*`, `funnel_sdt_*`, `loo_sdt_*`, `petpeese_sdt_*`,
  `excl_onoff_*`, `forest_sdt_specs`, `domain_forest_sdt` (PNG 300 dpi + PDF).
* `temp/sdt_skips.csv` — studies/artifacts not analysable and why.

<!-- SDT-SUITE:END -->
