# The coding scheme

The scheme is what the coding form is made of. It is not baked into the
application: fields, their order, their levels, the conditions under which they
appear and the screening criteria all live in a scheme file, and a project
points at one.

Open the **Scheme** tab to edit it.

## Where a scheme lives

```
<the CodingStudio folder>/Schemes/<id>/
    scheme.json      the sections, fields, choices, conditions
    criteria.json    the screening criteria and their rules
    manifest.json    name, version, description
    bundles/         the same thing packaged for agents and other tools
```

A project names its scheme in `Project/project.json`. Two projects can share one
scheme; a project can switch to another without losing its codings, because the
codings store field *names*, and the scheme keeps those names stable.

## The tab

The bar at the top has the scheme's name (open it for the name and
description, effect-size settings, field templates, loading a scheme file and
switching schemes), four parts, a status chip and **Review & save**.

| Part | What you do there |
|---|---|
| **Fields** | find a field on the left, change it in the middle, check the result on the right |
| **Screening criteria** | the abstract and full-text criteria and their auto-approval rules |
| **Versions** | every earlier version, with **Compare** and **Restore** |
| **Export** | copy the AI prompts, download the files, see where the scheme is stored |

Nothing is written until **Review & save**. It lists what changed and how many
codings are affected. The status chip checks the draft as you type; click it
for the list of problems and jump to one.

## A field

| In the editor | Meaning |
|---|---|
| **Question shown to coders** | the label in the coding form |
| **Help (behind ⓘ)** | what a coder reads when unsure |
| **Answer type** | One choice, Several, Number, Text or Yes/No |
| **Choices** | code (what is stored), label (what is shown), explanation, and how many records use the code |
| **Shown** | always, or only when another answer says so |
| **Required** | always, or only in some cases |
| **Place in the result row** | Outcome, Comparison, Numbers or Details, optionally behind *More* |
| **Technical** | stored name, what the analysis reads it as, moderator, section, order, delete |

On the right: the field as coders see it, how the corpus has answered it, and
its line in the AI prompt (with an extra instruction only AI coders read).

In the list on the left, a lock marks a field the analysis reads, and a dot
marks a field with a problem. Sections are renamed, ordered and deleted from
the `⋯` beside their name.

A closed field's explanations are kept inside its help text, one line per
choice (`1 - Lab: tested in a laboratory`). The editor shows them in the
Choices table.

### Roles

A field's name is yours to choose; its **role** is the contract with the
analysis (*Analysis reads this as* under Technical). The pipeline asks for the
field with a role, not for a field with a particular name. Changing a role is a
bigger decision than renaming a field.

## What the coding form shows

The form takes its fields, their sections, their places in a result row and the
intervention modules from the scheme, and picks up a save without a restart.
The only fields it never offers are internal ones that something else writes:
`Fully_Within`, `source_span`, `data_available`, the three corresponding-author
fields and the retired `Covariates` (`INTERNAL_FIELDS` in
`Scripts/scheme_legacy.py`).

Some field names are used by more than one intervention module. The scheme
keeps one definition per name; the extra memberships and their module-specific
wording come from the original `schema.json`.

Two settings are saved but not yet applied by the form: a condition on a whole
**section**, and **Required only in some cases**.

## The files

`Schemes/<id>/bundles/` and the **Export** part hold the scheme as
machine-readable files: the scheme itself, a JSON Schema, the coding prompt,
the screening prompt and an OpenAPI description. The copied prompt includes the
intervention modules and your unsaved changes.

## Versions

Each save keeps the version before it (the newest 20). **Restore** makes a
version the current one and keeps what you had as a new version; restoring
never removes one.

## Things to be careful about

* **A field that holds answers** (in the corpus or in coder files) keeps its
  stored name, because saved codings are not rewritten: change the *Question
  shown to coders* instead. It also cannot move between the experiment
  (study and module fields) and the result row. Moving it to another section
  or module, or to another place in the result row, is fine. A coding file
  that cannot be read, or is not downloaded, locks every field.
* **Changing a choice's code** changes the meaning of every coding that used
  it.
* **Deleting a field** leaves the stored values in the files; the form just no
  longer shows them.
* **Deleting a criterion** that screening already used leaves old verdicts
  without a criterion.

The save is refused when the scheme would not work: two fields with the same
stored name, two choices with the same code, or a condition pointing at a field
that does not exist. A broken rule expression in a screening criterion is only
a warning: that rule is skipped.
