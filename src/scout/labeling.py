"""Interactive labeling in the terminal. Never shows scores, filters or evidence."""

from collections.abc import Callable
from pathlib import Path

from scout.evaluation import Dataset, Label, load_labels, save_labels
from scout.models import Candidate
from scout.text import printable, prose

BODY_PREVIEW_CHARS = 1200
CHOICES = {"s": Label.STRONG, "w": Label.WEAK, "u": Label.UNSURE}
HELP = "[s]trong  [w]eak  [u]nsure  |  [b]ack  s[k]ip  [q]uit"


def label_dataset(
    dataset: Dataset,
    path: Path,
    *,
    ask: Callable[[str], str] = input,
    show: Callable[[str], None] = print,
) -> int:
    """Label until done or quit. Saves after every answer. Returns how many remain."""
    labels = load_labels(path)
    todo = [c for c in dataset.candidates if c.issue.key not in labels]
    show("With AI help, would you be glad to build this, and able to explain it in an interview?")
    position = 0
    while position < len(todo):
        candidate = todo[position]
        show(describe(candidate, len(labels) + 1, len(dataset.candidates)))
        try:
            answer = ask(f"{HELP} > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if answer == "q":
            break
        if answer == "b":
            position = max(0, position - 1)
            labels.pop(todo[position].issue.key, None)
        elif answer == "k":
            position += 1
        elif answer in CHOICES:
            labels[candidate.issue.key] = CHOICES[answer]
            save_labels(path, labels)
            position += 1
        else:
            show("Please type one of the letters shown.")
    return sum(c.issue.key not in labels for c in dataset.candidates)


def describe(candidate: Candidate, number: int, total: int) -> str:
    repo, issue = candidate.repository, candidate.issue
    body = printable(prose(issue.body), keep_newlines=True).strip()
    body = "\n".join(line for line in body.splitlines() if line.strip())
    if len(body) > BODY_PREVIEW_CHARS:
        body = body[:BODY_PREVIEW_CHARS] + " […]"
    return "\n".join(
        (
            "",
            "=" * 78,
            f"{number} of {total}   {repo.name}   ({repo.language or 'unknown language'})",
            printable(repo.description or ""),
            "",
            printable(issue.title),
            f"labels: {printable(', '.join(issue.labels)) or 'none'}   {issue.url}",
            "-" * 78,
            body or "(no description outside of logs and templates)",
            "",
        )
    )
