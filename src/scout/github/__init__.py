"""Read-only GitHub API access."""

from scout.github.client import GitHubClient, build_http_client
from scout.github.errors import BudgetExceededError, GitHubError, RateLimitedError

__all__ = [
    "BudgetExceededError",
    "GitHubClient",
    "GitHubError",
    "RateLimitedError",
    "build_http_client",
]
