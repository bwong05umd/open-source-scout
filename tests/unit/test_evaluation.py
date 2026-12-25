import json

import pytest

from builders import candidate, issue_facts
from conftest import NOW
from scout import cli
from scout.config import Config
from scout.evaluation import (
    Dataset,
    Label,
    evaluate,
    load_labels,
    ndcg_at,
    precision_at,
    sample,
    threshold_table,
)
from scout.labeling import describe, label_dataset
from scout.ranking import assess, rank

S, U, W = Label.STRONG, Label.UNSURE, Label.WEAK


def test_precision():
    assert precision_at([S, W, S, U, W, S]) == 0.4
    assert precision_at([S]) == 0.2  # four empty places


def test_ndcg_matches_a_hand_calculation():
    assert ndcg_at([S, U, W]) == 1
    assert ndcg_at([W, W]) == 0
    # (0 + 2/log2(3)) / (2 + 0)
    assert ndcg_at([W, S]) == pytest.approx(0.6309, abs=1e-4)


def labeled(count=40):
    items = [assess(candidate(n), Config(), NOW) for n in range(count)]
    return [(item, S if n % 4 == 0 else W) for n, item in enumerate(items)]


def test_perfect_ranker_beats_inverted_ranker_reproducibly():
    items = labeled()
    truth = {item.key: label is S for item, label in items}
    perfect = evaluate(items, lambda a: truth[a.key], rounds=100)
    inverted = evaluate(items, lambda a: -truth[a.key], rounds=100)
    assert perfect["ndcg@5"][0] == 1
    assert perfect["precision@5"][0] > inverted["precision@5"][0]
    assert perfect == evaluate(items, lambda a: truth[a.key], rounds=100)
    mean, low, high = perfect["precision@5"]
    assert low <= mean <= high


def test_all_weak_labels_do_not_crash():
    items = [(item, W) for item, _ in labeled(20)]
    assert evaluate(items, lambda a: 0, rounds=5)["ndcg@5"] == (0, 0, 0)


def test_threshold_table_counts_only_eligible():
    rejected = assess(candidate(1, issue_facts=issue_facts(assigned=True)), Config(), NOW)
    assert threshold_table([*labeled(4), (rejected, S)], [0, 100]) == [(0, 4, 1), (100, 0, 0)]


def test_sample_is_varied_capped_and_repeatable():
    ranked = rank(
        assess(
            candidate(n, repo, issue_facts=issue_facts(f"{repo}#{n}", assigned=n > 15)),
            Config(),
            NOW,
        )
        for repo in ("a/a", "b/b", "c/c", "d/d", "e/e")
        for n in range(1, 21)
    )
    dataset = sample(ranked, count=30, seed=1, now=NOW)
    keys = [c.issue.key for c in dataset.candidates]
    assert len(set(keys)) == len(keys)
    assert 25 <= len(keys) <= 30
    assert any(c.issue_facts.assigned for c in dataset.candidates)
    assert max(sum(k.startswith(p) for k in keys) for p in "abcde") <= 8
    assert dataset == sample(ranked, count=30, seed=1, now=NOW)


def test_labeling_saves_resumes_goes_back_and_hides_scores(tmp_path):
    dataset = Dataset(sampled_at=NOW, candidates=tuple(candidate(n) for n in (1, 2, 3)))
    path, shown = tmp_path / "labels.json", []

    def answers(*keys):
        queue = list(keys)
        return lambda _: queue.pop(0)

    # Unknown key, label 1 strong, go back and make it weak, then quit.
    first = answers("x", "s", "b", "w", "q")
    assert label_dataset(dataset, path, ask=first, show=shown.append) == 2
    assert load_labels(path) == {"acme/db#1": W}
    assert label_dataset(dataset, path, ask=answers("u", "k"), show=shown.append) == 1
    assert load_labels(path) == {"acme/db#1": W, "acme/db#2": U}
    assert "score" not in "".join(shown).lower()
    assert "\x1b" not in describe(candidate(), 1, 1)


def test_cli_blocks_scores_until_labeled_then_evaluates(tmp_path, capsys):
    dataset = Dataset(sampled_at=NOW, candidates=tuple(candidate(n) for n in range(40)))
    (tmp_path / "dataset.json").write_text(dataset.model_dump_json())
    paths = ["--data", str(tmp_path), "--state", str(tmp_path / "s.db")]
    assert cli.main(["rank", *paths]) == cli.EXIT_USAGE
    assert "not labeled yet" in capsys.readouterr().err
    assert cli.main(["evaluate", *paths]) == cli.EXIT_USAGE

    labels = {c.issue.key: S if n % 3 else W for n, c in enumerate(dataset.candidates)}
    (tmp_path / "labels.json").write_text(json.dumps(labels))
    assert cli.main(["evaluate", *paths]) == cli.EXIT_OK
    assert "40 labels: 26 strong, 0 unsure, 14 weak" in capsys.readouterr().out


def test_cli_mark_requires_a_known_issue(tmp_path, capsys):
    args = ["mark", "a/b#1", "dismissed", "--state", str(tmp_path / "s.db")]
    assert cli.main(args) == cli.EXIT_USAGE
    assert "has not been discovered" in capsys.readouterr().err
