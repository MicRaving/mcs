# Getting started

CodingStudio turns a folder of PDFs into a coded, double-checked, pooled evidence
base. You screen each paper, code its experiments, compare your coding with a
second coder's, and pool the effects. Everything you do lives in a **project
folder**, and every step writes a plain file there — nothing is hidden in a
database, and nothing is locked inside the app.

## The Project overview (Home)

* **Next step** - the paper to open next: your assigned papers first, else the
  first one under *To code*. **Continue** opens it.
* **One row per stage** - abstracts, full text, coding, second human coder,
  harmonization, reproduction, analysis, each with its progress and a button to
  the tab. Counts of "a person" leave the AI routes out (SB, MM, DS, OG, and any
  tag listed as `ai_tags` in `Project/project.json`). *Out of date* means codings
  changed after the last analysis run.
* **Needs you** - open review decisions, failed checks of the last run and
  duplicate studies still to settle.
* **Switch project** opens another one; **Help** shows these pages.

The numbers are counted in the background, so they can take a moment to appear.

## A project is a folder

| Folder / file | What lives there |
|---|---|
| `Papers/` | one PDF per study, named after the study's key |
| `Text/` | the PDF's text, same name, `.txt` — used by search and the text view |
| `Extraction/` | the **reference** coding: `<Key>.json`, one object per experiment |
| `Codings/` | one file per person who coded: `<Key> - <Initials>.json` |
| `Screening/` | abstract decisions, one file per screener |
| `Datasets/` | a study's public data, its `harmonizer.py` and the outputs |
| `Reproduction/` | `<Key>.md` — what was re-run and whether the paper's numbers came back |
| `Supplements/` | the paper's supplementary material |
| `Project/project.json` | the project's name and which scheme it uses |
| `Results/` | every product the analysis writes |
| `master_dataset.xlsx` | the screening workbook (abstracts and full-text verdicts) |

A study's **key** is its file name everywhere: the PDF, its text, its reference
coding, everyone's coding, its dataset folder. `Surname et al. (Year)` is the
convention, but the app only requires that the same string is used in every
folder — that is what lets it line the files up.

You do not have to create these folders by hand. *New project* makes them.

**A project in Nextcloud.** If the Nextcloud program on this computer already keeps the
project's folder in sync, the app asks before it downloads anything. *Open the synced
folder* uses no extra space, and Nextcloud sends your changes. *Use a separate copy* takes
extra space and is only needed for the team features: who else is working on a paper, paper
locks, assignments, the team's finished marks, and managing members. The app remembers that
you chose the separate copy.

## The workflow, in order

1. **Open the project.** Home, **Switch project**.
2. **Screen the abstracts** (Screening tab). Answer the inclusion criteria your
   scheme defines for each abstract.
3. **Screen the full text** (Coding tab → *Full-text exclusion*, at the top of
   the form). The same criteria, now against the whole paper.
4. **Code the paper** (Coding tab): its experiments, the arms compared, the
   outcome measures, and an effect size for each contrast.
5. **Let a second person code it.** They type their own initials in the coder
   field; their answers are saved in their own file and never touch yours.
6. **Compare** (Agreement tab → *Reliability*, then *Conflicts*). Anything the
   two coders disagree on is settled there.
7. **Bring the data together** (Harmonization tab) and **check each study**
   (Reproduction tab).
8. **Pool the evidence** (Analysis tab).

Screening and coding are independent and can run in parallel. Agreement and
analysis need the codings to be finished first.

## Your first hour

1. Open the project folder (Home → *Switch project* → *Open a folder*).
2. Type your initials in the coder field at the top right. Do this **first** —
   everything you save is filed under those initials.
3. Open **Screening** and screen five abstracts. It is the fastest way to learn
   what the corpus is about.
4. Open **Coding**, pick a paper, and read the form top to bottom without
   filling it in. The form is generated from the scheme, so it is also the
   definition of what you are expected to record.
5. Read *Coding a paper* and *Screening* here before you code for real.

## Keys

| Key | What it does |
|---|---|
| `Ctrl+K` | jump to the search box (papers, abstracts) |
| `Ctrl+S` | save now (the coding form also saves by itself) |
| `Ctrl+Enter` or `Insert` | Later: save and open the next paper (it stays unfinished; **Finish paper** has no key) |
| `Ctrl+B` | blind mode on / off |
| `Tab` / `Shift+Tab` | in coder mode, next / previous variable |
| `1`–`9`, then a second digit | in coder mode, pick that option of a closed field; for 10 and up type both digits within 0.6 s |
| `Ctrl+Enter` in a multi-line box | in coder mode, next variable (`Enter` adds a line) |
| `Y` / `N` / `U` | in screening: yes / no / unsure, then next criterion |
| `Tab` in screening | accept the pre-filled answer and go to the next criterion |

They only act in the tab they belong to: `Ctrl+S` does nothing while you are
reading the documentation.

## Where things are saved

* **Your coding** — `Codings/<Key> - <your initials>.json`, plus a readable
  `.md` note next to it. Saving twice overwrites only *your* file.
* **The reference coding** — `Extraction/<Key>.json`. Ordinary coding never
  writes there; the app only reads it.
* **Your screenings** — `Screening/<your initials>.json`, after every abstract.
* **The scheme** — next to the application, in `Schemes/<id>/`, not inside the
  project. Several projects can share one scheme.

The coding form saves by itself once you change something; screening saves when
you finish an abstract. A paper you only opened is not coded.

## When something looks wrong

| Symptom | Likely cause |
|---|---|
| A paper is greyed out or marked **missing** | its PDF is not in `Papers/`, or the file name differs from the key by one character |
| The form is empty for a paper | no `Extraction/` record and no coding of yours — start from blank |
| A field you expect is not there | the scheme does not have it; the scheme is shared by the project, not fixed by the app |
| The Analysis tab shows nothing | no `Results/` products yet — the analysis has not been run for this project |
| Your coding vanished | check the coder field: you may have saved under other initials |

## What the app does *not* do for you

* It does not fetch papers. You put the PDFs in `Papers/`.
* It does not decide what belongs in the analysis. You set the eligibility flag
  on each contrast — that flag is the single most consequential judgement in the
  whole coding.
* It does not write your methods section. It gives you the numbers, the flow of
  papers, and the agreement statistics.

## Updates

The desktop app keeps itself current (*Settings > Updates*).

* **On every start** the app asks GitHub's releases page whether a newer stable version
  exists. The check runs a few seconds after the window opens, never delays the start, and
  does nothing when you are offline. It sends only that request - no information about you or
  your projects. Pre-releases and drafts are ignored.
* **In the background** it downloads the build for your system and checks it against the
  release's `SHA256SUMS` (and its size). A download that does not match is deleted, and a
  release that publishes no checksum is never installed by itself.
* **A quiet notice** says "Update 0.x.y ready - installs when you close the app" with
  **Restart now** if you would rather not wait.
* **When you close the app** the new version is installed after the app has exited: on
  Windows the installer runs silently; on macOS the app is replaced from the downloaded zip.
  Nothing is ever replaced while the app runs. The next start is the new version.
* **If an install fails** the old version stays and the next start says why (the installer's
  log is in the update folder, `%LOCALAPPDATA%\CodingStudio\updates` on Windows). The same
  version is not tried again by itself; *Check for updates* retries it by hand.

Things to know:

* The switch **Install updates automatically** (default on) turns the start-up check, the
  download and the install on close off. *Check for updates* still works by hand.
* With two windows open, the update waits until the last one is closed.
* A copy installed for all users (under Program Files) needs administrator approval, so it
  does not install on close; use **Restart now** and confirm the prompt.
* A Flatpak is never replaced by the app: it only tells you that a version is available -
  run `flatpak update`.
* GitHub allows 60 unauthenticated requests an hour per network. An unchanged release costs
  none of them; if the limit is hit the app waits until it resets. A private repository shows
  as "no release is visible".
* Projects - including ones in Nextcloud - are not touched by an update.
* Servers and the browser mode never update themselves.
