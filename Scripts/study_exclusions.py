"""Experiment-level exclusions.

Five kinds of excluded *experiment* (the paper/source is kept whenever it contains other
eligible experiments):

1. **Non-independent experiments.**  Some included sources report the *same participants /
   same experiment* as another included source.  Pooling both would violate the
   independence assumption.  Where the duplicated source contains no unique eligible study
   it is excluded at full text (`master_dataset.xlsx`, criterion "Duplicate/non-independent
   report of an included study"; see `Scripts/FULLTEXT_DUPLICATE_LOG.md`).  Where the
   duplicated source also contains unique experiments (a multi-study dissertation), the
   whole source is kept and only the duplicated experiment(s) are dropped here, at the
   analysis layer.
2. **No misinformation intervention (C1).**  Some included papers contain a companion
   experiment that delivers no misinformation intervention (single-arm baseline,
   observational survey, measurement-only preference task).  The paper is kept for its
   other, eligible experiments; the non-intervention experiment is dropped here.  These
   records carry `Intervention_Type = ["other"]` with a `NO_INTERVENTION:` detail; see
   `Scripts/MODERATOR_JSON_FIX.md`.
3. **Coding-excluded records (C1/C2/C4).**  A record the coding itself marks as excluded
   that nevertheless carried pooled effects (decision D3, 2026-10-21).
4. **Confirmed same-trial duplicates (D4).**  A trial confirmed against the paper to be
   the same as another one (decision D4, 2026-10-21).  A *contested* verdict is not
   confirmed and is therefore not excluded; the verdicts live in
   `Results/duplicate_trial_verdicts_consolidated.csv`.
5. **Foreign records (D8).**  A record that belongs to a *different paper* than the one its
   study key points at.  The coding is left untouched (the three routes must agree for the
   IRR to mean anything), but such a record may not contribute to a pooled product, because
   the paper that supports it is not in the corpus and was never screened.

`Extraction/*.json` and the harmonized datasets are never edited (AGENTS.md); these maps are
applied by `metaanalysis.py` (keys are `Study_ID`) and `reanalysis.py` (keys are the
dataset `artifact` label, where one exists).

Nothing here is heuristic: each entry is a same-sample match (kind 1), a paper-verified
absence of any intervention (kind 2), a coding-excluded record (kind 3), a confirmed
same-trial duplicate (kind 4) or a record the paper does not contain (kind 5).
"""

import json
import os

# Full-text exclusions agreed by the coders in Coding Studio are published to
# ``Screening/fulltext_agreed.json``; every stage drops those whole studies.
# That file does not exist in either known project today, so the load-bearing
# source is the canonical coding's own ``Fulltext_Exclusion_Criterion`` field
# (AGENTS.md: C1-C4 on every record; non-empty = the study fails an inclusion
# criterion).  The two are UNIONED so a study flagged by either source is
# dropped everywhere (owner decision 2026-11-19: a full-text-excluded study is
# never part of any inferential or descriptive result).
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FULLTEXT_PATH = os.path.join(_ROOT, "Screening", "fulltext_agreed.json")
_EXTRACTION_DIR = os.path.join(_ROOT, "Extraction")
_FULLTEXT_CACHE = {"mtime": None, "keys": set()}
_CRITERION_FIELD = "Fulltext_Exclusion_Criterion"


#: {file name: ((mtime_ns, size), excluded?)} - per-file memo of the scan below.
_FIELD_MEMO = {}


def _criterion_field_keys():
    """Study keys whose canonical coding records a full-text exclusion.

    Memoised per file on (mtime_ns, size): only Extraction files that changed
    since the last call are re-parsed.  ``os.scandir`` returns the stat data
    with the directory listing, so an unchanged corpus costs one listing.

    (Before 2026-11-23 this re-parsed all ~830 files, 74 MB, on EVERY call;
    the pipeline calls it once per dataset folder / record, which made
    ``publication_bias.py`` read ~320 GB and run for hours.)
    """
    keys = set()
    seen = set()
    try:
        entries = list(os.scandir(_EXTRACTION_DIR))
    except OSError:
        _FIELD_MEMO.clear()
        return keys
    for entry in entries:
        name = entry.name
        if not name.endswith(".json"):
            continue
        seen.add(name)
        try:
            st = entry.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
        memo = _FIELD_MEMO.get(name)
        if memo is None or memo[0] != sig:
            excluded = False
            try:
                with open(entry.path, encoding="utf-8") as fh:
                    data = json.load(fh)
                recs = data if isinstance(data, list) else [data]
                excluded = any(isinstance(rec, dict)
                               and str(rec.get(_CRITERION_FIELD) or "").strip()
                               for rec in recs)
            except Exception:
                excluded = False
            memo = (sig, excluded)
            _FIELD_MEMO[name] = memo
        if memo[1]:
            keys.add(name[: -len(".json")])
    for gone in set(_FIELD_MEMO) - seen:
        del _FIELD_MEMO[gone]
    return keys


def fulltext_excluded_keys():
    """Study keys excluded at full text (agreed file ∪ coding criterion field)."""
    keys = _criterion_field_keys()
    try:
        mtime = os.path.getmtime(_FULLTEXT_PATH)
    except OSError:
        _FULLTEXT_CACHE.update(mtime=None, keys=set())
        return keys
    if _FULLTEXT_CACHE["mtime"] == mtime and _FULLTEXT_CACHE["keys"]:
        return keys | _FULLTEXT_CACHE["keys"]
    agreed = set()
    try:
        with open(_FULLTEXT_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            agreed = {str(k) for k in data}
    except Exception:
        agreed = set()
    _FULLTEXT_CACHE.update(mtime=mtime, keys=agreed)
    return keys | agreed


def is_fulltext_excluded(study_key):
    return str(study_key) in fulltext_excluded_keys()


# Non-independent thesis/dissertation copies carry a distinct `Diss` Study_ID infix
# (e.g. `CooksonDiss2021`, `MoravecDiss2020`) so that the corpus has no colliding
# `Study_ID`s even though the underlying sample is shared with the peer-reviewed
# article.  The duplicated thesis experiment is then dropped here; an experiment that
# is unique to the thesis is kept and is listed under `RETAINED_UNIQUE`.  See
# `Scripts/DUPFIX_REPORT.md` (pair 1-3) for the per-pair pre-rename labels / evidence.
#
# (study_key, experiment_label) -> dict(reason, duplicate_of, kept)
NONINDEPENDENT_EXCLUSIONS = {
    ("Lutzke (2019)", "LutzkeDiss2019_Exp1"): dict(
        reason=("Non-independent duplicate of Lutzke et al. (2019) Experiment 1: the "
                "University of Michigan thesis reports the identical 3x2 (control / "
                "Guidelines / Enhanced Guidelines) x (fake / real) online experiment with "
                "the same N=2,750 analysed US adults, published as the peer-reviewed Global "
                "Environmental Change article. The thesis contains no unique eligible "
                "experiment, so its only experiment is dropped; the article copy is kept."),
        duplicate_of="Lutzke et al. (2019) Exp1",
        kept="Lutzke et al. (2019) Exp1",
    ),
    ("Moravec (2020)", "MoravecDiss2020_Exp2"): dict(
        reason=("Non-independent duplicate of Moravec et al. (2020) Experiment 2: "
                "dissertation Essay 2 is the same N=398 online experiment crossing four "
                "fake-news flag designs with awareness training (the article reports the "
                "same participants and Table 3/4 believability effects). The dissertation's "
                "unique experiments Exp1 (EEG headline flag, N=83) and Exp3 (NewsGuard "
                "source ratings, N=76) are retained."),
        duplicate_of="Moravec et al. (2020) Exp2",
        kept="Moravec et al. (2020) Exp2",
    ),
    ("Winters (2021)", "WintersDiss2021_Exp1"): dict(
        reason=("Non-independent duplicate of Winters et al. (2021) Experiment 1: thesis "
                "Study IV is the same Contagious Misinformation Trial (three-arm WhatsApp "
                "audio-drama RCT; N=668 analysed of 736) reported in BMJ Global Health. The "
                "thesis's unique non-WhatsApp sub-sample (Exp2, N=58) is retained."),
        duplicate_of="Winters et al. (2021) Exp1",
        kept="Winters et al. (2021) Exp1",
    ),
    ("Maertens (2022)", "Maertens2022_Exp3"): dict(
        reason=("Non-independent duplicate of Maertens et al. (2021) Experiment 1: same "
                "N=118 longitudinal gamified-inoculation sample. The peer-reviewed article "
                "reports the same experiment with additional timepoints, so the dissertation "
                "copy is dropped."),
        duplicate_of="Maertens et al. (2021) Exp1",
        kept="Maertens et al. (2021) Exp1",
    ),
    ("Maertens (2022)", "Maertens2022_Exp4"): dict(
        reason=("Non-independent duplicate of Maertens et al. (2021) Experiment 2: same "
                "N=110 longitudinal gamified-inoculation sample (post + 9-week follow-up). "
                "The article copy is kept."),
        duplicate_of="Maertens et al. (2021) Exp2",
        kept="Maertens et al. (2021) Exp2",
    ),
    ("Maertens (2022)", "Maertens2022_Exp5"): dict(
        reason=("Non-independent duplicate of Maertens et al. (2021) Experiment 3: same "
                "N=87 within-subjects replication (no control group; 0 eligible effects). "
                "Dropped with the other shared experiments for consistency; no numeric effect."),
        duplicate_of="Maertens et al. (2021) Exp3",
        kept="Maertens et al. (2021) Exp3",
    ),
    # --- Maertens (2022) dissertation: Studies 1-2 are duplicates too (DUPLICATE_ROUND3) --
    # The dissertation is a multi-study compilation (Studies 1-7); every coded experiment
    # (Studies 1-3) is the same experiment as a peer-reviewed article, so each is dropped
    # here and the article kept.  The dissertation's Studies 4-7 were not effect-size
    # extracted and remain unique to the thesis (partial overlap at the source level).
    ("Maertens (2022)", "Maertens2022_Exp1"): dict(
        reason=("Non-independent duplicate of Maertens et al. (2020) Experiment 1, Journal "
                "of Environmental Psychology (DOI 10.1016/j.jenvp.2020.101455): dissertation "
                "Study 1 is the identical N=415 (480 recruited, US Prolific adults) four-arm "
                "climate-inoculation experiment (control / consensus / false-balance / "
                "inoculation) measuring perceived scientific consensus, with the same "
                "complete-case sample ('Within the complete-cases dataset (N = 415), 51% of "
                "participants were female'). The published article is kept."),
        duplicate_of="Maertens et al. (2020) Exp1",
        kept="Maertens et al. (2020) Exp1",
    ),
    ("Maertens (2022)", "Maertens2022_Exp2"): dict(
        reason=("Non-independent duplicate of Maertens et al. (2025) Experiment 1, Nature "
                "Communications (DOI 10.1038/s41467-025-57205-x): dissertation Study 2 is the "
                "identical N=1,825 longitudinal climate-inoculation experiment (2,657 "
                "recruited via Prolific; ~260 per group) with control / inoculation / "
                "repeated-inoculation booster arms forming perceived scientific consensus at "
                "T0 / T10 / T30. The peer-reviewed article is kept."),
        duplicate_of="Maertens et al. (2025) Exp1",
        kept="Maertens et al. (2025) Exp1",
    ),
    ("Cookson (2021)", "CooksonDiss2021_Exp4"): dict(
        reason=("Non-independent duplicate of Cookson et al. (2021): dissertation Study 7 "
                "(Chapter 7) is the same social-norms-approach RCT in UK parents of young "
                "children (normative feedback vs assessment-only control). The dissertation "
                "row currently has N_Analyzed=None and 0 eligible effects, so the exclusion "
                "is a documented no-op."),
        duplicate_of="Cookson et al. (2021) Exp1",
        kept="Cookson et al. (2021) Exp1",
    ),
    # --- Apuke 2023 / Zhao 2025 salami family ---------------------------------
    # Six reports (four Apuke 2023 papers, Zhao et al. 2025, and the retracted
    # Xu et al. 2025) all describe the same ~470-person Nigerian undergraduate
    # quasi-experiment at the Faculty of Communication and Media Studies, Taraba
    # State University, run by the same team (Apuke / Omar / Tunca / Gever /
    # Iyendo).  Apuke et al. (2023 a) and (2023 b) share identical N, per-cell
    # gender split, data-collection month (April 2021) and -- decisively --
    # identical post-test SDs in all six cells; Zhao et al. (2025) is the full
    # 3-arm version (audio-visual 118 / classroom 117 / waitlist 235) and shares
    # its stimulus table with Apuke & Gever (2023); Xu et al. (2025) was
    # RETRACTED in 2025 for "substantial overlaps ... in all sections" with
    # Apuke & Gever (2023) "plus two other prior works".  One report is retained
    # as the anchor -- Apuke & Gever (2023), the core-DV peer-reviewed article
    # that the retraction names and whose stimulus table Zhao reuses -- and the
    # other three Apuke reports plus Zhao are dropped as non-independent
    # carve-outs of the same sample.  Evidence and pairwise matrix:
    # Scripts/APUKE_SALAMI_ASSESSMENT.md; corpus sweep:
    # Scripts/SALAMI_CORPUS_SWEEP.md.
    ("Apuke et al. (2023 a)", "Apuke2023a_Exp1"): dict(
        reason=("Non-independent carve-out of the same 470-person study as Apuke & Gever "
                "(2023) / Apuke et al. (2023 b): identical N=470 (235/235), same Faculty of "
                "Communication and Media Studies (Taraba State University), same April 2021 "
                "data collection, identical per-cell gender split (control 117M/118F; "
                "treatment 118M/117F), same DVs/instruments and identical post-test SDs in "
                "all six cells as Apuke et al. (2023 b). It reframes the same data as a "
                "3-week multimedia-vs-classroom modality trial and contributes 0 "
                "eligible_primary contrasts (active comparator), so the exclusion is also a "
                "numeric no-op. Zhao et al. (2025) reports the underlying 3-arm design "
                "(audio-visual 118 / classroom 117 / waitlist 235)."),
        duplicate_of="Apuke & Gever (2023) Exp1",
        kept="Apuke & Gever (2023) Exp1",
    ),
    ("Apuke et al. (2023 b)", "Apuke2023b_Exp1"): dict(
        reason=("Non-independent carve-out of the same 470-person study as Apuke & Gever "
                "(2023): identical N=470 (235/235), same department/site, same April 2021 "
                "collection, identical per-cell gender split and identical post-test SDs in "
                "all six cells as Apuke et al. (2023 a). Core-outcome (knowledge / detection "
                "/ sharing) version of the one underlying 3-arm experiment reported in full "
                "by Zhao et al. (2025). One report is retained; this one is dropped."),
        duplicate_of="Apuke & Gever (2023) Exp1",
        kept="Apuke & Gever (2023) Exp1",
    ),
    ("Apuke et al. (2023)", "Apuke2023_Exp1"): dict(
        reason=("Non-independent carve-out of the same 470-person study as Apuke & Gever "
                "(2023): same N=470 (235/235), same Faculty of Communication and Media "
                "Studies (Taraba State University), same team/year, same G*power 470 "
                "parameters, same 18-35 range and near-identical gender split (236M/234F vs "
                "235M/235F). A different-outcome (theory-of-planned-behaviour) carve-out "
                "from the same cohort; one report is retained, so this is dropped."),
        duplicate_of="Apuke & Gever (2023) Exp1",
        kept="Apuke & Gever (2023) Exp1",
    ),
    ("Zhao et al. (2025)", "Zhao2025_Exp1"): dict(
        reason=("Non-independent with Apuke & Gever (2023): Zhao et al. (2025) is the same "
                "470-person quasi-experiment at the Faculty of Communication and Media "
                "Studies, Taraba State University (submitted 18 Feb 2022; 520 volunteered, "
                "470 included; audio-visual 118 / classroom 117 / waitlist 235), shares the "
                "same 8-week curriculum, expert panel, 20-item Preston/fullfact battery and "
                "the identical stimulus table as Apuke & Gever (2023), and is co-authored by "
                "Apuke, Tunca and Gever. It is the overarching report of the family; only one "
                "report per sample may enter the pooled analysis, and the core-DV anchor is "
                "retained."),
        duplicate_of="Apuke & Gever (2023) Exp1",
        kept="Apuke & Gever (2023) Exp1",
    ),
    # --- Pennycook 2023 working paper -> 2024 NHB article ----------------------
    # Same authors and same experiments; the 2023 record is a working paper (no
    # DOI) whose N match the 2024 Nature Human Behaviour article. It contains no
    # unique experiment, so all five experiments are dropped; the published
    # article (Exp1..Exp7, including two added replications) is kept.
    ("Pennycook et al. (2023)", "Pennycook2023_Exp1"): dict(
        reason=("Non-independent working-paper version of Pennycook et al. (2024), Nature "
                "Human Behaviour (DOI 10.1038/s41562-024-02023-2). Same authors and the same "
                "experiments with matching N (Exp2=2,033; Exp3/4=1,211; Exp5=1,804; Exp1 "
                "1,030 vs 1,027). The 2023 record is a working paper with no DOI and no "
                "unique experiment; the published 2024 article is kept."),
        duplicate_of="Pennycook et al. (2024) Exp1..Exp7",
        kept="Pennycook et al. (2024) Exp1..Exp7",
    ),
    ("Pennycook et al. (2023)", "Pennycook2023_Exp2"): dict(
        reason=("Non-independent working-paper version of Pennycook et al. (2024) "
                "Experiment 2 (same N=2,033 and design); the published 2024 article is kept."),
        duplicate_of="Pennycook et al. (2024) Exp1..Exp7",
        kept="Pennycook et al. (2024) Exp1..Exp7",
    ),
    ("Pennycook et al. (2023)", "Pennycook2023_Exp3"): dict(
        reason=("Non-independent working-paper version of Pennycook et al. (2024) "
                "Experiment 3 (same N~1,211 and design); the published 2024 article is kept."),
        duplicate_of="Pennycook et al. (2024) Exp1..Exp7",
        kept="Pennycook et al. (2024) Exp1..Exp7",
    ),
    ("Pennycook et al. (2023)", "Pennycook2023_Exp4"): dict(
        reason=("Non-independent working-paper version of Pennycook et al. (2024) "
                "Experiment 4 (same N=1,211 and design); the published 2024 article is kept."),
        duplicate_of="Pennycook et al. (2024) Exp1..Exp7",
        kept="Pennycook et al. (2024) Exp1..Exp7",
    ),
    ("Pennycook et al. (2023)", "Pennycook2023_Exp5"): dict(
        reason=("Non-independent working-paper version of Pennycook et al. (2024) "
                "Experiment 5 (same N=1,804 and design); the published 2024 article is kept."),
        duplicate_of="Pennycook et al. (2024) Exp1..Exp7",
        kept="Pennycook et al. (2024) Exp1..Exp7",
    ),
    # --- thesis -> article partial overlaps -----------------------------------
    ("Geers (2025)", "Geers2025_Exp1"): dict(
        reason=("Non-independent duplicate of Lorenz-Spreen et al. (2021) Experiment 1: the "
                "dissertation chapter reports the same trial and data (identical cell n and means, "
                "N=284; inbox-lane harmonize review, owner decision 2026-12-14). The dissertation's "
                "Exp3 is retained."),
        duplicate_of="Lorenz-Spreen et al. (2021) Exp1",
        kept="Lorenz-Spreen et al. (2021) Exp1",
    ),
    ("Geers (2025)", "Geers2025_Exp2"): dict(
        reason=("Non-independent duplicate of Lorenz-Spreen et al. (2021) Experiment 2 (same trial "
                "and data, N=544; owner decision 2026-12-14)."),
        duplicate_of="Lorenz-Spreen et al. (2021) Exp2",
        kept="Lorenz-Spreen et al. (2021) Exp2",
    ),
    ("Basol (2022)", "Basol2022_Exp3"): dict(
        reason=("Non-independent duplicate of Basol et al. (2021) Experiment 1: dissertation "
                "Experiment 3 is the same voluntary within-subject pre-post in-game Go Viral! "
                "survey (N=1,771). The dissertation's unique experiments Exp1/2/5/6/7 are "
                "retained."),
        duplicate_of="Basol et al. (2021) Exp1",
        kept="Basol et al. (2021) Exp1",
    ),
    ("Basol (2022)", "Basol2022_Exp4"): dict(
        reason=("Non-independent duplicate of Basol et al. (2021) Experiment 2: dissertation "
                "Experiment 4 is the same preregistered three-arm Go Viral! / UNESCO / Tetris "
                "RCT (N=1,777, UK/FR/DE). The dissertation's unique experiments Exp1/2/5/6/7 "
                "are retained."),
        duplicate_of="Basol et al. (2021) Exp2",
        kept="Basol et al. (2021) Exp2",
    ),
    ("Jolley (2014)", "Jolley2014_Exp9"): dict(
        reason=("Non-independent duplicate of Jolley & Douglas (2017) Experiment 1: "
                "dissertation Experiment 9 is the same five-condition (conspiracy-only, "
                "anti-conspiracy-only, both orders, control) MTurk anti-vaccine-conspiracy "
                "experiment (N=260). The dissertation's unique Experiment 10 (N=130, "
                "pre-warning) is retained."),
        duplicate_of="Jolley & Douglas (2017) Exp1",
        kept="Jolley & Douglas (2017) Exp1",
    ),
    ("Banks (2025)", "Banks2025_Exp1"): dict(
        reason=("Non-independent duplicate of Banks & Brannon (2026) Experiment 1: same "
                "N=406 US online experiment with the same six message frames (control, be "
                "unbiased, consider-the-opposite, cognitive dissonance, self-affirmation, "
                "inoculation). The 2025 record's unique Experiment 2 (N=309) is retained and "
                "the 2026 peer-reviewed article is kept."),
        duplicate_of="Banks & Brannon (2026) Exp1",
        kept="Banks & Brannon (2026) Exp1",
    ),
    ("Biddlestone et al. (2025 a)", "Biddlestone2025a_Exp1"): dict(
        reason=("Duplicate of Biddlestone et al. (2025): the two study keys carry a "
                "byte-identical PDF and extracted text and the same analysed samples "
                "(Exp1 N=1583, Exp2 N=1603). Only one copy may enter the analysis; "
                "Biddlestone et al. (2025) is retained."),
        duplicate_of="Biddlestone et al. (2025) Exp1",
        kept="Biddlestone et al. (2025) Exp1",
    ),
    ("Biddlestone et al. (2025 a)", "Biddlestone2025a_Exp2"): dict(
        reason=("Duplicate of Biddlestone et al. (2025): identical PDF/text and the same "
                "analysed sample (Exp2 N=1603). Biddlestone et al. (2025) is retained."),
        duplicate_of="Biddlestone et al. (2025) Exp2",
        kept="Biddlestone et al. (2025) Exp2",
    ),
}

# Unique experiments retained from the multi-study sources above.
# Maertens (2022) no longer appears: DUPLICATE_ROUND3 excluded its remaining coded
# experiments (Exp1 -> Maertens et al. 2020; Exp2 -> Maertens et al. 2025), so all five
# coded dissertation experiments are now dropped. The dissertation's uncoded Studies 4-7
# are unique to the thesis but were never effect-size extracted.
RETAINED_UNIQUE = {
    # Moravec dissertation Essay 1 (EEG, N=83) and Essay 3 (NewsGuard, N=76) are not
    # experiments reported in the ISR article (whose Exp1/Exp3 are different studies);
    # only Essay 2 is duplicated and dropped above.
    "Moravec (2020)": ["MoravecDiss2020_Exp1", "MoravecDiss2020_Exp3"],
    # Winters thesis Study IV's no-WhatsApp sub-sample (Exp2, N=58) is not in the BMJ GH
    # article; only the WhatsApp RCT (Exp1) is duplicated and dropped above.
    "Winters (2021)": ["WintersDiss2021_Exp2"],
    # Basol dissertation experiments that are NOT in Basol et al. (2021): the Bad News
    # game (Exp1), Join this Group (Exp2), the inoculation-talk study (Exp5/Exp6) and the
    # second-order inoculation experiment (Exp7).
    "Basol (2022)": ["Basol2022_Exp1", "Basol2022_Exp2", "Basol2022_Exp5",
                      "Basol2022_Exp6", "Basol2022_Exp7"],
    # Jolley dissertation Experiment 10 (pre-warning, N=130) is not the article's Exp2.
    "Jolley (2014)": ["Jolley2014_Exp10"],
    # Banks (2025) Experiment 2 (N=309) is unique to the 2025 record.
    "Banks (2025)": ["Banks2025_Exp2"],
}

# Pre-rename labels for the entries above (documentation only; the corpus now uses the
# `Diss` ids).  Kept so the mapping from the coding-note labels is traceable.
LEGACY_STUDY_IDS = {
    ("Lutzke (2019)", "Lutzke2019_Exp1"): "LutzkeDiss2019_Exp1",
    ("Moravec (2020)", "Moravec2020_Exp2"): "MoravecDiss2020_Exp2",
    ("Winters (2021)", "Winters2021_Exp1"): "WintersDiss2021_Exp1",
}

# ---------------------------------------------------------------------------
# No misinformation intervention (C1).
#
# Each entry is a companion experiment, inside an otherwise included paper, that
# delivers no misinformation intervention.  The paper is retained for its other,
# eligible experiment(s); only the non-intervention experiment is dropped from the
# analysis.  Verified against Text/<Key>.txt and each record's Rationale_Notes.
# (study_key, experiment_label) -> dict(reason, criterion)
NO_INTERVENTION_EXCLUSIONS = {
    ("Grüner (2021)", "Grüner2021_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is a single-arm within-subject baseline (no manipulation). "
                "The corrective-information intervention is delivered in Exp2, which "
                "is retained."),
        kept="Grüner2021_Exp2"),
    ("Lin et al. (2024)", "Lin2024_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 establishes the illusory-truth effect with no intervention arm. "
                "The accuracy-prompt intervention is in Exp2-4, which are retained."),
        kept="Lin2024_Exp2, Lin2024_Exp3, Lin2024_Exp4"),
    ("Mirhoseini et al. (2023)", "Mirhoseini2023_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is an observational lab/EEG study of predictors of fake-news "
                "detection with no manipulation. The feedback intervention is Exp2, "
                "which is retained."),
        kept="Mirhoseini2023_Exp2"),
    ("Orosz et al. (2024 a)", "Orosz2024a_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is a cross-sectional representative survey with no intervention. "
                "The media-literacy RCT is Exp2, which is retained."),
        kept="Orosz2024a_Exp2"),
    ("Pennycook et al. (2021)", "Pennycook2021_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is a non-intervention accuracy/sharing dissociation study. The "
                "accuracy-prompt experiments are Exp3-7, which are retained."),
        kept="Pennycook2021_Exp3..Exp7"),
    ("Pennycook et al. (2021)", "Pennycook2021_Exp2"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp2 is a descriptive survey of sharing motives with no intervention. "
                "The accuracy-prompt experiments are Exp3-7, which are retained."),
        kept="Pennycook2021_Exp3..Exp7"),
    ("Wang et al. (2025 a)", "Wang2025a_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is an observational simulated-feed study with no intervention. "
                "The inoculation video is delivered in Exp2-5, which are retained."),
        kept="Wang2025a_Exp2..Exp5"),
    ("Wang et al. (2025 b)", "Wang2025b_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 is a within-subject authenticity x valence sharing task with no "
                "intervention. The targeted accuracy prompt is Exp2, which is retained."),
        kept="Wang2025b_Exp2"),
    ("Wiley et al. (2009)", "Wiley2009_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp1 manipulates an argument-vs-descriptive essay-writing instruction, "
                "not a misinformation intervention. The SEEK source-evaluation unit is "
                "Exp2, which is retained."),
        kept="Wiley2009_Exp2"),
    ("Jalbert & Wack (2026)", "Jalbert2026_Exp2a"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp2a is a moderation-preference measurement task (importance ratings "
                "and forced choices); no intervention is delivered. The content-removal "
                "intervention is Exp1, which is retained."),
        kept="Jalbert2026_Exp1"),
    ("Jalbert & Wack (2026)", "Jalbert2026_Exp2b"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp2b is a moderation-preference measurement task; no intervention is "
                "delivered. Exp1 is retained."),
        kept="Jalbert2026_Exp1"),
    ("Jalbert & Wack (2026)", "Jalbert2026_Exp2c"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Exp2c is a moderation-preference measurement task; no intervention is "
                "delivered. Exp1 is retained."),
        kept="Jalbert2026_Exp1"),
    # Owner decision Q-OWN-1220-6 (2026-12-20): only the observational Study 1 leaves the
    # analysis; Study 2 (the inoculation RCT) is kept, so no Fulltext_Exclusion_Criterion
    # is set (that would drop the whole paper).
    ("Gong et al. (2026)", "Gong2026_Exp1"): dict(
        criterion="No misinformation intervention (C1)",
        reason=("Study 1 is an observational / LLM-annotation analysis of 221,253 tweets: "
                "no intervention and no intervention-vs-control contrast (decision "
                "Q-OWN-1220-6, 2026-12-20). The emotion-inoculation RCT is Study 2, which "
                "is retained."),
        kept="Gong2026_Exp2"),
}

    # --- excluded because the coding marks the study as excluded

    # --- excluded because the coding marks the study as excluded

    # --- excluded because the coding marks the study as excluded

    # --- excluded because the coding marks the study as excluded

    # --- excluded because the coding marks the study as excluded

CODING_EXCLUDED_STUDIES = {

    ('Anne Zappi Williams (2022)', 'AnneZappiWilliams2022_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Bender et al. (2023)', 'Bender2023_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Bennett (2020)', 'Bennett2020_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Coşkun et al. (2023)', 'Coskun2023_Exp1'): dict(

        criterion='C1, C2, C4',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Golan et al. (2013)', 'Golan2013_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Gordon et al. (2018)', 'Gordon2018_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Hunze et al. (2025)', 'Hunze2025_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Levy et al. (2019)', 'Levy2019_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept='Levy2019_Exp2'),

    ('Levy et al. (2019)', 'Levy2019_Exp2'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept='Levy2019_Exp1'),

    ('McVey & Davis (2002)', 'McVey2002_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Mora et al. (2017)', 'Mora2017_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Parker et al. (2008)', 'Parker2008_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Raich et al. (2010)', 'Raich2010_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Ratajczak et al. (2019)', 'Ratajczak2019_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Ridolfi & Vander Wal (2008)', 'Ridolfi2008_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Rivera et al. (2016)', 'Rivera2016_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Saman et al. (2025)', 'Saman2025_Exp1'): dict(

        criterion='C1, C4',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Scull & Kupersmidt (2011)', 'Scull2011_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Scull et al. (2018 a)', 'Scull2018a_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Sundgot-Borgen et al. (2019)', 'SundgotBorgen2019_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Tefo (2019)', 'Tefo2019_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Turetsky & Sanderson (2018)', 'TuretskySanderson2018_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Wollslager (2011)', 'Wollslager2011_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ("Yager & O'Dea (2010)", 'Yager2010_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Yamamiya et al. (2005)', 'Yamamiya2005_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

    ('Zounlome & Wong (2019)', 'Zounlome&Wong2019_Exp1'): dict(

        criterion='C1',

        reason=(
            "Excluded from the pooled analysis on the campaign owner's decision (2026-10-21): C1: the experiment delivers no misinformation intervention, so it cannot supply a misinformation-intervention effect. The study remains fully coded, harmonised and reproduced; the criterion is the screening layer and the pooled models select on eligible_primary without reading it, so without this entry the experiment kept contributing its effects."),

        kept=''),

}







    # --- same trial confirmed against the paper (decision D4, 2026-10-21)

CONFIRMED_DUPLICATE_TRIALS = {

    ('Helfers (2024)', '*'): dict(

        duplicate_of='Helfers & Ebersbach (2022)',

        reason=(
            'Same trial as Helfers & Ebersbach (2022), confirmed against both '
            'sources (2026-12-31): Study I of the dissertation is that journal '
            'article reprinted (N 588, debunking 260, control 328, identical '
            'means). No other study of the dissertation tests a misinformation '
            'intervention.'),

        kept='Helfers & Ebersbach (2022)'),

    ('Linegar et al. (2025)', '*'): dict(

        duplicate_of='Linegar et al. (2026)',

        reason=(
            'Same trial as Linegar et al. (2026), confirmed against both sources '
            '(2026-12-30): same authors, N 4,293 US voters, five election rumours, '
            'same means (placebo 4.89 to 5.32, inoculation 4.85 to 4.78). The 2025 '
            'record is a slide talk; the 2026 journal article also reports the '
            'one-week follow-up and has public data.'),

        kept='Linegar et al. (2026)'),

    ('Wong (2015)', '*'): dict(

        duplicate_of='Wong & Harrison (2012)',

        reason=(
            'Same trial as Wong & Harrison (2012), confirmed against both papers '
            '(2026-12-27): same age M/SD 19.84/1.47, and every HPV mean and SD is '
            'identical. It reports the 110 women who saw the HPV attack; the 2012 '
            'paper reports all 212 women and both attack topics.'),

        kept='Wong & Harrison (2012)'),

    ('Apuke et al. (2023 a)', '*'): dict(

        duplicate_of='Apuke et al. (2023 b)',

        reason=(
            'Same trial as Apuke et al. (2023 b), confirmed against the paper (decision D4, 2026-10-21): both April 2021, same 470/235/235, identical arm-level gender split, same 12-item knowledge scale and Preston task; (2023 b) published first'),

        kept='Apuke et al. (2023 b)'),

    ('Austin et al. (2007)', '*'): dict(

        duplicate_of='Pinkleton et al. (2007)',

        reason=(
            'Same trial as Pinkleton et al. (2007), confirmed against the paper (decision D4, 2026-10-21): a secondary analysis of a quasi-experiment: the same 723 participants from 76 schools, identical arms, same six-lesson curriculum'),

        kept='Pinkleton et al. (2007)'),

    ('Austin et al. (2015)', 'Austin2015_Exp1'): dict(

        duplicate_of='Pinkleton et al. (2012)',

        reason=(
            'Same trial as Pinkleton et al. (2012), confirmed against the paper (decision D4, 2026-10-21): wave 1 is Pinkleton (2012): N = 922, 655 treatment / 267 control; Austin (2015) says the original evaluations are in Pinkleton et al.'),

        kept='Pinkleton et al. (2012)'),

    ('Austin et al. (2020 a)', '*'): dict(

        duplicate_of='Austin et al. (2020)',

        reason=(
            'Same trial as Austin et al. (2020), confirmed against the paper (decision D4, 2026-10-21): the same FoodMania! trial: 189 parent-child dyads, same counties, Extension recruitment, same IRB No. 15012'),

        kept='Austin et al. (2020)'),

    ('Austin et al. (2024)', '*'): dict(

        duplicate_of='Austin et al. (2020)',

        reason=(
            'Same trial as Austin et al. (2020), confirmed against the paper (decision D4, 2026-10-21): the 2024 paper re-analyses the same 189 dyads and cites Austin et al. (2020a, 2020b) for the trial'),

        kept='Austin et al. (2020)'),

    ('Banerjee & Greene (2007)', '*'): dict(

        duplicate_of='Banerjee & Greene (2006)',

        reason=(
            'Same trial as Banerjee & Greene (2006), confirmed against the paper (decision D4, 2026-10-21): the same 260 students in two Northeastern schools, identical classroom-randomised arms and the same attitude-scale statistics'),

        kept='Banerjee & Greene (2006)'),

    ('Banks (2025)', 'Banks2025_Exp1'): dict(

        duplicate_of='Banks & Brannon (2026)',

        reason=(
            'Same trial as Banks & Brannon (2026), confirmed against the paper (decision D4, 2026-10-21): the article is the peer-reviewed version of dissertation Study 1: same 462 recruits, same 55+1 exclusions, final N = 406, same 6 message frames; the thesis Study 2 is a different trial'),

        kept='Banks & Brannon (2026)'),

    ('Basol (2022)', 'Basol2022_Exp1'): dict(

        duplicate_of='Basol et al. (2020)',

        reason=(
            'Same trial as Basol et al. (2020), confirmed by the owner (decision D-2026-12-10, open question Q-A5): the thesis repeats the 2020 experiment (the same F, n = 96/102 and d, N = 198); D4 missed it'),

        kept='Basol et al. (2020)'),

    ('Orosz et al. (2024 a)', 'Orosz2024a_Exp2'): dict(

        duplicate_of='Orosz et al. (2023)',

        reason=(
            'Same trial as Orosz et al. (2023), confirmed by the owner (decision D-2026-12-10, open question Q-A5): the preregistered two-arm RCT among Hungarian university students (801 randomised, N = 577 at the 4-week follow-up, six testimonials and an advice letter to a relative) is reported again in the 2024 Scientific Reports paper; its Study 1 is a survey excluded as C1'),

        kept='Orosz et al. (2023)'),

    ('Basol (2022)', 'Basol2022_Exp3'): dict(

        duplicate_of='Basol et al. (2021)',

        reason=(
            'Same trial as Basol et al. (2021), confirmed against the paper (decision D4, 2026-10-21): thesis chapter 4 is the published article itself (same chapter title, same N = 1,771/1,777); the other chapters are different trials'),

        kept='Basol et al. (2021)'),

    ('Basol (2022)', 'Basol2022_Exp4'): dict(

        duplicate_of='Basol et al. (2021)',

        reason=(
            'Same trial as Basol et al. (2021), confirmed against the paper (decision D4, 2026-10-21): thesis chapter 4 is the published article itself (same chapter title, same N = 1,771/1,777); the other chapters are different trials'),

        kept='Basol et al. (2021)'),

    ('Biddlestone et al. (2025 a)', '*'): dict(

        duplicate_of='Biddlestone et al. (2025)',

        reason=(
            'Same trial as Biddlestone et al. (2025), confirmed against the paper (decision D4, 2026-10-21): byte-identical PDFs (the same SHA-256): one Political Psychology article filed twice'),

        kept='Biddlestone et al. (2025)'),

    ('Gordon et al. (2018)', '*'): dict(

        duplicate_of='Gordon et al. (2016)',

        reason=(
            'Same trial as Gordon et al. (2016), confirmed against the paper (decision D4, 2026-10-21): the 2018 brief report re-analyses the same trial: the same 165 fifth/sixth-graders, same 10-week program and three waves'),

        kept='Gordon et al. (2016)'),

    ('Greene et al. (2015)', 'Greene2015_Exp2'): dict(

        duplicate_of='Banerjee et al. (2015)',

        reason=(
            "Same trial as Banerjee et al. (2015), confirmed against the paper (decision D4, 2026-10-21): Greene et al. (2015) Sample II is the same 2011 YMD test: identical N = 171, same ages, 34 Pennsylvania schools; Greene's Sample I is a different sample"),

        kept='Banerjee et al. (2015)'),

    ('Jolley (2014)', 'Jolley2014_Exp9'): dict(

        duplicate_of='Jolley & Douglas (2017)',

        reason=(
            'Same trial as Jolley & Douglas (2017), confirmed against the paper (decision D4, 2026-10-21): 2017 Study 1 is thesis Study 9: both 267 MTurk participants, the same five conditions and cell sizes, identical cell means'),

        kept='Jolley & Douglas (2017)'),

    ('Lutzke (2019)', '*'): dict(

        duplicate_of='Lutzke et al. (2019)',

        reason=(
            'Same trial as Lutzke et al. (2019), confirmed against the paper (decision D4, 2026-10-21): identical experiment, final N = 2,750, the same 3x2 design and the same F statistics; the single-author file is the manuscript'),

        kept='Lutzke et al. (2019)'),

    ('Maertens (2022)', 'Maertens2022_Exp1'): dict(

        duplicate_of='Maertens et al. (2020)',

        reason=(
            'Same trial as Maertens et al. (2020), confirmed against the paper (decision D4, 2026-10-21): thesis Study 1 is the 2020 article: 480 Prolific participants, 415 complete cases, the same 80-participant pilot'),

        kept='Maertens et al. (2020)'),

    ('Maertens (2022)', 'Maertens2022_Exp2'): dict(

        duplicate_of='Maertens et al. (2020)',

        reason=(
            'Same trial as Maertens et al. (2020), confirmed against the paper (decision D4, 2026-10-21): thesis Study 1 is the 2020 article: 480 Prolific participants, 415 complete cases, the same 80-participant pilot'),

        kept='Maertens et al. (2020)'),

    ('Maertens (2022)', 'Maertens2022_Exp3'): dict(

        duplicate_of='Maertens et al. (2020)',

        reason=(
            'Same trial as Maertens et al. (2020), confirmed against the paper (decision D4, 2026-10-21): thesis Study 1 is the 2020 article: 480 Prolific participants, 415 complete cases, the same 80-participant pilot'),

        kept='Maertens et al. (2020)'),

    ('Maertens (2022)', 'Maertens2022_Exp4'): dict(

        duplicate_of='Maertens et al. (2020)',

        reason=(
            'Same trial as Maertens et al. (2020), confirmed against the paper (decision D4, 2026-10-21): thesis Study 1 is the 2020 article: 480 Prolific participants, 415 complete cases, the same 80-participant pilot'),

        kept='Maertens et al. (2020)'),

    ('Maertens (2022)', 'Maertens2022_Exp5'): dict(

        duplicate_of='Maertens et al. (2020)',

        reason=(
            'Same trial as Maertens et al. (2020), confirmed against the paper (decision D4, 2026-10-21): thesis Study 1 is the 2020 article: 480 Prolific participants, 415 complete cases, the same 80-participant pilot'),

        kept='Maertens et al. (2020)'),

    ('Marten & Stadtler (2025 b)', '*'): dict(

        duplicate_of='Marten et al. (2025)',

        reason=(
            "Same trial as Marten et al. (2025), confirmed against the paper (decision D4, 2026-10-21): the '2025 b' file is the author accepted manuscript of the Learning and Individual Differences article: same 254 students, final 210"),

        kept='Marten et al. (2025)'),

    ('Moravec (2020)', '*'): dict(

        duplicate_of='Moravec et al. (2020)',

        reason=(
            "Same trial as Moravec et al. (2020), confirmed against the paper (decision D4, 2026-10-21): the dissertation's chapter 3 is titled exactly like the ISR article and reports the same N = 398 Qualtrics main study"),

        kept='Moravec et al. (2020)'),

    ('Neylan et al. (2023 b)', '*'): dict(

        duplicate_of='Neylan et al. (2023)',

        reason=(
            'Same trial as Neylan et al. (2023), confirmed against the paper (decision D4, 2026-10-21): the same DOI, the same 10 pages, the extracted texts match at 0.9999: one article downloaded twice'),

        kept='Neylan et al. (2023)'),

    ('Pennycook et al. (2023)', '*'): dict(

        duplicate_of='Pennycook et al. (2024)',

        reason=(
            'Same trial as Pennycook et al. (2024), confirmed against the paper (decision D4, 2026-10-21): the 2023 working paper and the 2024 article have identical per-study Ns'),

        kept='Pennycook et al. (2024)'),

    ('Ramasubramanian (2005)', '*'): dict(

        duplicate_of='Ramasubramanian & Oliver (2007)',

        reason=(
            'Same trial as Ramasubramanian & Oliver (2007), confirmed against the paper (decision D4, 2026-10-21): identical N = 227 (196 analysed) and identical statistics to the decimals'),

        kept='Ramasubramanian & Oliver (2007)'),

    ('Ramasubramanian (2007)', '*'): dict(

        duplicate_of='Ramasubramanian & Oliver (2007)',

        reason=(
            'Same trial as Ramasubramanian & Oliver (2007), confirmed against the paper (decision D4, 2026-10-21): the Media Psychology note 1 states the same experiment included the implicit judgment-and-memory mini-study, a salami slice of the same session'),

        kept='Ramasubramanian & Oliver (2007)'),

    ('Winters (2021)', 'WintersDiss2021_Exp2'): dict(

        duplicate_of='Winters et al. (2021)',

        reason=(
            "Same trial as Winters et al. (2021), confirmed against the paper (decision D4, 2026-10-21): the thesis's Study IV is the article's CMT RCT: the same 736 randomised 1:1:1, the same recruitment, the same registration NCT04112680, the same results"),

        kept='Winters et al. (2021)'),

}


# Foreign records (decision D8, 2026-10-22): a record whose study does not appear in the
# paper its study key points at.  The coding stays as it is (all three routes carry these
# records, so removing them from the canonical route would break the IRR measurement),
# but they may not contribute to a pooled product: the paper that supports them is not in
# the corpus and was never screened.
FOREIGN_RECORD_EXCLUSIONS = {

    ('Fendt et al. (2026 x)', 'Fendt2026_Morality1'): dict(

        criterion='Record belongs to a paper that is not in the corpus (D8)',

        reason=(
            "Foreign record. `Papers/Fendt et al. (2026 x).pdf` is 'Analytic Thinking x "
            "Lateral Reading' (19 pp.) and contains no morality-framing study: the words "
            "'moral'/'morality' occur 0 times in its full PDF text layer, and it reports no "
            "MIST-8 measure. This record is 'Analytic reflection and morality framing "
            "(Study 1: pre/post accuracy discernment)' (Fendt, Martin & Pennycook, N = 914), "
            "a different paper that is not in the corpus and was never screened in "
            "master_dataset.xlsx. The coding is left in place so the three coding routes "
            "stay comparable (SB and MM carry the same record under the same key), but the "
            "record may not contribute to any pooled product (decision D8, 2026-10-22)."),

        kept=''),

    ('Fendt et al. (2026 x)', 'Fendt2026_Morality2'): dict(

        criterion='Record belongs to a paper that is not in the corpus (D8)',

        reason=(
            "Foreign record. `Papers/Fendt et al. (2026 x).pdf` is 'Analytic Thinking x "
            "Lateral Reading' (19 pp.) and contains no morality-framing study: the words "
            "'moral'/'morality' occur 0 times in its full PDF text layer, and it reports no "
            "MIST-8 measure. This record is 'Analytic reflection and morality framing "
            "(Study 2: post-only MIST-8)' (Fendt, Martin & Pennycook, N = 705), a different "
            "paper that is not in the corpus and was never screened in master_dataset.xlsx. "
            "The coding is left in place so the three coding routes stay comparable (SB and "
            "MM carry the same record under the same key), but the record may not contribute "
            "to any pooled product (decision D8, 2026-10-22)."),

        kept=''),

}


# --- families of reports that are ONE trial: the primary pools keep one report (the exclusion lists
# above drop the others); a sensitivity analysis leaves the WHOLE family out (owner decision
# D-2026-12-10, Q-A5).  ``{family name: (study keys, ...)}`` - any list of keys works; the suite builds
# one "without the <family>" table per entry (``analysis_multiverse_meta.family_sensitivity_results``).
SENSITIVITY_FAMILIES = {
    "Apuke family": ("Apuke & Gever (2023)", "Apuke et al. (2023)", "Apuke et al. (2023 a)",
                     "Apuke et al. (2023 b)", "Zhao et al. (2025)"),
}

# --- sets of studies whose effects dominate a pool: kept in every primary pool, left out together in
# the same "without ..." sensitivity analysis (owner decision Q-OWN-1222-D2: the two Brodsky studies
# have pretest SDs near the floor, so their change on the pretest SD is very large).
SENSITIVITY_STUDY_SETS = {
    "Brodsky studies": ("Brodsky (2022)", "Brodsky et al. (2023)"),
}


# --- one outcome coded twice under different names: the reported pre->post change and the posttest
# row that carries the separate pre and post cells (owner decision Q-OWN-1222-D1).  The names are join
# keys and stay as coded; ``suite_common.borrowed_duplicates`` reads this table to see that both rows
# are one cell.  ``{(study key, Study_ID, dv_name of the change row): (dv_name, group1_label,
# group2_label of the posttest row)}``.  ``None`` as arm labels: both rows carry the same labels, so one
# entry covers every arm of the outcome.
_BRODSKY = ("Brodsky et al. (2023)", "Brodsky2023_Exp1")
_BRODSKY_ARMS = ("CTRL-F", "Business-as-usual control")
_BYRD_CELL = ("Health Decision Literacy (HDL, 0-12)", "PIP (pretest-intervention-posttest)",
              "PP control (pretest-posttest no intervention)")
_MAERTENS = ("Maertens et al. (2020)", "Maertens2020_Exp1")
_FASCE = ("Fasce et al. (2026)", "Fasce2026_Exp1")
_SIEBERT = ("Siebert & Siebert (2023)", "SiebertSiebert2023_Exp1")
_SIEBERT_CONTROL = "No-debiasing control (filler)"
SAME_OUTCOME_ROWS = {
    (*_BRODSKY, "Use of lateral reading (number of 4 open-response problems read laterally): time x condition"):
        ("Use of lateral reading (number of 4 open-response problems read laterally) at posttest", *_BRODSKY_ARMS),
    (*_BRODSKY, "Use of lateral reading with an accurate trust rating (number of 4 problems): time x condition"):
        ("Use of lateral reading with an accurate trust rating (number of 4 problems) at posttest", *_BRODSKY_ARMS),
    (*_BRODSKY, "Preference for lateral reading (number of 3 multiple-choice problems selecting the lateral "
                "reading strategy): time x condition"):
        ("Preference for lateral reading (number of 3 problems selecting the lateral reading strategy) at posttest",
         *_BRODSKY_ARMS),
    ("Byrd (2025)", "Byrd2025_Exp2", "HDL improvement (pre-post change, PIP)"): _BYRD_CELL,
    ("Byrd (2025)", "Byrd2025_Exp3", "HDL improvement (pre-post change, PIP)"): _BYRD_CELL,
    (*_MAERTENS, "Perceived scientific consensus: inoculation vs control, T1 to T2"):
        ("Perceived scientific consensus: Inoculation (consensus+inoculation) vs control, immediate posttest (T2)",
         "Inoculation (consensus+inoculation)", "No-treatment control"),
    (*_MAERTENS, "Perceived scientific consensus: consensus vs control, T1 to T2"):
        ("Perceived scientific consensus: Consensus message only vs control, immediate posttest (T2)",
         "Consensus message only", "No-treatment control"),
    (*_MAERTENS, "Perceived scientific consensus: false-balance vs control, T1 to T2"):
        ("Perceived scientific consensus: false-balance vs control, immediate posttest (T2)",
         "False-balance (consensus+misinformation)", "No-treatment control"),
    (*_FASCE, "Change in endorsement of egg-cleanse usage reasons (8-item scale): tailored debunk vs control"):
        ("Endorsement of egg-cleanse usage reasons at posttest (8 items): tailored debunk vs control",
         "Tailored debunk", "Passive control"),
    (*_FASCE, "Change in endorsement of egg-cleanse usage reasons (8-item scale): non-tailored debunk vs control"):
        ("Endorsement of egg-cleanse usage reasons at posttest (8 items): non-tailored debunk vs control",
         "Non-tailored debunk", "Passive control"),
    ("Kreuer et al. (2026)", "Kreuer2026_Exp1",
     "Total rape myth acceptance (RMA), pre to post (intervention vs control)"):
        ("Total rape myth acceptance (RMA), immediate posttest",
         "Educational intervention (rape-myth debunking)", "Control (unrelated scientific article)"),
    (*_SIEBERT, "Biased opinion rating t1 to t4 (higher = more biased): counter-explanation"):
        ("Biased opinion rating at t4 (posttest): counter-explanation",
         "Counter-explanation (CE)", _SIEBERT_CONTROL),
    (*_SIEBERT, "Biased opinion rating t1 to t4 (higher = more biased): counter-speech"):
        ("Biased opinion rating at t4 (posttest): counter-speech", "Counter-speech (CS)", _SIEBERT_CONTROL),
    (*_SIEBERT, "Biased opinion rating t1 to t4 (higher = more biased): awareness training"):
        ("Biased opinion rating at t4 (posttest): awareness training", "Awareness training (AT)", _SIEBERT_CONTROL),
    ("Whitehead et al. (2025)", "Whitehead2025_Exp3", "Belief change in false science claims (post-pre change)"):
        ("Belief in false science claims at posttest (1-7)", None, None),
    ("Whitehead et al. (2025)", "Whitehead2025_Exp4", "Belief change in false science claims (post-pre change)"):
        ("Belief in false science claims at posttest (1-7)", None, None),
    ("Whitehead et al. (2025)", "Whitehead2025_Exp6",
     "Belief change in COVID-19 vaccine misinformation (post-pre change)"):
        ("Belief in COVID-19 vaccine misinformation at posttest (1-7)", None, None),
    ("Blank et al. (2019)", "Blank2019_Exp1",
     "Stereotypical memory distortion (relative stereotypicality, labelled target) — pre→post change by condition (DiD)"):
        ("Stereotypical memory distortion (relative stereotypicality of chosen answers, labelled target) — posttest (Time 2)", None, None),
    ("Blank et al. (2019)", "Blank2019_Exp1",
     "Memory accuracy (percentage of correct answers, labelled target) — pre→post change by condition (DiD)"):
        ("Memory accuracy (percentage of correct answers, labelled target) — posttest (Time 2)", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MIST accuracy: fake COVID headlines (proportion correctly judged fake) - post-pre controlled change"):
        ("MIST accuracy: fake COVID headlines (proportion correctly judged fake) - posttest", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MIST accuracy: fake general headlines (proportion correctly judged fake) - post-pre controlled change"):
        ("MIST accuracy: fake general headlines (proportion correctly judged fake) - posttest", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MIST accuracy: real COVID headlines (proportion correctly judged real) - post-pre controlled change"):
        ("MIST accuracy: real COVID headlines (proportion correctly judged real) - posttest", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MIST accuracy: real general headlines (proportion correctly judged real) - post-pre controlled change"):
        ("MIST accuracy: real general headlines (proportion correctly judged real) - posttest", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MOCRI accuracy: manipulative statements - post-pre controlled change"):
        ("MOCRI accuracy: manipulative statements - posttest", None, None),
    ("Dickinson et al. (2025)", "Dickinson2025_Exp1",
     "MOCRI accuracy: non-manipulative statements - post-pre controlled change"):
        ("MOCRI accuracy: non-manipulative statements - posttest", None, None),
    ("Wasike (2026)", "Wasike2026_Exp1",
     "Clickbait detection accuracy — clickbait and non-clickbait headlines (0-10) — pre-post change (DiD)"):
        ("Clickbait detection accuracy — clickbait and non-clickbait headlines (0-10) — post-test", None, None),
    ("Wasike (2026)", "Wasike2026_Exp1",
     "Engagement with clickbait headlines — composite (click, read, share; 1-5) — pre-post change (DiD)"):
        ("Engagement with clickbait headlines — composite (click, read, share; 1-5) — post-test", None, None),
    ("Ignat (2026)", "Ignat2026_Exp1",
     "AI-Content Discrimination Task (% correct classifications of 10 stimuli: 5 text, 5 images; 5 human-produced, 5 AI-generated) -- post-pre change, Experimental minus Control (difference-in-differences)"):
        ("AI-Content Discrimination Task (% correct classifications of 10 stimuli: 5 text, 5 images; 5 human-produced, 5 AI-generated) -- post-test, Experimental vs Control", None, None),
    ("Saleh et al. (2023)", "Saleh2023_Exp1",
     "WhatsApp messages - Perceived manipulativeness (post-pre change, DiD)"):
        ("WhatsApp messages - Perceived manipulativeness (post)", None, None),
    ("Lyons et al. (2025)", "Lyons2025_Exp1",
     "Discernment (AUC of accuracy ratings): pre-to-1-week-follow-up change, feedback vs no feedback"):
        ("Discernment (AUC of accuracy ratings), 1 week later", None, None),
    ("Ozono & Tanaka (2025)", "Ozono2025_Exp3",
     "Pseudo-psychological beliefs (BPPQ General, 5 items, 1-7) — pretest-corrected pre-to-follow-up change (DiD, No-performance vs Pure control)"):
        ("Pseudo-psychological beliefs (BPPQ General, 5 items, 1-7) — four-week follow-up (No-performance vs Pure control)", None, None),
}


ALL_EXCLUSIONS = {}
ALL_EXCLUSIONS.update(CODING_EXCLUDED_STUDIES)
ALL_EXCLUSIONS.update(NONINDEPENDENT_EXCLUSIONS)
ALL_EXCLUSIONS.update(NO_INTERVENTION_EXCLUSIONS)
ALL_EXCLUSIONS.update(CONFIRMED_DUPLICATE_TRIALS)
ALL_EXCLUSIONS.update(FOREIGN_RECORD_EXCLUSIONS)


WILDCARD = "*"


def is_excluded(study_key, experiment):
    """True if this (study_key, experiment label) is excluded for either reason.

    A pre-rename (legacy) experiment label is resolved through ``LEGACY_STUDY_IDS`` so
    that callers holding the old id still map to the current exclusion.

    An entry whose experiment label is ``"*"`` excludes **every** experiment of
    the study key.  That is what a confirmed same-trial duplicate needs: the
    whole paper is the same trial as the paper kept, so no experiment of it may
    be pooled again.
    """
    key = (str(study_key), str(experiment))
    if key in ALL_EXCLUSIONS:
        return True
    if (str(study_key), WILDCARD) in ALL_EXCLUSIONS:
        return True
    alias = LEGACY_STUDY_IDS.get(key)
    if alias is not None and (str(study_key), alias) in ALL_EXCLUSIONS:
        return True
    return False


def reason(study_key, experiment):
    e = ALL_EXCLUSIONS.get((str(study_key), str(experiment)))
    if e is None:
        e = ALL_EXCLUSIONS.get((str(study_key), WILDCARD))
    return e["reason"] if e else ""


def criterion(study_key, experiment):
    e = ALL_EXCLUSIONS.get((str(study_key), str(experiment)))
    if e is None:
        e = ALL_EXCLUSIONS.get((str(study_key), WILDCARD))
    return e.get("criterion", "Duplicate/non-independent report of an included study") if e else ""


def excluded_labels(study_key):
    """Set of excluded experiment labels for a study (for artifact-level filtering).

    Includes any pre-rename label that maps to a current excluded experiment, so a
    dataset sidecar that still carries the old artifact id is filtered too.
    """
    out = {exp for (k, exp) in ALL_EXCLUSIONS if str(k) == str(study_key)}
    for (k, old), new in LEGACY_STUDY_IDS.items():
        if str(k) == str(study_key) and (str(study_key), new) in ALL_EXCLUSIONS:
            out.add(old)
    return out


def excluded_labels_all(study_key):
    """Like ``excluded_labels`` but resolves a ``"*"`` entry to every
    experiment of the study key that the corpus actually carries.

    Callers that filter on a specific experiment label need the real
    labels, not the wildcard marker, so the labels are taken from the
    extraction files when the wildcard is in play.
    """
    labels = excluded_labels(study_key)
    if WILDCARD not in labels:
        return labels
    import glob
    import json
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "Extraction", str(study_key) + ".json")
    if os.path.isfile(path):
        try:
            data = json.load(open(path, encoding="utf-8"))
            recs = data if isinstance(data, list) else data.get("experiments", [])
            for r in recs:
                sid = r.get("Study_ID")
                if sid:
                    labels.add(str(sid))
        except Exception:
            pass
    labels.discard(WILDCARD)
    return labels


def table():
    """List of rows for the workbook's `Excluded_Experiments` sheet."""
    rows = []
    for (study_key, experiment), e in NONINDEPENDENT_EXCLUSIONS.items():
        rows.append({"study_key": study_key, "experiment": experiment,
                     "kind": "non_independent",
                     "duplicate_of": e["duplicate_of"], "kept_source": e["kept"],
                     "reason": e["reason"]})
    for (study_key, experiment), e in NO_INTERVENTION_EXCLUSIONS.items():
        rows.append({"study_key": study_key, "experiment": experiment,
                     "kind": "no_intervention",
                     "duplicate_of": "", "kept_source": e.get("kept", ""),
                     "reason": e["reason"]})
    for (study_key, experiment), e in CODING_EXCLUDED_STUDIES.items():
        rows.append({"study_key": study_key, "experiment": experiment,
                     "kind": "coding_excluded",
                     "duplicate_of": "", "kept_source": e.get("kept", ""),
                     "reason": e["reason"]})
    for (study_key, experiment), e in CONFIRMED_DUPLICATE_TRIALS.items():
        rows.append({"study_key": study_key, "experiment": experiment,
                     "kind": "confirmed_duplicate",
                     "duplicate_of": e.get("duplicate_of", ""),
                     "kept_source": e.get("kept", ""),
                     "reason": e["reason"]})
    for (study_key, experiment), e in FOREIGN_RECORD_EXCLUSIONS.items():
        rows.append({"study_key": study_key, "experiment": experiment,
                     "kind": "foreign_record",
                     "duplicate_of": "", "kept_source": e.get("kept", ""),
                     "reason": e["reason"]})
    return rows


if __name__ == "__main__":
    for r in table():
        if r["kind"] == "non_independent":
            print(f"{r['study_key']} / {r['experiment']}  ->  drop (dup of {r['duplicate_of']})")
        else:
            print(f"{r['study_key']} / {r['experiment']}  ->  drop (no intervention; "
                  f"kept: {r['kept_source']})")
    print("retained unique:", RETAINED_UNIQUE)
