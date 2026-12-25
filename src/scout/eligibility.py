"""Hard filters, separate from scoring. Unknown information never rejects an issue."""

import re
from datetime import datetime, timedelta

from scout.config import EligibilitySettings, ProfileSettings
from scout.models import AiPolicy, Candidate, Rejection
from scout.text import has_term

_LEARNING = re.compile(
    r"\bawesome\b|cheat-?sheets?|\bcourses?\b|\btutorials?\b|\binterview|\bbooks?\b|roadmap"
    r"|\bexamples\b|\bcurated list\b|\bfirst[ -]principles?\b",
    re.IGNORECASE,
)
_TRIVIAL = re.compile(
    r"\btypos?\b|\bbroken link|\breadme\b|\bdocs?\b|\bdocumentation\b|\bspelling\b|\bchangelog\b",
    re.IGNORECASE,
)
_NOT_WORK = re.compile(
    r"^\W*(?:question|help|discussion|support)\b|\broadmap\b|\btracking issue\b|\[tracker\]"
    r"|^how (?:do|to|can)\b|\bdependency dashboard\b",
    re.IGNORECASE,
)
_DOC_LABELS = ("documentation", "docs", "question", "support", "discussion", "duplicate")
GPU_TERMS = (
    *("gpu", "gpus", "tpu", "tpus", "cuda", "rocm", "nvidia", "vram", "nccl", "tensorrt"),
    *("rtx", "a100", "h100", "h200"),
)


def check(
    candidate: Candidate, settings: EligibilitySettings, profile: ProfileSettings, now: datetime
) -> tuple[Rejection, ...]:
    """Return every rule the candidate breaks. Empty means eligible."""
    repo, issue = candidate.repository, candidate.issue
    repo_facts, facts = candidate.repository_facts, candidate.issue_facts
    labels = " | ".join(issue.labels)
    found: list[Rejection] = []

    def reject(rule: str, reason: str) -> None:
        found.append(Rejection(rule=rule, reason=reason))

    if repo.archived:
        reject("archived", "repository is archived")
    if repo.license is None:
        reject("no_license", "GitHub detects no license, so reuse terms are unclear")
    if _LEARNING.search(" ".join((repo.name, repo.description or "", *repo.topics))):
        reject("learning_resource", "repository looks like a guide or list, not software")
    if repo_facts:
        inactive = timedelta(days=settings.inactive_after_days)
        if repo_facts.last_merged_at is None:
            reject("inactive", "no merged pull request by a person among the last 50")
        elif now - repo_facts.last_merged_at > inactive:
            reject("inactive", f"last merge was {repo_facts.last_merged_at:%Y-%m-%d}")
        if repo_facts.size_gb > profile.max_repository_gb:
            reject("too_large", f"repository is {repo_facts.size_gb:.1f} GB")
        if repo_facts.outside_authors < settings.min_outside_authors:
            reject(
                "few_outsiders",
                f"only {repo_facts.outside_authors} recent merged authors from outside the team",
            )
        if profile.uses_ai and repo_facts.ai_policy is AiPolicy.BANNED:
            reject("ai_not_allowed", f"project rules say: {repo_facts.ai_policy_quote}")

    if issue.author_is_bot:
        reject("bot_author", "opened by a bot")
    if _TRIVIAL.search(issue.title):
        reject("trivial", "title suggests documentation or cosmetic work")
    if _NOT_WORK.search(issue.title):
        reject("not_actionable", "title suggests a question or tracking issue")
    if has_term(labels, _DOC_LABELS):
        reject("not_actionable", f"labels: {labels}")
    if has_term(labels, settings.reject_labels):
        reject("blocked_label", f"labels: {labels}")
    if len(issue.body.strip()) < settings.min_body_chars:
        reject("too_vague", f"description is only {len(issue.body.strip())} characters")
    if now - issue.created_at > timedelta(days=settings.max_issue_age_days):
        reject("abandoned", f"open since {issue.created_at:%Y-%m-%d}")
    if not profile.has_gpu and has_term(f"{issue.title} | {labels}", GPU_TERMS):
        reject("needs_gpu", "title or labels mention GPU hardware")

    if facts:
        if not facts.is_open:
            reject("closed", "issue has been closed")
        if facts.assigned:
            reject("assigned", "someone is assigned")
        if facts.open_closing_prs:
            numbers = ", ".join(f"#{number}" for number in facts.open_closing_prs)
            reject("competing_pr", f"open pull request would close it: {numbers}")
        if settings.reject_mentioning_prs and facts.open_mentioning_prs:
            numbers = ", ".join(f"#{number}" for number in facts.open_mentioning_prs)
            reject("possible_pr", f"open pull request mentions it: {numbers}")
        expiry = timedelta(days=settings.claim_expires_days)
        if facts.last_claim_at and now - facts.last_claim_at <= expiry:
            reject("claimed", f"a comment on {facts.last_claim_at:%Y-%m-%d} appears to claim it")
        # A later or equal confirmation keeps the issue. The report then mentions the doubt.
        if facts.last_doubt_at and (
            facts.last_confirmed_at is None or facts.last_confirmed_at < facts.last_doubt_at
        ):
            when = f"{facts.last_doubt_at:%Y-%m-%d}"
            reject("doubtful", f"a comment on {when} suggests it is fixed or not a real bug")
        on_hold = timedelta(days=settings.hold_expires_days)
        if facts.last_hold_at and now - facts.last_hold_at <= on_hold:
            reject("on_hold", f"a comment on {facts.last_hold_at:%Y-%m-%d} says it is not open yet")
    return tuple(found)
