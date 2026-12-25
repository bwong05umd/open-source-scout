"""Builds the daily report and renders it as Markdown. JSON is the model's own dump.

Everything is derived from collected facts or fixed templates, and templates are labeled as such.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from scout.config import Config
from scout.models import AiPolicy, Assessment, EvidenceKind, IssueFacts, Report, ReportItem
from scout.ranking import ADVANCED, find_concepts, is_beginner
from scout.text import FILE_PATH, printable, prose

PROBLEM_CHARS = 400

# Concept -> (interview question, relevant role)
_GUIDES = {
    "concurrency": (
        "How did you reproduce the race reliably, and how do you know the fix is correct?",
        "Systems engineer",
    ),
    "distributed systems": (
        "What happens to your change when a node fails halfway through?",
        "Distributed systems engineer",
    ),
    "performance": (
        "How did you measure the problem, and what did you rule out before changing code?",
        "Performance engineer",
    ),
    "reliability": (
        "Which failure modes did you consider, and which did you leave out?",
        "Site reliability engineer",
    ),
    "storage and queries": (
        "What guarantees did the storage layer make, and how did you preserve them?",
        "Database engineer",
    ),
    "networking and protocols": (
        "How did you keep older clients working?",
        "Infrastructure engineer",
    ),
    "security": (
        "What was the threat, and how did you test that it is closed?",
        "Security engineer",
    ),
    "observability": (
        "How would an on-call engineer use what you added?",
        "Platform engineer",
    ),
    "API design": (
        "Which alternative designs did you reject, and why?",
        "Backend engineer",
    ),
}


def report_day(now: datetime, config: Config) -> str:
    return now.astimezone(ZoneInfo(config.report.timezone)).date().isoformat()


def build_report(
    ranked: Sequence[Assessment],
    chosen: Sequence[Assessment],
    lookup_failures: int,
    config: Config,
    now: datetime,
) -> Report:
    return Report(
        day=report_day(now, config),
        threshold=config.ranking.threshold,
        issues_scanned=len(ranked),
        issues_eligible=sum(item.eligible for item in ranked),
        lookup_failures=lookup_failures,
        items=tuple(_item(assessment) for assessment in chosen),
    )


def _item(assessment: Assessment) -> ReportItem:
    candidate = assessment.candidate
    repo, issue = candidate.repository, candidate.issue
    repo_facts, facts = candidate.repository_facts, candidate.issue_facts
    text = " ".join(printable(prose(issue.body), keep_newlines=True).split())
    strengths = find_concepts(issue.title, text)
    concepts = sorted(strengths, key=lambda name: (-strengths[name], name))[:4]
    difficulty, effort = _difficulty(strengths, issue.labels)

    blockers = []
    doubt = ""
    if facts and not facts.maintainer_commented:
        blockers.append("No visible maintainer reply yet, so ask whether a fix is wanted")
    if facts and facts.open_mentioning_prs:
        blockers.append("Other open pull requests mention this issue")
    if facts and facts.last_doubt_at:
        doubt = (
            f"A comment on {facts.last_doubt_at:%Y-%m-%d} questions whether this is still a bug. "
            "Reproduce it first"
        )
    if repo.license == "NOASSERTION":
        blockers.append("GitHub could not identify the license, so read it first")
    hardware = next(d for d in assessment.score.dimensions if d.name == "hardware")
    blockers += [e.text for e in hardware.evidence if e.kind is EvidenceKind.HEURISTIC]

    ai_rules = "Unknown, so check the contributing guide"
    if repo_facts and repo_facts.ai_policy is AiPolicy.NOT_FOUND:
        ai_rules = "None found, so check the contributing guide"
    elif repo_facts and repo_facts.ai_policy_quote:
        ai_rules = f'Read them first. Found: "{printable(repo_facts.ai_policy_quote)}"'

    activity = "Unknown"
    if repo_facts:
        activity = (
            f"{repo_facts.merged_last_30_days} of the last {repo_facts.merged_sample} human pull "
            "requests merged in the past 30 days"
        )
        if repo_facts.outside_median_merge_hours is not None:
            activity += (
                f"; apparent outsiders waited a median {repo_facts.outside_median_merge_hours:.0f}h"
            )
    skill = " and ".join(concepts[:2]) or "software engineering"
    return ReportItem(
        key=issue.key,
        title=printable(issue.title),
        url=issue.url,
        repository_url=repo.url,
        organization=repo.name.split("/")[0],
        problem=_shorten(text, PROBLEM_CHARS) or "No description outside of logs and templates",
        score=assessment.score,
        technologies=tuple(filter(None, (repo.language, *repo.topics[:5]))),
        concepts=tuple(concepts),
        difficulty_guess=difficulty,
        effort_guess=effort,
        maintainer_activity=activity,
        related_pull_requests=facts.open_mentioning_prs if facts else (),
        availability=_availability(facts),
        doubt=doubt,
        ai_rules=ai_rules,
        contributing_url=repo_facts.contributing_url if repo_facts else None,
        mentioned_files=tuple(dict.fromkeys(FILE_PATH.findall(text)))[:5],
        blockers=tuple(blockers),
        generic_approach=(
            "Read the contributing guide and comment to confirm the approach before coding",
            "Ask your AI tool to explain the code involved, then reproduce the problem yourself",
            "Write a failing test, then make the smallest change that passes it",
            "Measure before and after if the issue is about speed or memory",
            "Open a pull request only when you can explain every line without the AI tool",
        ),
        roles=tuple(dict.fromkeys(_GUIDES[name][1] for name in concepts)) or ("Backend engineer",),
        resume_bullet_template=(
            f"Resolved [problem] in {repo.name}, applying {skill}; [measured result once merged]"
        ),
        interview_questions=tuple(_GUIDES[name][0] for name in concepts[:3])
        or ("What was the root cause, and how did you find it?",),
    )


def _availability(facts: IssueFacts | None) -> str:
    if facts is None or facts.comments_read is None:
        return "Unknown, so read the comments first"
    if facts.last_claim_at:
        return (
            f"Someone showed interest on {facts.last_claim_at:%Y-%m-%d}, and no newer claim was "
            "found. Ask whether they are still on it"
        )
    read = f"{facts.comments_read} of {facts.comments}" if facts.comments else "no"
    return f"No claim found ({read} comments read). Check again before you start"


def _difficulty(strengths: Mapping[str, float], labels: Iterable[str]) -> tuple[str, str]:
    if is_beginner(labels):
        return "beginner friendly (maintainer label)", "a few days part-time"
    advanced = sum(strengths.get(name, 0) for name in ADVANCED)
    if advanced >= 1.5:
        return "hard", "2 to 4 weeks part-time"
    if advanced >= 0.5 or len(strengths) >= 4:
        return "moderate", "1 to 2 weeks part-time"
    return "approachable", "a few days part-time"


def render_markdown(report: Report) -> str:
    lines = [f"# Open Source Scout: {report.day}", "", summary(report), ""]
    for place, item in enumerate(report.items, 1):
        score = item.score
        lines += [
            f"## {place}. {escape(item.title)}",
            "",
            f"[{escape(item.key)}]({item.url}) in [{escape(item.organization)}]"
            f"({item.repository_url})",
            "",
            f"> {escape(item.problem)}",
            "",
            f"**Score {score.adjusted:.0f}/100**, {score.confidence:.0%} confidence",
            "",
            "| Dimension | Points | Evidence |",
            "|---|---:|---|",
        ]
        for part in score.dimensions:
            evidence = "; ".join(f"{escape(e.text)} ({e.kind})" for e in part.evidence)
            lines.append(f"| {part.name} | {part.points:.1f}/{part.weight:g} | {evidence} |")
        related = ", ".join(f"#{number}" for number in item.related_pull_requests)
        facts = [
            ("Technologies", ", ".join(item.technologies)),
            ("Concepts", ", ".join(item.concepts)),
            ("Maintainers", item.maintainer_activity),
            ("Open pull requests mentioning it", related or "none found"),
            ("Files named in the issue (not checked)", ", ".join(item.mentioned_files)),
            ("Is anyone on it", item.availability),
            ("Is it still a bug", item.doubt),
            ("Project rules on AI", item.ai_rules),
            ("Watch out for", "; ".join(item.blockers)),
            ("Rough guess", f"{item.difficulty_guess}, {item.effort_guess}"),
            ("Relevant roles", ", ".join(item.roles)),
        ]
        lines += ["", *(f"- **{name}:** {escape(value)}" for name, value in facts if value)]
        if item.contributing_url:
            lines.append(f"- [Contributing guide]({item.contributing_url})")
        lines += ["", "**General approach** (not specific to this issue)", ""]
        lines += [f"{number}. {step}" for number, step in enumerate(item.generic_approach, 1)]
        lines += ["", "**Interview questions to prepare for**", ""]
        lines += [f"- {question}" for question in item.interview_questions]
        lines += [
            "",
            "**Resume bullet template** (fill in only after it is merged)",
            "",
            escape(item.resume_bullet_template),
            "",
        ]
    return "\n".join(lines)


def summary(report: Report) -> str:
    count = len(report.items)
    found = (
        f"{count} {'opportunity' if count == 1 else 'opportunities'}"
        if count
        else "Nothing cleared the bar today"
    )
    text = (
        f"{found}, from {report.issues_scanned:,} issues scanned and {report.issues_eligible:,} "
        f"eligible. Minimum score: {report.threshold:g}."
    )
    if report.lookup_failures:
        text += f" {report.lookup_failures} lookups failed, so some issues may be missing."
    return text


def escape(text: str) -> str:
    """Neutralize Markdown in untrusted text, so it cannot add links, images or table cells."""
    return re.sub(r"([\\`*_{}\[\]()<>#|~!])", r"\\\1", " ".join(text.split()))


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
