"""Labeled dataset and ranking metrics.

Labels are the user's own judgment, collected without showing scores. Otherwise the evaluation
would only measure agreement with the ranking itself.
"""

import json
import math
import random
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, ConfigDict

from scout.models import Assessment, Candidate

POOL_SIZE = 20
TOP = 5


class Label(StrEnum):
    STRONG = "strong"
    UNSURE = "unsure"
    WEAK = "weak"


GAIN = {Label.STRONG: 2, Label.UNSURE: 1, Label.WEAK: 0}


class Dataset(BaseModel):
    """Frozen inputs, so later ranking changes are compared on identical data."""

    model_config = ConfigDict(frozen=True)

    sampled_at: datetime
    candidates: tuple[Candidate, ...]


def sample(
    ranked: Sequence[Assessment], *, count: int, seed: int, now: datetime, max_per_repo: int = 8
) -> Dataset:
    """Pick a varied set: 85% eligible, split evenly by score third, and 15% rejected.

    A purely random sample would be mostly weak issues. The order is shuffled and nothing records
    which group an issue came from, so labeling stays blind.
    """
    rng = random.Random(seed)  # noqa: S311 - not used for security
    known = [item for item in ranked if item.candidate.issue_facts is not None]
    eligible = [item for item in known if item.eligible]
    rejected = [item for item in ranked if not item.eligible]
    third = math.ceil(len(eligible) / 3)
    groups = [eligible[i * third : (i + 1) * third] for i in range(3)]
    rejected_count = round(count * 0.15)
    per_group = math.ceil((count - rejected_count) / 3)
    used: dict[str, int] = {}
    chosen: list[Candidate] = []
    for group, quota in [*((group, per_group) for group in groups), (rejected, rejected_count)]:
        taken = 0
        for item in rng.sample(group, len(group)):
            name = item.candidate.repository.name
            if taken >= quota or len(chosen) >= count:
                break
            if used.get(name, 0) >= max_per_repo:
                continue
            used[name] = used.get(name, 0) + 1
            chosen.append(item.candidate)
            taken += 1
    rng.shuffle(chosen)
    return Dataset(sampled_at=now, candidates=tuple(chosen))


def load_labels(path: Path) -> dict[str, Label]:
    if not path.exists():
        return {}
    return {key: Label(value) for key, value in json.loads(path.read_text("utf-8")).items()}


def save_labels(path: Path, labels: Mapping[str, Label]) -> None:
    """Write to a temporary file first, so a crash cannot damage existing labels."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(labels, indent=2), encoding="utf-8")
    temporary.replace(path)


def precision_at(labels: Sequence[Label], k: int = TOP) -> float:
    """Share of the top k that are strong. Missing places count as misses."""
    return sum(label is Label.STRONG for label in labels[:k]) / k


def ndcg_at(labels: Sequence[Label], k: int = TOP) -> float:
    """How close the top k is to the best possible order, from 0 to 1."""

    def dcg(ordered: Sequence[Label]) -> float:
        return sum(GAIN[label] / math.log2(i + 2) for i, label in enumerate(ordered[:k]))

    best = dcg(sorted(labels, key=lambda label: -GAIN[label]))
    return dcg(labels) / best if best else 0.0


Scorer = Callable[[Assessment], float]


def evaluate(
    items: Sequence[tuple[Assessment, Label]], scorer: Scorer, *, seed: int = 0, rounds: int = 1000
) -> dict[str, tuple[float, float, float]]:
    """Mean and 95% bootstrap interval of each metric over simulated daily pools.

    Each round redraws the dataset with replacement and ranks pools of 20 from it.
    """
    rng = random.Random(seed)  # noqa: S311 - not used for security
    scored = [(scorer(item), item.key, label) for item, label in items]
    samples: dict[str, list[float]] = {"precision@5": [], "ndcg@5": []}
    for _ in range(rounds):
        drawn = rng.choices(scored, k=len(scored))
        size = min(POOL_SIZE, len(drawn))
        pools = [drawn[i : i + size] for i in range(0, len(drawn) - size + 1, size)]
        ordered = [
            [label for _, _, label in sorted(pool, key=lambda row: (-row[0], row[1]))]
            for pool in pools
        ]
        samples["precision@5"].append(mean(precision_at(labels) for labels in ordered))
        # NDCG is undefined when a pool holds nothing worth finding, so skip those pools.
        defined = [ndcg_at(labels) for labels in ordered if any(GAIN[x] for x in labels)]
        if defined:
            samples["ndcg@5"].append(mean(defined))
    return {name: _interval(values) for name, values in samples.items()}


def threshold_table(
    items: Sequence[tuple[Assessment, Label]], thresholds: Sequence[int]
) -> list[tuple[int, int, int]]:
    """For each threshold: how many eligible issues pass, and how many of those are strong."""
    rows = []
    for threshold in thresholds:
        passed = [label for a, label in items if a.eligible and a.score.adjusted >= threshold]
        rows.append((threshold, len(passed), sum(label is Label.STRONG for label in passed)))
    return rows


def _interval(values: list[float]) -> tuple[float, float, float]:
    if not values:
        return 0.0, 0.0, 0.0
    ordered = sorted(values)
    last = len(ordered) - 1
    return mean(ordered), ordered[round(0.025 * last)], ordered[round(0.975 * last)]
