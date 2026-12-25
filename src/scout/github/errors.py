"""Errors raised by the GitHub client."""


class GitHubError(Exception):
    """A request failed and retrying did not or would not help."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RateLimitedError(GitHubError):
    """GitHub asked for a longer pause than this run allows."""


class BudgetExceededError(GitHubError):
    """The run used its configured API budget."""
