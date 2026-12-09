"""Timepoint terms are words; examples are labels that occur in the corpus."""
import pytest

import analysis_multiverse_meta as AM
import contract as CT
import metaanalysis as MA

POST, PERSIST, BOTH, NONE = "posttest", "persistence", "posttest and pre->post", "none"


def question(dv):
    post, follow, spans = AM.timing(dv)
    if follow:
        return PERSIST
    return (BOTH if spans else POST) if post else NONE


@pytest.mark.parametrize("t1, t2, posttest_type, label, expected", [
    # "follow" inside another word is not a follow-up
    ("post", None, 1, "Warning vs control, accounts with many followers (post)", POST),
    ("post", None, 5, "Intervention vs control on followers", POST),
    ("pre", "post", 5, "Shares by the users' followers", BOTH),
    ("post", None, 1, "Unfollow intentions: treatment vs control", POST),
    ("post", None, 1, "Instruction to follow the source vs control", POST),
    # follow-ups, in the fields; the label only when the fields say nothing
    ("followup_2w", None, 2, "Inoculation vs control", PERSIST),
    ("follow-up", None, 2, "", PERSIST),
    ("follow_up", None, None, "", PERSIST),
    ("followup_78w", None, 2, "", PERSIST),
    ("followup_next_academic_year", None, 2, "", PERSIST),
    ("followup_2w_W3", None, 2, "", PERSIST),
    ("post+followup_pooled", None, 3, "", PERSIST),
    ("Time 2 (7-day)", None, 2, "", PERSIST),
    ("T2_2weeks", None, 2, "", PERSIST),
    (None, None, None, "Treatment vs control at the one-week follow-up", PERSIST),
    ("post", None, 1, "Treatment vs control, before the one-week follow-up", POST),
    ("post", None, 1, "Intervention vs control, controlling for pretest", POST),
    ("post", None, 1, "Baseline vs fact-check label", POST),
    ("T0", "T3", 3, "", PERSIST),
    # waves are resolved by posttest_type
    ("wave3", None, 2, "", PERSIST),
    ("wave2", None, 1, "", POST),
    # immediate posttests
    ("post", None, 1, "posttest, 1 week after instruction began (14-week campaign)", POST),
    ("T1_immediate", None, 1, "", POST),
    ("Time 1 (immediate)", None, 1, "", POST),
    ("post_w2", None, 1, "", POST),
    ("first_endline_immediate", None, 1, "", POST),
    ("post (time 2)", None, 1, "", POST),
    ("T2", None, 1, "", POST),
    (None, None, 1, "", POST),
    ("cross_sectional", None, 4, "", POST),
    # pre->post contrasts
    ("pre", "post", 1, "", BOTH),
    ("baseline", "endline (3-5 months)", 1, "", BOTH),
    ("baseline_W1", "post_W2", 1, "", BOTH),
    ("before_labeling", "after_labeling", 5, "", BOTH),
    ("pre_verification", "post_verification", 1, "", BOTH),
    ("change_post_pre", None, 1, "", BOTH),
    ("change", None, 1, "", BOTH),
    # coded as delayed: follow-up even when the timepoint says "post"
    ("post", None, 2, "", PERSIST),
    ("post", None, "delayed", "", PERSIST),
    ("post_w2", None, 2, "", PERSIST),
    ("post", "pre", 2, "", PERSIST),
    ("baseline", "endline (3-5 months)", 2, "", PERSIST),
    (None, None, 2, "", PERSIST),
    # "both": the timepoint text decides
    ("post", None, 3, "", POST),
    ("pre", "post", 3, "", BOTH),
    ("followup_2w", None, 3, "", PERSIST),
    # a row naming only the pretest is a baseline, whatever posttest_type says
    ("pre", None, 1, "", NONE),
    ("baseline", None, 4, "", NONE),
    ("pre", "pretest", 1, "", NONE),
    ("baseline_W1", None, 1, "", NONE),
    # measured before a later step, after the contrasted intervention
    ("pre_verification", None, 1, "", POST),
    ("pre_training", None, 1, "", POST),
    # nothing to assign
    ("baseline_W1", None, 2, "", NONE),
    ("change_T2_minus_T1", None, 2, "", NONE),
])
def test_corpus_labels(t1, t2, posttest_type, label, expected):
    dv = {"timepoint_1": t1, "timepoint_2": t2, "posttest_type": posttest_type,
          "comparison_label": label}
    assert question(dv) == expected


@pytest.mark.parametrize("label", ["followers", "unfollow", "following the news", "fuller",
                                   "expressed", "prebunking"])
def test_words_are_not_matched_inside_other_words(label):
    assert not CT.says_followup(label)
    assert not CT.says_pre(label)
    assert CT.classify_timepoint(label) == "other"


def test_the_workbook_router_agrees_about_followers():
    dv = {"timepoint_1": "post", "comparison_label": "reach among followers"}
    assert MA.dv_bucket(dv) == "posttest"
    dv["comparison_label"] = "PIP (pretest-intervention-posttest) vs control"
    assert MA.dv_bucket(dv) == "posttest"
    assert MA.dv_bucket({"comparison_label": "effect at follow up"}) == "followup"


def test_the_workbook_router_reads_before_a_later_step_as_a_posttest():
    assert MA.dv_bucket({"timepoint_1": "pre_verification", "posttest_type": 1}) == "posttest"
    assert MA.dv_bucket({"timepoint_1": "pre", "posttest_type": 1}) == "pre"


def test_the_workbook_router_follows_the_delayed_coding():
    dv = {"timepoint_1": "post", "posttest_type": 2}
    assert MA.dv_bucket(dv) == "followup"
    assert MA.dv_bucket({**dv, "posttest_type": 1}) == "posttest"
    assert MA.dv_bucket({"timepoint_1": "baseline", "posttest_type": 2}) != "followup"
