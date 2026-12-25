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
