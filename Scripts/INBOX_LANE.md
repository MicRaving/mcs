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
   reconcile (Sonnet) rule majorities by script, paper-class items by a master agent -> Extraction/<Key>.json
```

| stage | model (first line of the prompt) | artefacts the check validates |
|---|---|---|
| canonical | `commandcode/deepseek/deepseek-v4.1-flash` | `Extraction/<Key>.json` + `.md` (B_validate, `mark_source --verify --fields`, exclusion values within the eight codes, a dataset record: `Datasets/<Key>/SOURCE.md` **or** a `## Dataset acquisition` section) |
| ds | `commandcode/deepseek/deepseek-v4.1-flash` | `Codings/<Key> - DS.json/.md` (B_validate, mark_source) |
| mm | `opencode-go/minimax-m3.1-flash` | `Codings/<Key> - MM.json/.md` (B_validate, mark_source) |
| sb | `opencode-go/minimax-m3.1-flash` | `Codings/<Key> - SB.json/.md` (B_validate) |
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

Out of scope (later lanes): harmonizer, reproduction report, `Results/` products, adding the keys to the
analysis, the human-master decisions.
