"""Which routes the inbox lane's reconcile stage waits for, and how a SINGLE other route is triaged.

The lane's state carries ``reconcile_routes`` (default ``["ds", "mm", "sb"]``).  With MM and SB the
existing triage applies: two routes against the canonical coding give majorities, and the rule class
is applied by script.  With ONE other route (today: DS) there is no majority at all, so

* the rule class is empty and nothing is applied by script,
* every difference is an open question: those the paper can settle go to the master agent (Sonnet),
* a difference in a PROTECTED field (the human master's: eligible_primary, dv_polarity,
  Fulltext_Exclusion_Criterion, n_arms, control_group_type, Fully_Within, the numeric effect fields) -
  and a different number of experiments, which would add or drop records that carry those fields -
  goes to ``temp/inbox_route/human_queue.csv`` and never to the master agent.

The differences themselves come from the existing triage (``tier_coder_disagreements`` /
``split_coder_disagreements``: record fields, DV rows paired by name AND by contrast), run in a throw-away
mini project that holds the one other route in a slot the scripts know; the labels are put back here.

See ``Scripts/INBOX_LANE.md``.
"""
from __future__ import annotations

import json
import re

ROUTES = ("ds", "mm", "sb")
DEFAULT_ROUTES = ["ds", "mm", "sb"]
LABEL = {"ds": "DS", "mm": "MM", "sb": "SB"}

#: the human master's fields (AGENTS.md "Coder disagreements"): the master agent may not touch them
PROTECTED_RECORD = ("Fulltext_Exclusion_Criterion", "n_arms", "control_group_type",
                    "Control_Group_Type", "Fully_Within")
PROTECTED_DV = ("eligible_primary", "dv_polarity", "yi", "vi", "d_val", "g_val", "t_val", "F_val",
                "n1i", "n2i", "m1i", "m2i", "sd1i", "sd2i", "df_num", "df_den",
                "fisher_z", "fisher_z_se", "r_val", "chi2_val", "z_val", "beta_val", "beta_se",
                "n_total")
PROTECTED_FIELDS = frozenset(PROTECTED_RECORD) | frozenset(PROTECTED_DV)


def normalize_routes(value):
    """A validated, ordered, de-duplicated route list from ``"ds"`` / ``"ds,mm"`` / a list."""
    if isinstance(value, str):
        value = [p for p in re.split(r"[,\s]+", value.strip().lower()) if p]
    out = []
    for r in value or []:
        r = str(r).strip().lower()
        if r not in ROUTES:
            raise ValueError("unknown route %r (use %s)" % (r, ", ".join(ROUTES)))
        if r not in out:
            out.append(r)
    if not out:
        raise ValueError("reconcile needs at least one route")
    return [r for r in ROUTES if r in out]


def plan(routes):
    """How reconcile triages: ``voters`` are the routes compared with the canonical coding,
    ``evidence`` the routes only shown to the master agent, ``single`` whether there is no majority."""
    routes = normalize_routes(routes)
    voters = [r for r in ("mm", "sb") if r in routes]
    if voters:
        return {"routes": routes, "voters": voters, "evidence": ["ds"] if "ds" in routes else [],
                "single": len(voters) == 1}
    return {"routes": routes, "voters": ["ds"], "evidence": [], "single": True}


def slot_of(route):
    """The file slot the triage scripts know the route under (DS is carried in the SB slot)."""
    return "SB" if route == "ds" else LABEL[route]


def relabel_routes(text, label, slot):
    """``{"canonical": .., "SB": ..}`` -> the same JSON with ``slot`` renamed to ``label``."""
    if label == slot:
        return text
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return text
    if isinstance(d, dict) and slot in d:
        d = {(label if k == slot else k): v for k, v in d.items()}
    return json.dumps(d, default=str)


def is_protected(row):
    """A queue row the master agent may not settle."""
    return row.get("field") in PROTECTED_FIELDS or row.get("kind") == "n_experiments"


def classify_single(human_rows, agent_rows, label, slot):
    """Re-sort the split's queues for a SINGLE other route.

    Returns ``(human, agent)``: every protected-field row (and the experiment count) is human; what
    stays with the master agent is a question for the paper (never a majority)."""
    human, agent = [], []
    for src, is_human in ((human_rows, True), (agent_rows, False)):
        for r in src:
            r = dict(r)
            r["routes"] = relabel_routes(r.get("routes", ""), label, slot)
            if is_human:
                human.append(r)
            elif is_protected(r):
                r["rule"] = "human: protected field differs between canonical and %s (no majority)" % label
                r["why"] = ("the %s route and the canonical coding differ in a field the human master "
                            "decides (or in the experiment count, which adds or drops records that "
                            "carry such fields); the master agent does not touch it" % label)
                r.pop("resolved_value", None)
                human.append(r)
            else:
                if str(r.get("rule", "")).startswith("majority"):
                    r["rule"] = "paper: read the paper, settle the value"
                r.pop("resolved_value", None)
                agent.append(r)
    return human, agent


#: the phrases of ``build_master_agent_worklist.HEAD`` that speak of three routes
_HEAD_REWRITES = (
    ("You settle the disagreements between the three independent coding routes.",
     "You settle the disagreements between the canonical coding and ONE independent coding route (%(L)s)."),
    ("There are three routes over the same corpus:\n"
     "  canonical  Extraction/<Key>.json     (the analysis route)\n"
     "  SB         Codings/<Key> - SB.json  (SpaceBunny route)\n"
     "  MM         Codings/<Key> - MM.json  (MiniMax route)\n",
     "There are two routes over this paper:\n"
     "  canonical  Extraction/<Key>.json     (the analysis route)\n"
     "  %(L)s         Codings/<Key> - %(L)s.json  (an independent coding)\n"),
    ("You may also read the two agent codings for THIS key only\n"
     "  (Codings/<Key> - SB.json, Codings/<Key> - MM.json) to see what each route\n"
     "  claimed.",
     "You may also read the %(L)s coding for THIS key only\n"
     "  (Codings/<Key> - %(L)s.json) to see what it claimed."),
)


def rewrite_head(text, label):
    """Put the single-route wording into the worklist's head; returns ``(text, n_replaced)``."""
    n = 0
    for old, new in _HEAD_REWRITES:
        if old in text:
            text = text.replace(old, new % {"L": label})
            n += 1
    return text, n


def single_route_notice(label):
    return "\n".join([
        "ONE OTHER ROUTE, NO MAJORITY",
        "  Only the canonical coding and the %s coding exist for this key. Two routes can never form a" % label,
        "  majority, so NOTHING was settled by a rule: every item below is an open question. The",
        "  canonical value stays unless the PAPER shows the %s value (or the item is a gap the canonical" % label,
        "  coding left blank and the paper supports a value). Where the paper decides neither way, keep the",
        "  canonical value and say so. %s is a different run of the same kind of model, so its agreement" % label,
        "  with a canonical value is not evidence. Differences in protected fields and in the number of",
        "  experiments are NOT in your list: they were sent to the human master.",
    ])
