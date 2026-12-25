from datetime import timedelta

import pytest

from builders import candidate, issue, issue_facts, repository, repository_facts
from conftest import NOW
from scout.config import EligibilitySettings, ProfileSettings
from scout.eligibility import check

SETTINGS = EligibilitySettings(reject_labels=("stale", "on hold"))


def rules(item, **profile):
    return {r.rule for r in check(item, SETTINGS, ProfileSettings(**profile), NOW)}


def labels(*names):
    return {"nodes": [{"name": name} for name in names]}


def test_good_candidate_passes():
    assert rules(candidate()) == set()


@pytest.mark.parametrize(
    ("rule", "overrides"),
    [
        ("archived", {"repository": repository(archived=True)}),
        ("no_license", {"repository": repository(license=None)}),
        ("learning_resource", {"repository": repository("x/awesome-databases")}),
        ("inactive", {"repository_facts": repository_facts(last_merged_at=None)}),
        (
            "inactive",
            {"repository_facts": repository_facts(last_merged_at=NOW - timedelta(days=46))},
        ),
        ("too_large", {"repository_facts": repository_facts(size_gb=22.0)}),
        ("bot_author", {"issue": issue(author={"login": "b", "__typename": "Bot"})}),
        ("trivial", {"issue": issue(title="Fix typo in README")}),
        ("not_actionable", {"issue": issue(title="[Question] How do I shard?")}),
        ("not_actionable", {"issue": issue(labels=labels("kind/docs"))}),
        ("blocked_label", {"issue": issue(labels=labels("On-Hold"))}),
        ("too_vague", {"issue": issue(body="it broke")}),
        ("abandoned", {"issue": issue(createdAt="2023-01-01T00:00:00Z")}),
        ("closed", {"issue_facts": issue_facts(is_open=False)}),
        ("assigned", {"issue_facts": issue_facts(assigned=True)}),
        ("competing_pr", {"issue_facts": issue_facts(open_closing_prs=(7,))}),
        ("on_hold", {"issue_facts": issue_facts(last_hold_at=NOW - timedelta(days=90))}),
        ("claimed", {"issue_facts": issue_facts(last_claim_at=NOW - timedelta(days=30))}),
    ],
)
def test_each_rule_rejects(rule, overrides):
    assert rules(candidate(**overrides)) == {rule}


@pytest.mark.parametrize(
    "title", ["Hang on 8x RTX 6000", "All GPUs idle", "CUDA graph leak", "TPU support"]
)
def test_gpu_issues_need_a_gpu(title):
    item = candidate(issue=issue(title=title))
    assert rules(item) == {"needs_gpu"}
    assert rules(item, has_gpu=True) == set()


def test_unknown_information_never_rejects():
    assert rules(candidate(repository_facts=None, issue_facts=None)) == set()


def test_old_claim_expires():
    old = issue_facts(last_claim_at=NOW - timedelta(days=31))
    assert rules(candidate(issue_facts=old)) == set()


def test_mentioning_pull_request_rejects_only_when_asked():
    item = candidate(issue_facts=issue_facts(open_mentioning_prs=(7,)))
    assert rules(item) == set()
    strict = SETTINGS.model_copy(update={"reject_mentioning_prs": True})
    assert [r.rule for r in check(item, strict, ProfileSettings(), NOW)] == ["possible_pr"]


def test_doubt_rejects_unless_the_problem_was_confirmed_since():
    def found(confirmed):
        doubt = NOW - timedelta(days=5)
        facts = issue_facts(last_doubt_at=doubt, last_confirmed_at=confirmed)
        return rules(candidate(issue_facts=facts))

    assert found(None) == found(NOW - timedelta(days=9)) == {"doubtful"}
    assert found(NOW - timedelta(days=5)) == found(NOW - timedelta(days=1)) == set()


def test_projects_that_rarely_merge_outsiders_can_be_skipped():
    strict = SETTINGS.model_copy(update={"min_outside_authors": 3})
    for authors, expected in ((2, ["few_outsiders"]), (3, [])):
        item = candidate(repository_facts=repository_facts(outside_authors=authors))
        assert [r.rule for r in check(item, strict, ProfileSettings(), NOW)] == expected
