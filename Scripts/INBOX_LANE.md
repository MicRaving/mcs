# The inbox lane

New full texts dropped into `Papers/inbox/` go through **intake -> canonical extraction (+ dataset
acquisition) -> three blind coder routes (DS, MM, SB) -> reconciliation** and end as a reconciled
canonical `Extraction/<Key>.json`.  One script, `Scripts/inbox_route.py`, owns the per-paper state and
hands out the work; it **never spawns an agent** - the parent session or a scheduled task dispatches
the subagents with `--next-stage` + `--prompt` and records the outcome with `--check` / `--mark`.

```
Papers/inbox/*.pdf --intake--> key assigned, Papers/<Key>.pdf, Text/<Key>.txt
   canonical (DeepSeek)  Extraction/<Key>.json+.md, Datasets/<Key>/, Supplements/
        | Fulltext_Exclusion_Criterion non-empty -> STOP (state "excluded"; `--continue <Key>` overrides)
   ds (DeepSeek)  Codings/<Key> - DS.json+.md      blind, one job per key at a time
   mm (MiniMax)   Codings/<Key> - MM.json+.md      (`--parallel-routes` lifts the one-job rule
   sb (MiniMax)   Codings/<Key> - SB.json+.md       for the three blind routes of one key)
   harmonize (DeepSeek) Datasets/<Key>/ harmonizer + products, reproduction script, Reproduction/<Key>.md
        only when Datasets/<Key>/ holds acquired raw data, else auto-closed `skipped`; independent of ds/mm/sb
   reconcile (Sonnet) rule majorities by script, paper-class items by a master agent -> Extraction/<Key>.json
        (reconcile and harmonize never wait for each other)
```

| stage | model (first line of the prompt) | artefacts the check validates |
|---|---|---|
| canonical | `commandcode/deepseek/deepseek-v4.1-flash` | `Extraction/<Key>.json` + `.md` (B_validate, `mark_source --verify --fields`, exclusion values within the eight codes, a dataset record: `Datasets/<Key>/SOURCE.md` **or** a `## Dataset acquisition` section) |
| ds | `commandcode/deepseek/deepseek-v4.1-flash` | `Codings/<Key> - DS.json/.md` (B_validate, mark_source) |
| mm | `opencode-go/minimax-m3.1-flash` | `Codings/<Key> - MM.json/.md` (B_validate, mark_source) |
| sb | `opencode-go/minimax-m3.1-flash` | `Codings/<Key> - SB.json/.md` (B_validate) |
| harmonize | `commandcode/deepseek/deepseek-v4.1-flash` | the products of AGENTS.md step 3 + `harmonizer.py`, `<Key> - reproduction.py`, `Reproduction/<Key>.md`; then, on a **temp mini project**: the harmonizer re-run twice (deterministic, same content as delivered), `audit_harmonizers` (7/7 clauses), `audit_polarity` (0 mismatches), `validate_polarity`, structural contract (`_01` twins span 0-1, no `flag_*_01`, sidecar columns and polarity vocabulary, `exclusions.csv`/`conditions.csv` headers and roles), the reproduction engine (`run_reproducers --only <Key>` there: no crash, `repro_facts.json`), and `parse_reproduction_reports` (the five elements, not a stub, `**reproduced:**` verdict) |
| reconcile | `claude-agent/sonnet#high` | `Extraction/<Key>.json` valid **and** every protected field unchanged |

## Commands

```
python Scripts/inbox_route.py --intake [--dry-run] [--offline]
python Scripts/inbox_route.py --status [--json]
python Scripts/inbox_route.py --next-stage N [--with-prompt] [--parallel-routes]   # claims what it returns
python Scripts/inbox_route.py --prompt "<Key>" canonical|ds|mm|sb|reconcile        # the exact subagent prompt
python Scripts/inbox_route.py --check  "<Key>" <stage>                              # validates the artefacts
python Scripts/inbox_route.py --mark   "<Key>" <stage> done|failed|todo             # done only when the check passes
python Scripts/inbox_route.py --sweep                                               # running + artefacts valid -> done; stale (4 h) -> failed
python Scripts/inbox_route.py --continue "<Key>"                                    # route an excluded key on anyway
python Scripts/inbox_route.py --c3-list [--no-fetch]                                # Results/c3_only_candidates.csv
python Scripts/inbox_route.py --harmonize-review-list [--json] [--all] [--review-prompt]  # the single Sonnet review
python Scripts/inbox_route.py --harmonize-reviewed "<Key>" ["<Key>" ...]            # drop reviewed keys from that list
```

`--root <project>` (or `INBOX_ROOT` / `CODING_STUDIO_ROOT`) points the script at a project folder;
without it the folder holding `Scripts/` is the project.  The prompts print the project path and, when
the script lives outside the project, the `--root` argument for the lane check.

### Dispatching (what a scheduled task does)

1. `python Scripts/inbox_route.py --sweep`
2. `python Scripts/inbox_route.py --next-stage 4 --with-prompt` -> a JSON list of
   `{key, stage, model, prompt_cmd, prompt}`; each job is already marked `running` (never two jobs on one
   key, never a job handed out twice).
3. spawn one subagent per item on `item.model` with `item.prompt` as its task.
4. when it returns: `--check "<Key>" <stage>`; on `OK` -> `--mark ... done`, otherwise `--mark ... failed`
   (a stage is retried up to 3 times, then the key is `blocked` until `--mark ... todo`).
A reconcile job whose worklist is empty is closed by `--next-stage` itself (`"auto"` in the item).

## Intake

For every `Papers/inbox/*.pdf`: the DOI is read from the PDF (first pages, Springer-style file names) and
resolved at OpenAlex (generic User-Agent, only the DOI / title is sent - no e-mail, nothing about the
project); a DOI that is merely a reference on page 1 is rejected by a title check.  The file is **identified
by its content, never by its file name** (the pilot's `Abascal (2023).pdf` was a Hoes et al. paper).

* **Screening records** (`an`) are matched by DOI, else by title (>= .93); every match carries OG's
  abstract decision and the `c3_only` flag (see below).  Several records for one report are normal and
  only flagged.
* **Duplicates** of a coded study (same PDF bytes, same DOI, title similarity >= .9, or >= .75 in the same
  year) are **not** keyed: the file is archived with a `*.intake.json` and the row in
  `temp/inbox_route/intake_log.csv` says `duplicate` and names the key.  Resolve it by hand.
* **Study key**: `Surname et al. (Year)` / `A & B (Year)` / `A (Year)` from the OpenAlex authors; particles
  stay lowercase (`van der Linden`); on a collision the first free ` (Year a)` ... suffix; existing keys
  are never renamed (the state carries a `key_collision` flag for the owner).  A paper whose authors or
  year cannot be resolved stays in the inbox (`needs_owner`).
* Placed additively: `Papers/<Key>.pdf` (copy), `Text/<Key>.txt` (page texts); the original moves to
  `archive/_inbox_processed_<date>/`.  An already registered file (same bytes) is `already_in_lane`.

## Decisions and rules

* **C3-only records.** Owner decision 2026-12-14: a record OG excluded **only** on C3 (C3 = No, no other
  criterion No) is eligible for full-text extraction.  Its prompt says so and tells the canonical agent to
  judge C3 on the full text.  `--c3-list` writes `Results/c3_only_candidates.csv` (record, DOI, whether a
  PDF is in `Papers/` / the lane / the inbox, the open-access fetch result, `needs_owner`); it fetches
  **one** PDF per report (twins share it), keeps a download only when it is a PDF whose first pages contain
  the title, never logs in, and drops what it finds into `Papers/inbox/c3_<an>.pdf` for the next intake.
* **Exclusion stops the lane.** A non-empty `Fulltext_Exclusion_Criterion` on the canonical coding sets
  `excluded`; ds/mm/sb/reconcile never run (`--continue` overrides).  The paper is still fully coded.
* **Independence.** DS/MM/SB prompts forbid `Extraction/<Key>.*`, other `Codings/<Key> - *`,
  `Reproduction/<Key>.*` and derived `Datasets/<Key>/` products; the raw deposit and `SOURCE.md` are fine.
* **Scope of the coders.** DS is told to skip its retrieval, harmonizer and reproduction sections (the
  canonical stage owns the acquisition; harmonization / reproduction are a later lane); SB writes no
  harmonizer and needs no source spans.
* **Reconciliation** (`reconcile_prep`): the corpus-wide triage scripts (`tier_coder_disagreements`,
  `split_coder_disagreements`, `apply_coder_majority_fixes`, `build_master_agent_worklist`) read their own
  folder as the project, so they run in a **throw-away mini project** under
  `temp/inbox_route/work/<Key>/` that holds only this key's canonical + MM + SB files - nothing else in
  `Extraction/`, `Codings/` or `Results/` is touched.  Rule majorities are written back to
  `Extraction/<Key>.json` (the original archived to `archive/_inbox_reconcile_<date>/`); the human-master
  items are appended to `temp/inbox_route/human_queue.csv`; the master agent's worklist becomes the
  Sonnet prompt.  DS enters as supporting evidence (`ds_vs_canonical.csv`): it shares a model family with
  the canonical route, so canonical + DS agreeing is **not** a majority.  A snapshot of the protected
  fields (`Fulltext_Exclusion_Criterion`, `n_arms`, `control_group_type`, `Fully_Within`, `eligible_primary`,
  `dv_polarity`, the numeric effect fields) is taken after the rules; the `reconcile` check fails if the
  master agent changed one.
* **Additive only.** The lane writes `Papers/`, `Text/`, `Extraction/`, `Codings/`, `Datasets/`,
  `Supplements/` and `Results/c3_only_candidates.csv` for **new** keys; its own bookkeeping is in
  `temp/inbox_route/` (state + backup + `temp/inbox_route_state_mirror.json`, `intake_log.csv`,
  `human_queue.csv`, `work/<Key>/`).  An existing artefact is never overwritten.

## Which routes reconcile waits for (`reconcile_routes`)

A lane-level setting in the state (`reconcile_routes`, default `["ds", "mm", "sb"]`; a state file without it
behaves exactly as before).  `python Scripts/inbox_route.py --set-reconcile-routes ds` writes it
(`ds`, `mm`, `sb`, any comma list); `--status` shows it.

* **Queue.** `reconcile` is runnable when the canonical stage and every listed route are done.  A route that
  is **not** listed is not handed out by `--next-stage` / `--has-work` / `--status`, even to a worker whose
  `--stages` names it (`--stages mm,sb` gets nothing); `--allow-unlisted-routes` is the explicit override
  for reliability codings.  A key that is already reconciled is never reconciled again: a route that
  arrives later (the setting widened, or `--allow-unlisted-routes`) is only **compared** -
  `--compare-route "<Key>" ds|mm|sb` writes `temp/inbox_route/work/<Key>/<route>_compare.csv` (protected
  differences / open questions) and touches nothing else.  The reconcile slot records `routes` it was
  settled against.
* **With MM and/or SB** the triage is the established one: majorities by script, the rest to the master
  agent, DS (when listed) as supporting evidence.
* **With ONE other route (today DS)** there is no majority, so the rule class is empty and no script edits the
  canonical coding.  The existing triage still finds the differences, in a mini project that holds the
  canonical file and the other route (record fields; DV rows paired by name **and** by contrast, as in
  `tier_coder_disagreements`' contrast-aligned pass), and `inbox_reconcile.classify_single` sorts them:
  * **human queue** (`temp/inbox_route/human_queue.csv`): every difference in `eligible_primary`,
    `dv_polarity`, `Fulltext_Exclusion_Criterion`, `n_arms`, `control_group_type`, `Fully_Within` or a
    numeric effect field, and a different number of experiments (it would add or drop records that carry
    those fields).  The master agent never sees them.
  * **master agent** (Sonnet): everything else is an open question for the paper (record facts,
    taxonomies, domains, labels, gaps the canonical coding left).  The canonical value stays unless the
    paper shows the other value; DS agreeing with a canonical value is not evidence.  The worklist head is
    rewritten for one route.
  * Only protected differences, or none: no Sonnet job - `--next-stage` closes reconcile by itself.
* The lane check for `reconcile` is unchanged: the canonical file must still validate and no protected
  field may differ from the snapshot taken at prep (the snapshot now also covers `fisher_z`, `r_val`,
  `chi2_val`, `z_val`, `beta_val`, `beta_se`, `n_total`).

## The harmonize stage

Owner decision 2026-12-14: the lane also harmonizes and reproduces the acquired primary datasets, done by
DeepSeek; Sonnet only reviews once, at the end.

* **Runnable** after `canonical` is done, when the key is not excluded (or was `--continue`d) and
  `Datasets/<Key>/` holds raw data files (`inbox_harmonize.data_files`: data extensions, not `SOURCE.md`,
  notes, code or products).  Otherwise `--sweep` / `--next-stage` / `--has-work` close the stage as
  `skipped` with the reason in the state.  It is a job like the others: one job per key unless
  `--parallel-routes`; `--stages harmonize` (or `canonical,ds,harmonize`) selects it.  It does not gate
  the key's `done` phase, and a harmonize that failed 3 times does not block the coding stages.
* **State files written before the stage existed** need no migration: a missing `harmonize` slot reads
  as `todo` and is created when the first job is handed out.
* **The prompt** sends the agent to `HARMONIZER_INSTRUCTIONS.md` and `AGENTS.md` step 3: wide
  `harmonized.csv(.gz)`, `harmonized_variables.csv`, `exclusions.csv`, `conditions.csv`, `variables.csv`,
  `harmonizer.py` in `Datasets/<Key>/`; then `generate_repro_wrappers.py --key` (or a bespoke script),
  the report `Reproduction/<Key>.md` with the five required elements, from the printed numbers plus >= 5
  cells of the paper checked against the wide table.  It may read `Extraction/<Key>.json` (read only),
  never the blind codings; it must not run `run_harmonizers.py` / `run_reproducers.py` (they rewrite shared
  `Results/` files with one study).
* **The check** (`check_harmonize`, ~1-3 minutes) runs in `temp/inbox_route/work/<Key>/mini_check`, a copy
  of this key only, so the corpus-wide audits and the reproduction runner never touch the real `Results/`.
  Its slow result is cached against the products' signature (`harmonize_check.json`), so sweeps do not
  repeat it, and a sweep waits until no product was written in the last 2 minutes.  The durable
  `repro_facts.json` / `repro_results.csv` that the engine produces there are copied into the real
  `Datasets/<Key>/` when absent (never overwritten).  Datasets over 1.5 GB are refused by the check
  (owner review).
* **`--harmonize-review-list`** lists the keys whose harmonize is `done` and not yet reviewed, with the
  harmonizer, products, reproduction script and report, the audit summary file and its headline numbers
  (`--json` for machines, `--all` to include reviewed ones).  `--review-prompt` prints ONE Sonnet review
  prompt for all of them (conditions and roles, DVs and polarity, exclusions, two printed cells, silent
  distortions; report only, no coding edits); `--harmonize-reviewed <Key>...` records that it was done.

Out of scope (later lanes): `Results/` products, adding the keys to the analysis, the human-master
decisions, the Datasets-hygiene pruning of the new folders.
