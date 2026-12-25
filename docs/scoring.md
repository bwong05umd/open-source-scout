# Scoring and evaluation

## Filters come first

Filters answer "could you work on this at all?" and give a reason: archived, unlicensed, inactive
or oversized repositories; learning resources; bot, trivial, vague or very old issues; issues that
need a GPU; projects that refuse AI-written code, if your profile sets `uses_ai`; and issues that
are assigned, claimed or already have a closing pull request. Missing
information never rejects an issue.

### Project rules on AI

Scout reads the contributing guide, `AI_POLICY.md`, `AGENTS.md` and the pull request template. If a
sentence there refuses AI-written contributions, the project is rejected and the sentence is kept
as the reason. Mixed messages count as a refusal. This is pattern matching, so it can miss a rule
or misread one, and rules kept in other files are not seen. The report always says what was found.
Read the project's rules before you start.

### Is someone already on it?

Scout skips an issue that has an assignee, an open pull request that would close it, or a recent
comment that sounds like a claim ("I'm picking this up", "I opened #123"). It also skips issues
that a comment calls on hold or not ready for contributions. It reads the latest 50 comments. With
`reject_mentioning_prs`, any open pull request in the same project that mentions the issue is enough
to skip it. A claim stops counting after 30 days and a hold after 180, but an old claim still
lowers the score and appears in the report.

On comments from 200 live issues, the rules written on 2026-12-25 found recent claims on 68 issues.
The earlier ones found 47, and none were lost. The new rules were written from the same comments,
so expect more misses on new ones.

### Is it still a bug?

Scout also skips an issue when the latest word is doubt, such as "I can't reproduce this", "fixed
in #123" or "working as intended". If a later comment confirms the problem, or one comment does
both, the issue stays and the report warns you to reproduce it first.

On 200 live issues not used to write the rule, its first version skipped 12, and about 8 of those
looked right to the author. It was then corrected using those mistakes, so its current accuracy on
new issues is unmeasured.

## Eight dimensions

| Dimension | Weight | Main signals |
|---|---:|---|
| Approachability | 25 | Beginner label, a way to check the fix, stated cause, named files; hard topics and large scope count against it |
| Relevance | 20 | Repository topics and issue text against your interests; language |
| Depth | 10 | Engineering concepts, counted more in the title than the body |
| Credibility | 10 | Distinct merged authors, recent merges, releases, age; stars at most 15% |
| Impact | 5 | Reported measurements, serious effects, reactions and comments |
| Feasibility | 20 | Outside authors merged, merge time, reproduction steps, maintainer replies |
| Storytelling | 5 | Several concepts, clear before and after, stated causes |
| Hardware | 5 | GPU mentions, slow builds, repository size |

The goal is work that a newer engineer can build with AI help and still explain. Harder issues are
ranked lower, not removed. Beginner issues are also searched for separately and looked up first,
because few of a busy project's newest issues carry the label.

Code blocks, template comments and collapsed logs are ignored, because they mention everything.
Each dimension lists its evidence as `fact`, `heuristic` or `unknown`.

## The bar for a recommendation

An issue needs a score of at least `threshold` and an approachability of at least
`min_approachability`. The example config also skips projects with fewer than three recent merged
authors from outside the team. A report has at most three issues, and can have none.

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

**Status.** No labels exist yet. The weights, the prior and the threshold of 66 are untested
starting values. The threshold was 75 until the weights changed on 2026-12-25, when no live issue
reached it.
