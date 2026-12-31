# AGENTS.md — Misinformation-intervention meta-analysis

Workspace root: the project folder that holds this file (the checkout of this repository, with the research data beside it)

## What this project is
A meta-analysis and re-analysis of experiments that test **misinformation interventions**
(inoculation, sourcing / lateral reading, media-literacy tips, fact-checking, debunking,
accuracy prompts, friction, social norms, source-credibility labels, warning labels, community
correction, platform exposure reduction, open-mindedness). Papers are screened, coded to a
schema, their public datasets are acquired, harmonized, reproduced, and pooled.

## Folder contract (root)
```
Datasets/<Study Key>/     derivation sources + codebooks + `harmonizer.py` + products
                          (`<Key> - prepared*.csv`, `<Key> - harmonized*.csv`,
                          `<Key> - variables.csv`, `- dv_direction.csv`, `- exclusions.csv`,
                          `- conditions.csv`, `- variable_assignments.csv` (coder assignments),
                          `- repro_results.csv` + `- repro_facts.json` (durable reproduction
                          facts, see D10)); data no derivation step reads is archived
                          (see "Datasets hygiene" below)
Papers/<Study Key>.pdf    the included paper
Text/<Study Key>.txt      extracted text of that paper
Supplements/              supplementary material, one canonical home per study:
                          `<Key> Supplement N.pdf|docx|html|...` (never inside `Datasets/`)
Reproduction/<Study Key>.md   reproduction report (exclusions, discrepancies, results)
Extraction/<Study Key>.json   schema-v3 coding of the paper (one object per experiment)
Extraction/<Study Key>.md     coding decisions / notes
Project/                  the project's own manifest (which scheme it uses):
                          project.json
Scripts/coding_web/Schemes/   the SCHEMES, next to the CodingStudio app itself:
                          Schemes/<id>/{manifest.json, scheme.json,
                          criteria.json, bundles/, history/}
                          (the app carries its vocabulary; a project carries
                          the data)
Scripts/                  essential Python used by the campaign
Scripts/analysis/         the analysis pipeline (metaanalysis.py, reanalysis.py, state.py,
                          run_harmonizers.py, run_reproducers.py)
run_analysis.py           one entry point that runs the analysis pipeline (see below)
master_dataset.xlsx       the master screening dataset (abstract + full-text verdicts) -
                          DERIVED since 2026-11-24: built by `Scripts/compile_master.py`
                          from Project/master_base.xlsx + Screening/<Tag>.json +
                          Fulltext/<Tag>.json; never edit it by hand
Fulltext/<Tag>.json       per-coder full-text decisions (owned by the tag)
Project/master_base.xlsx  the workbook with decision columns blanked (keeps the
                          curated Effective_Verdict stage); hidden while blinded
Project/master_records.csv.gz  decision-free record list (an, title, abstract,
                          authors, year, doi, source); screening falls back to it
Results/                  EVERY analysis product (metaanalysis.xlsx, reanalysis.xlsx,
                          reanalysis_all.csv, state.json, harmonization_mapping.xlsx,
                          reproduction_summary.xlsx, combined_harmonized.csv.gz,
                          Analysis_Suite_Results.xlsx, analysis_suite.xlsx, figures/, ...)
                          plus the audit/validation products: analysis_log.jsonl,
                          acquisition_log.jsonl, acquisition_attempts.csv,
                          reproduction_report_audit.csv, master_reproduction_sheet.xlsx,
                          extraction_validation.csv, extraction_needs_coding.csv,
                          extraction_autofix_log.csv, sanity_report.xlsx, text_quality.csv,
                          harmonizer_audit.csv, polarity_audit.csv, audit_summary_*.md,
                          MANUAL_DECISIONS_NEEDED.md, IMPLEMENTATION_STATUS.md,
                          harmonization_coverage.csv, harmonization_coverage_summary.csv,
                          assignment_audit.csv, variable_assignment_log.jsonl,
                          repro_dossier/ (per-study JSON + results CSV), repro_dossier_index.csv,
                          repro_dossier_validation.csv, repro_logs/, extraction_source_location_*.csv,
                          PLAN_*.md, INTERFACES_*.md, TRACK_*_CHANGES.md
temp/                     ALL temporary/intermediate files go here (never the root)
archive/                  everything not part of the current contract, for review/deletion
```

Nothing is written to the project root except `master_dataset.xlsx`, `MR_Preregistration.*`,
`CodingStudio.exe` / `CodingStudio/` (the built desktop app; onedir by default — keep `_internal/`
beside the exe), `run_analysis.py` and `AGENTS.md`; every analysis product lands in `Results/`.
The one exception is the `Project/` folder, which holds the project's own configuration
(the scheme, the criteria, the manifest) and is meant to be versioned with the code.

## The coding scheme (project = folder, one scheme per project)

A **project** is a folder with the layout above plus a `Project/` folder, which
holds the project's **manifest** — and the manifest *names* the scheme the
project uses.  A second corpus is a second folder that the app can open
(`POST /api/root`, the "project folder" button).

The **schemes live next to the CodingStudio app**, in `<app dir>/Schemes/<id>/`
(the app carries its vocabulary; a project carries the data).  A scheme folder
holds `manifest.json`, `scheme.json`, `criteria.json`, `bundles/` and `history/`.
The scheme is read through `Scripts/project_context.py`, which is the single
place that answers "which project is active?" and "which scheme does it use?" -
the desktop app, the analysis pipeline and the agent tooling all go through it,
so they can never disagree.

* `Scripts/scheme_lib.py` — the scheme library: what a scheme *is* (blocks, fields, roles,
  conditions, kinds, rules), the normaliser, the block derivation, the condition evaluator
  and the scheme validator.
* `Scripts/scheme_legacy.py` — the converter from the legacy misinformation schema (v3.1,
  `Scripts/coding_web/schema.json`) into a scheme.  The conversion is **name-preserving**:
  every field keeps its v3.1 name, so the 792 `Extraction/<Key>.json` and the 3 148
  `Codings/<Key> - <Coder>.json` stay valid.
* `Scripts/project_context.py` — the active project, its scheme, its criteria, and the
  role lookups (`value_by_role`).

The **role** is the load-bearing idea: the pipeline asks "what is the value of the
`eligible_primary` field?" and never asks "what is the value of `eligible_primary`?".
Field names are user data; roles (`scheme_lib.ALL_ROLES`) are the contract.  The legacy
alias table `scheme_lib.LEGACY_ROLE_ALIASES` is one-to-one by construction — the scheme
validator fails the build when a name would claim two roles.

Regenerate the project's scheme from the legacy schema with
`python Scripts/convert_legacy_schema.py` (it refuses to overwrite without `--force`);
`python Scripts/convert_legacy_schema.py --check` proves the conversion is lossless.
`Scripts/validate_scheme.py` is the gate: scheme structure, role integrity, corpus
conformance and the legacy-fallback check.

## Naming convention (canonical)
Every artifact is named by its **study key**: `Surname et al. (Year)` (3+ authors),
`Surname & Surname (Year)` (2), `Surname (Year)` (1); collisions within a year get ` (Year a)`,
` (Year b)`. The same key is used across `Papers/`, `Text/`, `Extraction/`, `Reproduction/`,
`Datasets/`. Fix deviations with `python Scripts/fix_names.py` and audit with
`python Scripts/name_audit.py` (legitimate lowercase particles like `van`/`von`/`de` and
organisational authors are expected non-"canonical" matches).

## Pipeline
1. **Code** each paper into `Extraction/<Key>.json` (+ `.md`) against the `Sandbox` schema v3.0.
   The schema is materialised for the web coder as `Scripts/coding_web/schema.json` (rebuilt with
   `python Scripts/build_coding_schema.py`) and every coding is checked with
   `python Scripts/B_validate.py --dir Extraction`.
   Every coding also sets the common field **`Fulltext_Exclusion_Criterion`**: leave it **empty**
   when the study meets all inclusion criteria, otherwise list the unmet one(s) of the
   eight full-text exclusion criteria (owner decision 2026-11-19): **C1** no
   misinformation intervention, **C2** no control/comparison group (a study that measured the same people
   before and after is **not** C2 but *fully within*, see "Fully-within studies"), **C3** not English,
   **C4** not a primary experimental study (an observational study is C4),
   **irretrievable** no obtainable copy, **no_contrast** no eligible contrast reported,
   **duplicate** non-independent report of an included study, **domain_mismatch**
   outcome/intervention outside misinformation susceptibility.  A study that fails a
   criterion is **still fully coded, harmonized
   and reproduced**; the field only keeps the screening layer / PRISMA flow consistent.
   - **One comparison per intervention arm** (owner decision 2026-12-22, Q-OWN-1222-E1): every
     misinformation-intervention arm against the no-intervention control is its own
     `eligible_primary` 1 row, also when the arms share the control (the three-level model accounts
     for it). Arms that are no misinformation intervention, arm-vs-arm rows and second
     specifications are 0.
   - **Interactions** (Q-OWN-1222-E2): condition × veracity (the effect on discernment) and
     condition × time (the pretest-corrected effect) of ONE intervention arm vs the control may be
     eligible (1 df, signed), unless the same effect is already eligible from other rows. Every
     other interaction is 0.
   - **`Setting`** (Q-OWN-1222-E3): 4 "online panel survey" was merged into 5 "online". The other
     coder routes keep their 4; `scheme_lib.merged_level` reads it as 5 in every comparison.
   - **Intervention-vs-control contrasts — encode in this preference order.** (a) the
     per-condition descriptives `n/M/SD` (preferred, always poolable); (b) the reported
     *pairwise-vs-control* statistic (`t`, or `F` with `df_num == 1`, or `r`, or a reported
     `d`/`g`); (c) **never** a multi-df omnibus `F`/`chi2`/`eta2` (`df_num > 1`) or a
     `contrast_type = 11` (`omnibus_model_term`) term as the `eligible_primary == 1` effect.
     A multi-df omnibus compares more than two cells at once, cannot be signed, and must not be
     converted to a single two-arm `d`. If only an omnibus is reported, **search the same
     paragraph and the referenced table** for pairwise comparisons or per-condition means/SDs
     before falling back; if none exists, set a non-empty `missing_metrics_reason` that names the
     paragraph/table searched. The pipeline guard (`suite_common.meta_effect` /
     `metaanalysis.effect`, predicate `suite_common.is_omnibus_eligible`) refuses such a row, and
     `validate_extraction.py` queues it under `OMNIBUS_ONLY_ELIGIBLE` / `OMNIBUS_AS_ELIGIBLE`.
2. **Acquire** the study data into `Datasets/<Key>/` (raw originals + codebooks + analysis
   scripts). Originals are never overwritten; once the dataset is derived + harmonized, prune it
   to the derivation sources per **Datasets hygiene** below.
3. **Harmonize** — `Datasets/<Key>/harmonizer.py` writes a **WIDE** `<Key> - harmonized.csv`
   (one row per participant/session) plus `<Key> - harmonized_variables.csv`. Rules:
   - uniform DV names `dv_<domain>[_<veracity>][_<time>]`; the sidecar records `veracity`
     (true/false stimuli) and `timepoint` (pre/post/follow-up);
   - uniform covariate names `cov_*`;
   - every numeric variable also gets a `<name>_01` column linearly rescaled to 0–1 within its
     own observed range, so a 1–7 scale cannot dominate a 0–1 scale.
   - author exclusion/attention checks are part of the harmonization: retain them as `flag_*`
     columns (verbatim, **no** `_01` twin) and write `<Key> - exclusions.csv`
     (`flag, keep, applies_to, reason`) stating which DVs each check gates (`*` = all,
     `dv_*_source_*` globs, or `domain:<dv_domain>`); no exclusions ⇒ header-only file.
   - every DV is oriented so **higher = more desirable** (more discernment, more credibility for
     true news, less misinformation sharing, more analytic processing): record its orientation in
     the sidecar as `dv_polarity` (`higher_is_better` / `higher_is_worse`); `reanalysis.py`
     (`Scripts/analysis/`) reverse-codes the `higher_is_worse` DVs (value → 1 − value) before pooling.
4. **Merge stays WIDE** — study data is never melted for the merge. The full union (~19k column
   names × 2.26M rows) is *not* materialised; `reanalysis_all.csv` is a catalogue of the wide
   datasets. A single **combined wide table** is also written with only the columns present in
   **≥ 3 studies** (`combined_harmonized.csv.gz` + `combined_harmonized_variables.csv`, built by
   `Scripts/combine_harmonized.py`, run automatically by `reanalysis.py`; ids + `dv_*`/`cov_*`
   raw and `_01` + `flag_*`), carrying a `study_key` column that names the source dataset.
   The gzip CSV is readable by base R (`read.csv("combined_harmonized.csv.gz")`); a parquet
   twin is available with `--parquet` for `arrow::read_parquet()`.
5. **SDT re-analysis** — only `reanalysis.py` melts the `dv_*_01` columns, **without covariates**,
   reverse-codes `dv_polarity = higher_is_worse` DVs (so positive = better), applies every study's
   `<Key> - exclusions.csv` rules (per-DV row filters on the `flag_*` columns), splits participants
   by the harmonized arm column (`condition`, falling back to `condition_raw`) into the
   intervention arm and the no-misinformation-intervention control arm (roles from the study's
   `<Key> - conditions.csv` when present, else the flagged heuristic in
   `Scripts/suite_common.classify_condition`), and pools the **intervention-vs-control effect on
   discrimination** into `reanalysis.xlsx` (multilevel model, with DL and RVE beside it).
   **The mean difference leads** (owner decision Q-OWN-1222-I1, 2026-12-22): per participant
   `diff = true + false − 1` (belief in true minus belief in false items, 0–1 scale). The headline
   `d` / `vi` is Hedges' g of `diff` between the arms (`stat_core.sdt_arm_contrast`), the unit of
   the meta-analysis layer. **Additional measures** of the same cells: the plain difference on the
   0–1 scale (`md_raw`, sheet `MetaResults_raw01`), d′ = z(HR) − z(FAR) (`dprime`,
   `MetaResults_dprime`) and the response bias c (`criterion_score`, `MetaResults_c`). d′ and c
   share ONE correction for rates of 0 and 1 (`stat_core.sdt_items`): n is the optional sidecar
   column `n_items` (items averaged into a DV column), summed over the participant's columns.
   Without it n is the number of columns, but at least 10 (`SDT_DEFAULT_ITEMS`). Without
   participants, true and false values are two independent samples (variances add up). The DiD is
   `g_post − g_pre` with summed variances. The arm-pooled **level** (mean `diff`, 0–1 scale, d′ in
   its own column) is the auxiliary `Discrimination_level` sheet. Cells without a control arm, and
   cells with an arm without spread (SD 0, no g), leave every pool and are counted in `RunAudit`.
   The metric codes `d_sdt` / `d_sdt_did` in the spec tables keep their names but hold g.
6. **Meta-analysis** — `metaanalysis.py` flattens `Extraction/*.json`, derives one effect per
   contrast, and runs a random-effects model on `eligible_primary == 1` contrasts, overall and
   per DV domain.  **One route order** for the workbook and the suite (`stat_core.meta_effect`):
   coded standardised effect (`yi`/`vi`, `g`, `d`, `fisher_z`), then arm descriptives, then `t`,
   `r`.  A raw coefficient (`beta_val`) is never an effect; `F` is not converted by the pipeline.
   Arm sizes are the row's own; an `n_total` is halved only when it can belong to the two compared
   arms (`stat_core.split_arm_size`), with equal arms it is `N / n_arms`, otherwise the row is
   refused.  **Change effects are on the raw-score scale**: a value coded
   `effect_standardiser = change_score` or `model_residual` is put on the pretest SD
   (`stat_core.raw_scale_conversion`): from the arms' pretest SDs with the change SD of the cells,
   else the coded mean change, else the posttest SDs and r; only without a pretest SD are equal pre
   and post SDs assumed.  The r is the row's `prepost_r`, else `contract.DEFAULT_PREPOST_R` (.6),
   which is also the r of the derived differences in differences; r = .3 / .7 are the
   sensitivity values.  The log (`standardiser_converted`) names the basis of each row.  **Confidence and
   metacognition** are the domain `confidence` or `outcome_scope = transfer`, never a word in
   the DV name.  **One cell feeds a question once**: the study's own row for a question wins over a
   row borrowed from the other kind (`suite_common.borrowed_duplicates`): the posttest row in the posttest pool, the
   change row in the DiD pool (owner decision Q-OWN-1222-D1; pairs coded under different names:
   `study_exclusions.SAME_OUTCOME_ROWS`).  Every eligible row
   that is not pooled is logged with its reason (`rows_refused`).
   **Three separate questions are reported, never pooled together:** (1) immediate posttest
   (effectiveness), (2) follow-up only (persistence), (3) pretest-corrected DiD (pre→post). A row
   coded `posttest_type` 2 (delayed) belongs to (2) even when its timepoint says "post" (owner
   decision 2026-12-08); for `posttest_type` 3 (both) the timepoint text decides. Never
   pool follow-up with the immediate posttest and never treat a pretest/baseline row as an outcome.
   **One routing rule** (`analysis_multiverse_meta.timing`, also used by the workbook): the coded
   timepoints and `posttest_type` decide; the comparison label is read only when both timepoints
   are empty and no `posttest_type` is coded, and then only for the word "follow-up" - a word like
   "pretest" or "baseline" in a label never routes a row.
   **The veracity family rule** (`suite_common.build_primary_composite`, owner decision
   2026-12-09).  ONE coded question per outcome row, `veracity_basis`: **combined** (true and
   false items together: a discernment difference, d' / AUC, an overall accuracy over both
   veracities), **true_only** / **false_only** (one veracity) or **not_veracity** (a scale, an
   attitude, a behaviour).  The computation (SDT, proportion, count, change score ...) stays in
   `score_types`; the tokens `separate_*`, `discernment_difference` and `composite` are no longer
   offered in the form (stored values stay readable, `legacy_options`).  The family is
   `veracity_basis` when it is set - combined = **difference** family, true_only / false_only =
   **component**, not_veracity = `other` - and otherwise today's `score_types` reading
   (`contract.dv_family`), so no estimate moves until rows get the field (the correction lane
   fills it; `Scripts/propose_veracity_basis.py` only PROPOSES values to a CSV, nothing writes a
   coding).  The primary question is the combined index (built from a true/false component pair
   of one comparison, otherwise the directly reported index); the secondary question is the
   components - a combined index is never pooled together with its own components.
   **One-sided stand-ins**: when a comparison (same D9/D9b keys) has components of ONE veracity
   only - no combined index and no true/false pair - those components stand in for the primary
   question and carry `one_sided = True` (spec table, pooled table, log rule `one_sided_stand_in`).
   A stand-in is never pooled with a combined index or a pair of the same comparison, and a third
   set beside a pair stays secondary.  The sensitivity analysis without stand-ins is the
   `one_sided_sensitivity` sheet (suite workbook), `pb_one_sided_sensitivity.csv` and the APA table
   "Sensitivity to One-Sided Stand-Ins" (`AM.one_sided_sensitivity_results`).  Code a total row
   (combined) when the paper reports one, and set parts of it to `eligible_primary` 0 (P-double).
   **Only the first measurement after the intervention is immediate** (owner, 2026-12-09): of
   several immediate rows of one comparison and outcome (intervention, outcome, both arms,
   contrast type, second timepoint) the one with the shortest coded `delay_weeks` is immediate,
   every row with a longer coded delay is follow-up (`AM.later_immediate_rows`, logged as
   `second_immediate_routed_to_followup`).  Rows without a coded delay are never moved; the rule
   check `second_immediate` lists what the fields cannot settle.
   **Totals and their parts** (owner decision 2026-12-09, policy P-double "keep the total, drop
   the parts" with a switch, because either reading can be the better one for a question).  A
   row that is an item, a subscale, a subgroup, a second scoring or a model variant of a total
   says `aggregate_role = part` and names the total's `dv_name` in `part_of` (a group id works
   too: the total then says `aggregate_role = total` and carries the id in its own `part_of`);
   BOTH stay `eligible_primary = 1` - a part is never set to 0 for being a part.  Default
   ("prefer total"): every part is left out of the pools, which equals the approved P-double
   result.  `PREFER_PARTS=1` / `--prefer-parts` / Analysis > More > "Pool parts instead of
   totals": the parts are pooled and the totals they name are left out; a total and its part are
   never pooled together (`contract.aggregate_rows`, `Scripts/validate_aggregates.py`, gate
   `aggregates`).  A part whose total cannot be found (`part_of` empty or wrong) drops no total.
   The parts of one sample are the same people, so they enter the dependence-aware models
   (3-level, RVE; the experiment is the cluster); the DerSimonian-Laird line treats them as
   independent, so read the multilevel or RVE line for a "prefer parts" result.  A result that is
   part of NOTHING (a counterfactual policy, an alternative definition, another sample) is not a
   part: it is a judgement (eligible 0 / another comparison), never `aggregate_role`.
   **Randomisation** (owner decision 2026-12-09: non-randomised designs are KEPT).  The
   record-level field `randomisation` (design group, after `within_between`; role
   `randomisation`) says how participants were assigned: `individual` | `cluster` |
   `quasi_experimental` | `self_selected` | `not_reported`; empty = not coded.  No older field
   carries it (`within_between` is about exposure to the conditions, `Assignment_Level` belongs
   to the platform-exposure module), and a value is never filled in by a script:
   `Scripts/propose_randomisation.py` only WRITES A CSV of suggestions (`Results/
   randomisation_proposal.csv`: the module field, the paper text, the record's description,
   with the evidence sentence) for the correction lane.  Every pool keeps every design - the
   default pools do not move.  It is a moderator (Analysis tab: featured moderator
   "Randomisation"; the tab takes the first value of a multi-experiment study, the suite uses the
   experiment's own value per row; suite `Moderator` table: the pool per level and the
   meta-regression of non-randomised minus randomised) and the basis of a sensitivity analysis
   "without non-randomised designs" (`quasi_experimental` + `self_selected` left out;
   `individual`, `cluster`, `not_reported` and not coded stay) for every spec, i.e. all three
   questions: `AM.non_randomised_sensitivity_results`, workbook sheet
   `non_randomised_sensitivity`, `pb_non_randomised_sensitivity.csv`, the APA table "Sensitivity
   to Non-Randomised Designs" and the APA descriptive "Assignment of Participants", like the
   one-sided stand-in sensitivity.  A "general accurate information" arm against a control is
   eligible when it targets judging the credibility of information like the classic
   interventions (owner ruling); no pipeline rule keys on the arm's wording, so such a row is
   pooled like any other (test `test_a_general_accurate_information_row_is_pooled_like_any_other`).
   **Quality concern and report families** (owner decisions 2026-12-10, Q-H2 / Q-A5).  The
   record-level free-text field `quality_concern` (design group, after `randomisation`; role
   `quality_concern`) marks a study whose data or reporting raise a doubt the coding cannot
   express (an expression of concern, inconsistent printed statistics): the coding stays as it
   is, every pool keeps the study, any non-empty text is a concern, a script never fills it (the
   lane proposes it as a record-level `owner` change).  The sensitivity analysis "without studies
   with a quality concern" (`AM.quality_sensitivity_results`, sheet `quality_sensitivity`,
   `pb_quality_sensitivity.csv`, APA table) covers every spec.  Reports of ONE trial are listed in
   `study_exclusions.SENSITIVITY_FAMILIES` (`{family name: (study keys)}`; today the Apuke family:
   Apuke & Gever 2023, Apuke 2023 / 2023 a / 2023 b, Zhao 2025): the primary pools keep one
   report of it (the others are on the exclusion lists), `AM.family_sensitivity_results` leaves
   the WHOLE family out (sheet `family_sensitivity`, `pb_family_sensitivity.csv`, one APA table
   per family).  All the "without ..." sensitivities (stand-ins, non-randomised designs, quality,
   families) are built by ONE function, `AM.leave_out_sensitivity_results`.  Confirmed duplicates
   of 2026-12-10: Basol (2022) Exp1 (= Basol et al. 2020) and Orosz et al. (2024 a) Exp2 (= Orosz
   et al. 2023) in `CONFIRMED_DUPLICATE_TRIALS` (decision D-2026-12-10).
   **Research paradigm** (owner decision 2026-12-10, "mark the family (moderator)").  The
   record-level field `paradigm` (Stimuli group, after `Stimuli_Topic`; role `paradigm`):
   `news_misinformation` | `eyewitness_misinformation` | `health_misinformation` | `other`; empty =
   not coded and its OWN level (never read as news).  No older field says it (`Stimuli_Topic` /
   `Intervention_Topic` are free text, `Assessment_Paradigm` is how learning is assessed and lives in
   three intervention modules).  Only the owner's decisions fill it (the lane proposes it as a
   record-level `owner` change; the 7 eyewitness studies are `eyewitness_misinformation`).  Every pool
   keeps every paradigm; it is a featured moderator of the Analysis tab, an APA descriptive and
   a suite `Moderator` table (the pool per level, "(not coded)" included, and the difference of
   every other coded level from `news_misinformation`, else the most frequent one).
   **A composite may only join the components of ONE intervention and of ONE arm
   pair** (decisions D9/D9b, 2026-10-22).  The intervention id, the arm pair
   (`group1_label` + `group2_label`) and `timepoint_1` are part of the builder's
   grouping keys, so a record with several interventions or several arm pairs
   cannot pair the "true" row of one contrast with the "false" row of another.
   The full `comparison` label is **not** a contrast key - it usually also names
   the measured item, so grouping by it would forbid the pairs the composite
   exists to build.  The builder counts every such mistake in `Family_Stats`
   (`derived_pairs_cross_intervention`) and logs it in
   `Scripts/NONREDUNDANCY_SUPPRESSED.csv` under the rule `cross_intervention_pair`;
   the counter must stay **0**.  Both callers (`metaanalysis.py` and
   `analysis_multiverse_meta.py`) must use the same grouping, or the parity gate
   reports a workbook DIVERGENCE.
   **Bayesian model** (owner decision 2026-12-19): `stat_core.bayes_three_level` /
   `bayes_three_level_meta` - the same dependence structure as the REML headline (contrasts in
   experiments in studies; `cluster` and `study` exactly as `three_level_re` takes them, i.e.
   `cluster_id` and `study_key`, experiments keyed by (study, cluster)).  `mu` (or every
   coefficient) ~ N(0, mu_sd^2) is integrated out analytically; the three SDs (study, experiment,
   contrast) get the chosen half-normal / half-Cauchy prior each and are integrated on a
   deterministic tensor grid (coarse zoom rounds onto the posterior, then 21 points per SD with
   trapezoid weights; the nested Sherman-Morrison closed forms make a grid point O(k)).  A level
   the data cannot separate is left out like in `three_level_re` (its SD is `None`).  `tau` is the
   posterior mean of the TOTAL SD; `bf10` is Savage-Dickey on the mean, `bf01_tau0` is "all SDs 0",
   `bf01_study` / `bf01_experiment` / `bf01_contrast` one level at a time.  The HEADLINE heterogeneity Bayes factor is
   `bf01_study` (between-study; owner decision 2026-12-20) in the Analysis tab, the APA text and
   `pb_bayes_pooled.csv`; `bf01_tau0` and the other levels are secondary detail.
   **Frequentist moderator models** (owner decision 2026-12-20) are three-level too:
   `stat_core.three_level_meta_reg` (REML, = `metafor::rma.mv(yi, vi, mods = X, random = ~ 1 |
   study/cluster/effect)`, the `three_level_re` structure; model-based SEs, z tests, Q_M), used by
   `/api/analysis/moderate`, the APA moderator tables and every suite "Difference
   (meta-regression)" row (`pb_moderator.csv`, `AM.moderator_contrast`); with an intercept only it
   is `three_level_re` (tested to 1e-6, `Scripts/tests/test_three_level_meta_reg.py`).  Every Bayesian number of
   the Analysis tab (pooled card, domain / age / intervention groups, forests, moderator models,
   PET / Egger, APA text, `pb_bayes_pooled.csv`) comes from it; the single-level `bayes_pool` is only
   the labelled `single_level` line of the prior-sensitivity panel.
7. **State** — `Scripts/analysis/state.py` writes `Results/state.json` (abstract/full-text
   exclusions by reason, full texts acquired/coded, datasets reproduced/harmonized, missing datasets).
8. **Audit & gates** — `run_analysis.py` also wires `persist` (`Scripts/persist_repro_artifacts.py`),
   `dossier` (`Scripts/build_repro_dossier.py` -> `Results/repro_dossier/`), `coverage`
   (`Scripts/harmonization_coverage.py` -> `Results/harmonization_coverage.csv`), a report-only
   `audit` step (harmonizer/polarity/assignment/dossier/report/sanity/extraction validators; a
   non-zero exit is a WARNING) and a hard `gate` step (`validate_polarity`, `validate_fully_within`,
   `B_validate --dir Extraction`, `parity_check`).  `python run_analysis.py --validate` runs the core
   pipeline plus both; `Scripts/parity_check.py` is the single-source-of-truth acceptance test (the
   app, `publication_bias` and the canonical workbooks must agree to 1e-9).
   **The gates compare two builds of the corpus, so they must run on a frozen corpus.**
   `validate_fully_within` builds the meta-analysis twice (switch off / switch on) and
   `parity_check` compares the workbook against a product written minutes earlier.  While a
   master agent is still editing `Extraction/`, the two sides read different corpora and the
   gate reports a difference that is not a defect.  Run the gates after the master pass has
   drained; a gate failure while the agents are running is not evidence of a defect.
9. **Harmonizer assignments** — coders label missing variables in
   `Datasets/<Key>/<Key> - variable_assignments.csv` (drafts in `Codings/`), applied by the runners'
   post-hook via `Scripts/variable_assignments.py`; `Scripts/audit_assignments.py` checks parity.
   Coverage gaps are listed by `Scripts/harmonization_coverage.py` (**ten** essential slots;
   the S10 covariates slot was retired 2026-11-19, owner decision — the `Covariates` coding
   field was coded in 0 of 1,272 records, so the slot was a permanent gap; existing `cov_*`
   columns keep flowing through the harmonization layer untouched).

## Conventions
- **Temporary files**: every script MUST write intermediates to `temp/` (root-level), never the
  project root or a study folder; every analysis product goes to `Results/`. The analysis scripts
  set `tempfile.tempdir` to `temp/`; per-study `harmonizer.py` does the same (`<root>/temp`).
  **Never read or write under `Sandbox/`** — that tree is curated by a different session. Namespace
  your own intermediates as `temp/<owner>/` (a unique owner name, never a generic filename such as
  `temp/validate_extraction.py`); per-study writes go only to the real `Extraction/<Key>.{json,md}`
  (archive the original first).
  `__pycache__` is regenerated by Python and can be redirected with
  `PYTHONPYCACHEPREFIX=<root>/temp/pycache`.
- **Never overwrite** non-empty harmonized files, papers or extractions, and never delete another
  process's files — move unwanted items to `archive/` (recoverable). Archived **source** data must
  be restored before a dataset can be re-derived; see "Datasets hygiene".
- **No invented numbers** in coding: every effect is sourced, else a non-empty
  `missing_metrics_reason`. DVs carry `contrast_type` and `eligible_primary` (1 = intervention vs
  a no-misinformation-intervention control).
- **pandas ≥ 3**: `to_excel` must use the `sheet_name=` keyword (positional args changed).

## Space Bunny (SB) reliability route

A second, independent coding route produced by `opencode-go/space-bunny-free`, run in parallel for
reliability/IRR.  It is purely **additive** — every SB artefact carries a ` - SB` suffix and no
canonical artefact is ever overwritten:

| layer | SB artefact |
|---|---|
| coding | `Codings/<Key> - SB.json` (+ `.md`) — the coder slot, so the app/IRR reads SB as a new coder |
| harmonizer + products | `Datasets/<Key>/harmonizer - SB.py` → `<Key> - harmonized - SB.csv` (+ `- harmonized_variables - SB.csv`, `- exclusions - SB.csv`, `- conditions - SB.csv`) |
| reproducer | `<Key> - reproduction - SB.py` + `Reproduction/<Key> - SB.md` |

Conventions in `Scripts/SB_ROUTE.md`; coding rules in `Scripts/SB_CODING_INSTRUCTIONS.md`.
Queue/dispatch: `python Scripts/sb_route.py --status|--next N|--prompt "<Key>"|--mark "<Key>" --status running|done|failed`
(state in `temp/sb/state.json`; the scheduled task *SB pool refill* tops the pool back up to 24).
Merge/agreement: `python Scripts/sb_merge.py` → `Results/sb_coding_agreement.csv`,
`Results/sb_harmonization_agreement.csv`, `Results/sb_route_summary.json`.  The survey/analysis
scripts ignore ` - SB` artefacts (`state.py`, `parse_reproduction_reports.py`,
`build_repro_dossier.py`).

## MM (MiniMax) coding route

A third, independent coding route produced by `opencode/minimax-m3.1-flash-free#max` (max
thinking), used for the same reliability/IRR purpose as SB.  Like SB it is purely **additive** —
every MM artefact carries a ` - MM` suffix and no canonical artefact is ever overwritten:

| layer | MM artefact |
|---|---|
| coding | `Codings/<Key> - MM.json` (+ `.md`) — the coder slot, so the app/IRR reads MM as a new coder |

Coding rules in `Scripts/MM_CODING_INSTRUCTIONS.md`.  Every DV carries
`source_span`/`source_quote`/`source_location` and every non-empty record field carries a
`source_spans` entry; both are checked by `Scripts/B_validate.py` and
`Scripts/mark_source.py --verify --fields`.
Queue/dispatch: `python Scripts/mm_route.py --status|--next N|--prompt "<Key>"|--mark "<Key>" --status done|failed|--live|--unlive`
(state in `temp/mm_route/state.json`, mirrored to `temp/mm_route_state_mirror.json`).
Wave audit: `python Scripts/mm_verify_all.py` → `Results/mm_coding_audit.csv`.
Merge/agreement: `python Scripts/mm_merge.py` → `Results/mm_coding_agreement.csv`,
`Results/mm_route_summary.json`.  The survey/analysis scripts ignore ` - MM` artefacts.

**The route is finished** — 792/792 keys coded, 0 queued, 0 failed, 0 blocked; the last wave
audit found 21 622 DV rows, 61 798 record fields, 0 mark problems, 0 failing files, 0
`Study_ID` collisions, 0 invalid exclusion values.  The two scheduled pool-refill tasks are
**stopped**: "Retrieval pool refill" is disabled, and "MM pool refill" is parked on a one-shot
date (2035-01-01) because the OpenChamber scheduler drops the `disabled` boolean before it
reaches the tool (`schedule.toggle` rejects it with *"disabled must be a boolean"* for both
`true` and `false`, while `name`, `prompt` and `cron` update fine).  **To re-arm the MM pool**
after new papers are screened into `Extraction/`: set that task's schedule back to a cron
(`*/25 * * * *`) and run `python Scripts/mm_route.py --housekeeping` then `--next 20`.

Two invariants the MM route must hold, both checked by `mm_verify_all.py`:
* no `Study_ID` is shared by two study keys (`Study_ID` is the IRR join key) — fix a collision
  with `python Scripts/mm_align_study_ids.py --apply`;
* `Fulltext_Exclusion_Criterion` carries only the eight criteria (`C1`-`C4`, `irretrievable`, `no_contrast`, `duplicate`, `domain_mismatch`) or nothing.

**Coder-agent rules that matter.**  An agent may delete **only** its own scratch folder
`temp/mm/<Key>/`; the router's state lives in `temp/mm_route/` and must survive.  A coding
agent must not read `Extraction/<Key>.*` or any other `Codings/<Key> - *.json` (another coder's
answers) and must not grep across `Extraction/` or `Codings/`.

## Inbox lane (new full texts -> a reconciled canonical coding)

New PDFs dropped into `Papers/inbox/` are taken through intake (identified by content, DOI via OpenAlex;
matched to their screening record(s); a duplicate of a coded study is flagged and stopped; a collision-safe
study key; `Papers/<Key>.pdf` + `Text/<Key>.txt`), a canonical extraction by one DeepSeek agent
(`Extraction/<Key>.json+.md`, the primary dataset into `Datasets/<Key>/` with `SOURCE.md`, supplements into
`Supplements/`), and - unless the canonical coding full-text-excludes the paper - three blind coder routes
(DS `commandcode/deepseek/deepseek-v4.1-flash`, MM and SB `opencode-go/minimax-m3.1-flash`) and a reconciliation (rule
majorities by script, paper-class items by a Sonnet master agent that may not touch the protected fields
of "Coder disagreements").  `python Scripts/inbox_route.py --intake | --status | --next-stage N
[--with-prompt] | --prompt <Key> <stage> | --check <Key> <stage> | --mark <Key> <stage> done|failed|todo |
--c3-list`; state in `temp/inbox_route/` (+ mirror).  The script never spawns an agent; the parent session
dispatches the jobs it hands out (one job per key at a time).  A `harmonize` stage (DeepSeek, only when
`Datasets/<Key>/` holds acquired raw data, else `skipped`) harmonizes and reproduces the dataset independently of
reconcile; its check re-runs the harmonizer and the audits on a temp mini project; `--harmonize-review-list`
feeds the single final Sonnet review.  The routes reconcile waits for are a lane setting
(`--set-reconcile-routes ds`; default ds,mm,sb): with DS as the only other route there is no majority, so
protected-field differences go to `temp/inbox_route/human_queue.csv` and the rest to the Sonnet master agent;
routes outside the list are not handed out and, once a key is reconciled, only compared.  Owner decision 2026-12-14: a record OG
excluded **only** on C3 is eligible for full-text extraction (`--c3-list` -> `Results/c3_only_candidates.csv`,
open-access PDFs are fetched into the inbox).  The lane is additive for new keys only; processed inbox files move
to `archive/_inbox_processed_<date>/`.  Details: `Scripts/INBOX_LANE.md`.

## Corresponding author

Every paper carries the contact the paper directs correspondence to, in **two separate
fields** (name and address are not one blob) plus a provenance note:

| field | meaning |
|---|---|
| `Corresponding_Author_Name` | the person, e.g. `"Jane Roe"`; `null` when the paper names no corresponding author |
| `Corresponding_Author_Email` | the address as printed in the paper; `null` when none is printed or none resolves to the corresponding author |
| `Corresponding_Author_Source` | where it was read from, e.g. `"pdf: correspondence note, p. 1"`, `"openalex: corresponding_author_ids"`, `"paper: no corresponding author named"` |

All three are record-level fields on **every** record of `Extraction/<Key>.json`.  They are in
the schema (`Scripts/coding_web/schema.json`, group *Metadata & Identification*) and are added
by `Scripts/build_coding_schema.py`'s campaign overrides, so they survive a schema rebuild.

Harvest order (`Scripts/code_corresponding_author.py`): the paper's own correspondence note
→ the address' local part matched against the author list → OpenAlex
`corresponding_author_ids`.  A candidate is only written when the **name is one of the
paper's own authors**, so an editor, production office, repository mailbox or IRB contact
can never be mistaken for the contact.  What the harvest cannot resolve goes to an agent
(`Scripts/corresponding_author_queue.py`); what no agent can resolve stays `null` with an
explicit source — a paper that prints no address has no address.

Never invent an address from a domain pattern.  `null` + `"paper: no corresponding author
named"` is the correct answer for the many theses, preprints and blind submissions in the
corpus.

## Coder disagreements (canonical vs SB vs MM)

The three routes code the same corpus independently, so they disagree.  Every difference is
sorted by **what settling it requires**, never by how often it happens:

| destination | meaning | who |
|---|---|---|
| **rule** | two of the three routes carry the same value | a script (`Scripts/apply_coder_majority_fixes.py`) |
| **master agent** | the paper's wording settles it (experiment count, a field the paper states, a row's taxonomy, how complete an enumeration is) | an agent reads the paper (`Scripts/build_master_agent_worklist.py` → `temp/mm_route/master_batches/`) |
| **human master** | a judgement the paper does **not** dictate, with no majority: `eligible_primary`, `dv_polarity`, `Fulltext_Exclusion_Criterion` | a person (`Results/HUMAN_MASTER_BRIEFING.md`) |

Pipeline:
```
python Scripts/tier_coder_disagreements.py     # what differs, per key
python Scripts/split_coder_disagreements.py    # rule / agent / human
python Scripts/apply_coder_majority_fixes.py   # apply the rule  (--apply)
python Scripts/build_master_agent_worklist.py  # the agent's work
python Scripts/master_agent.py --next          # hand out the next batch
python Scripts/build_human_master_briefing.py  # the human's sheet
python Scripts/compare_irr_baseline.py         # did the IRR move?
python Scripts/check_disagreement_resolution.py  # is the rule class closed?
python Scripts/write_coder_disagreement_report.py
```
The master-agent pass is **resumable**: `Scripts/master_agent.py` keeps its queue in
`temp/mm_route/master_state.json` (mirrored to `temp/mm_route_master_state_mirror.json`), hands
out one batch at a time (`--next`, `--next --all`) and records completion
(`--mark <batch> --set-status done|failed|running`).  A rate limit, a crash or the end of a
session costs at most one batch.  Its progress is reported by
`Scripts/check_disagreement_resolution.py` and appears in the report's methods section
("the paper class … *N of M batches settled so far*"), so the report always shows the
state of the pass rather than a snapshot of it.

**Never dispatch a batch that is already running.**  Two agents editing the same study key
race, and each overwrites the other's field values; one such race was caught mid-pass and
had to be adjudicated by hand.  `--next` therefore skips the batches marked `running`
(`--include-running` overrides that, but only after checking no agent is still on them).
Mark a batch `running` the moment it is handed out, and `done` when it lands.

**A batch the provider refuses is released, not failed.**  The free tier rate-limits
(`Rate limit exceeded`, `free-models-per-day`), and a batch that hits it is *not* a
failed batch - it is a batch nobody worked on.  Release it back into the pool:

```
python Scripts/master_agent.py --mark <batch> --set-status todo
```

`--set-status todo` removes the state entry, so the batch returns to the todo pool and
can be dispatched again later.  `failed` would leave it stranded in the queue.

**A master agent must not read `Results/coder_*queue*.csv`.**  Those files carry the three
routes' values for *every* key, so opening one to look up a field definition would expose
other keys' route values and bias a judgement that is supposed to come from the paper (one
agent did exactly this, and disclosed it).  The brief therefore carries the field
vocabularies and the key's own items inline, and says not to open the queue files.

**A mis-coded `effect_size_type_reported` silently drops rows from the pool.**  The
standardisation guard reads `none` as "not standardised" and refuses the row, so a row can
be missing from a pooled product with nothing in the logs to say why.  The master pass
found six such rows in `Bråten et al. (2019)`; correcting the type to the paper's put them
back (the persistence pool moved 381 -> 387 contrasts).

The master agent reads the paper and writes the **canonical** route only; it must not touch
`Fulltext_Exclusion_Criterion`, `eligible_primary`, `dv_polarity`, `n_arms`,
`control_group_type`, `Fully_Within` or any numeric effect field (`yi`, `vi`, `d_val`,
`g_val`, `t_val`, `F_val`, `n1i`, `n2i`, `m1i`, `m2i`, `sd1i`, `sd2i`, `df_num`, `df_den`) —
those are the human master's.  It must also leave a field **empty** rather than fill it with
0 when the paper does not state the thing, because an empty value can mean "not stated".

Products: `Results/coder_disagreement_tiers.{json,csv}`, `coder_disagreement_human_queue.csv`,
`coder_disagreement_agent_queue.csv`, `coder_master_worklist.{json,csv}`,
`coder_majority_fixes.csv`, `Results/HUMAN_MASTER_BRIEFING.md`, `Results/CODER_DISAGREEMENTS.md`.

**The human queue is reviewed in a page, not in a file.**  With 2,522 items the
markdown dump is 1.9 MB and unreadable, so `Scripts/build_human_review_page.py`
writes `Results/human_review/index.html`: filter by field, by study key, by
confidence or by decision, search the evidence text, mark each item
approve / override / hold, and export the filled sheet back to CSV.  The page
reads only the products; it never touches the corpus.  The export is copied
over `Results/human_decisions_review.csv` and applied with
`python Scripts/apply_human_decisions.py --apply`.

Rules that matter:
* **Never overwrite a route.**  The SB and MM routes are the IRR evidence; the canonical route
  is the analysis route.  The reconciliation writes to the canonical route only, and the
  pre-reconciliation agreement products are frozen to `Results/irr_baseline_<date>/` **first** —
  otherwise the IRR measurement becomes circular.
* **Match DV rows by position inside a `dv_name`, not by a composite key.**  A `dv_name`
  repeats once per arm pair / timepoint / condition (1,865 names repeat in one route); the
  composite-key matching silently drops 1,129 of the 1,131 real DV conflicts.
* **The name-based pairing is not enough - run the contrast-aligned pass too.**  The
  name-based pass compares two routes only where their `dv_name` *strings* agree.  When
  one route embeds the contrast in the name (`Food advertising literacy: differentiating
  advertising authenticity (Group A vs Group C, posttest)`) and the other names the
  outcome alone (`Advertising authenticity`), the strings never match, the comparison has
  nothing to pair, and the canonical route and that route are **never compared at all** -
  the disagreement can only surface between the two agent routes, under the agent route's
  name.  `Scripts/tier_coder_disagreements.py` therefore runs a second, **additive** pass
  over the rows the name-based pass left over: they are paired by the *contrast* they
  describe (the arm codes and a coarse timepoint class) and, within a contrast, by how
  much the outcome names overlap (`MIN_OVERLAP = 0.6`).  The pass never removes a conflict
  the name-based pass found, so it cannot hide one; it only adds candidates, and every
  candidate is settled by a master agent that reads the paper.  Measured on the corpus it
  finds **9,632** row-level conflicts over **642** keys that the name-based pass could not
  see, and it moved the human queue from 166 items over 133 studies to **2,522 over 400**.
  Every aligned conflict is addressed by the **canonical** row it belongs to, so the queue
  names a row that exists and a decision can be written.  The product is
  `Results/dv_route_alignment_conflicts.csv`; the summary the report reads is
  `Results/dv_route_alignment_summary.json`.
* **An agent brief must not carry evidence quoted from a different key.**  A brief for
  `Vraga et al. (2022)` quoted a passage on "p. 714" that belongs to `Scull et al. (2022)`;
  the agent checked, said so, and re-derived every value from the paper it actually had.
  Quote evidence only for the key in hand, and tell an agent that finds a citation does
  not match to re-derive rather than comply.
* **A list-subset relation is not a majority.**  One route's list being a subset of another's
  is a completeness question and goes to the master agent, never to the script.
  (Two routes carrying the *same* longer list against a shorter third route is exactly this
  case — e.g. `Apuke et al. (2023)`, where SB and MM both name three intervention types and
  the canonical route names one.)
* **Every "paper" rule reaches the master agent, including "paper: completeness".**  The
  worklist builder must not skip a rule class the triage routed to the agent: a skipped
  class is a class that is silently never settled.  `Intervention_Type` is read by the
  analysis, so it belongs to the *pool* bucket of the worklist even though it is a coding
  field.
* **A blank is not always "no".**  Several fields use an empty value to mean "not stated" or
  "unclear" (`code_available`, `consent_reported`, `WEIRD_Rich`), so a gap the canonical route
  left is the master agent's job, not the script's.
* **Never majority-vote a fact or a judgement.**  `N_Analyzed`, `Gender_Ratio`, `n_arms`,
  `control_group_type`, `Fulltext_Exclusion_Criterion` and the effect fields stay with the
  human/agent path.
* **Compare per record, aligned on `Study_ID`.**  A field can differ between the records of one
  paper (`Intervention_Type` in 51 files, `Setting` in 38).  The routes spell the *same*
  experiment's id differently (`Amar2026_Exp1` vs `AMAR2026_Exp1`), so the comparison must
  fall back to a spelling-insensitive id and then to position — an exact match alone
  silently skips the record-level comparison for **270 of the 792 keys**.
* **A blank `Fulltext_Exclusion_Criterion` is ambiguous** — it may mean "meets every inclusion
  criterion" or "this route did not record one" — so a criterion recorded by only one route is
  a paper question, and two different sets of recorded criteria is a human question.
* **Never write to a key a master agent is editing.**  `apply_coder_majority_fixes.py` defers
  the keys held by a running batch (the state says which); `--include-running` overrides that
  and races.

### Audits the pass produced

| script | what it finds |
|---|---|
| `Scripts/check_disagreement_resolution.py` | the state of the four classes; **fails** when a rule-settable disagreement is still pending.  Runs as the `disagreements` gate |
| `Scripts/check_rationale_consistency.py` | `Rationale_Notes` prose that states a value the record no longer has (the note is not updated when a later pass changes the field) |
| `Scripts/check_experiment_alignment.py` | keys where the routes code a different *number* of experiments, or the same experiment id carries a different N |
| `Scripts/find_duplicate_trials.py` | publications that may report the **same trial** - 45 candidate pairs over 48 keys.  The meta-analysis clusters by `study_key \| experiment_id \| control_arm`, so it **cannot** cluster across papers: a trial published three times is counted three times.  Some are already handled by `Scripts/study_exclusions.py`; the rest need a campaign-owner decision about which outcomes are unique |
| `Scripts/check_effect_sign_consistency.py` | a DV row whose `effect_favors` contradicts the sign of its **oriented** effect (`yi x polarity_sign`).  A sign error flips a pooled estimate, and two studies stored the *absolute* value of the paper's coefficient.  The 1,196 rows it lists are mostly a question of the **convention** (whether `yi` is group1 - group2); the hard subset carries the paper's own `beta_val` with the opposite sign |
| `Scripts/check_contrast_control_consistency.py` | a row whose `contrast_type` disagrees with its record's `control_group_type`.  It compares the **arm pair**, not the label: a row that contrasts two *active* arms is not governed by the record's control arm, and a **waitlist** (`control_group_type = 4`) is untreated at measurement |

### The exclusion mechanism (`Scripts/study_exclusions.py`)

Five lists feed one `ALL_EXCLUSIONS` dict, keyed by `(study_key, experiment)`:

| list | what it holds |
|---|---|
| `NONINDEPENDENT_EXCLUSIONS` | a paper that re-reports a trial already in the corpus |
| `NO_INTERVENTION_EXCLUSIONS` | an experiment that delivers no misinformation intervention (C1) |
| `CODING_EXCLUDED_STUDIES` | a record the coding itself marks as excluded (C1/C2/C4) that nevertheless contributed pooled effects - decision D3, 2026-10-21 |
| `CONFIRMED_DUPLICATE_TRIALS` | a trial confirmed against the paper to be the same as another - decision D4, 2026-10-21 |
| `FOREIGN_RECORD_EXCLUSIONS` | a record whose study does not appear in the paper its study key points at (the paper is not in the corpus) - decision D8, 2026-10-22 |

An experiment label of `"*"` means **every experiment of that study key**.  It is what a
confirmed duplicate needs (the whole paper is the same trial) and what a C1 exclusion needs
(no arm of the study can supply a misinformation-intervention effect).  A confirmed
duplicate is often only *part* of a paper, so the scope is per experiment where that is the
case: `Basol (2022)` drops `Basol2022_Exp3`/`Basol2022_Exp4` and keeps its other five
experiments; `Jolley (2014)` drops `Jolley2014_Exp9` and keeps `Jolley2014_Exp10`.

**The `Fulltext_Exclusion_Criterion` and the pool.**  Until 2026-11-19 the criterion was
only the screening layer and the pooled models selected on `eligible_primary` without
reading it, so an excluded experiment kept contributing its effects unless the exclusion
list said otherwise (hence `CODING_EXCLUDED_STUDIES`, D3).  Since the owner decision of
2026-11-19 `study_exclusions.fulltext_excluded_keys()` also drops **every study key** whose
canonical coding records a criterion on any record (union with
`Screening/fulltext_agreed.json`), in `metaanalysis.py` and the suite.  The per-record
lists above still matter for experiment-level exclusions of studies that are otherwise
included.  The comparison that finds excluded-but-pooled records is made **per record** -
see `Scripts/check_excluded_but_pooled.py`.

**A contested verdict is not a confirmed one.**  The duplicate verification ran in parallel
and the verifiers sometimes disagreed (the Apuke family, `Scull et al. (2024)` vs
`Scull et al. (2026 a)`).  Those pairs are **not** excluded; the decision was to exclude
only the confirmed pairs, and a contested pair is not confirmed.  The verdicts are
consolidated in `Results/duplicate_trial_verdicts_consolidated.csv`.

## Datasets hygiene

Keep in `Datasets/<Key>/` **only** what the dataset is derived and harmonized from:

* the **source files** read by `harmonizer.py`, `<Key> - prepare*.py` and
  `<Key> - reproduction.py` (match the filename, the relative path, *and* the part after
  `<Key> - `, because scripts often build paths as `KEY + " - dataset.xls"`);
* our **products**: `- prepared*.csv`, `- harmonized*.csv`, `- harmonized_variables.csv`,
  `- variables.csv`, `- dv_direction.csv`, `- exclusions.csv`, `- conditions.csv`,
  `- variable_assignments.csv` (coder variable assignments/labels), `- repro_results.csv`,
  `- repro_facts.json` (durable per-study reproduction facts);
* **codebooks / readmes / the paper / survey instruments / variable maps**.

Archive everything else to `archive/_datasets_nonsource_<date>/` (recoverable): raw data that no
derivation step reads, the authors' derived outputs, geographic/auxiliary data, rendered analysis
HTML, and byte-identical duplicate copies. Supplementary documents go to `Supplements/`
(`<Key> Supplement N.<ext>`), never inside a dataset folder.

Rules of engagement:
1. Gate — only touch a dataset once it is **harmonized and reproduced/partial**.
2. Skips — leave any dataset whose `harmonizer.py` **globs** for inputs (e.g. `*.sav`, `*.csv`);
   a name-based test is unreliable there.
3. Verify after every pass — re-run the affected harmonizers in a temp copy (shape unchanged) and
   the full `Scripts/analysis/run_reproducers.py` (0 crashes). A reproduction script that reads a
   raw file it cannot find is the signal that a needed source was archived.
4. `Datasets/` never contains supplements, and raw data is never silently deleted — only archived.

## Known limitations / open items
- `veracity` (true/false) is decoded from uniform DV names; for studies whose DV names do not
  encode stimulus veracity it is blank and no SDT discrimination can be computed. Fill these from
  the coding JSON (`discernment_defined_as` / `score_types`) on a future pass.
- No harmonizer writes the sidecar column `n_items` yet, so d′ and c assume 10 items (or the number
  of columns when it is larger). The headline (g) and the 0–1 difference do not depend on it.
- The participant-level moderators of the re-analysis (`build_sdt_participant.py`) are on the 0–1
  scale, not in SD units. Compare their levels with each other, not with the pooled g.
- `Reproduction/` has a report for every dataset-backed study (337); some `not reproducible`
  verdicts are genuine data gaps (e.g. `Cheng et al. (2026)` — raw fNIRS only, no behavioural data).
- `Datasets/` exists only for studies with public data (the rest are listed in `state.json`).
- **Datasets-hygiene exceptions** (deliberately not pruned): `Marten & Stadtler (2025 b)` and
  `Offer-Westort et al. (2024)` — their harmonizer reads inputs via a glob, so the source set
  cannot be established by name.
- Archived non-source data lives in `archive/_datasets_nonsource_<date>/` (+ the aux/supplement
  archives); restore a file before re-deriving a dataset.
- **Byte-identical duplicate papers stay in `Papers/`** (e.g. `Biddlestone et al. (2025 a)` is a
  byte-for-byte copy of `Biddlestone et al. (2025)`).  The duplicate is removed from the *analysis*
  by `Scripts/study_exclusions.py` (`NONINDEPENDENT_EXCLUSIONS`), not by deleting the file: the
  `Extraction/<Key>.json` and its coding still need a paper to point at, and the coding routes
  (`- SB`, `- MM`) cover every key including the excluded ones.  Deleting the PDF would break
  `mark_source --verify` for that key.

## Quick checks
```
python run_analysis.py        # core pipeline: meta -> sdt -> state (all products in Results/)
python run_analysis.py --all  # + harmonize/combine/reproduce + the analysis suite
python run_analysis.py --list # show the steps
python Scripts/name_audit.py  # naming audit
python Scripts/validate_polarity.py  # veracity-dependent dv_polarity invariant (exit 1 on fail)
python Scripts/validate_fully_within.py  # fully-within switch, both settings (exit 1 on fail)
python Scripts/B_validate.py --dir Extraction      # coding completeness (expect 531/531)
python Scripts/validate_extraction.py             # effect/timing/N gaps -> Results/extraction_validation.csv
python Scripts/validate_sanity.py                 # title/author + participant-N + garbled-text checks
python Scripts/audit_harmonizers.py               # harmonizer contract audit (expect 266/266 per clause)
python Scripts/audit_polarity.py                  # sidecar polarity audit (expect 0 mismatches)
python Scripts/harmonization_coverage.py          # harmonization coverage matrix (ten essential slots; S10 covariates retired 2026-11-19)
python Scripts/audit_assignments.py               # coder assignments parity (exit 1 on mismatch)
python Scripts/validate_repro_dossier.py          # per-study reproduction dossier completeness
python Scripts/parse_reproduction_reports.py      # 5 required report elements (expect 342/342)
python Scripts/convert_legacy_schema.py --check    # the scheme conversion is lossless
python Scripts/validate_scheme.py                  # scheme structure, roles, corpus conformance
python Scripts/check_scheme_module.py              # the scheme library's own invariants
python Scripts/check_coding_rules.py               # rule checks for coding errors -> Results/coding_rule_flags.csv
python Scripts/check_coding_rules.py --key "<Key>"  # one study's flags (what the correction lane reads)
python Scripts/apply_lane_proposals.py --proposals <dir>          # DRY RUN: what the approved lane changes would do
python Scripts/apply_lane_proposals.py --proposals <dir> --apply  # write them into Extraction/ (archived first)
python Scripts/validate_aggregates.py              # totals and parts: default / prefer-parts pools (gate `aggregates`)
python Scripts/swap_study_ids_routes.py --key "<Key>" --proposals <dir>  # DRY RUN: a Study_ID swap in the canonical file AND the other routes (--apply archives first)
python Scripts/propose_randomisation.py            # suggestions for `randomisation` -> Results/randomisation_proposal.csv (CSV only)
python Scripts/screening_recall_audit.py --also-check C2  # human-check list of abstract exclusions
python Scripts/screening_recall_audit.py --evaluate       # miss rate from the filled list (Scripts/SCREENING_RECALL_NOTE.md)
```

`apply_lane_proposals.py` is the one way the correction lane's proposals reach the canonical
route (the owner policies P-design - `randomisation`, design notes in `study_issues` - and
P-informative are approved like the others; the report lists the proposals' own `pass` tags
(r59-randomisation, r59-paired, r59-scope ...) per kind / policy): kind `owner` (a judgement the owner has settled; `"decision": "<Q-id>"` is required, no
flag; every field is allowed; `Fulltext_Exclusion_Criterion` is set on EVERY record of the file -
a string or list, empty = the study is included - where the record still holds the proposal's old
set; an owner change wins its cell over a policy change; the report and the log CSV list them per
Q-id; a judgement and an owner change without a decision stay held; when one cell is changed
several times in a proposal the first change wins, a LATER owner decision supersedes an earlier
one (Q-F4 corrects Q-F2), the same value twice is no conflict, and an owner change also applies
where the file holds the value an earlier change of the same proposal already set; several texts
for one note field (`study_issues`) are joined, all kept), kind `rule` and the policies P-control, P-timing, P-data, P-standardiser, P-scope,
P-onesided (`veracity_basis`; `--exclude-veracity-basis` leaves it out) and P-double (translated
to `aggregate_role` / `part_of`).  Two owner corrections to P-scope live in the tool's
`SCOPE_OVERRIDES` table, not in the proposal files: Nagler (2023) is kept (its `domain_mismatch`
proposal stays held) and ALL its outcomes are transfer; Jones (2026) "COVID-19 vaccine knowledge" and
every rating of manipulativeness (Pennycook 2024 manipulation / emotion discernment, Roozenbeek
2022 a and Fendt 2026 d technique recognition) are `outcome_scope core` with `eligible_primary` 1;
Kobayashi (2026) "HPV vaccine literacy", Zhang (2024) and Ahmad (2024) are transfer only (kept, no
exclusion); Gidron (2023): guideline adherence transfer, everything else unrelated (also rows the
proposal does not touch).  Decisions the proposals already carry need no override: Tommasi (2023)
kept (critical thinking unrelated, self-nudging transfer), Jalbert (2025) individual experiments
kept with the pooled "Experiment 4" rows ineligible, Hirshleifer (2026) exposure / sharing of
misinformation core and platform usage unrelated.  A P-double row with no identifiable total is marked a part with an
empty `part_of` (so the default pools equal the approved "keep the total" result; with prefer-parts
it drops no total).  The only full-text exclusions it writes are the seven of its
`OWNER_EXCLUSIONS` list (Comer 2008, Tjaden & Gninafon 2022, Schreurs & Vandenbosch 2026,
SEMENOG 2020, Minihold 2024, Vanderhoven 2014: `domain_mismatch`; Okop 2025: `C1`), as a one-item
list on EVERY record of the file; `study_exclusions.fulltext_excluded_keys` and `prisma_report.coded_papers` read that field,
so these studies leave every pool and the PRISMA box "coded but excluded at full text" counts
them.  Every judgement and every other `Fulltext_Exclusion_Criterion` proposal is held and
listed.  Two change types need their own flag and are listed in their own report section:
`<move row to experiment>` (`--move-rows`: a target `Study_ID` not in the file becomes a new
record at the end with every record-level field copied from the source record except the
`Study_ID`; one that is in the file receives the rows and the source's `Interventions` entries it
lacks; a source record the move EMPTIES is dropped - never one that still holds rows - after the
file is archived and with a line in the report; per-sample fields such as `N_Analyzed` of new
records are copies that still have to be coded; a rerun finds the mark in `Rationale_Notes` and
treats the proposal as `already`), `<field>@<Study_ID>` (a record-level change for the record with
that id, applied after the moves) and
`Study_ID` changes (`--swap-study-ids`: all of a key's changes atomically; `Study_ID` is the IRR
join key, so the report names the `Codings/<Key> - *.json` files that carry the old ids and the
tool never edits them).  The lane keeps adding AND rewriting proposal files, so a dry run with `--out`
FREEZES them: every proposal file is copied to `<out>/proposals_frozen/` and listed with its
SHA-256 in `lane_apply_snapshot.json`; `--apply --snapshot <file>` reads the files from that frozen
folder (no `--proposals` needed), re-verifies every hash (a frozen file that no longer matches or is
gone is listed and left out) and so applies exactly what the dry run showed, whatever happens to the
live folder afterwards; the applied copy is kept beside the archived originals
(`archive/_lane_apply_<date>/proposals_frozen`).  An older snapshot without a frozen folder still
works against `--proposals` (changed / new files are listed and left out); `--apply` without a
snapshot is refused unless `--allow-live-proposals`.  It is a dry run unless `--apply`, applies a
change only where the file still holds the proposal's old value, archives every file to
`archive/_lane_apply_<date>/` first, notes each changed record in `Rationale_Notes`, never
touches `Codings/` or a key a running master batch holds, and is idempotent.  `--double-without-total hold`
holds a P-double row whose total cannot be identified instead of marking it a part.

`swap_study_ids_routes.py` carries a `Study_ID` change through the canonical file and the other
routes (`Codings/<Key> - <Coder>.json`) in one step: the lane's `Study_ID` changes (or `--map
OLD=NEW`) rewrite the canonical ids and their `<id>_I<n>` Intervention_ID strings; every route
file is matched to the canonical records by content (`N_Analyzed`, `n_arms`; a tie is ambiguous and
that file is left alone), a route record that carries a swapped id gets the id of the record it
matches, one that is already right (Fendt 2026 b: the SB route) or uses another naming scheme (the
MM route) is left as it is; the `.md` notes and `Datasets/<Key>/` files that mention the ids are
only listed.  Dry run unless `--apply`; everything is archived to `archive/_study_id_swap_<date>/`
and written together; a second run changes nothing.  This (not `apply_lane_proposals.py
--swap-study-ids`, which only touches the canonical file) is the way to swap ids.

`check_coding_rules.py` (report-only, part of the `audit` step) flags eligible rows whose numbers
contradict each other, the coded direction, the sample size, or the double-counting policies, and
adds the findings of the older checkers and the route disagreements.  It never edits a coding: a
flag is a place to look in the paper.  `--audit <folder>` prints precision and recall against
audited rows (`batch*_result.csv`).

`Fully_Within` fallback (record without the field): one arm AND every eligible row a pre->post contrast
(`contract.is_pre_post_contrast`: `contrast_type` 4 plus a `pre`/`change` timepoint or a pre side in the labels).
A single group that sees every condition (fact-checked vs control trials, Pretus 2023 Exp3) has a
within-subject control cell and is NOT fully-within, whatever its `contrast_type`.
`data_available` (moderator) is DERIVED from `Datasets/<Key>/` and never read from a coding
(`analysis_lib._DERIVED_MODERATORS`); the stored guesses of the inbox coders are cleared by proposal.

### Fully-within studies: before-after without a control group (owner rule 2026-12-31)

**Definition.** No group went without the misinformation intervention, but the SAME outcome was measured before and
after it in the SAME people. One group, or several groups that all got an intervention (e.g. the same fact-check
from different sources).

| design | coding |
|---|---|
| untreated / misinformation-only control group | normal study, `Fully_Within` false |
| no such group, same outcome before and after | **included**: `Fully_Within = true`, `Fulltext_Exclusion_Criterion` empty (NOT C2) |
| no such group, nothing measured before | excluded, **C2** (Q-OWN-1227-A) |
| one group that also judged items without the intervention | normal study (within-person control), `Fully_Within` false |

**Rows.** One pre-post row per arm and outcome: `contrast_type` 4, `timepoint_1` post (or follow-up), `timepoint_2` pre,
`eligible_primary` 1, `yi` = mean change / pretest SD. A pooled row over the arms is 0 when the arms can be coded; when only the
overall change can be computed, that one row is 1. Arm-vs-arm rows are 0. `randomisation` = `quasi_experimental`
for a single group. The other criteria still apply (C1, C4, `domain_mismatch` ...); in a paper with several experiments the
criterion stays empty as soon as one experiment qualifies.

**The switch.** Fully-within experiments, and single rows that are a within-person change with no control contrast
(`contrast_type` 4 against the pretest) whatever other arms the experiment has, are **left out of every pooled product by
default** and come in only on request. It never changes inclusion, the coding or the PRISMA counts.

| where | how |
|---|---|
| whole pipeline | set `INCLUDE_FULLY_WITHIN=1`, then `python run_analysis.py` (PowerShell: `$env:INCLUDE_FULLY_WITHIN="1"`) |
| one script | `--include-fully-within`, e.g. `python Scripts/analysis/metaanalysis.py --include-fully-within` |
| app | Analysis > More > "Include fully-within studies" |
| code | `contract.is_fully_within`, `contract.include_fully_within`; products carry a `.fullywithin` marker with the setting |

It moves the DiD (pre→post) pool, and the follow-up pool for such single rows measured at follow-up; the immediate-posttest
pool never moves. Enforced by `Scripts/validate_fully_within.py`.

**Screening.** A before-after study without a control group passes C2 at title/abstract level.
