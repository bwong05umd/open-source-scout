"""Data passed between pipeline stages. ``None`` always means "unknown", never "no"."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict

MAX_BODY_CHARS = 20_000


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class DiscoverySource(StrEnum):
    WATCHLIST = "watchlist"
    ESTABLISHED = "established"
    EMERGING = "emerging"
    BEGINNER = "beginner"


class Repository(_Model):
    name: str
    url: str
    description: str | None
    stars: int
    language: str | None
    # SPDX id. GitHub reports "NOASSERTION" for a license it found but could not identify.
    license: str | None
    topics: tuple[str, ...]
    created_at: datetime
    pushed_at: datetime | None
    archived: bool
    fork: bool
    source: DiscoverySource

    @classmethod
    def from_rest(cls, data: dict[str, Any], source: DiscoverySource) -> Self:
        return cls(
            name=data["full_name"],
            url=data["html_url"],
            description=data.get("description"),
            stars=data["stargazers_count"],
            language=data.get("language"),
            license=(data.get("license") or {}).get("spdx_id"),
            topics=tuple(data.get("topics") or ()),
            created_at=data["created_at"],
            pushed_at=data.get("pushed_at"),
            archived=data["archived"],
            fork=data["fork"],
            source=source,
        )


class Issue(_Model):
    """An open issue. Title, body and labels are untrusted text written by strangers."""

    repository: str
    number: int
    title: str
    url: str
    body: str
    labels: tuple[str, ...]
    author: str | None
    author_is_bot: bool
    created_at: datetime
    updated_at: datetime
    comment_count: int

    @property
    def key(self) -> str:
        return f"{self.repository}#{self.number}"

    @classmethod
    def from_graphql(cls, node: dict[str, Any], repository: str) -> Self:
        author = node["author"] or {}  # null when the account was deleted
        return cls(
            repository=repository,
            number=node["number"],
            title=node["title"],
            url=node["url"],
            body=node["body"][:MAX_BODY_CHARS],
            labels=tuple(label["name"] for label in node["labels"]["nodes"]),
            author=author.get("login"),
            author_is_bot=author.get("__typename") == "Bot",
            created_at=node["createdAt"],
            updated_at=node["updatedAt"],
            comment_count=node["comments"]["totalCount"],
        )


class AiPolicy(StrEnum):
    BANNED = "banned"
    ALLOWED = "allowed"  # possibly with conditions, such as disclosure
    NOT_FOUND = "not_found"


class RepositoryFacts(_Model):
    """Enrichment for one repository. Pull request figures cover its last 50 merges, minus bots."""

    name: str
    fetched_at: datetime
    size_gb: float
    contributing_url: str | None
    last_release_at: datetime | None
    merged_sample: int
    merged_last_30_days: int
    last_merged_at: datetime | None
    distinct_authors: int
    # Authors GitHub does not show as team members. Employees with private membership count too.
    outside_authors: int
    outside_median_merge_hours: float | None
    # None in facts saved before this was collected.
    ai_policy: AiPolicy | None = None
    ai_policy_quote: str | None = None


class IssueFacts(_Model):
    """Enrichment for one issue."""

    key: str
    fetched_at: datetime
    issue_updated_at: datetime
    is_open: bool
    assigned: bool
    reactions: int
    comments: int
    maintainer_commented: bool
    last_claim_at: datetime | None
    open_closing_prs: tuple[int, ...]
    open_mentioning_prs: tuple[int, ...]
    # None in facts saved before these were collected.
    last_hold_at: datetime | None = None
    last_doubt_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    comments_read: int | None = None


class Candidate(_Model):
    repository: Repository
    issue: Issue
    repository_facts: RepositoryFacts | None = None
    issue_facts: IssueFacts | None = None


class EvidenceKind(StrEnum):
    FACT = "fact"
    HEURISTIC = "heuristic"
    UNKNOWN = "unknown"


class Evidence(_Model):
    kind: EvidenceKind
    text: str


class Rejection(_Model):
    rule: str
    reason: str


class DimensionScore(_Model):
    name: str
    weight: float
    value: float  # 0 to 1
    confidence: float  # 0 to 1
    evidence: tuple[Evidence, ...]

    @property
    def points(self) -> float:
        return self.weight * self.value


class Score(_Model):
    raw: float
    confidence: float
    adjusted: float
    dimensions: tuple[DimensionScore, ...]


class Assessment(_Model):
    candidate: Candidate
    rejections: tuple[Rejection, ...]
    score: Score

    @property
    def key(self) -> str:
        return self.candidate.issue.key

    @property
    def eligible(self) -> bool:
        return not self.rejections


class StageFailure(_Model):
    """A unit of work that failed without stopping the run."""

    stage: str
    target: str
    error: str


class DiscoveryResult(_Model):
    started_at: datetime
    repositories: tuple[Repository, ...]
    issues: tuple[Issue, ...]
    failures: tuple[StageFailure, ...]
    metrics: dict[str, float]


class ReportItem(_Model):
    """One recommendation. Fields named ``*_guess`` or ``generic_*`` are not verified facts."""

    key: str
    title: str
    url: str
    repository_url: str
    organization: str
    problem: str
    score: Score
    technologies: tuple[str, ...]
    concepts: tuple[str, ...]
    difficulty_guess: str
    effort_guess: str
    maintainer_activity: str
    availability: str = ""  # these are empty in reports queued before they were added
    doubt: str = ""
    ai_rules: str = ""
    related_pull_requests: tuple[int, ...]
    contributing_url: str | None
    mentioned_files: tuple[str, ...]
    blockers: tuple[str, ...]
    generic_approach: tuple[str, ...]
    roles: tuple[str, ...]
    resume_bullet_template: str
    interview_questions: tuple[str, ...]


class Report(_Model):
    day: str  # YYYY-MM-DD in the configured timezone
    threshold: float
    issues_scanned: int
    issues_eligible: int
    lookup_failures: int
    items: tuple[ReportItem, ...]
