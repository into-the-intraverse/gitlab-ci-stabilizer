# ci-stabilizer

A Claude Code skill for GitLab. It collects the failed CI jobs of a period or of one merge request, reads their
logs, separates CI instability from bugs in the code, and opens draft merge requests that fix the instability.
When a change is fine and only exposed an old defect, it says so: a defect in a test or the CI setup gets a draft merge
request, a defect in product code is only reported.

Page for the team: `docs/how-it-works.html`.

## Install

Copy the folder `ci-stabilizer/` into the project whose CI you want to stabilize, and commit it. Everyone who
works in that repository then has the skill.

    cp -r ci-stabilizer <your project>/.claude/skills/

You need Python 3.9+, git, and a GitLab token in the environment variable `GITLAB_TOKEN`: scope `read_api` for a
report only, scope `api` to open merge requests. The GitLab address and the project come from the `origin` remote;
`GITLAB_URL` and `GITLAB_PROJECT` override them.

## Run by hand

In Claude Code, in the project folder:

    /ci-stabilizer last 24 hours
    /ci-stabilizer last week
    /ci-stabilizer why is !123 red?
    /ci-stabilizer last week, report only, no merge requests

The report is `.ci-stabilizer/report.md`. Git ignores that folder.

## Run every night or every week

1. Copy `assets/ci-stabilizer.gitlab-ci.yml` to `.gitlab/ci-stabilizer.yml` and include it from `.gitlab-ci.yml`:

       include:
         - local: .gitlab/ci-stabilizer.yml

   Its `stage: test` must be one of your stages.
2. Create a project access token: role Developer, scopes `api` and `write_repository`. Add it as the CI/CD
   variable `GITLAB_TOKEN`: masked, protected, **environment scope `ci-stabilizer`**. The job token cannot open
   merge requests. The environment scope keeps the token away from the job in which Claude reads the logs; that
   job stops if it sees the token.
3. Add `ANTHROPIC_API_KEY`: masked, protected.
4. In Build > Pipeline schedules create a schedule on the default branch with the variable `CI_STABILIZER_SCOPE`:

   | Schedule | Cron | `CI_STABILIZER_SCOPE` |
   |---|---|---|
   | every night | `0 3 * * *` | `--since 24h` |
   | every week | `0 4 * * 1` | `--since 7d` |

   For one merge request, run a schedule by hand with `--mr 123`.
5. Your other jobs also run in a scheduled pipeline unless their `rules` say otherwise. To leave them out:

       rules:
         - if: $CI_STABILIZER_SCOPE
           when: never

Optional variables: `CI_STABILIZER_MODEL` (default `opus`) and `CI_STABILIZER_EXTRA`, text added to the prompt,
such as `Write the report in Russian.`

## What it never does

It never merges, never force-pushes, never touches your checkout, and opens at most 5 draft merge requests per run.
A fix that is already open, or was closed in the last 30 days, is not proposed again.

## Develop

    uv run --no-project --with pytest pytest tests

`tests/shop_scenario.py` starts a fake GitLab with a week of failures whose causes are known; the cases in
`ci-stabilizer/evals/` were run against it:

    python tests/shop_scenario.py <empty dir>

`tests/exposed_scenario.py` does the same for the case `exposed-by-new-change`: three merge requests that fail in code
they did not touch. It needs pytest:

    uv run --no-project --with pytest python tests/exposed_scenario.py <empty dir>
