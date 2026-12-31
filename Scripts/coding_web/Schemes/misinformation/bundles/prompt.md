# Misinformation Interventions (v3.1) — coding prompt

## Job

You are an expert academic research assistant and data coder. Read the paper thoroughly and code every independent experiment it reports.

## Output contract

Return a **JSON array** with one object per experiment, and nothing else - no prose, no markdown fence:

```json
[
  {
    "<study field>": "value",
    "DV_Metrics": [
      { "<metric field>": "value" }
    ]
  }
]
```

- one array element per **independent experiment**, not per paper; a paper with two experiments has two elements;
- every study field of this scheme appears in every record, even when the paper does not state it - use `null` (or `[]` for a list field) instead of leaving the key out;
- `DV_Metrics` holds one entry per inferential dependent variable and per reported group contrast;
- use the option values exactly as listed below - the label in brackets is the meaning of the value, the value itself is what you write.

## Rules

- **No invented numbers.** Every number must be sourced from the paper (its text, tables or figures). If a number is not reported, leave the field `null` and record a non-empty `missing_metrics_reason` that names what you looked for (the table, figure or paragraph). Never derive, estimate, or carry over a value that the paper does not report.
- **Never leave a contrast unexplained.** A DV row without a complete effect needs a non-empty `missing_metrics_reason`.
- code what the paper says, not what the design implies; leave a field empty rather than guessing.
- cite the source of every value in the source-location field of the DV row (page, table or figure) when the scheme provides one.

## Study fields

### Metadata & Identification

* **Study_ID** — Study ID (required): Unique ID string, [Author][Year]_Exp[1-9]. Study_ID = first-author surname + year + `_ExpN`, ASCII only, e.g. `Austin2025_Exp1`, `Jolley2014_Exp9`; a two-study paper uses `_Exp1`, `_Exp2`. One record per trial/experiment, and the record's `DV_Metrics` hold that experiment's own contrasts. [role: study_id]
* **Parent_Study_ID** — Parent Study ID: Study_ID of the record one level up in the hierarchy (experiment -> paper/study). Null for a top-level record.  The per-record aggregation level was removed on 2026-09-17; every extraction record now describes one experiment and carries its own DV contrasts. Bookkeeping key - no source span required. Leave it null for a top-level record: every record now describes one experiment and carries its own DV contrasts. [role: parent_study_id]
* **Year** — Publication Year (required): Publication year. Metadata field: read the publication year from page 1 of the paper (the title block or the citation line). [role: year]
* **Publication**: Form of the publication.
paper_peer_reviewed - Paper (peer-reviewed): journal article that passed external peer review
paper_unreviewed - Paper (unreviewed): article without external peer review
thesis - Thesis: master's-level thesis
dissertation - Dissertation: doctoral dissertation
preprint - Preprint: author-shared, not yet peer reviewed
working_paper - Working paper: institute working paper
conference_paper - Conference paper: proceedings or presentation
unpublished_manuscript - Unpublished manuscript: not published anywhere
report - Report: institutional or technical report Metadata field: read the publication form from page 1 (the journal line, the thesis statement or the preprint banner). Use only the codes in the options list. Options: paper_peer_reviewed, paper_unreviewed, thesis, dissertation, preprint, working_paper, conference_paper, unpublished_manuscript, report. [role: publication]
* **DOI**: Digital Object Identifier, or null. Metadata field: read the DOI from page 1 (the header, the first-page footer or the journal citation line). Leave it null when the paper prints no DOI. [role: doi]
* **Authors** (required): Author names (Last, First), semicolon-separated. Metadata field: read the author list from page 1 and write it as `Last, First; Last, First`. [role: authors]
* **Title** (required): Title of the paper. Metadata field: read the title from page 1, verbatim. [role: title]
* **Study_Description** — Study Description (required): 2-sentence description of the study design and primary aim. Required on every record. Write two sentences describing the study design and the primary aim, taken from the paper's abstract and method section. Bookkeeping key - no source span required. [role: description]
* **Rationale_Notes** — Rationale Notes: Brief note on inferred values, group-size inference, and effect-size conversions. Empty string if none. Record here every inference the paper does not state: the group-size inference and its method, the effect-size conversion and its assumption, the paper's silence on an absence coding, and any design fact the fields cannot carry (e.g. a fully-within design). Bookkeeping key - no source span required. Empty string when there is nothing to note. [role: notes]
* **Fulltext_Exclusion_Criterion** — Full-text exclusion criterion: Leave EMPTY when the study meets every inclusion criterion. Otherwise list the unmet criterion/criteria - the eight full-text exclusion criteria: C1 = No misinformation intervention; C2 = No control/comparison group (a study that measured the same people before and after the intervention is Fully_Within, not C2); C3 = Not English; C4 = Not a primary experimental study (an observational study with no experimental intervention is C4); irretrievable = full text not obtainable; no_contrast = no eligible contrast reported; duplicate = non-independent report of an included study; domain_mismatch = outcome/intervention outside misinformation susceptibility. A study that fails a criterion is STILL fully coded, harmonized and reproduced as normal. Leave it EMPTY when the study meets every inclusion criterion. Otherwise list the unmet criterion/criteria and only those: C1 = no misinformation intervention, C2 = no control/comparison group and no measurement before the intervention either (when the same outcome was measured before and after in the same people, set Fully_Within instead of C2), C3 = not English, C4 = not a primary experimental study. If the study meets C1-C4 but reports no eligible intervention-vs-control contrast, leave the field empty and explain the design fact in Rationale_Notes - never write a label such as 'insufficient reporting' here. A failed criterion never excuses a thin coding: still code every experiment and every DV normally. Options: C1 (No misinformation intervention (C1)), C2 (No control/comparison group (C2)), C3 (Not English (C3)), C4 (Not a primary experimental study (C4)), irretrievable (Fulltext irretrievable (no obtainable copy)), no_contrast (No eligible contrast reported (study ran, but reports none)), duplicate (Duplicate/non-independent report of an included study), domain_mismatch. [role: fulltext_exclusion_criterion]
* **Corresponding_Author_Name** — Corresponding author (name): Name of the author the paper directs correspondence to, e.g. "Jane Roe". Empty when the paper names no corresponding author. Recorded separately from the address in 'Corresponding_Author_Email'. The person the paper directs correspondence to, e.g. 'Jane Roe'; null when the paper names no corresponding author. A candidate counts only when the name is one of the paper's own authors, so an editor, a production office, a repository mailbox or an IRB contact is never mistaken for the contact. Bookkeeping key - no source span required. [role: corresponding_author_name]
* **Corresponding_Author_Email** — Corresponding author (email): E-mail address of the corresponding author, as printed in the paper. Empty when no address is printed or none could be resolved to the corresponding author. The e-mail address as printed in the paper; null when no address is printed or none resolves to the corresponding author. Never invent an address from a domain pattern - null plus 'paper: no corresponding author named' is the correct answer for a paper that prints no address. [role: corresponding_author_email]
* **Corresponding_Author_Source** — Corresponding author (source): Where the corresponding author was read from, e.g. "pdf: correspondence note, p. 1" or "openalex: corresponding_author_ids". Where the contact was read from, e.g. 'pdf: correspondence note, p. 1', 'openalex: corresponding_author_ids', or 'paper: no corresponding author named' when the paper names none. All three corresponding-author fields are record-level and appear on every record. [role: corresponding_author_source]

### Sample

* **N_Recruited** — N Recruited: Number of participants recruited before exclusions, or null. A table-based numeric field: mark the table cell/row (or the participant-flow sentence) that reports how many were recruited before exclusions. Leave it null when the paper does not state it. Where to look: recruit, enrolled, sampled. [role: n_recruited]
* **N_Analyzed** — N Analyzed: Final analyzed sample size, or null. A table-based numeric field: mark the table cell/row (or the participant-flow sentence) that reports the final analysed sample. Leave it null when the paper does not state the analysed N. Where to look: analy, final sample, excluded. [role: sample_n]
* **Age_Mean** — Mean Age: Numeric mean age, or null (leave null when only a median/range/category is reported). A table-based numeric field: mark the table cell/row that reports the mean age. Leave it null when the paper reports only a median, a range or a category. Where to look: mean age, years old, age. [role: age_mean]
* **Age_Group** — Age Group: Age group of the sample.
1 - Children: under ~13
2 - Adolescents: roughly 13-17
3 - Adults: 18 and over
4 - Mixed: more than one age group 1 = children, 2 = adolescents, 3 = adults, 4 = mixed. Derive it from the sample the paper describes; null when it cannot be determined. Options: 1, 2, 3, 4. Where to look: students, adults, age. [role: age_group]
* **Gender_Ratio** — Gender Ratio: Object mapping gender labels to percentages or counts, e.g. {"female": 59, "male": 40, "non-binary": 1}; null if not reported. A table-based numeric field: mark the table cell/row that reports the gender breakdown, and write it as an object mapping the paper's own gender labels to the reported percentages or counts. Null if not reported. Where to look: female, male, gender. [role: gender_ratio]
* **Country** — Countries: Array of country strings, e.g. ["USA", "UK"]. Empty array if not reported. A list-valued field: mark a passage that supports the listed values - one country string per country the sample was drawn in. Empty array if the paper does not report the country. Where to look: country, nationwide. [role: country]
* **International_Sample** — International Sample: Does the sample span more than one country?
0 - single country
1 - sample spans multiple countries A boolean/derived coding: mark the sentence that states the underlying fact - the sample spans more than one country (1) or a single country (0). Null when the paper does not make it clear. Options: 0, 1. [role: international_sample]
* **WEIRD_Western** — WEIRD - Western: WEIRD-W: is the sample Western? Leave empty when unclear.
0 - not: not a Western sample
1 - Western: Western country or population A boolean/derived coding: mark the sentence that states the underlying fact (the sample's Western status, or the country and region it comes from), not the code itself. Null when the paper does not make it clear. Options: 0, 1. [role: weird_western]
* **WEIRD_Educated** — WEIRD - Educated: WEIRD-E: is the sample highly educated? Leave empty when unclear.
0 - not: not education-heavy
1 - Educated/high-education: university-heavy or highly educated A boolean/derived coding: mark the sentence that states the underlying fact (the sample's education level, or the country and region it comes from), not the code itself. Null when the paper does not make it clear. Options: 0, 1. [role: weird_educated]
* **WEIRD_Industrialized** — WEIRD - Industrialized: WEIRD-I: industrialized economy? Leave empty when unclear.
0 - not: not industrialized
1 - Industrialized: industrialized economy A boolean/derived coding: mark the sentence that states the underlying fact (the sample's industrialized status, or the country and region it comes from), not the code itself. Null when the paper does not make it clear. Options: 0, 1. [role: weird_industrialized]
* **WEIRD_Rich** — WEIRD - Rich: WEIRD-R: rich / high-income? Leave empty when unclear.
0 - not: not high-income
1 - Rich/high-income: rich economy A boolean/derived coding: mark the sentence that states the underlying fact (the sample's income status, or the country and region it comes from), not the code itself. Null when the paper does not make it clear. Options: 0, 1. [role: weird_rich]
* **WEIRD_Democratic** — WEIRD - Democratic: WEIRD-D: democratic political system? Leave empty when unclear.
0 - not: not democratic
1 - Democratic: democratic system A boolean/derived coding: mark the sentence that states the underlying fact (the sample's democratic status, or the country and region it comes from), not the code itself. Null when the paper does not make it clear. Options: 0, 1. [role: weird_democratic]
* **Setting**: Where the study ran.
1 - Lab: controlled laboratory setting
2 - Field: real-world setting
3 - Classroom: school or university class
5 - Online: a web-hosted survey or experiment, however people were recruited (also a paid panel)
6 - Simulated field: mock feed/site inside the study
7 - Other: say which in the notes Mark the sentence or the method section that states where the study ran: 1 lab, 2 field, 3 classroom, 5 online (wherever the participants were recruited, also a paid panel), 6 simulated field, 7 other. Options: 1, 2, 3, 5, 6, 7. Where to look: online, laboratory, classroom, field. [role: setting]

### Sample detail

* **N_Reported_Per_Condition** — N Reported Per Condition: Does the paper print the per-condition sample sizes?
0 - not reported (must be inferred): sizes must be derived from the total N
1 - cell sizes explicitly reported: every condition's n is printed 1 = the paper reports the cell size of every condition explicitly, 0 = the cell sizes must be inferred, null = unclear. When you set 0, say in Rationale_Notes how the cell sizes were obtained. Options: 0, 1. [role: n_reported_per_condition]
* **N_Inference_Method** — N Inference Method: How the per-condition sample sizes were obtained.
1 - Reported: cell sizes printed as-is
2 - Equal split of total N: assumed n = N / arms
3 - Other (say how in the Rationale Notes): any other derivation - state it in Rationale Notes 1 = the cell sizes are reported, 2 = an equal split of the total N was assumed, 3 = another derivation - then specify it in Rationale_Notes. Options: 1, 2, 3. [role: n_inference_method]
* **Age_SD** — Age SD: Standard deviation of age, or null. A table-based numeric field: mark the table cell/row that reports the SD of age; null when the paper reports only the mean. [role: age_sd]
* **Age_Reported_As** — Age Reported As: How the paper reports age.
1 - Mean/SD: mean with standard deviation
2 - Median/Range: median and/or range
3 - Categorical band: age brackets (e.g. 18-25)
4 - Not reported: no age information 1 = mean/SD, 2 = median/range, 3 = categorical band, 4 = not reported. This field says how the paper reports age; Age_Mean and Age_SD carry the numbers. Options: 1, 2, 3, 4. [role: age_reported_as]
* **Gender_Reported_As** — Gender Reported As: How the paper reports gender.
1 - Percentages: shares per gender
2 - Counts: numbers per gender
3 - Not reported: no gender breakdown 1 = the paper reports percentages, 2 = counts, 3 = not reported. Gender_Ratio carries the numbers. Options: 1, 2, 3. [role: gender_reported_as]
* **Covariates**: Retired from hand coding (owner decision, 2026-11-19): coded in 0 of 1,272 records and hidden from the coder form (scheme coder.form=hide); nothing writes it any more. The field stays declared so already-stored values keep validating. Array of objects listing variables controlled for, [{"covariate": string, "dv_name": string, "r_val": number|null}]. Empty array if none. A list-valued field: mark a passage that supports the listed values - one entry per variable the paper controlled for, with the DV it belongs to and the reported correlation when the paper gives one. Empty array if the paper controls for nothing. [role: covariates]
* **Sample_Region** — Sample Region: Region/description when Country is not applicable (e.g. "international English-speaking", "Sub-Saharan Africa"). A free-text field: write the region or description the paper gives where a country does not apply (e.g. 'international English-speaking', 'Sub-Saharan Africa'). Leave it empty when the paper does not report one - never invent a value. [role: sample_region]

### Open Science & Design

* **dataset_availability_status** — Dataset Availability Status: Are the study data public?
1 - Open URL: direct download link given
2 - Upon request: available on request only
3 - Not available: no data access
4 - Not stated: the paper says nothing 1 = the paper gives an open URL, 2 = the data are available on request, 3 = the data are not available, 4 = not stated. An absence coding: for 4, mark the nearest relevant statement and say in Rationale_Notes that the paper contains no explicit statement. Options: 1, 2, 3, 4. [role: dataset_availability]
* **data_url** — Data URL: Direct URL to the dataset, or null. A free-text field: copy the direct URL to the dataset exactly as the paper prints it. Leave it empty when there is none - never reconstruct a URL. [role: dataset_url]
* **data_repository** — Data Repository: Repository name/ID (e.g. OSF ujwy3, Dryad, Zenodo), or null. A free-text field: name the repository and, where the paper gives one, its identifier (e.g. 'OSF ujwy3', 'Dryad', 'Zenodo'). Leave it empty when the paper names no repository. [role: data_repository]
* **data_available** — Data Available (derived): Derived, not paper-coded: 1 when a harmonized participant-level dataset exists in `Datasets/<Study Key>/`, else 0. Populated by the reanalysis / analysis-suite scripts (`Scripts/suite_common.py:_data_available_map`). Not paper-coded: the pipeline sets this to 1 when a harmonized participant-level dataset exists in `Datasets/<Study Key>/` and to 0 otherwise. Leave it empty when you code. [role: data_available]
* **code_available** — Code Available: Is analysis code available? Leave empty when not stated.
0 - not: no code offered
1 - analysis code available: code is shared 1 = the paper offers analysis code, 0 = it does not, null = not stated. A boolean/derived coding: mark the sentence that states the underlying fact (the availability statement, a repository link or the open-science badge). Options: 0, 1. [role: code_available]
* **preregistration_status** — Preregistration Status: Was the analysis preregistered?
1 - None: no preregistration
2 - Registered (no URL given): registered, no link printed
3 - Registered (URL given): registered with a link 1 = no preregistration, 2 = registered but no URL given, 3 = registered with a URL. An absence coding: for 1, mark the nearest relevant statement (e.g. the open-science statement) and say in Rationale_Notes that the paper contains no explicit statement of a preregistration. Options: 1, 2, 3. [role: preregistration_status]
* **preregistration_url** — Preregistration URL: URL of the preregistration, or null. Copy the preregistration URL exactly as the paper prints it. Leave it empty when the paper registers without a URL (preregistration_status = 2) or does not register at all. Code only if preregistration_status equals 3. [role: preregistration_url]
* **ethics** — Ethics Approval: How is ethics approval reported?
0 - No mention: nothing said
1 - Mentioned: approval stated
2 - Institution named: the board/committee is named
3 - Institution and protocol number: full approval details 0 = the paper does not mention ethics, 1 = it mentions ethics approval, 2 = it names the institution, 3 = it gives the institution and the protocol number. Mark the sentence (or the ethics-approval footnote) that states it. Options: 0, 1, 2, 3. [role: ethics]
* **consent_reported** — Consent Reported: Was informed consent reported? Leave empty when not stated.
0 - not: consent not reported
1 - informed consent reported: consent was obtained 1 = the paper reports that informed consent was obtained, 0 = it does not, null = not stated. A boolean/derived coding: mark the sentence that states the underlying fact (the consent sentence in the participants or ethics section). Options: 0, 1. [role: consent_reported]
* **n_arms** — Number of Arms: Number of independent experimental groups/conditions. Count the independent experimental groups/conditions the experiment has, including the control arm. The number decides how many eligible primary contrasts the experiment can carry - one per intervention arm against the shared no-intervention control. [role: n_arms]
* **design_factors** — Design Factors: Array of manipulated factors, e.g. ["inoculation", "misinformation"] or ["credibility_badge", "social_norm"]. A list-valued field: mark a passage that supports the listed values - one string per manipulated factor, e.g. ['inoculation', 'misinformation']. Empty array when the design is single-factor. [role: design_factors]
* **factor_levels** — Factor Levels: Array of objects, [{"factor": string, "levels": [string]}]. A list-valued field: mark a passage that supports the listed values - one entry per factor with its levels, e.g. [{'factor': 'inoculation', 'levels': ['yes', 'no']}]. Code only if design_factors has a value. [role: factor_levels]
* **within_between** — Within/Between: How were participants allocated?
1 - Between-subjects: each person sees one condition
2 - Within-subjects: every person sees all conditions
3 - Mixed: both between and within factors 1 = between-subjects, 2 = within-subjects, 3 = mixed. Mark the sentence that states how participants were allocated. Options: 1, 2, 3. Where to look: between-subjects, within-subjects. [role: design]
* **randomisation** — Randomisation: How participants were assigned to the arms.
individual - participants were randomly assigned
cluster - clusters (classes, schools, sites, regions) were randomly assigned
quasi_experimental - assignment was not random (existing groups, matched or natural comparison groups, a policy)
self_selected - participants chose or opted into an arm
not_reported - the paper does not say
Empty = not coded. quasi_experimental and self_selected are the non-randomised designs: kept in every pool, a moderator, and left out of one sensitivity analysis. How participants were assigned to the arms: individual (participants randomly assigned), cluster (classes, schools, sites or regions randomly assigned), quasi_experimental (assignment was not random: existing groups, matched or natural comparison groups, a policy), self_selected (participants chose or opted into the arm), not_reported (the paper does not say). Mark the sentence that states it. Leave the field empty when you have not read it - never infer a value from the design alone. Options: individual (Individual randomisation), cluster (Cluster randomisation), quasi_experimental (Quasi-experimental), self_selected (Self-selected), not_reported (Not reported). [role: randomisation]
* **quality_concern** — Quality concern: A doubt about the study's data or reporting that does not change the coding (an expression of concern, a retraction notice, inconsistent printed statistics, a dataset that does not reproduce the paper). Write what the concern is. Empty = none noted. The study stays in every pool; the sensitivity analysis 'without studies with a quality concern' leaves out the studies that carry any text here. Leave empty unless the paper, its data or a notice raise a doubt that the coding cannot express: an expression of concern or retraction, printed statistics that contradict each other, a dataset that does not reproduce the paper. Write what the concern is, in one sentence. The study stays in every pool; it is left out only of the sensitivity analysis 'without studies with a quality concern'. [role: quality_concern]
* **unit_of_analysis** — Unit of Analysis: The unit the analysis treats as one observation.
1 - Participant: person-level
2 - Item/headline: stimulus-level
3 - Dyad/group: pair- or group-level
4 - Other: say which 1 = participant, 2 = item/headline, 3 = dyad/group, 4 = other. Mark the sentence that states the unit the analysis treats as the observation - and set 2 when the paper analyses headlines or claims as the data points. Options: 1, 2, 3, 4. Where to look: participants, items. [role: unit_of_analysis]
* **clustering** — Clustering: Clustering/random effects structure, e.g. "standard errors clustered by post", or null. A free-text field: write the clustering/random-effects structure the paper uses, e.g. 'standard errors clustered by post'. Leave it empty when the paper does not state one - never invent a value. [role: clustering]
* **control_group_type** — Control Group Type: What does the control arm receive?
1 - No-treatment/Passive: nothing or a neutral task
2 - Placebo (unrelated content): filler content, no intervention
3 - Active (alternative intervention): a different intervention
4 - Waitlist: the intervention comes later
5 - Misinformation-only: misinformation with no counter-content
6 - Other: say which 1 = no-treatment/passive, 2 = placebo (unrelated content), 3 = active (alternative intervention), 4 = waitlist, 5 = misinformation-only, 6 = other. Mark the sentence that describes the control arm. A contrast is eligible_primary = 1 only when this control receives no misinformation intervention of its own. Options: 1, 2, 3, 4, 5, 6. Where to look: control group, placebo, comparison. [role: control_group_type]
* **Fully_Within** — Fully within (single arm): True when no group went without the intervention but the same people were measured before and after it. Left out of every pooled result by default; the switch 'Include fully-within studies' brings it in. Set it true when no group went without the misinformation intervention AND the same outcome was measured before and after it in the same people: one group, or several groups that all got an intervention. Then leave Fulltext_Exclusion_Criterion empty (it is not C2) and code each arm's change as contrast_type = 4 (timepoints post and pre) with eligible_primary = 1. Fully-within studies are left out of every pooled result by default and come in with the switch 'Include fully-within studies'. Without a measurement before the intervention the study is C2, not fully within. A single group that also judged items without the intervention has a within-person control and is not fully within. Record the design fact in Rationale_Notes. [role: fully_within]

### Intervention

* **Intervention_Type** — Intervention Type: The intervention families this experiment delivers (choose all; multi-type experiments are allowed).
inoculation - Inoculation: preemptive warning plus refutation builds resistance
prebunking_warning - Prebunking / warning: a brief warning shown before or beside content
lateral_reading - Lateral reading: leave the page, check the source elsewhere
credibility_labels - Source-credibility labels: trust badges or ratings on sources
media_literacy_tips - Media-literacy tips: short tips for spotting false content
fact_checking_training - Fact-checking training: a taught fact-checking workflow
openmindedness_intervention - Open-mindedness training: actively open-minded thinking, consider-the-opposite
debunking_and_rebuttals - Debunking / rebuttal: a correction shown after exposure
community_correction - Community correction: peer or community notes and flags
accuracy_prompts - Accuracy prompt: a nudge to think about accuracy
friction - Friction: an extra step or pause before sharing
social_norms - Social norms: descriptive or injunctive norm messages
platform_exposure_reduction - Platform exposure reduction: downranking, removal or deplatforming
other - Other: say what in Intervention Type Detail A list-valued field: mark a passage that supports the listed values - one code per intervention the experiment delivers; a multi-type experiment is allowed. When the paper separates the components, keep the `Interventions[]` arms explicit and bind every DV to its arm with `Intervention_ID`. Options: inoculation, prebunking_warning, lateral_reading, credibility_labels, media_literacy_tips, fact_checking_training, openmindedness_intervention, debunking_and_rebuttals, community_correction, accuracy_prompts, friction, social_norms, platform_exposure_reduction, other. Where to look: intervention, training, treatment. [role: intervention_type]
* **Intervention_Type_Detail** — Intervention Type Detail: REQUIRED when Intervention_Type includes "other"; specify the combined/specific approach. Otherwise null. REQUIRED when Intervention_Type includes 'other': write the combined or specific approach the paper used. Otherwise leave it empty. Code only if Intervention_Type includes other. [role: intervention_detail]
* **Intervention_Topic** — Intervention Topic: Topic or domain of the intervention (e.g. vaccines, climate change), or null. A free-text field: write the topic or domain the intervention addressed (e.g. vaccines, climate change). Leave it empty when the paper does not report one - never invent a value. [role: intervention_topic]
* **Intervention_Duration** — Intervention Duration (minutes): Numeric duration of the intervention in minutes, or null. A table-based numeric field: mark the sentence or table cell that reports the exposure time in minutes. Leave it null when the paper does not state a duration. Where to look: minutes, duration, session. [role: intervention_duration]
* **Modality**: How the intervention is delivered.
1 - Text: reading material
2 - Video: video clip or lecture
3 - Game/Gamified: game or interactive module
4 - Mixed: more than one modality
5 - Other (specify in detail/notes): say which
6 - Personal training: in-person training session 1 = text, 2 = video, 3 = game/gamified, 4 = mixed, 5 = other (say which in the notes), 6 = personal training. Mark the method-section sentence that describes the delivery channel. Options: 1, 2, 3, 4, 5, 6. Where to look: video, game. [role: modality]
* **Exposure_Schedule** — Exposure Schedule: How exposure to the intervention is scheduled.
1 - Single massed session: once, in one block
2 - Spaced (multiple continuous sessions): repeated over days
3 - Boosted (delayed follow-up session): an extra later session 1 = a single massed session, 2 = spaced over several continuous sessions, 3 = boosted (a delayed follow-up session). Mark the procedure-section sentence that describes the schedule. Options: 1, 2, 3. [role: exposure_schedule]
* **Attention_Cues** — Attention Cues: Cues that hold attention to the message (choose all).
Visual Signaling/Highlighting: content marked up or highlighted
Explicit Ignore Instructions: told to ignore the distractor
Physiological/Emotional Focus: bodily or emotional engagement cues A list-valued field: mark a passage that supports the listed values - every cue the intervention used to hold attention: visual signalling/highlighting, explicit ignore instructions, physiological/emotional focus. Where to look: attention, warning. [role: attention_cues]

### Instruction & Learning

* **Pedagogy_Type** — Pedagogy Type: Teaching approach of the intervention.
1 - Direct Instruction: learners are told how to evaluate
2 - Guided Inquiry: guided discovery with prompts
3 - Co-created/Collaborative: learners produce the answers together 1 = direct instruction, 2 = guided inquiry, 3 = co-created/collaborative. Mark the procedure sentence that describes how the material was taught. Options: 1, 2, 3. [role: pedagogy_type]
* **Instructor_Type** — Instructor Type: Who delivers the intervention.
1 - Researcher: a study team member
2 - Teacher: a school or university teacher
3 - Peer: a fellow student or participant
4 - Computer: software delivers it
5 - Anthropomorphic Agent: a character, robot or AI persona
6 - Other: say who 1 = researcher, 2 = teacher, 3 = peer, 4 = computer, 5 = anthropomorphic agent, 6 = other. Mark the sentence that names who delivered the intervention. Options: 1, 2, 3, 4, 5, 6. [role: instructor_type]
* **Feedback_Mechanics** — Feedback Mechanics: Does practice give feedback?
0 - None: no feedback
1 - Knowledge of Results (correct/incorrect): right/wrong only
2 - Elaborated (explanation): why the answer is right
3 - Forced Mastery: repeat until a criterion is met 0 = none, 1 = knowledge of results (correct/incorrect), 2 = elaborated (an explanation), 3 = forced mastery. Mark the procedure sentence that describes the feedback given during the intervention. Options: 0, 1, 2, 3. [role: feedback_mechanics]
* **Affective_Design** — Affective Design: Emotional design of the material.
0 - Neutral: no emotional framing
1 - Intentional Negative Trigger: fear or threat deliberately evoked
2 - Humor/Positive Reinforcement: humor or warmth 0 = neutral, 1 = intentional negative trigger, 2 = humour/positive reinforcement. Mark the sentence that describes the affective framing of the intervention. Options: 0, 1, 2. [role: affective_design]
* **Media_Support** — Media Support: Media that carry the intervention (choose all).
Visual aids: charts or infographics
Video: moving footage
Audio: sound only
Text: written material
Interactive/gamified: clickable or game-like
Model teaching: demonstration by a model
Physical materials: handouts or posters
Other: say which A list-valued field: mark a passage that supports the listed values - the media supports the intervention used, e.g. ['Model teaching', 'Visual aids']. [role: media_support]
* **Comm_Strategies** — Communication Strategies: How the intervention communicates (choose all).
Sketching/narrative: drawn or story-based retelling
Verbal labelling: naming the techniques aloud
Interview techniques: question-and-answer practice
Group discussion: shared deliberation
Debate: structured pro versus con
Other: say which A list-valued field: mark a passage that supports the listed values - the communication strategies used, e.g. ['Interview techniques', 'Sketching/narrative', 'Verbal labelling']. [role: comm_strategies]
* **ICAP_Role** — ICAP Role: Learner engagement mode (ICAP).
1 - Passive: receives only
2 - Active: does something with the material
3 - Constructive: generates new content
4 - Interactive: co-creates with others 1 = passive, 2 = active, 3 = constructive, 4 = interactive. Mark the sentence that describes how far the intervention made the learner engage with the material. Options: 1, 2, 3, 4. [role: icap_role]
* **Social_Context** — Social Context: Social setting of the intervention.
1 - Individual: done alone
2 - Prosocial: cooperative
3 - Competitive: contest framing 1 = individual, 2 = prosocial, 3 = competitive. Mark the sentence that describes whether the intervention was done alone, in a prosocial setting or in a competitive one. Options: 1, 2, 3. [role: social_context]
* **Retrieval_Practice** — Retrieval Practice: Do learners retrieve the material from memory?
0 - Absent: no retrieval
1 - Present: recall is practised 0 = absent, 1 = present. Mark the procedure sentence that shows whether the intervention made learners retrieve the material (e.g. practice tests, recall prompts). Options: 0, 1. [role: retrieval_practice]
* **Contrasting_Cases** — Contrasting Cases: Are manipulative and neutral examples contrasted?
0 - No: no contrast
1 - Yes (manipulative vs. neutral examples): the two kinds are shown side by side 0 = no, 1 = yes - the intervention contrasted manipulative with neutral examples. Mark the passage that shows the contrast. Options: 0, 1. [role: contrasting_cases]
* **Concept_Labeling** — Concept Labeling: Is the manipulation concept named?
0 - Implicit: techniques not named
1 - Explicit: the concept is labelled 0 = implicit, 1 = explicit. Mark the passage that shows whether the intervention named the concept explicitly. Options: 0, 1. [role: concept_labeling]
* **Interleaving**: Is practice mixed or blocked?
0 - Blocked: one type at a time
1 - Interleaved: types mixed together 0 = blocked, 1 = interleaved. Mark the passage that shows whether the material or the practice was mixed or blocked. Options: 0, 1. [role: interleaving]
* **Practice_Strategy** — Practice Strategy: Practice formats used (choose all).
Recall tests: retrieval quizzes
Easy-to-hard sequencing: difficulty ramps up
Classification/sorting: sorting items into types
Compare-and-contrast: side-by-side comparison
Self-explanation/reflection: explain your own answer
Guided practice: scaffolded exercises
Feedback-based practice: practice driven by feedback
Media production: making media oneself
Other: say which A list-valued field: mark a passage that supports the listed values - the practice strategies used, e.g. ['Recall tests', 'Easy-to-hard sequencing']. [role: practice_strategy]
* **Self_Efficacy** — Self-Efficacy Support: Is learner confidence explicitly supported?
0 - No: no support
1 - Yes (explicit support/indicators): mastery feedback or efficacy prompts 0 = no, 1 = yes - the intervention explicitly supported self-efficacy (e.g. mastery feedback, efficacy statements). Mark the passage that shows it. Options: 0, 1. [role: self_efficacy]

### Stimuli

* **Synthetic** — Synthetic Stimuli: Are the stimuli fabricated for the study?
1 - Synthetic: made up for the study
2 - Real: real published content
3 - Mixed: both kinds 1 = synthetic stimuli, 2 = real stimuli, 3 = mixed. Mark the method sentence that says how the stimuli were made. Options: 1, 2, 3. Where to look: synthet, real. [role: synthetic]
* **Stimuli** — Stimuli Type: What the stimuli are.
1 - Headlines: headline-style posts
2 - Claims: standalone claims
3 - Source: source information alone
4 - Headline+Claim: both
5 - Claim+Source: both
6 - Headline+Source: both
7 - Video: video stimuli
8 - Images: picture stimuli
9 - Other: say which 1 = headlines, 2 = claims, 3 = source, 4 = headline+claim, 5 = claim+source, 6 = headline+source, 7 = video, 8 = images, 9 = other. Mark the stimuli-section sentence (or the table heading) that names the material. Options: 1, 2, 3, 4, 5, 6, 7, 8, 9. Where to look: headlines, claims, stimuli. [role: stimuli]
* **Stimuli_Topic** — Stimuli Topic: Topic or domain of the stimuli, or null. A free-text field: write the topic or domain of the stimuli, e.g. vaccines, climate change. Leave it empty when the paper does not report one - never invent a value. [role: stimuli_topic]
* **paradigm** — Research paradigm: The kind of misinformation research the experiment belongs to.
news_misinformation - headlines, posts or claims about the news and politics
eyewitness_misinformation - the eyewitness / false-memory paradigm: post-event misinformation about a witnessed event, tested on a memory test
health_misinformation - health claims and health communication
other - none of these
Empty = not coded; it is its own level in the analyses (never read as news). The kind of misinformation research the experiment belongs to: news_misinformation (headlines, posts, claims about the news and politics), eyewitness_misinformation (the eyewitness / false-memory paradigm: post-event misinformation about a witnessed event, tested on a memory test), health_misinformation (health claims and health communication), other. Leave the field empty when you have not read the paper - an empty field is its own level in the analyses and is never taken for news. Options: news_misinformation (News misinformation), eyewitness_misinformation (Eyewitness misinformation), health_misinformation (Health misinformation), other. [role: paradigm]

## Intervention modules

A module block applies when the record's intervention type routes to it. Fill only the block that applies.

_Psychological Inoculation / Prebunking applies when Intervention_Type is one of: inoculation._

### Psychological Inoculation / Prebunking

* **Inoculation_Target** — Inoculation Target: What the inoculation teaches resistance to.
1 - Fact-based: defends specific facts
2 - Technique-based: exposes manipulation techniques
3 - Logic-based: teaches the general logic of manipulation 1 = fact-based, 2 = technique-based, 3 = logic-based. Mark the sentence that describes what the inoculation taught. Options: 1, 2, 3.
* **Threat_Warning** — Threat Warning: Does the message forewarn a threat (a manipulation risk)?
0 - Absent: no threat
1 - Implicit: subtly raised
2 - Explicit forewarning: openly stated up front 0 = absent, 1 = implicit, 2 = explicit forewarning. Mark the sentence that shows whether a threat was signalled. Options: 0, 1, 2.
* **Manipulation_Strategy** — Manipulation Strategies: Verbatim list of techniques refuted, e.g. ["Ad Hominem", "False Cause", "Bandwagon", "Emotional storytelling", "Fake experts", "Naturalistic fallacy", "Conspiracy theories", "False balance"]. A list-valued field: mark a passage that supports the listed values - the techniques the inoculation refuted, verbatim, e.g. ['Ad Hominem', 'False Cause'].
* **Active_vs_Passive** — Active vs Passive: How the inoculation is experienced.
1 - Passive inoculation (text reading, video viewing): read or watch only
2 - Active inoculation (gamified interactive roleplay): play a role
3 - Mixed: both 1 = passive inoculation (reading a text, watching a video), 2 = active (gamified, interactive role-play), 3 = mixed. Mark the procedure-section sentence. Options: 1, 2, 3.
* **Perspective_Taking** — Perspective Taking: Whose perspective the learner takes.
0 - None/neutral: no role
1 - Defender perspective: the reader protecting themselves
2 - Misinformation creator/evil perspective (e.g. Bad News game): play the manipulator
3 - Both: both perspectives 0 = none/neutral, 1 = defender perspective, 2 = misinformation-creator/evil perspective (e.g. the Bad News game), 3 = both. Options: 0, 1, 2, 3.
* **Technique_Count** — Number of Techniques: Number of manipulation techniques explicitly taught/refuted, or null. The number of manipulation techniques explicitly taught or refuted; null when the paper does not enumerate them.
* **Technique_Taxonomy** — Standardized Technique Taxonomy: Standardised technique names (choose all).
emotional_manipulation - Emotional manipulation: plays on feelings
fake_experts - Fake experts: false authority invoked
conspiracy - Conspiracy: hidden-motive narrative
polarization - Polarization: us-versus-them framing
amplification - Amplification: reach inflated (bots, brigading)
trolling - Trolling: provocation for disruption
naturalistic_fallacy - Naturalistic fallacy: 'natural means good' reasoning
ad_hominem - Ad hominem: attacks the source, not the claim
false_dichotomy - False dichotomy: only two options offered
coherence_break - Coherence break: internal inconsistency exploited
discrediting - Discrediting: undermines credible sources
scapegoating - Scapegoating: blames one group
false_balance - False balance: fringe equals mainstream
conjunction_fallacy - Conjunction fallacy: plausible detail misleads
impersonation - Impersonation: pretends to be another outlet or person A list-valued field: mark a passage that supports the listed values - one standardized name per technique the inoculation refuted, e.g. ['emotional_manipulation', 'fake_experts']. Options: emotional_manipulation, fake_experts, conspiracy, polarization, amplification, trolling, naturalistic_fallacy, ad_hominem, false_dichotomy, coherence_break, discrediting, scapegoating, false_balance, conjunction_fallacy, impersonation.
* **Forewarning_Explicitness** — Forewarning Explicitness: How explicit the forewarning is.
0 - Absent: none
1 - Implicit: hinted
2 - Explicit: stated plainly 0 = absent, 1 = implicit, 2 = explicit. Mark the sentence that shows how explicitly the threat was forewarned. Options: 0, 1, 2.
* **Refutation_Present** — Refutation Present: Does the inoculation include a refutation?
0 - Threat forewarning only: a warning, no refutation
1 - Explicit refutation included: the falsehood is countered 1 = an explicit refutation was included, 0 = threat forewarning only, null = unclear. Mark the sentence that shows the refutation. Options: 0, 1.
* **Immunizing_Message_Length_Words** — Immunizing Message Length (words): Word count of the inoculation/immunizing text, or null. The word count of the inoculation/immunizing text; null when the paper does not report it. If you count the message the paper prints, say in Rationale_Notes that the value was counted rather than reported.
* **Booster_Session_Administered** — Booster Session Administered: Was a booster given later?
0 - No booster
1 - Booster administered at follow-up 0 = no booster, 1 = a booster was administered at follow-up. Mark the procedure-section sentence that names the booster session. Options: 0, 1.
* **Booster_Content** — Booster Content: Description of any delayed booster session content, or null. A free-text field: describe the content of the delayed booster session. Leave it empty when there was no booster - never invent a value. Code only if Booster_Session_Administered equals 1.
* **Longevity_Test_Delay_Days** — Follow-up Delay (Days): Days between inoculation and delayed post-test, or 0 if immediate only. The number of days between the inoculation and the delayed post-test; 0 when only an immediate test was run.

_Lateral Reading and Verification Strategies applies when Intervention_Type is one of: lateral_reading_and_verification, sourcing._

### Lateral Reading and Verification Strategies

* **Verification_Strategy_Type** — Strategy Taught: Verification heuristics taught (choose all).
lateral_reading - Lateral reading: open new tabs, check the source elsewhere
reverse_image_search - Reverse image search: look the image up
click_restraint - Click restraint: skim results before clicking
wikipedia_source_tracking - Wikipedia source tracking: follow the citations
original_context_tracing - Original context tracing: find the original post
source_credibility_check - Source credibility check: judge the outlet
fact_checking_site_use - Fact-checking site use: check a fact-checking site
CRAAP_checklist - CRAAP checklist: currency, relevance, authority, accuracy, purpose A list-valued field: mark a passage that supports the listed values - the verification heuristics taught, e.g. ['lateral_reading', 'click_restraint']. Options: lateral_reading, reverse_image_search, click_restraint, wikipedia_source_tracking, original_context_tracing, source_credibility_check, fact_checking_site_use, CRAAP_checklist.
* **Educational_Format** — Format of Instruction: Format of the instruction.
1 - Classroom curriculum/course modules (teacher modeling and guided practice)
2 - Short standalone instructional video
3 - Gamified interactive learning module
4 - Prompt/pop-up nudge during browsing
5 - Written guidelines/cheatsheet
6 - Self-guided web platform
7 - Other: say which 1 = classroom curriculum/course module, 2 = short standalone instructional video, 3 = gamified interactive module, 4 = prompt/pop-up nudge, 5 = written guidelines/cheatsheet, 6 = self-guided web platform, 7 = other. Options: 1, 2, 3, 4, 5, 6, 7.
* **Instructional_Duration_Minutes** — Instruction Duration (Minutes): Total exposure in minutes (or estimate for a curriculum). The total exposure in minutes; an estimate is allowed for a curriculum - say so, and say how large the estimate is, in Rationale_Notes.
* **Assessment_Paradigm** — Assessment Paradigm: How learning is assessed.
1 - Technique-adoption paradigm (authentic web evaluation with screen recording/digital trace)
2 - Controlled website credibility judgment task
3 - Self-reported verification-strategy usage
4 - Knowledge/skill assessment quiz 1 = technique-adoption paradigm (authentic web evaluation with screen recording or digital trace), 2 = controlled website-credibility judgment task, 3 = self-reported verification-strategy usage, 4 = knowledge/skill assessment quiz. Options: 1, 2, 3, 4.
* **Tracked_Behavioral_Indicators** — Tracked Web Navigation Behaviors: Tracked web navigation metrics (choose all).
opened_new_tabs - Opened new tabs: tab opens while evaluating
search_engine_queries - Search engine queries: searches issued
time_on_source_domain - Time on source domain: dwell time per domain
external_credibility_references - External credibility references: credibility sources opened A list-valued field: mark a passage that supports the listed values - the tracked metrics, e.g. ['opened_new_tabs', 'time_on_source_domain']. Options: opened_new_tabs, search_engine_queries, time_on_source_domain, external_credibility_references.
* **Target_Audience_Level** — Target Population: Who the training targets.
1 - Middle/high-school students
2 - College/university students
3 - General adult public
4 - Older adults
5 - Professionals (e.g. teachers, journalists) 1 = middle/high-school students, 2 = college/university students, 3 = general adult public, 4 = older adults, 5 = professionals (teachers, journalists). Options: 1, 2, 3, 4, 5.
* **Intervention_Source_Concept** — Source Concept: Which source-evaluation concept is taught.
1 - Sourcing: judge the source at hand
2 - Lateral Reading: leave the page, check the source elsewhere
3 - Both/Mixed: both concepts 1 = sourcing, 2 = lateral reading, 3 = both/mixed. Sourcing = leaving the text to assess the author/publisher via third-party sources; lateral reading = reading what other sources say about the source. Options: 1, 2, 3.
* **Search_Task** — Search Task: Description of the search/evaluation task participants completed, or null. A free-text field: describe the search/evaluation task participants completed. Leave it empty when the paper does not report one - never invent a value.
* **Training_Strategies** — Training Strategies: Training strategies used (choose all).
Explicit strategy instruction: the strategy is taught directly
Modeling/demonstration: shown an example
Scaffolded practice: guided exercises
Feedback: answers get a response
Group discussion: talked through together A list-valued field: mark a passage that supports the listed values - the training strategies used, e.g. ['Explicit strategy instruction', 'Modeling/demonstration'].
* **Human_Trainer** — Human Trainer: Who delivers the training.
1 - Researcher
2 - Teacher
3 - Peer
4 - Computer/AI
5 - Other: say who 1 = researcher, 2 = teacher, 3 = peer, 4 = computer/AI, 5 = other. Mark the sentence that names who delivered the training. Options: 1, 2, 3, 4, 5.

_Media-Literacy Tips applies when Intervention_Type is one of: media_literacy_tips._

### Media-Literacy Tips

* **Tips_Content_Checklist** — Specific Tips Included: The tips actually delivered (choose all).
be_skeptical_of_headlines - Be skeptical of headlines
inspect_the_url - Inspect the URL
investigate_the_source - Investigate the source
watch_for_unusual_formatting - Watch for unusual formatting
check_the_photos_images - Check the photos/images
inspect_dates - Inspect dates
check_evidence_and_references - Check evidence and references
cross_check_other_reports - Cross-check other reports
check_if_satire - Check if it is satire
consider_the_source - Consider the source
look_for_expert_consensus - Look for expert consensus A list-valued field: mark a passage that supports the listed values - the tips actually delivered, e.g. ['be_skeptical_of_headlines', 'inspect_the_url']. Options: be_skeptical_of_headlines, inspect_the_url, investigate_the_source, watch_for_unusual_formatting, check_the_photos_images, inspect_dates, check_evidence_and_references, cross_check_other_reports, check_if_satire, consider_the_source, look_for_expert_consensus.
* **Delivery_Channel** — Delivery Channel: How the tips reach the user.
1 - Static graphic/infographic embedded in feed/survey
2 - Platform advertisement/sponsored post (e.g. Meta tips campaign)
3 - Text message/ WhatsApp micro-course
4 - Print pamphlet/flyer
5 - Short video clip
6 - Other: say which 1 = static graphic/infographic embedded in a feed or survey, 2 = platform advertisement/sponsored post, 3 = text message or WhatsApp micro-course, 4 = print pamphlet/flyer, 5 = short video clip, 6 = other. Options: 1, 2, 3, 4, 5, 6.
* **Exposure_Frequency** — Delivery Schedule: Delivery schedule of the tips.
1 - Single one-off exposure: seen once
2 - Multi-day repeated micro-lessons (e.g. 5-day SMS)
3 - Always-accessible sidebar/guide 1 = a single one-off exposure, 2 = multi-day repeated micro-lessons, 3 = an always-accessible sidebar/guide. Options: 1, 2, 3.
* **Geographic_Setting** — Geographic / Economic Context: Economic context of the deployment.
1 - Global North
2 - Global South
3 - Cross-national: both
4 - Other/unclear 1 = Global North, 2 = Global South, 3 = cross-national, 4 = other/unclear. Options: 1, 2, 3, 4.
* **Target_Sample_Literacy** — Target Sample Demographics: Who the tips target.
1 - General urban/internet users
2 - Rural / lower education and digital literacy population
3 - Mixed 1 = general urban/internet users, 2 = rural or lower-education and lower-digital-literacy population, 3 = mixed. Options: 1, 2, 3.
* **Discernment_vs_General_Skepticism** — Evaluated Discernment Effect: What the tips achieved.
1 - Selective discernment increased (lower belief/sharing of false, preserved belief of true)
2 - General skepticism induced (decreased belief in both true and false)
3 - No significant effect 1 = selective discernment increased (belief/sharing of false fell, belief of true preserved), 2 = general scepticism induced (belief in both true and false fell), 3 = no significant effect. Code it from the reported pattern, not from the authors' label. Options: 1, 2, 3.
* **Tip_Topic_Specific** — Topic-Specific vs General: Are the tips generic or topic-specific?
0 - Topic-specific tips: tied to one topic
1 - Generic/topic-agnostic tips: apply anywhere 1 = generic/topic-agnostic tips, 0 = topic-specific tips, null = unclear. Options: 0, 1.

_Fact-Checking Training applies when Intervention_Type is one of: fact_checking_training._

### Fact-Checking Training

* **Fact_Check_Strategy** — Strategy Taught: Fact-checking strategies taught (choose all).
claim_decomposition - Claim decomposition: break the claim into parts
search_operator_use - Search operator use: advanced search syntax
fact_checking_website_use - Fact-checking website use: consult a fact-checking site
reverse_image_search - Reverse image search: look the image up
original_context_tracing - Original context tracing: find the original post
SIFT - SIFT: stop, investigate, find, trace
evidence_tracing - Evidence tracing: follow the evidence
expert_consensus_lookup - Expert consensus lookup: check what experts say A list-valued field: mark a passage that supports the listed values - the fact-checking strategies taught, e.g. ['claim_decomposition', 'SIFT']. Options: claim_decomposition, search_operator_use, fact_checking_website_use, reverse_image_search, original_context_tracing, SIFT (SIFT (stop, investigate, find, trace)), evidence_tracing, expert_consensus_lookup.
* **Training_Focus** — Training Focus: What the verification targets.
1 - Claim/fact verification: the content itself
2 - Source verification: who published it
3 - Both claim and source
4 - Other: say which 1 = claim/fact verification, 2 = source verification, 3 = both claim and source, 4 = other. Options: 1, 2, 3, 4.
* **Training_Format** — Training Format: How the training is taught.
1 - Direct instruction: the workflow is told
2 - Modeling/demonstration: an example is shown
3 - Scaffolded practice with feedback: guided practice
4 - Gamified practice: game-like drills
5 - Self-directed materials: work alone
6 - Mixed 1 = direct instruction, 2 = modeling/demonstration, 3 = scaffolded practice with feedback, 4 = gamified practice, 5 = self-directed materials, 6 = mixed. Options: 1, 2, 3, 4, 5, 6.
* **Transfer_Task** — Transfer Task: Description of any novel-context transfer task, or null. A free-text field: describe any novel-context transfer task. Leave it empty when the paper reports none - never invent a value.
* **Feedback_Provided** — Feedback Provided: Is feedback given during practice?
0 - No
1 - Yes (corrective/elaborated feedback during practice) 1 = corrective/elaborated feedback was given during practice, 0 = no, null = unclear. Mark the procedure-section sentence that shows the feedback. Options: 0, 1.

_Open-Mindedness / Actively Open-Minded Thinking applies when Intervention_Type is one of: openmindedness_intervention._

### Open-Mindedness / Actively Open-Minded Thinking

* **Mechanism**: The open-mindedness mechanism used.
1 - Actively open-minded thinking (AOT) training
2 - Consider-the-opposite/ counterargument generation
3 - Perspective-taking induction
4 - Intellectual-humility training
5 - Values affirmation
6 - Reflection/ metacognitive prompt
7 - Other: say which 1 = actively open-minded thinking (AOT) training, 2 = consider-the-opposite/counterargument generation, 3 = perspective-taking induction, 4 = intellectual-humility training, 5 = values affirmation, 6 = reflection/metacognitive prompt, 7 = other. Options: 1, 2 (Consider-the-opposite/counterargument generation), 3, 4, 5, 6 (Reflection/metacognitive prompt), 7.
* **Target_Response** — Target Response: What the intervention tries to move.
1 - Belief updating/receptivity to correction
2 - Myside bias reduction
3 - Sharing behaviour
4 - Openness attitudes
5 - Multiple 1 = belief updating/receptivity to correction, 2 = myside-bias reduction, 3 = sharing behaviour, 4 = openness attitudes, 5 = multiple. Options: 1, 2, 3, 4, 5.
* **Session_Structure** — Session Structure: How the training is structured.
1 - Single brief exercise
2 - Multi-session training
3 - Integrated into curriculum
4 - Booster session 1 = a single brief exercise, 2 = multi-session training, 3 = integrated into the curriculum, 4 = a booster session. Options: 1, 2, 3, 4.
* **Delivered_Via** — Delivered Via: Delivery medium.
1 - Text exercise
2 - Video
3 - Interactive dialogue
4 - Group discussion
5 - Task/quiz
6 - Mixed 1 = text exercise, 2 = video, 3 = interactive dialogue, 4 = group discussion, 5 = task/quiz, 6 = mixed. Options: 1, 2, 3, 4, 5, 6.
* **Outcome_Measures** — Outcome Measures: Array, e.g. ["AOT scale", "receptiveness to opposing views", "belief accuracy", "sharing intentions"]. A list-valued field: mark a passage that supports the listed values - the outcome measures the paper reports, e.g. ['AOT scale', 'belief accuracy'].

_Debunking and Rebuttals applies when Intervention_Type is one of: debunking_and_rebuttals._

### Debunking and Rebuttals

* **Refutation_Type** — Refutation Strategy Type: What the rebuttal attacks.
1 - Topic rebuttal / factual debunking (correcting facts directly)
2 - Technique rebuttal (exposing rhetorical tactics/fallacies)
3 - Combined topic and technique rebuttal 1 = topic rebuttal (the facts corrected directly), 2 = technique rebuttal (rhetorical tactics exposed), 3 = combined topic and technique rebuttal. Options: 1, 2, 3.
* **Correction_Structure_Steps** — Four-Step Structure Compliance: Which of the four debunking steps are present (choose all).
fact_first_statement - Fact lead: state the truth first
salience_warning_pre_exposure - Warning before the misconception is repeated
misinformation_specification_and_flaw_explanation - Name the falsehood and explain its flaw
alternative_causal_explanation - Give an alternative explanation A list-valued field: mark a passage that supports the listed values - the debunking steps that are present, e.g. ['fact_first_statement', 'alternative_causal_explanation']. Options: fact_first_statement (Fact lead (truth first)), salience_warning_pre_exposure (Warning before repeating the myth), misinformation_specification_and_flaw_explanation (Name the myth and explain its flaw), alternative_causal_explanation.
* **Alternative_Causal_Explanation_Present** — Alternative Causal Explanation Present: Does the correction explain what really happened?
0 - Simple retraction/negation only: 'that is false' alone
1 - Explicit alternative causal model provided 1 = an explicit alternative causal model was provided, 0 = a simple retraction/negation only, null = unclear. Options: 0, 1.
* **Narrative_Format** — Correction Format: Form of the correction.
1 - Narrative correction (story/case-based)
2 - Non-narrative correction (factual/list-based)
3 - Visual/infographic 1 = narrative (story/case-based) correction, 2 = non-narrative (factual/list-based), 3 = visual/infographic. Options: 1, 2, 3.
* **Correction_Source** — Source of Debunking: Who delivers the debunk.
1 - Professional independent fact-checker
2 - Government/public-health institution
3 - Peer/social correction (user comment)
4 - Algorithmic/ platform system message
5 - Anonymous/unattributed source
6 - Trusted messenger (e.g. local health worker)
7 - Other: say who 1 = professional independent fact-checker, 2 = government/public-health institution, 3 = peer/social correction, 4 = algorithmic/platform system message, 5 = anonymous/unattributed source, 6 = trusted messenger, 7 = other. Mark the sentence that names who delivered the correction. Options: 1, 2, 3, 4 (Algorithmic/platform system message), 5, 6, 7.
* **Timing_Relative_to_Misinformation** — Timing of Correction: When the correction arrives.
1 - Immediate correction (same exposure instance)
2 - Delayed correction (subsequent session/turn)
3 - Pre-exposure rebuttal: before the misinformation 1 = immediate correction (the same exposure instance), 2 = delayed correction (a later session or turn), 3 = pre-exposure rebuttal. Options: 1, 2, 3.
* **Misinformation_Continued_Influence_Assessed** — Continued Influence Effect (CIE) Measured: Is the continued influence effect measured?
0 - No (isolated item belief/accuracy rating only)
1 - Yes (open-ended inferential reasoning/scenario comprehension) 1 = yes - the design assessed continued influence with open-ended inferential reasoning or scenario comprehension, 0 = no - only an isolated belief or accuracy item was measured. Options: 0, 1.
* **Repeated_Correction** — Repeated Correction: Is the correction repeated?
0 - No
1 - Yes (same correction delivered more than once) 1 = the same correction was delivered more than once, 0 = no, null = unclear. Options: 0, 1.
* **Threat_to_Worldview** — Identities/Worldviews Threat: Does the correction threaten an identity?
0 - No
1 - Yes (correction challenges a salient identity/worldview) 1 = the correction challenges a salient identity or worldview, 0 = no, null = unclear. Options: 0, 1.

_Community / Collective Correction applies when Intervention_Type is one of: community_correction._

### Community / Collective Correction

* **Crowd_Mechanism** — Crowd Mechanism: How the crowd corrects.
1 - Community notes/context annotations
2 - Peer comment correction
3 - Collective intelligence/judgment platform
4 - Crowd flagging/reporting
5 - Collective evaluation task
6 - Other: say which 1 = community notes/context annotations, 2 = peer comment correction, 3 = collective intelligence/judgment platform, 4 = crowd flagging/reporting, 5 = collective evaluation task, 6 = other. Options: 1, 2, 3, 4, 5, 6.
* **Visibility** — Correction Visibility: Who can see the correction.
1 - Visible to all users
2 - Visible only to a subgroup
3 - Collapsed/behind a click 1 = visible to all users, 2 = visible only to a subgroup, 3 = collapsed/behind a click, null = unclear. Options: 1, 2, 3.
* **Primary_Outcome** — Primary Outcome: The community platform's primary outcome.
1 - Belief accuracy
2 - Sharing/engagement
3 - Correction adoption
4 - Discernment
5 - Multiple 1 = belief accuracy, 2 = sharing/engagement, 3 = correction adoption, 4 = discernment, 5 = multiple. Options: 1, 2, 3, 4, 5.

_Source-Credibility Labels applies when Intervention_Type is one of: source_credibility_labels, warning_and_fact_checking_labels._

### Source-Credibility Labels

* **Rating_System** — Credibility System: The credibility rating shown.
1 - Continuous journalistic index (e.g. NewsGuard 0-100)
2 - Categorical/ color-coded badge (green trustworthy/red untrustworthy)
3 - Binary trust seal/warning shield
4 - Crowdsourced trust metric
5 - The Trust Project transparency indicators
6 - Other: say which 1 = continuous journalistic index (e.g. NewsGuard 0-100), 2 = categorical/colour-coded badge, 3 = binary trust seal or warning shield, 4 = crowdsourced trust metric, 5 = The Trust Project transparency indicators, 6 = other. Options: 1, 2 (Categorical/color-coded badge (green trustworthy/red untrustworthy)), 3, 4, 5, 6.
* **Unit_of_Evaluation** — Evaluated Unit: What the rating evaluates.
1 - Domain/news-outlet level
2 - Specific publication channel/page
3 - Individual author/journalist 1 = domain/news-outlet level, 2 = a specific publication channel or page, 3 = individual author/journalist. Options: 1, 2, 3.
* **Interface_Integration_Method** — Interface Integration Method: Where the label appears.
1 - Browser extension/add-on in natural browsing
2 - In-feed badge beside the headline
3 - Search-engine results page snippet label
4 - Survey experimental card overlay
5 - Other: say where 1 = browser extension/add-on in natural browsing, 2 = in-feed badge beside the headline, 3 = search-engine results snippet label, 4 = survey experimental card overlay, 5 = other. Options: 1, 2, 3, 4, 5.
* **Metric_Transparency_Degree** — Information Detail Provided: How much the rating explains.
1 - Simple badge/score only: no criteria shown
2 - Expandable nutrition label with specific criteria (transparency, corrections, ownership) 1 = a simple badge/score only, 2 = an expandable label with specific criteria (transparency, corrections, ownership). Options: 1, 2.
* **Information_Diet_Quality_Assessed** — Information Diet Quality Assessed: Is the quality of the information diet tracked?
0 - No (isolated headline evaluation only)
1 - Yes (tracked domain visits/exposure quality via digital trace) 1 = yes - the design tracked domain visits or exposure quality via a digital trace, 0 = no - an isolated headline evaluation only. Options: 0, 1.
* **Label_Provider** — Label Provider: Who produces the label.
1 - Independent rating org (NewsGuard/Trust Project)
2 - Platform
3 - Researchers
4 - Crowd
5 - Other: say who 1 = an independent rating organisation (NewsGuard/Trust Project), 2 = a platform, 3 = the researchers, 4 = a crowd, 5 = other. Options: 1, 2, 3, 4, 5.

_Warning and Fact-Checking Labels applies when Intervention_Type is one of: source_credibility_labels, warning_and_fact_checking_labels._

### Warning and Fact-Checking Labels

* **Label_Type** — Label Type: The label attached to content.
1 - General warning label (content may be disputed/inaccurate)
2 - Specific fact-checking label (fact-checker attribution + rating)
3 - Contextual information label (background without rating) 1 = general warning label, 2 = specific fact-checking label (fact-checker attribution plus a rating), 3 = contextual information label without a rating. Options: 1, 2, 3.
* **Rating_Granularity** — Veracity Rating Granularity: How fine the veracity rating is.
1 - Binary ('False'/'Disputed')
2 - Graded/multi-level (e.g. False, Partly False, Altered, Missing Context)
3 - Numeric scale 1 = binary ('False'/'Disputed'), 2 = graded/multi-level (e.g. False, Partly False, Altered, Missing Context), 3 = a numeric scale. Options: 1 (Binary ("False"/"Disputed")), 2, 3.
* **Display_Timing_and_Salience** — Display Mode: How the label is shown.
1 - In-line tag below/above headline
2 - Interstitial warning/obscuring overlay (click-through)
3 - Post-interaction warning (after share click) 1 = an in-line tag below/above the headline, 2 = an interstitial warning or obscuring overlay, 3 = a post-interaction warning after the share click. Options: 1, 2, 3.
* **Fact_Checker_Identity_Visible** — Fact-Checking Source Disclosed: Is the fact-checker named?
1 - Named independent fact-checker (PolitiFact, Snopes)
2 - Platform message ('Independent fact-checkers')
3 - Unspecified source 1 = a named independent fact-checker, 2 = a platform message ('Independent fact-checkers'), 3 = an unspecified source. Options: 1, 2 (Platform message ("Independent fact-checkers")), 3.
* **Implied_Truth_Effect_Tested** — Implied Truth Effect Tested: Is the implied-truth effect tested?
0 - No (only labelled vs control)
1 - Yes (tested whether unlabelled false headlines gained spurious accuracy) 1 = yes - the design tested whether unlabelled false headlines gained spurious accuracy, 0 = no - only labelled vs control. Options: 0, 1.
* **Primary_Outcome_Variable** — Primary Evaluated Outcome: What the label study measures.
1 - Accuracy/veracity judgments
2 - Sharing intentions/click-to-share
3 - Belief in underlying claim
4 - Both accuracy and sharing 1 = accuracy/veracity judgments, 2 = sharing intentions / click-to-share, 3 = belief in the underlying claim, 4 = both accuracy and sharing. Options: 1, 2, 3, 4.
* **Audience** — Label Audience: Who the label targets.
1 - General users
2 - Targeted at sharers
3 - Targeted at consumers
4 - Both 1 = general users, 2 = targeted at sharers, 3 = targeted at consumers, 4 = both. Options: 1, 2, 3, 4.

_Accuracy Prompts applies when Intervention_Type is one of: accuracy_prompts._

### Accuracy Prompts

* **Prompt_Mechanism** — Prompt Mechanism: How accuracy is prompted.
1 - Direct headline accuracy evaluation (rate veracity of a single neutral/unrelated headline)
2 - Explicit prime/reminder (text prompt reminding user accuracy matters)
3 - Educational video/multimedia prime on the value of accurate information
4 - Passive accuracy salience banner/header
5 - Other prompt format: say which 1 = direct headline accuracy evaluation, 2 = an explicit prime/reminder, 3 = an educational video/multimedia prime, 4 = a passive accuracy-salience banner/header, 5 = other prompt format. Options: 1, 2, 3, 4, 5.
* **Evaluation_Item_Veracity** — Veracity of Prompt Item: Veracity of the prompt item.
1 - True
2 - False
3 - Neutral/non-political
4 - Both true and false shown 1 = true, 2 = false, 3 = neutral/non-political, 4 = both true and false shown, null = not applicable. Options: 1, 2, 3, 4.
* **Evaluation_Item_Political_Concordance** — Political Concordance of Prompt Headline: Political slant of the prompt headline.
1 - Politically concordant: matches the reader
2 - Politically discordant: opposes the reader
3 - Politically neutral/apolitical 1 = politically concordant, 2 = politically discordant, 3 = politically neutral/apolitical, null = not applicable. Options: 1, 2, 3.
* **Prompt_Timing** — Timing of Prompt: When the prompt appears.
1 - Prior to feed browsing task
2 - In-line during feed browsing (periodically)
3 - At immediate point of sharing decision 1 = before the feed-browsing task, 2 = in-line during feed browsing, 3 = at the immediate point of the sharing decision. Options: 1, 2, 3.
* **Delivery_Context** — Delivery Context: Where the prompt is delivered.
1 - Survey/lab simulation (headline-discernment paradigm)
2 - Social media platform direct message (field experiment, e.g. Twitter DM)
3 - Platform public feed/interstitial 1 = a survey/lab simulation (headline-discernment paradigm), 2 = a social-media platform direct message (field experiment), 3 = a platform public feed or interstitial. Options: 1, 2, 3.
* **Number_of_Prompts** — Prompt Repetition Count: Total number of accuracy prompts delivered during the experimental session. The total number of accuracy prompts delivered during the experimental session.
* **Evaluated_Headline_Domain** — Evaluated Content Domain: Array of content domains tested, e.g. ["politics", "covid-19", "climate_change", "general_science", "conspiracy"]. A list-valued field: mark a passage that supports the listed values - the content domains tested, e.g. ['politics', 'covid-19'].
* **Primary_Discernment_Metric** — Primary Discernment Metric: The headline discernment measure.
1 - Sharing discernment (Sharing True minus Sharing False)
2 - Accuracy discernment (Belief True minus Belief False)
3 - Raw false-sharing reduction only
4 - Quality score of shared domains (digital trace data) 1 = sharing discernment (sharing true minus sharing false), 2 = accuracy discernment (belief true minus belief false), 3 = raw false-sharing reduction only, 4 = quality score of the shared domains (digital-trace data). Options: 1, 2, 3, 4.

_Friction applies when Intervention_Type is one of: friction._

### Friction

* **Friction_Mechanism** — Friction Mechanism: The friction added.
1 - Read-before-sharing prompt (open/read article link)
2 - Pause-and-think reflection prompt
3 - Second-step confirmation modal (extra click)
4 - Cognitive justification requirement (write why true/false)
5 - Time delay constraint (mandatory wait timer)
6 - Other: say which 1 = read-before-sharing prompt, 2 = pause-and-think reflection prompt, 3 = second-step confirmation modal, 4 = cognitive justification requirement, 5 = time delay constraint, 6 = other. Options: 1, 2, 3, 4, 5, 6.
* **Friction_Modality** — Modal Interface Type: How blocking the friction is.
1 - Non-blocking warning/banner
2 - Blocking pop-up modal requiring user input
3 - Hard delay timer 1 = non-blocking warning/banner, 2 = a blocking pop-up modal requiring user input, 3 = a hard delay timer. Options: 1, 2, 3.
* **Target_Action** — Action Subject to Friction: Which action is slowed.
1 - Share/Retweet action
2 - Post creation/submission
3 - External link navigation
4 - Like/Upvote 1 = share/retweet action, 2 = post creation/submission, 3 = external link navigation, 4 = like/upvote. Options: 1, 2, 3, 4.
* **Content_Targeting_Rule** — Targeting Rule for Friction Trigger: Which content triggers the friction.
1 - Universal friction (all links/shares)
2 - Unopened-link trigger only
3 - Suspect/flagged content trigger only 1 = universal friction (all links/shares), 2 = an unopened-link trigger only, 3 = a suspect/flagged-content trigger only. Options: 1, 2, 3.
* **Primary_Behavioral_Outcome** — Primary Outcome Metric: What the friction study measures.
1 - Sharing intention (self-report)
2 - Observed platform sharing (digital trace)
3 - Link click-through/reading rate
4 - Sharing discernment (true vs. false sharing-rate delta) 1 = sharing intention (self-report), 2 = observed platform sharing (digital trace), 3 = link click-through/reading rate, 4 = sharing discernment (the true vs false sharing-rate delta). Options: 1, 2, 3, 4.
* **Friction_Disclosed** — Friction Disclosed to User: Is the friction explained to the user?
0 - No (silent friction)
1 - Yes (rationale shown) 1 = yes - the rationale was shown, 0 = silent friction, null = unclear. Options: 0, 1.

_Social Norms applies when Intervention_Type is one of: social_norms._

### Social Norms

* **Norm_Type** — Social Norm Type: The norm conveyed.
1 - Descriptive norm (what most people do)
2 - Injunctive norm (what is approved/disapproved)
3 - Dynamic norm (trending change in peer behaviour)
4 - Combined descriptive and injunctive 1 = descriptive norm (what most people do), 2 = injunctive norm (what is approved/disapproved), 3 = dynamic norm (a trending change in peer behaviour), 4 = combined descriptive and injunctive. Options: 1, 2, 3, 4.
* **Norm_Framing** — Normative Framing: Valence of the norm message.
1 - Positive/truth-promoting framing
2 - Negative/misinformation-discouraging framing 1 = positive/truth-promoting framing, 2 = negative/misinformation-discouraging framing. Options: 1, 2.
* **Reference_Group** — Reference Group Specified: The group the norm references.
1 - Broad platform peer group
2 - National/fellow-citizen group
3 - Ideological/in-group peers
4 - Unspecified/generic social consensus
5 - Local community 1 = a broad platform peer group, 2 = a national/fellow-citizen group, 3 = ideological in-group peers, 4 = unspecified/generic social consensus, 5 = a local community. Options: 1, 2, 3, 4, 5.
* **Delivery_Format** — Presentation Format: How the norm is shown.
1 - Statistical normative statement/banner
2 - Simulated social counter/ upvote ratio
3 - Peer comment feedback prompt
4 - Interactive norm elicitation task 1 = a statistical normative statement/banner, 2 = a simulated social counter or upvote ratio, 3 = a peer comment feedback prompt, 4 = an interactive norm elicitation task. Options: 1, 2 (Simulated social counter/upvote ratio), 3, 4.
* **Primary_Target_Variable** — Primary Behavioral / Cognitive Outcome: The outcome the norm moves.
1 - Sharing intentions
2 - Belief in misinformation
3 - Flagging/reporting suspicious content
4 - Discernment score 1 = sharing intentions, 2 = belief in misinformation, 3 = flagging/reporting suspicious content, 4 = a discernment score. Options: 1, 2, 3, 4.
* **Ingroup_Congruence** — In-group Congruence of Norm Source: Is the norm source in-group?
1 - Ideological in-group source
2 - Out-group/general source
3 - Not applicable 1 = an ideological in-group source, 2 = an out-group/general source, 3 = not applicable, null = unclear. Options: 1, 2, 3.

_Platform Exposure Reduction / Downranking applies when Intervention_Type is one of: platform_exposure_reduction._

### Platform Exposure Reduction / Downranking

* **Exposure_Mechanism** — Exposure Mechanism: How exposure is reduced.
1 - Downranking/demotion in feed or search
2 - Removal/deletion of content
3 - Deplatforming/account removal
4 - Reduced distribution/reach
5 - Warning interruption before exposure
6 - Other: say which 1 = downranking/demotion in feed or search, 2 = removal/deletion of content, 3 = deplatforming/account removal, 4 = reduced distribution/reach, 5 = a warning interruption before exposure, 6 = other. Options: 1, 2, 3, 4, 5, 6.
* **Platform**: Platform or system (e.g. "Facebook", "Instagram", "Search", "YouTube"), or null. A free-text field: name the platform or system, e.g. 'Facebook', 'Instagram', 'Search', 'YouTube'. Leave it empty when the paper does not name one - never invent a value.
* **Targeting_Rule** — Targeting Rule: What gets targeted.
1 - Untrustworthy sources/domains
2 - False content items
3 - Engagement/reach threshold
4 - Universal exposure limit
5 - Other: say which 1 = untrustworthy sources/domains, 2 = false content items, 3 = an engagement/reach threshold, 4 = a universal exposure limit, 5 = other. Options: 1, 2, 3, 4, 5.
* **Assignment_Level** — Assignment Level: How the reduction is assigned.
1 - User-level randomization
2 - Cluster/geography randomization
3 - Platform-wide policy
4 - Natural experiment
5 - Other: say which 1 = user-level randomization, 2 = cluster/geography randomization, 3 = a platform-wide policy, 4 = a natural experiment, 5 = other. Options: 1, 2, 3, 4, 5.
* **Content_Harm_Level** — Content Harm Level: How harmful the targeted content is.
1 - Low-quality/untrustworthy
2 - False/misleading
3 - Harmful
4 - Mixed 1 = low-quality/untrustworthy, 2 = false/misleading, 3 = harmful, 4 = mixed, null = unclear. Options: 1, 2, 3, 4.

### Generic Misinformation Intervention

* **Theory_Basis** — Theory Basis: Theory the intervention is based on (e.g. "inoculation theory", "elaboration likelihood", "motivated reasoning", "none stated"), or null. A free-text field: name the theory the intervention is based on (e.g. 'inoculation theory', 'elaboration likelihood', 'motivated reasoning') or write 'none stated'. Never invent a source.
* **Intervention_Delivery** — Intervention Delivery: How the intervention is taught.
1 - Direct Instruction: told how
2 - Interactive/Practice: learner practises
3 - Game-based: learner plays
4 - Other: say which 1 = direct instruction, 2 = interactive/practice, 3 = game-based, 4 = other. Options: 1, 2, 3, 4.
* **Message_Timing** — Message Timing: When the message meets the misinformation.
1 - Pre-exposure/prebunking: before it
2 - Concurrent: at the same time
3 - Post-exposure/debunking: after it
4 - Mixed 1 = pre-exposure/prebunking, 2 = concurrent, 3 = post-exposure/debunking, 4 = mixed. Options: 1, 2, 3, 4.
* **Correction_Scope** — Correction Scope: What the correction covers.
1 - Specific claim: one claim
2 - Technique/generalizable: a technique
3 - General/abstract: the general problem
4 - Other: say which 1 = a specific claim, 2 = technique/generalizable, 3 = general/abstract, 4 = other. Options: 1, 2, 3, 4.
* **Intervention_Components** — Intervention Components: Components the intervention combines (choose all).
Corrective information: the facts put right
Threat/forewarning: warned up front
Refutation: the falsehood countered
Technique exposure: manipulation tactics shown
Narrative/storytelling: told as a story
Discussion/interaction: talked through
Emotion induction/regulation: feelings steered
Source salience: who said it, made clear
Instruction: explicit teaching
Nudge: a small prompt
Feedback: a response to answers
Community messaging: peer-delivered message
Platform/exposure reduction: reach cut
Other: say which A list-valued field: mark a passage that supports the listed values - the components the intervention combined, e.g. ['Correction', 'Warning', 'Skills training'].

_Sourcing / Source Evaluation applies when Intervention_Type is one of: lateral_reading_and_verification, sourcing._

### Sourcing / Source Evaluation

* **Source_Eval_Strategy** — Source Evaluation Strategy: The strategy taught - e.g. "lateral reading", "click restraint", "source-checking", "fact-checking site use", "CRAAP". A free-text field: name the source-evaluation strategy taught, e.g. 'lateral reading', 'click restraint', 'CRAAP'. Leave it empty when the paper does not state one - never invent a value.
* **Assessment_Format** — Assessment Format: How source evaluation is measured.
1 - Quantitative rating scales
2 - Multiple-choice/forced-choice
3 - Open response/qualitative
4 - Mixed 1 = quantitative rating scales, 2 = multiple-choice/forced-choice, 3 = open response/qualitative, 4 = mixed. Options: 1, 2, 3, 4.

## Effect sizes (`DV_Metrics`)

One entry per inferential dependent variable (DV) and per reported group contrast, inside the array of the same name.

### DV_Metrics

* **dv_name** — Outcome name: Name/label of the dependent variable. Name the dependent variable as the paper names it, e.g. 'Accuracy (true minus false headlines)'. One row per distinct contrast x outcome x timepoint, so the name may repeat across rows; keep it recognisable. [role: dv_name]
* **dv_domain** — Domains: The outcome's domain (choose all).
technique_recognition - Technique recognition: spotting manipulation tactics
credibility - Credibility: perceived accuracy or credibility of claims/sources
sharing_intention - Sharing intention: willingness to share
search_behavior - Search behavior: information-seeking actions
attitude_policy - Attitude/policy: opinions or policy views
trust - Trust: trust in media or institutions
media_literacy_attitudes - Media-literacy attitudes: confidence in one's skills
critical_thinking - Critical thinking: general reasoning
other - Other: say which in the DV name Controlled list: technique_recognition, credibility, sharing_intention, search_behavior, attitude_policy, trust, media_literacy_attitudes, critical_thinking, other. Confidence in one's own judgement and other metacognition is not a core outcome: code domain 'other', outcome_scope 'transfer' and eligible_primary 0. A belief or accuracy outcome that is only measured with certainty ('truth discernment with certainty') is a credibility outcome (outcome_scope 'core'). The retired label 'affect' is read as 'other'. The domain decides dv_polarity: a credibility score is better when it is higher for TRUE news, a sharing score is worse when it is higher for FALSE news, and technique_recognition mixes the two - derive the polarity per DV, never per domain. Options: technique_recognition, credibility, sharing_intention, search_behavior, attitude_policy (Attitude / policy), trust, media_literacy_attitudes, critical_thinking, other. [role: dv_domain]
* **score_types** — Score types: How the score is computed (choose all). Which items it is based on (true, false, both) is the separate field 'Based on veracity'.
signal_detection_auc - SDT AUC: area under the ROC curve
signal_detection_d_prime - SDT d': sensitivity (zHit minus zFA)
signal_detection_c - SDT c: response bias
signal_detection_other - SDT other: another signal-detection index
dichotomous_accuracy - Dichotomous accuracy: 0/1 correct
continuous_accuracy - Continuous accuracy: graded accuracy
proportion - Proportion: a share of responses
proportion_difference - Proportion difference: difference of shares
behavioral_choice - Behavioral choice: an option chosen
count - Count: a number of instances
single_item - Single item: one item only
behavioral_intention - Behavioral intention: self-reported intent
change_score - Change score: post minus pre
other - Other: describe it in Discernment Defined As Controlled list: signal_detection_auc, signal_detection_d_prime, signal_detection_c, signal_detection_other, dichotomous_accuracy, continuous_accuracy, proportion, proportion_difference, behavioral_choice, other, count, single_item, behavioral_intention, change_score. They say how the score is computed. Which veracity it is based on is veracity_basis, never a score type (the old tokens separate_true, separate_false, separate_manipulative, separate_nonmanipulative, discernment_difference and composite are no longer chosen; stored ones stay readable). Options: signal_detection_auc, signal_detection_d_prime, signal_detection_c, signal_detection_other, dichotomous_accuracy, continuous_accuracy, proportion, proportion_difference, behavioral_choice, count, single_item, behavioral_intention, change_score, other. [role: score_types]
* **veracity_basis** — Based on veracity: Which stimuli the score is based on.
combined - true and false items together: a discernment difference, d' or AUC, an overall accuracy over both veracities
true_only - true items only
false_only - false items only (the misinformation items)
not_veracity - not based on veracity: a scale, an attitude, a behaviour
The computation (SDT, proportion, count, change score ...) stays in Score types. Empty = not judged yet: the row is read from its old score types. ONE question with three answers. combined = the score uses true AND false items together (a discernment difference, d' or AUC, an overall accuracy over both veracities). true_only / false_only = one veracity only (false_only for the misinformation items, whatever the paper calls them). not_veracity = the score does not depend on veracity: an ordinary scale, an attitude, a behaviour. A multi-item scale is not_veracity unless its items are all true or all false. One-sided scores (true_only / false_only) stand in for the combined index when a comparison has none; if the paper reports both a total and the two parts, code the total combined and the parts true_only / false_only (the parts are then not pooled beside the total). The veracity decides dv_polarity: a score that is higher for true news is better, a score that is higher for false news is worse. Options: combined (True and false combined), true_only (True only), false_only (False only), not_veracity. [role: veracity_basis]
* **discernment_defined_as** — How discernment is defined: How a difference/discernment score is computed, e.g. "manipulative minus non-manipulative", or null. Write how the difference/discernment score is computed, e.g. 'manipulative minus non-manipulative'. Null when the DV is not a difference score. The veracity of the two components decides the sign of dv_polarity. [role: discernment]
* **dv_polarity** — Better if: Direction of a good score (per DV, never assumed).
1 - higher score is better/protective: more discernment or accuracy
0 - higher score is worse: more misinformation belief or sharing
(empty = not applicable) 1 = higher is better/protective, 0 = higher is worse, null = not applicable. Derive it per DV, never assume it: more discernment, more credibility for TRUE news, LESS sharing of FALSE news and more analytic processing are better (1). A rating where higher means more belief in or sharing of false information is 0. The polarity depends on the domain and on the stimulus veracity, so read dv_domain and score_types before answering. Options: 0 (Lower score), 1. [role: polarity]
* **outcome_scope** — Outcome scope: Which outcome family this result measures.
core - misinformation susceptibility: belief, credibility or accuracy judgements, discernment, sharing of (mis)information, verification behaviour
transfer - related but peripheral: metacognition or confidence, attitudes or intentions the misinformation targets, media-literacy self-efficacy, related knowledge. Code Primary result 0, and use it only for a comparison that would otherwise qualify (intervention vs control, not a part of a total)
unrelated - not an outcome of the question: well-being, screen time, favourability, language skills, manipulation checks, mediators
(empty = not judged yet: the row counts as before) core = misinformation susceptibility (belief, credibility or accuracy judgements, discernment, sharing of (mis)information, verification behaviour). transfer = related but peripheral (metacognition or confidence, attitudes or intentions the misinformation targets, media-literacy self-efficacy, related knowledge): code eligible_primary 0, set dv_polarity, and use it only for a comparison that would otherwise qualify (intervention vs control, not a part of a total). unrelated = anything else (well-being, screen time, favourability, manipulation checks, mediators). Empty = not judged yet. Options: core, transfer, unrelated. [role: outcome_scope]
* **scale_type** — Scale type: The response scale's form.
1 - Limited Likert: fixed points (e.g. 1-7)
2 - Slider/continuous: any value in a range
3 - Proportion/percentage: 0-100 share
4 - Count: a number of instances
5 - Signal-detection index: d', AUC or c
6 - Dichotomous: two values
7 - Other: say which 1 = limited Likert, 2 = slider/continuous, 3 = proportion/percentage, 4 = count, 5 = signal-detection index, 6 = dichotomous, 7 = other. Options: 1, 2, 3, 4, 5, 6, 7. [role: scale_type]
* **scale_points** — Scale points: Number of response scale points, if applicable. The number of response-scale points the DV used (e.g. 7 for a 7-point Likert). Null when the DV is not a scale. Code only if scale_type has a value. [role: scale_points]
* **scale_min** — Scale minimum: Minimum possible score/value. The minimum possible score or value of the DV. Code only if scale_type has a value. [role: scale_min]
* **scale_max** — Scale maximum: Maximum possible score/value. The maximum possible score or value of the DV. Code only if scale_type has a value. [role: scale_max]
* **comparison_label** — Comparison: Label of the specific contrast and timepoint, e.g. "Good Bad Vaxx vs Control (post)". Label the specific contrast and timepoint, e.g. 'Good Bad Vaxx vs Control (post)'. [role: comparison_label]
* **group1_label** — Group 1: First group name in the comparison. The name of the first group in the comparison, as the paper names it - the group the n1i/m1i/sd1i values and the t/F statistics belong to. [role: group1_label]
* **group2_label** — Group 2: Second group name in the comparison. The name of the second group in the comparison, as the paper names it - the control arm for an eligible primary contrast. [role: group2_label]
* **contrast_type** — Type of comparison: Which two cells this contrast compares.
1 - Primary treatment vs no-treatment control
2 - Treatment vs active/placebo control
3 - Dose-response: different doses compared
4 - Within-person: the same people, pre vs post
5 - Factorial main effect: one factor's average
6 - Simple effect: one cell of a factorial
7 - Other: describe it
8 - Misinformation vs no misinformation
9 - Informative message vs control
10 - Factorial interaction: factors jointly
11 - Omnibus model term: a whole-model test - never the eligible primary effect
12 - Moderator main effect: a moderator's average
13 - Non-intervention factor: a factor that is not the intervention, 8=Misinformation vs no misinformation, 9=Informative message vs control, 10=Factorial interaction, 11=Omnibus model term, 12=Moderator main effect, 13=Non-intervention factor. 1 = primary treatment vs no-treatment control, 2 = treatment vs active/placebo control, 3 = dose-response, 4 = within-person, 5 = factorial main effect, 6 = simple effect, 7 = other, 8 = misinformation vs no misinformation, 9 = informative message vs control, 10 = factorial interaction, 11 = omnibus model term (never eligible), 12 = moderator main effect, 13 = non-intervention factor. Options: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13. [role: contrast_type]
* **eligible_primary** — Primary result: Is this a contrast the meta-analysis pools?
1 - eligible primary contrast: a misinformation intervention versus a control that got no misinformation intervention. Every intervention arm against the control gets its own row, also when they share the control. Condition x veracity and condition x time of one arm may count
0 - not primary: any other contrast 1 = the eligible primary meta-analytic contrast: a misinformation intervention vs a NO-misinformation-intervention control. With several intervention arms, EVERY arm against the control is its own eligible row, also when they share the control. A condition x veracity interaction (the effect on discernment) or a condition x time interaction (the pretest-corrected effect) of one intervention arm vs the control may be eligible, unless the same effect is already eligible from other numbers. 0 = everything else: active comparators, arms that are no misinformation intervention, arm-vs-arm and dose contrasts, within-person training gains, moderator terms, omnibus terms, all other interactions and descriptives. Never code an omnibus term or a decomposition more than once as eligible. Options: 0, 1 (eligible primary meta-analytic contrast (intervention vs no-inoculation control)). [role: eligible_primary]
* **aggregate_role** — Total or part: Whether this result is a total of other results of the same comparison, or one part of such a total (an item, a subscale, a subgroup, a second scoring of the same answers, a model-based variant of the main contrast).
total - the result that covers the others
part - one of the results a total is made of
Code Primary result 1 on both. By default the total is pooled and its parts are left out; the analysis can be switched to pool the parts instead. Empty = neither. total = a result that covers other results of the same comparison; part = one of the results a total is made of: an item of a scale, a subscale, a subgroup (age, gender, party ...) of the full sample, a re-scoring of the same answers, a model-based variant of the main contrast. Code Primary result 1 on BOTH - never set a part to 0 for being a part: the analysis pools the total by default and can be switched to pool the parts. Put the totals' dv_name in part_of on every part. A result that is no part of anything (a counterfactual policy, another sample) is not a part: it is a different judgement (primary result 0 / another comparison). Options: total, part (Part of a total). [role: aggregate_role]
* **part_of** — Part of: On a part: the Outcome name of its total, exactly as written on the total's row (or a group id that the total carries in its own 'Part of'). It is what lets the analysis pool the parts instead of the total. Empty on a total. On a part: the Outcome name of its total, copied exactly from the total's row (same experiment). Without it the analysis cannot drop the total when it is switched to the parts. [role: part_of]
* **timepoint_1** — Time: First timepoint label, e.g. "post", "followup_4w", "pre". Put the measured timepoint in timepoint_1: 'post' for the immediate posttest, 'pre' for a pretest, 'followup_<n>' for a later measurement. Never pool a follow-up as an immediate posttest and never treat a pretest row as an outcome. [role: timepoint_1]
* **timepoint_2** — Second time: Second timepoint label, or null for cross-sectional single-time contrasts. The comparison timepoint when the contrast is a change (e.g. 'post' when timepoint_1 = 'pre'), null for a cross-sectional single-time contrast. A pretest row is not an outcome: use it only as a pre-post change. [role: timepoint_2]
* **posttest_type** — Posttest timing: When the outcome is measured.
1 - Immediate: right after the intervention
2 - Delayed: at a follow-up
3 - Both: immediate and delayed
4 - Cross-sectional: one shot, no post
5 - Other: say which 1 = immediate, 2 = delayed, 3 = both, 4 = cross-sectional, 5 = other. Options: 1, 2, 3, 4, 5. [role: posttest_type]
* **delay_weeks** — Delay (weeks): Numeric delay in weeks; null if only immediate effects are reported. The numeric delay in weeks between the intervention and the measured outcome; null if only immediate effects are reported. Code only if posttest_type does not equal 1. [role: delay_weeks]
* **prepost_r** — Pre-post correlation: The study's own correlation between pretest and posttest of this outcome, from the paper or its data (-1 to 1). Empty = the project default is used. The study's own pretest-posttest correlation for this outcome, from the paper or its data. Never an assumed or typical value. [role: prepost_r]
* **n1i_pre** — N before, group 1: Pre-test sample size group 1. The pretest sample size of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives (n1i_pre, m1i_pre, sd1i_pre, n2i_pre, m2i_pre, sd2i_pre) and the six posttest ones; that pair is the 'descriptives' effect route - the preferred, always poolable one. [role: n1_pre]
* **m1i_pre** — Mean before, group 1: Pre-test mean group 1. The pretest mean of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: m1_pre]
* **sd1i_pre** — SD before, group 1: Pre-test SD group 1. The pretest SD of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: sd1_pre]
* **n2i_pre** — N before, group 2: Pre-test sample size group 2. The pretest sample size of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: n2_pre]
* **m2i_pre** — Mean before, group 2: Pre-test mean group 2. The pretest mean of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: m2_pre]
* **sd2i_pre** — SD before, group 2: Pre-test SD group 2. The pretest SD of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: sd2_pre]
* **n1i_post** — N after, group 1: Post-test sample size group 1. The posttest sample size of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route - the preferred, always poolable one. [role: n1_post]
* **m1i_post** — Mean after, group 1: Post-test mean group 1. The posttest mean of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: m1_post]
* **sd1i_post** — SD after, group 1: Post-test SD group 1. The posttest SD of group 1, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: sd1_post]
* **n2i_post** — N after, group 2: Post-test sample size group 2. The posttest sample size of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: n2_post]
* **m2i_post** — Mean after, group 2: Post-test mean group 2. The posttest mean of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: m2_post]
* **sd2i_post** — SD after, group 2: Post-test SD group 2. The posttest SD of group 2, read from the table cell that reports it. A pre-post row carries the six pretest descriptives and the six posttest ones; that pair is the 'descriptives' effect route. [role: sd2_post]
* **n1i** — N, group 1: Sample size group 1 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i): a DV row that carries all six is poolable on its own, and this is the PREFERRED route. The sample size of group 1 at the tested timepoint. [role: n1]
* **m1i** — Mean, group 1: Mean group 1 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i) - the preferred, always poolable route. The mean of group 1 at the tested timepoint. [role: m1]
* **sd1i** — SD, group 1: SD group 1 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i) - the preferred, always poolable route. The SD of group 1 at the tested timepoint. [role: sd1]
* **n2i** — N, group 2: Sample size group 2 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i) - the preferred, always poolable route. The sample size of group 2 at the tested timepoint (the control arm for an eligible primary contrast). [role: n2]
* **m2i** — Mean, group 2: Mean group 2 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i) - the preferred, always poolable route. The mean of group 2 at the tested timepoint. [role: m2]
* **sd2i** — SD, group 2: SD group 2 for the tested timepoint (metafor alias). Part of the 'descriptives' effect route (n1i, m1i, sd1i, n2i, m2i, sd2i) - the preferred, always poolable route. The SD of group 2 at the tested timepoint. [role: sd2]
* **t_val** — t statistic: Exact t-test statistic. Part of the 't' effect route: t_val + (n1i and n2i, or n_total). A balanced two-arm design may give only n_total (n1 = n2 = n_total / 2). [role: t]
* **F_val** — F statistic: Exact F-statistic. Part of the '1-df F' effect route: F_val + df_num + df_den + (n1i and n2i, or n_total). Only df_num == 1 is a two-arm contrast. [role: F]
* **df_num** — df numerator: Numerator df for F-tests. The numerator df of the F test - part of the '1-df F' effect route. df_num > 1 means a multi-df omnibus: it compares more than two cells at once, cannot be signed, and must never be converted into a single two-arm d nor be the eligible primary effect. [role: df_num]
* **df_den** — df denominator: Denominator df for F-tests. The denominator df of the F test - part of the '1-df F' effect route (F_val + df_num + df_den + n). [role: df_den]
* **z_val** — z statistic: Exact z statistic (e.g. logistic/ordinal regression). The exact z statistic the paper reports (e.g. logistic or ordinal regression). It is not one of the eight effect routes on its own: report it, but the row still needs a route it can be pooled by. [role: z]
* **chi2_val** — Chi-square statistic: Exact chi-square statistic. The exact chi-square statistic the paper reports. A multi-df chi2 is an omnibus: it is never the eligible primary effect and must not be converted into a single two-arm effect. [role: chi2]
* **r_val** — Correlation r: Exact correlation coefficient. Part of the 'r' effect route: r_val + n_total. [role: r]
* **fisher_z** — Fisher z: Fisher's z of the contrast's two-group correlation (point-biserial r, phi, ...), signed like the effect (positive = group 1 higher). Converted to Hedges' g: r = tanh(z), then r to d with n1/n2 or N. Part of the 'Fisher z' effect route: fisher_z + (n1i and n2i, n_total or fisher_z_se). Enter Fisher's z of the two-group correlation here, NEVER in yi: yi is read as d/g, and a z there halves the effect. Sign it like the effect (positive = group 1 higher). [role: fisher_z]
* **fisher_z_se** — Fisher z, standard error: Standard error of z.  Only used when the row has no sample size (it stands for n = 1/SE^2 + 3). Standard error of fisher_z; needed only when the row has no sample size. [role: fisher_z_se]
* **n_total** — Total N: Total N for correlation/statistical fallback conversions. Part of the 't' and 'r' effect routes (t_val + n_total, r_val + n_total), and the fallback for a balanced two-arm design, where n1 = n2 = n_total / 2. A DV row with no complete effect route must carry a non-empty missing_metrics_reason. [role: n_total]
* **beta_val** — Regression beta: Unstandardized or standardized regression coefficient (state which in conversion_method). Part of the 'regression coefficient' effect route: beta_val + (beta_se, sei or vi) or n_total. [role: beta]
* **beta_se** — Regression beta, standard error: Standard error of the regression coefficient. The standard error of the regression coefficient - part of the 'regression coefficient' effect route. [role: beta_se]
* **log_odds** — Log odds: Log-odds coefficient. The log-odds coefficient the paper reports. [role: log_odds]
* **odds_ratio** — Odds ratio: Odds ratio. Part of the 'odds ratio' effect route: odds_ratio + or_ci_low + or_ci_high. [role: or]
* **or_ci_low** — Odds ratio CI, lower: Lower bound of the odds-ratio confidence interval. The lower bound of the odds-ratio confidence interval - part of the 'odds ratio' effect route. [role: or_ci_low]
* **or_ci_high** — Odds ratio CI, upper: Upper bound of the odds-ratio confidence interval. The upper bound of the odds-ratio confidence interval - part of the 'odds ratio' effect route. [role: or_ci_high]
* **risk_ratio** — Risk ratio: Risk ratio. The risk ratio the paper reports. [role: rr]
* **p_val** — p value: Exact p-value, or the reported bound when censored. The exact p-value, or the reported bound when the p-value is censored. A p-value alone is not an effect: leave the effect empty and record the reason in missing_metrics_reason unless the p-value came with a usable statistic. [role: p]
* **p_censored** — p value given as: Is the p-value an inequality?
0 - exact value
1 - reported as an inequality (e.g. p<.001) 1 = the p-value was reported as an inequality (e.g. p < .001), 0 = an exact value. Options: 0, 1. [role: p_censored]
* **eta2_p** — Partial eta squared: Partial eta-squared for ANOVA effects. The partial eta-squared the paper reports. A multi-df eta2 is an omnibus: it is never the eligible primary effect and must not be converted into a single two-arm effect. [role: eta2p]
* **eta2_p_ci_low** — Partial eta squared CI, lower: Lower bound of the partial eta-squared CI. The lower bound of the partial eta-squared confidence interval. [role: eta2p_ci_low]
* **eta2_p_ci_high** — Partial eta squared CI, upper: Upper bound of the partial eta-squared CI. The upper bound of the partial eta-squared confidence interval. [role: eta2p_ci_high]
* **d_val** — Cohen's d: Pre-calculated Cohen's d. Part of the 'standardised d/g' effect route: d_val or g_val + (n1i and n2i, or n_total). [role: d]
* **g_val** — Hedges' g: Pre-calculated Hedges' g. Part of the 'standardised d/g' effect route: d_val or g_val + (n1i and n2i, or n_total). [role: g]
* **d_ci_low** — d CI, lower: Lower CI bound for d. The lower confidence bound the paper reports for d. [role: d_ci_low]
* **d_ci_high** — d CI, upper: Upper CI bound for d. The upper confidence bound the paper reports for d. [role: d_ci_high]
* **g_ci_low** — g CI, lower: Lower CI bound for g. The lower confidence bound the paper reports for g. [role: g_ci_low]
* **g_ci_high** — g CI, upper: Upper CI bound for g. The upper confidence bound the paper reports for g. [role: g_ci_high]
* **d_se** — d, standard error: Standard error for d. The standard error the paper reports for d. [role: d_se]
* **g_se** — g, standard error: Standard error for g. The standard error the paper reports for g. [role: g_se]
* **yi** — Effect size: Standardized effect size estimate used for meta-analysis. Part of the 'reported effect' effect route: yi + (vi or sei). [role: yi]
* **vi** — Effect size variance: Variance of the effect size. The variance of the effect size - part of the 'reported effect' effect route (yi + vi or sei). [role: vi]
* **sei** — Effect size standard error: Standard error of the effect size. The standard error of the effect size - part of the 'reported effect' effect route (yi + vi or sei). [role: sei]
* **effect_size_type_reported** — Reported effect size: Which effect size the paper reports.
d - Cohen's d
g - Hedges' g
eta2p - Partial eta squared
beta - Regression coefficient
odds_ratio - Odds ratio
r - Correlation r
fisher_z - Fisher z of a correlation
means - Group means/SDs only
dprime - d' (signal detection)
c - c criterion (signal detection)
other - Other: describe it in Conversion Method
none - None reported Which effect size the paper reported: d, g, eta2p, beta, odds_ratio, r, fisher_z, means, dprime, c, other, none. Read it from the paper - 'none' means the paper reported no standardised effect, and the row is then refused by the standardisation guard, so set it to the estimator the paper actually used. A mis-coded value here silently drops the row from the pool, with nothing in the logs to say why. Options: d, g, eta2p, beta, odds_ratio, r, fisher_z, means, none, dprime, c, other (Other (describe in Conversion Method)). [role: effect_type_reported]
* **effect_standardiser** — Standardised by: Which standard deviation the coded effect (yi, d, g, t, F, r) divides by.
raw_pre - the pretest SD
raw_post_pooled - the posttest SD, or SDs pooled over timepoints or arms
change_score - the SD of change scores: paired or change-score t, time x condition t or F of a repeated-measures or mixed model, d_z
model_residual - the residual SD of a model with the pretest as covariate (ANCOVA, posttest regressed on condition and pretest)
unknown - the paper does not say
change_score and model_residual are converted to the raw-score scale. Leave empty for odds ratios and effects computed from the arm descriptives. Which SD the coded effect divides by: raw_pre, raw_post_pooled, change_score (paired or change-score t, time x condition t or F, d_z), model_residual (ANCOVA or regression with the pretest as covariate), unknown. Decide from what the paper says it did, never from the size of the value. Empty for odds ratios and effects computed from the arm descriptives. Options: raw_pre, raw_post_pooled (Posttest or pooled SD), change_score (Change-score SD), model_residual (Residual SD after the pretest), unknown. [role: effect_standardiser]
* **effect_favors** — Effect favors: Which group/condition the sign favors (e.g. "treatment", "control", "group1"). Which group/condition the sign favours, e.g. 'treatment', 'control', 'group1'. [role: effect_favors]
* **effect_direction_meaning** — What the direction means: Interpretation of a positive sign (e.g. "positive = treatment reduced misinformation beliefs"). What a positive sign means, e.g. 'positive = treatment reduced misinformation beliefs'. [role: effect_direction_meaning]
* **conversion_method** — Conversion method: How yi/vi were obtained, e.g. "reported d", "t+n to d", "d to vi formula". How yi and vi were obtained, e.g. 'reported d', 't+n to d', 'd to vi formula'. State any assumption and its size here when a value had to be estimated (an imputed SD, an F with df_num > 1, a p-value-only result), and only enter the effect when the leeway is small (<= 10%). [role: conversion_method]
* **conversion_inputs** — Conversion inputs: Inputs used for conversion, e.g. {"n1i":181,"n2i":199,"t_val":9.2}. The inputs used for the conversion, e.g. {"n1i": 181, "n2i": 199, "t_val": 9.2}. [role: conversion_inputs]
* **cell_descriptives** — Descriptives per group and time: Array of objects, one per group-time cell, each {"group": string, "timepoint": string, "n": number|null, "mean": number|null, "sd": number|null}. One entry per group-time cell: {"group": string, "timepoint": string, "n": number|null, "mean": number|null, "sd": number|null}. [role: cell_descriptives]
* **missing_metrics_reason** — Why numbers are missing: Short explanation when no full descriptives or fallback statistics are available; empty string otherwise. Required when the row carries no usable effect: say concretely what is missing and name the paragraph or table you searched, e.g. 'only an omnibus F (df = 2, 3) is reported in the results paragraph; no pairwise statistics in Table 3'. Never use it for a label such as 'insufficient reporting'. Leave it empty when the row has a usable effect. [role: missing_reason]
* **source_location** — Source location: Where the statistic is reported in the paper, e.g. "Table 2, p. 7", "Fig. 1", "Sect. 3.2"; empty string when truly absent. Where the statistic is reported in the paper, e.g. 'Table 2, p. 7', 'Fig. 1', 'Sect. 3.2'. Empty string only when the source is truly absent. [role: source_location]
* **source_quote** — Source quote: Verbatim statistic from the paper, e.g. "d = 0.31, 95% CI [0.12, 0.50]"; must be findable in Text/<Key>.txt after whitespace normalisation. The verbatim statistic from the paper, e.g. 'd = 0.31, 95% CI [0.12, 0.50]'. Copy it word for word from the paper or Text/<Key>.txt - do not paraphrase it; it must be findable in the text after whitespace normalisation. If the quote cannot be found, shorten it to a contiguous phrase and retry; if it crosses a page break or sits in an image-only table, quote the table caption or the sentence that introduces the table. [role: source_quote]
* **source_span** — Source span (PDF rectangle): The page and the normalised rectangles of the passage the source quote was taken from. The page and the normalised rectangles of the passage the source quote was taken from - the object printed by `python Scripts/mark_source.py "<Study Key>" "<quote>"`, added verbatim. Every DV needs one; if a DV is genuinely unmarkable (no extractable text), say why in missing_metrics_reason and Rationale_Notes and leave the best span you can (caption or heading). Check that the page and the rectangles are sensible before moving on. [role: source_span]

Metric roles in use: F, aggregate_role, beta, beta_se, cell_descriptives, chi2, comparison_label, contrast_type, conversion_inputs, conversion_method, d, d_ci_high, d_ci_low, d_se, delay_weeks, df_den, df_num, discernment, dv_domain, dv_name, effect_direction_meaning, effect_favors, effect_standardiser, effect_type_reported, eligible_primary, eta2p, eta2p_ci_high, eta2p_ci_low, fisher_z, fisher_z_se, g, g_ci_high, g_ci_low, g_se, group1_label, group2_label, log_odds, m1, m1_post, m1_pre, m2, m2_post, m2_pre, missing_reason, n1, n1_post, n1_pre, n2, n2_post, n2_pre, n_total, or, or_ci_high, or_ci_low, outcome_scope, p, p_censored, part_of, polarity, posttest_type, prepost_r, r, rr, scale_max, scale_min, scale_points, scale_type, score_types, sd1, sd1_post, sd1_pre, sd2, sd2_post, sd2_pre, sei, source_location, source_quote, source_span, t, timepoint_1, timepoint_2, veracity_basis, vi, yi, z.

Preferred effect-size families: descriptives, t, F, r, fisher_z, yi, d_g, odds_ratio, risk_ratio, beta, eta2p, chi2.

A complete effect is one of these role bundles (field names in brackets):

- full descriptives (n1i, m1i, sd1i, n2i, m2i and sd2i)
- t with n1i and n2i
- F with df_num, df_den, n1i and n2i
- r with n_total
- Fisher z with n_total or fisher_z_se
- yi with vi or sei
- d or g with n1i and n2i

Never leave a contrast without a complete effect set. Leave a numeric field `null` when the paper does not report it and record why in `missing_metrics_reason` (a non-empty sentence that names the table, figure or paragraph you searched).
