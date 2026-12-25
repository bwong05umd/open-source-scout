"""Run configuration, loaded from TOML and validated before any network call."""

import tomllib
from pathlib import Path
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# These strings are interpolated into GitHub search queries, so their shape is restricted.
RepoName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")]
Topic = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=50)]
Label = Annotated[str, StringConstraints(pattern=r'^[^"\\\r\n]+$', max_length=50)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RepositorySettings(_Section):
    watchlist: tuple[RepoName, ...] = ()
    exclude: tuple[RepoName, ...] = ()
    topics: tuple[Topic, ...] = ()
    min_stars: int = Field(default=1000, ge=0)
    pushed_within_days: int = Field(default=30, ge=1)
    emerging_min_stars: int = Field(default=200, ge=0)
    emerging_created_within_days: int = Field(default=365, ge=1)
    results_per_topic: int = Field(default=15, ge=1, le=1000)
    max_repositories: int = Field(default=40, ge=1)


class IssueSettings(_Section):
    updated_within_days: int = Field(default=90, ge=1)
    max_per_repository: int = Field(default=50, ge=1)
    exclude_labels: tuple[Label, ...] = ()
    exclude_linked_prs: bool = True


class GitHubSettings(_Section):
    max_concurrency: int = Field(default=8, ge=1, le=50)
    timeout_seconds: float = Field(default=20, gt=0)
    max_attempts: int = Field(default=4, ge=1, le=10)
    max_wait_seconds: float = Field(default=120, ge=0)
    api_budget: int = Field(default=800, ge=1)


Fraction = Annotated[float, Field(ge=0, le=1)]


class Interest(_Section):
    name: str
    weight: Fraction = 1.0
    terms: tuple[Annotated[str, StringConstraints(min_length=2)], ...] = Field(min_length=1)


class ProfileSettings(_Section):
    """Who the results are for. Everything personal lives here, not in code."""

    languages: dict[str, Fraction] = {}
    interests: tuple[Interest, ...] = ()
    has_gpu: bool = False
    max_repository_gb: float = Field(default=5, gt=0)


class EnrichmentSettings(_Section):
    max_issues: int = Field(default=200, ge=1)
    cache_hours: float = Field(default=24, ge=0)


class EligibilitySettings(_Section):
    min_body_chars: int = Field(default=100, ge=0)
    max_issue_age_days: int = Field(default=730, ge=1)
    inactive_after_days: int = Field(default=45, ge=1)
    claim_expires_days: int = Field(default=30, ge=0)
    reject_labels: tuple[str, ...] = ()


class Weights(_Section):
    relevance: float = Field(default=25, ge=0)
    depth: float = Field(default=20, ge=0)
    credibility: float = Field(default=15, ge=0)
    impact: float = Field(default=15, ge=0)
    feasibility: float = Field(default=10, ge=0)
    storytelling: float = Field(default=10, ge=0)
    hardware: float = Field(default=5, ge=0)

    @model_validator(mode="after")
    def _sum_to_100(self) -> Self:
        total = sum(self.model_dump().values())
        if abs(total - 100) > 1e-6:
            raise ValueError(f"weights must add up to 100, not {total:g}")
        return self


class RankingSettings(_Section):
    weights: Weights = Weights()
    threshold: float = Field(default=75, ge=0, le=100)
    # Score assumed for an opportunity about which nothing is known.
    prior: float = Field(default=40, ge=0, le=100)
    max_recommendations: int = Field(default=5, ge=1)
    max_per_repository: int = Field(default=2, ge=1)


class ReportSettings(_Section):
    # Decides which calendar day a report belongs to.
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, KeyError, OSError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value


class Config(_Section):
    repositories: RepositorySettings = RepositorySettings()
    issues: IssueSettings = IssueSettings()
    github: GitHubSettings = GitHubSettings()
    profile: ProfileSettings = ProfileSettings()
    enrichment: EnrichmentSettings = EnrichmentSettings()
    eligibility: EligibilitySettings = EligibilitySettings()
    ranking: RankingSettings = RankingSettings()
    report: ReportSettings = ReportSettings()


def load_config(path: Path) -> Config:
    """Load a config file. Raises OSError, TOMLDecodeError or ValidationError."""
    with path.open("rb") as handle:
        return Config.model_validate(tomllib.load(handle))
