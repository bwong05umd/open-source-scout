import random
from datetime import timedelta

import pytest
from pydantic import ValidationError

from builders import candidate, issue, issue_facts, repository, repository_facts
from conftest import NOW
from scout.config import Config, Interest, ProfileSettings, RankingSettings, Weights
from scout.models import EvidenceKind
from scout.ranking import assess, find_concepts, rank, select, signature
from scout.text import has_term, prose

CONFIG = Config(
    profile=ProfileSettings(
        languages={"Python": 1.0}, interests=(Interest(name="Databases", terms=("database",)),)
    ),
    ranking=RankingSettings(threshold=60),
)


def run(item, config=CONFIG):
    return assess(item, config, NOW)


def dimension(item, name):
    return next(d for d in run(item).score.dimensions if d.name == name)


def approachable(**overrides):
    fields = {
        "title": "API returns 500 on an empty list",
        "body": "Steps to reproduce: send []. Root cause: src/api/list.py reads the first item "
        "without checking that there is one.",
        "labels": {"nodes": [{"name": "good first issue"}]},
    }
    return issue(1, **(fields | overrides))


def test_score_is_the_weighted_sum_pulled_toward_the_prior():
    score = run(candidate()).score
    raw = sum(d.weight * d.value for d in score.dimensions)
    confidence = sum(d.weight * d.confidence for d in score.dimensions) / 100
    assert score.raw == pytest.approx(raw, abs=0.01)
    assert score.adjusted == pytest.approx(confidence * raw + (1 - confidence) * 40, abs=0.01)


def test_every_dimension_is_bounded_and_explained():
    for item in (candidate(), candidate(repository_facts=None, issue_facts=None)):
        for part in run(item).score.dimensions:
            assert 0 <= part.value <= 1
            assert 0 <= part.confidence <= 1
            assert part.evidence


def test_strong_issue_beats_weak_issue():
    weak = candidate(issue=issue(2, title="Change button color", body="Make it blue. " * 10))
    strong = candidate(issue=approachable())
    assert run(strong).score.adjusted > run(weak).score.adjusted + 10


def test_beginner_friendly_issue_beats_an_equally_documented_hard_one():
    hard = candidate(issue=issue(2, title="Deadlock when a replica leader fails over"))
    assert run(candidate(issue=approachable())).score.adjusted > run(hard).score.adjusted + 5
    assert run(hard).eligible  # harder work is ranked lower, not removed


def test_large_scope_is_less_approachable():
    small, large = candidate(issue=approachable()), candidate(issue=approachable(title="RFC: API"))
    assert dimension(large, "approachability").value < dimension(small, "approachability").value


def test_missing_facts_lower_confidence_and_are_labeled_unknown():
    known, unknown = candidate(), candidate(repository_facts=None, issue_facts=None)
    assert run(unknown).score.confidence < run(known).score.confidence
    assert run(unknown).score.adjusted < run(known).score.adjusted
    kinds = {e.kind for d in run(unknown).score.dimensions for e in d.evidence}
    assert EvidenceKind.UNKNOWN in kinds


def test_stars_alone_do_not_make_a_project_credible():
    famous = candidate(
        repository=repository(stargazers_count=500_000),
        repository_facts=repository_facts(
            distinct_authors=2, merged_last_30_days=1, last_release_at=None
        ),
    )
    modest = candidate(repository=repository(stargazers_count=2_000))
    assert dimension(famous, "credibility").value < dimension(modest, "credibility").value


def test_ranking_ignores_input_order():
    items = [run(candidate(n, repo)) for repo in ("a/x", "b/y") for n in range(1, 9)]
    expected = [item.key for item in rank(items)]
    for seed in range(5):
        random.Random(seed).shuffle(items)
        assert [item.key for item in rank(items)] == expected


def test_select_applies_threshold_repository_cap_and_limit():
    settings = RankingSettings(threshold=60, max_recommendations=3, max_per_repository=2)
    items = rank(run(candidate(n, repo)) for repo in ("a/x", "b/y") for n in (1, 2, 3))
    assert [i.key for i in select(items, settings, {})] == ["a/x#1", "a/x#2", "b/y#1"]
    assert select(items, RankingSettings(threshold=100), {}) == []


def test_select_requires_eligible_and_enriched():
    rejected = run(candidate(1, issue_facts=issue_facts(assigned=True)))
    unenriched = run(candidate(2, issue_facts=None))
    assert select([rejected, unenriched], RankingSettings(threshold=0), {}) == []


def test_seen_issue_returns_only_after_a_meaningful_change():
    before = candidate(issue_facts=issue_facts(maintainer_commented=False))
    seen = {"acme/db#1": signature(before)}
    more_chatter = candidate(issue_facts=issue_facts(maintainer_commented=False, comments=9))
    settings = CONFIG.ranking
    assert select([run(before)], settings, seen) == []
    assert select([run(more_chatter)], settings, seen) == []
    assert len(select([run(candidate())], settings, seen)) == 1  # a maintainer replied
    assert select([run(candidate())], settings, {"acme/db#1": ""}) == []  # dismissed


def test_text_matching():
    assert has_term("uses on-hold label", ["on hold"])
    assert not has_term("staleness", ["stale"])
    assert "deadlock" not in prose("ok ```\ndeadlock\n``` <!-- deadlock --> <details>deadlock")
    assert set(find_concepts("Deadlock on retry", "")) == {"concurrency", "reliability"}


def test_weights_must_total_100():
    with pytest.raises(ValidationError, match="add up to 100"):
        Weights(relevance=50)


def test_select_can_require_approachable_issues():
    easy = run(candidate(issue=approachable()))
    hard = run(candidate(2, issue=issue(2, title="Deadlock when a replica leader fails over")))
    settings = RankingSettings(threshold=0, min_approachability=0.7)
    assert select([hard, easy], settings, {}) == [easy]


def test_old_claim_ranks_below_an_unclaimed_issue():
    free = candidate(issue=approachable())
    claimed = candidate(
        issue=approachable(), issue_facts=issue_facts(last_claim_at=NOW - timedelta(days=60))
    )
    assert run(claimed).eligible
    assert run(claimed).score.adjusted < run(free).score.adjusted
