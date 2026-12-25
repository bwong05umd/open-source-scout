"""Run configuration, loaded from TOML and validated before any network call."""

import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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


class Config(_Section):
    repositories: RepositorySettings = RepositorySettings()
    issues: IssueSettings = IssueSettings()
    github: GitHubSettings = GitHubSettings()


def load_config(path: Path) -> Config:
    """Load a config file. Raises OSError, TOMLDecodeError or ValidationError."""
    with path.open("rb") as handle:
        return Config.model_validate(tomllib.load(handle))
