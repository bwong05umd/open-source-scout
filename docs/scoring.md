# Scoring and evaluation

## Filters come first

Filters answer "could you work on this at all?" and give a reason: archived, unlicensed, inactive
or oversized repositories; learning resources; bot, trivial, vague or very old issues; issues that
need a GPU; and issues that are assigned, claimed or already have a closing pull request. Missing
information never rejects an issue.

## Seven dimensions

| Dimension | Weight | Main signals |
|---|---:|---|
| Relevance | 25 | Repository topics and issue text against your interests; language |
| Depth | 20 | Engineering concepts, counted more in the title than the body |
| Credibility | 15 | Distinct merged authors, recent merges, releases, age; stars at most 15% |
| Impact | 15 | Reported measurements, serious effects, reactions and comments |
| Feasibility | 10 | Outside authors merged, merge time, reproduction steps, maintainer replies |
| Storytelling | 10 | Several concepts, clear before and after, stated causes |
| Hardware | 5 | GPU mentions, slow builds, repository size |

Code blocks, template comments and collapsed logs are ignored, because they mention everything.
Each dimension lists its evidence as `fact`, `heuristic` or `unknown`.

## Confidence

`adjusted = confidence × raw + (1 − confidence) × prior`

Each dimension also states how much is really known. Low confidence pulls the score toward a
mediocre prior (40), so a thinly documented issue cannot rank high on guesses.

## Evaluation

1. `scout sample` freezes about 100 issues: 85% eligible, spread across score levels, and 15%
   rejected to check the filters. It never shows the scores.
2. `scout label` collects your judgment.
3. `scout evaluate` compares Scout with sorting by stars, by date and arbitrarily, using
   precision@5 and NDCG@5 over simulated pools of 20, with 95% bootstrap intervals.

**Limits.** The sample is deliberately varied, so its share of strong issues is not the real-world
share. About 100 labels gives wide intervals. One person's labels measure fit to that person. If
weights are tuned on these labels, new labels are needed for an unbiased result.

**Status.** No labels exist yet. The weights, the prior and the threshold of 75 are untested
starting values.
