"""Deterministic, explainable scoring. Pure functions: no I/O, clock or randomness.

Each dimension returns a value (how good) and a confidence (how much is really known). See
docs/scoring.md for the reasoning and limits.
"""

import math
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from scout.config import Config, ProfileSettings, RankingSettings
from scout.eligibility import GPU_TERMS, check
from scout.models import (
    Assessment,
    Candidate,
    DimensionScore,
    Evidence,
    EvidenceKind,
    IssueFacts,
    Repository,
    RepositoryFacts,
    Score,
)
from scout.text import FILE_PATH, has_term, prose

FACT, HEURISTIC, UNKNOWN = EvidenceKind.FACT, EvidenceKind.HEURISTIC, EvidenceKind.UNKNOWN
Result = tuple[float, float, list[Evidence]]  # value, confidence, evidence

# Engineering concepts: how strongly each suggests depth, and the words that signal it.
CONCEPTS: dict[str, tuple[float, re.Pattern[str]]] = {
    name: (weight, re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE))
    for name, weight, pattern in (
        (
            "concurrency",
            1.0,
            r"race condition|races?|deadlock\w*|concurren\w+|thread\w*|mutex|locks?|atomic\w*",
        ),
        (
            "distributed systems",
            1.0,
            r"distributed|cluster\w*|raft|leader|replica\w*|shard\w*|failover|partition\w*",
        ),
        (
            "performance",
            1.0,
            r"performance|latency|throughput|slow\w*|optimi[sz]\w+|overhead|memory leak|cach\w+",
        ),
        (
            "reliability",
            0.9,
            r"retr(?:y|ies)|timeouts?|crash\w*|hangs?|recover\w*|data loss|corrupt\w*|panics?",
        ),
        (
            "storage and queries",
            0.9,
            r"transaction\w*|index\w*|query plan\w*|optimizer|wal|compaction|snapshots?|joins?",
        ),
        (
            "networking and protocols",
            0.7,
            r"grpc|rpc|http2?|protocol\w*|stream\w+|websockets?|connection pool\w*",
        ),
        (
            "security",
            0.7,
            r"authori[sz]\w+|authenticat\w+|permission\w*|vulnerab\w+|rbac|encrypt\w+|oauth",
        ),
        ("observability", 0.6, r"tracing|traces?|metrics|telemetry|spans?"),
        ("API design", 0.5, r"apis?|endpoints?|schema\w*|interfaces?|sdk"),
    )
}
_QUANTITY = re.compile(
    r"\d[\d,.]*\s?(?:%|x\b|ms\b|seconds?\b|min(?:utes)?\b|[kmg]i?b\b|qps\b|rps\b|tokens/s)",
    re.IGNORECASE,
)
_SEVERE = re.compile(
    r"\b(?:regression|data loss|corrupt\w*|incorrect results?|wrong (?:results?|rows)|deadlock\w*"
    r"|crash\w*|memory leak|out of memory|oom)\b",
    re.IGNORECASE,
)
_REPRODUCTION = re.compile(
    r"\b(?:repro\w*|steps to|expected (?:behaviou?r|result|output)|actual (?:behaviou?r|result))\b",
    re.IGNORECASE,
)
_REASONING = re.compile(
    r"\b(?:root cause|because|trade-?offs?|alternatives?|design"
    r"|proposed (?:fix|solution|change))\b",
    re.IGNORECASE,
)
_LARGE_SCOPE = re.compile(
    r"\b(?:rfc|epic|umbrella|meta|proposal|redesign|rewrite)\b", re.IGNORECASE
)
_AUTHOR_OFFERS = re.compile(
    r"\b(?:i(?:'m| am) (?:willing|happy)|happy|willing|i can|i'd be happy) to (?:submit|open|send"
    r"|contribute|work)|\bi can (?:submit|open|send) a (?:pr|pull request)",
    re.IGNORECASE,
)
_WELCOME_LABELS = (
    "help wanted",
    "good first issue",
    "accepted",
    "contributions welcome",
    "community",
)
_BEGINNER_LABELS = (
    *("good first issue", "good first bug", "first timers only", "beginner", "beginner friendly"),
    *("easy", "starter", "low hanging fruit", "newcomer"),
)
# Concepts where a fix can look right and still be wrong, which is hard to judge as a beginner.
ADVANCED = {"concurrency", "distributed systems", "performance", "storage and queries"}
_SLOW_BUILDS = {"C++", "C", "Rust"}


def assess(candidate: Candidate, config: Config, now: datetime) -> Assessment:
    return Assessment(
        candidate=candidate,
        rejections=check(candidate, config.eligibility, config.profile, now),
        score=score(candidate, config.profile, config.ranking, now),
    )


def rank(assessments: Iterable[Assessment]) -> list[Assessment]:
    """Best first. The key breaks ties, so input order never matters."""
    return sorted(assessments, key=lambda a: (-a.score.adjusted, a.key))


def score(
    candidate: Candidate, profile: ProfileSettings, settings: RankingSettings, now: datetime
) -> Score:
    repo, issue = candidate.repository, candidate.issue
    repo_facts, facts = candidate.repository_facts, candidate.issue_facts
    text = prose(issue.body)
    concepts = find_concepts(issue.title, text)
    results: dict[str, Result] = {
        "approachability": _approachability(issue.title, text, issue.labels, concepts),
        "relevance": _relevance(repo, issue.title, text, profile),
        "depth": _depth(concepts),
        "credibility": _credibility(repo, repo_facts, now),
        "impact": _impact(issue.title, text, concepts, facts),
        "feasibility": _feasibility(text, issue.labels, repo_facts, facts),
        "storytelling": _storytelling(text, concepts, issue.comment_count),
        "hardware": _hardware(repo, text, repo_facts, profile),
    }
    weights = settings.weights.model_dump()
    dimensions = tuple(
        DimensionScore(
            name=name,
            weight=weights[name],
            value=round(_clamp(value), 4),
            confidence=confidence,
            evidence=tuple(evidence),
        )
        for name, (value, confidence, evidence) in results.items()
    )
    raw = sum(d.points for d in dimensions)
    confidence = sum(d.weight * d.confidence for d in dimensions) / 100
    # Weak evidence pulls the score toward a mediocre prior instead of letting it rank high.
    adjusted = confidence * raw + (1 - confidence) * settings.prior
    return Score(
        raw=round(raw, 2),
        confidence=round(confidence, 3),
        adjusted=round(adjusted, 2),
        dimensions=dimensions,
    )


def find_concepts(title: str, text: str) -> dict[str, float]:
    """Concepts mentioned, with strength. The title counts more than a passing mention."""
    found = {}
    for name, (weight, pattern) in CONCEPTS.items():
        if pattern.search(title):
            found[name] = weight
        elif mentions := len(pattern.findall(text)):
            found[name] = weight * (0.6 if mentions >= 3 else 0.3)
    return found


def select(
    ranked: Iterable[Assessment], settings: RankingSettings, blocked: Mapping[str, str]
) -> list[Assessment]:
    """Recommendations: enriched, eligible, above the threshold and not already seen.

    ``blocked`` maps issue keys to the signature they were last seen with. An empty signature
    blocks for good; otherwise the issue returns once its signature changes.
    """
    chosen: list[Assessment] = []
    per_repository: dict[str, int] = {}
    for item in ranked:
        name = item.candidate.repository.name
        if (
            not item.eligible
            or item.candidate.issue_facts is None
            or item.score.adjusted < settings.threshold
            or _value(item, "approachability") < settings.min_approachability
            or blocked.get(item.key) in ("", signature(item.candidate))
            or per_repository.get(name, 0) >= settings.max_per_repository
        ):
            continue
        chosen.append(item)
        per_repository[name] = per_repository.get(name, 0) + 1
        if len(chosen) >= settings.max_recommendations:
            break
    return chosen


def _value(item: Assessment, dimension: str) -> float:
    return next(part.value for part in item.score.dimensions if part.name == dimension)


def signature(candidate: Candidate) -> str:
    """Changes only when an already recommended issue deserves a second look."""
    facts = candidate.issue_facts
    engaged = facts.maintainer_commented if facts else None
    return f"title={candidate.issue.title}|maintainer={engaged}"


def is_beginner(labels: Iterable[str]) -> bool:
    return has_term(" | ".join(labels), _BEGINNER_LABELS)


def _approachability(
    title: str, text: str, labels: tuple[str, ...], concepts: dict[str, float]
) -> Result:
    """Could a newer engineer with AI help build this, check it and understand it?"""
    value, confidence, evidence = 0.35, 0.65, []
    if is_beginner(labels):
        value, confidence = value + 0.5, 0.9
        evidence.append(Evidence(kind=FACT, text="maintainers labeled it beginner friendly"))
    else:
        evidence.append(Evidence(kind=UNKNOWN, text="no beginner label"))
    if _REPRODUCTION.search(text):
        value += 0.2
        evidence.append(Evidence(kind=HEURISTIC, text="clear way to check that a fix works"))
    if _REASONING.search(text):
        value += 0.1
        evidence.append(Evidence(kind=HEURISTIC, text="explains a cause or possible fix"))
    if FILE_PATH.search(text):
        value += 0.1
        evidence.append(Evidence(kind=HEURISTIC, text="names the code involved"))
    if advanced := sorted(ADVANCED & concepts.keys()):
        value -= 0.35 * min(1, sum(concepts[name] for name in advanced))
        evidence.append(Evidence(kind=HEURISTIC, text=f"harder topics: {', '.join(advanced)}"))
    if _LARGE_SCOPE.search(title):
        value -= 0.35
        evidence.append(Evidence(kind=HEURISTIC, text="title suggests a large or undecided scope"))
    return value, confidence, evidence


def _relevance(repo: Repository, title: str, text: str, profile: ProfileSettings) -> Result:
    about = " | ".join((repo.name, repo.description or "", *repo.topics))
    in_repo = [i for i in profile.interests if has_term(about, i.terms)]
    in_issue = [i for i in profile.interests if has_term(f"{title} | {text}", i.terms)]
    area = max((i.weight for i in in_repo), default=0.0)
    issue_fit = max((i.weight for i in in_issue), default=0.0)
    language = profile.languages.get(repo.language or "", 0.2)
    names = ", ".join(i.name for i in in_repo) or "none"
    evidence = [
        Evidence(kind=HEURISTIC, text=f"repository matches interests: {names}"),
        Evidence(kind=FACT, text=f"main language: {repo.language or 'not reported'}"),
    ]
    return 0.6 * area + 0.25 * language + 0.15 * issue_fit, 0.85, evidence


def _depth(concepts: dict[str, float]) -> Result:
    if not concepts:
        text = "no known engineering concept found; the wording may just be unusual"
        return 0.2, 0.4, [Evidence(kind=UNKNOWN, text=text)]
    names = ", ".join(sorted(concepts, key=lambda name: (-concepts[name], name)))
    value = 0.2 + 0.8 * min(1, sum(concepts.values()) / 2.2)
    in_title = max(concepts.values()) >= 0.7
    evidence = [Evidence(kind=HEURISTIC, text=f"concepts mentioned: {names}")]
    return value, 0.8 if in_title else 0.65, evidence


def _credibility(repo: Repository, facts: RepositoryFacts | None, now: datetime) -> Result:
    # Stars are capped at 15% of this dimension because they are easy to inflate.
    stars = min(1, math.log10(max(repo.stars, 1)) / 5)
    age_years = (now - repo.created_at) / timedelta(days=365)
    value = 0.15 * stars + 0.10 * min(1, age_years / 2)
    evidence = [Evidence(kind=FACT, text=f"{repo.stars:,} stars, {age_years:.1f} years old")]
    if facts is None:
        evidence.append(Evidence(kind=UNKNOWN, text="pull request activity was not available"))
        return value + 0.35, 0.25, evidence
    released = facts.last_release_at and now - facts.last_release_at <= timedelta(days=180)
    value += 0.35 * min(1, facts.distinct_authors / 15)
    value += 0.25 * min(1, facts.merged_last_30_days / 30)
    value += 0.15 if released else 0
    evidence.append(
        Evidence(
            kind=FACT,
            text=f"last {facts.merged_sample} human merges came from {facts.distinct_authors} "
            f"authors; {facts.merged_last_30_days} were in the last 30 days",
        )
    )
    release = f"{facts.last_release_at:%Y-%m-%d}" if facts.last_release_at else "none on GitHub"
    evidence.append(Evidence(kind=FACT, text=f"latest release: {release}"))
    return value, 0.95, evidence


def _impact(title: str, text: str, concepts: dict[str, float], facts: IssueFacts | None) -> Result:
    evidence = []
    value = 0.15
    everything = f"{title}\n{text}"
    if quantity := _QUANTITY.search(everything):
        value += 0.3
        evidence.append(Evidence(kind=HEURISTIC, text=f"reports a measurement: {quantity[0]}"))
    if severe := _SEVERE.search(everything):
        value += 0.25
        evidence.append(Evidence(kind=HEURISTIC, text=f"describes a serious effect: {severe[0]}"))
    if "performance" in concepts:
        value += 0.15
        evidence.append(Evidence(kind=HEURISTIC, text="performance work can be benchmarked"))
    if facts is None:
        evidence.append(Evidence(kind=UNKNOWN, text="user interest was not available"))
        return value, 0.45, evidence
    value += 0.15 * min(1, (facts.reactions + facts.comments) / 8)
    evidence.append(
        Evidence(kind=FACT, text=f"{facts.reactions} reactions, {facts.comments} comments")
    )
    return value, 0.65, evidence


def _feasibility(
    text: str,
    labels: tuple[str, ...],
    repo_facts: RepositoryFacts | None,
    facts: IssueFacts | None,
) -> Result:
    value, confidence, evidence = 0.1, 0.4, []
    if repo_facts:
        confidence += 0.25
        value += 0.25 * min(1, repo_facts.outside_authors / 8)
        evidence.append(
            Evidence(
                kind=HEURISTIC,
                text=f"{repo_facts.outside_authors} recent merged authors appear to be outside "
                "the team (private members can look the same)",
            )
        )
        if (hours := repo_facts.outside_median_merge_hours) is not None:
            value += 0.15 * _clamp((720 - hours) / (720 - 72))
            evidence.append(Evidence(kind=FACT, text=f"their median merge time: {hours:.0f}h"))
        if repo_facts.contributing_url:
            value += 0.1
            evidence.append(Evidence(kind=FACT, text="has a contributing guide"))
    else:
        evidence.append(Evidence(kind=UNKNOWN, text="outside contributions were not available"))
    if has_term(" | ".join(labels), _WELCOME_LABELS):
        value += 0.15
        evidence.append(Evidence(kind=FACT, text=f"labels: {', '.join(labels)}"))
    if _REPRODUCTION.search(text):
        value += 0.15
        evidence.append(Evidence(kind=HEURISTIC, text="describes how to reproduce it"))
    if facts:
        confidence += 0.15
        if facts.maintainer_commented:
            value += 0.15
            evidence.append(Evidence(kind=FACT, text="a maintainer has commented"))
        else:
            evidence.append(Evidence(kind=UNKNOWN, text="no visible maintainer comment"))
        if facts.last_claim_at:
            value -= 0.25
            evidence.append(
                Evidence(
                    kind=HEURISTIC,
                    text=f"someone showed interest on {facts.last_claim_at:%Y-%m-%d}",
                )
            )
        if facts.open_mentioning_prs:
            numbers = ", ".join(f"#{number}" for number in facts.open_mentioning_prs)
            value -= 0.15
            evidence.append(Evidence(kind=FACT, text=f"open pull requests mention it: {numbers}"))
    if _AUTHOR_OFFERS.search(text):
        value -= 0.2
        evidence.append(Evidence(kind=HEURISTIC, text="the author may plan to fix it"))
    return value, confidence, evidence


def _storytelling(text: str, concepts: dict[str, float], comments: int) -> Result:
    value = 0.15 + 0.4 * min(1, len(concepts) / 3)
    evidence = [Evidence(kind=HEURISTIC, text=f"{len(concepts)} concepts to discuss")]
    if _REPRODUCTION.search(text):
        value += 0.15
        evidence.append(Evidence(kind=HEURISTIC, text="has a clear before and after"))
    if _REASONING.search(text):
        value += 0.2
        evidence.append(Evidence(kind=HEURISTIC, text="discusses causes or alternatives"))
    value += 0.1 * min(1, comments / 5)
    return value, 0.5, evidence


def _hardware(
    repo: Repository, text: str, facts: RepositoryFacts | None, profile: ProfileSettings
) -> Result:
    value, confidence = 1.0, 0.6
    evidence = []
    if not profile.has_gpu and has_term(text, GPU_TERMS):
        value -= 0.5
        evidence.append(Evidence(kind=HEURISTIC, text="description mentions GPU hardware"))
    if repo.language in _SLOW_BUILDS:
        value -= 0.3
        evidence.append(Evidence(kind=HEURISTIC, text=f"{repo.language} builds can be heavy"))
    if facts:
        confidence = 0.75
        value -= 0.2 * min(1, facts.size_gb / profile.max_repository_gb)
        evidence.append(Evidence(kind=FACT, text=f"repository size: {facts.size_gb:.1f} GB"))
    else:
        evidence.append(Evidence(kind=UNKNOWN, text="repository size was not available"))
    return value, confidence, evidence


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
