# ci-stabilizer

A skill for GitLab, run by [Pi](https://pi.dev) with your own model, or by Claude Code. It collects the failed CI jobs
of a period or of one merge request, reads their logs, separates CI instability from bugs in the code, and opens draft
merge requests that fix the instability.
When a change is fine and only exposed an old defect, it says so: a defect in a test or the CI setup gets a draft merge
request, a defect in product code is only reported.

Page for the team: [docs/how-it-works.html](docs/how-it-works.html).

## Install

Copy the folder [ci-stabilizer](ci-stabilizer/) into the project whose CI you want to stabilize, and commit it. Everyone who
works in that repository then has the skill.

    cp -r ci-stabilizer <your project>/.claude/skills/

You need Python 3.9+, git, and two environment variables:

| Variable | Value |
|---|---|
| `CI_STABILIZER_GITLAB_TOKEN` | a [GitLab token](#gitlab-token) |
| `CI_STABILIZER_GITLAB_PROJECT_URL` | full link to the project, like `https://gitlab.com/group/project`; not needed in a pipeline |

Without a valid link the scripts stop. Run them in a checkout of that project: by hand, fixes are pushed to its `origin`.

## GitLab token

Create one token per project. In GitLab open your avatar > Edit profile > Access > Personal access tokens, and choose
Generate token > Fine-grained token. Set an expiration date. Under Group and project access select only the project you want
to stabilize. Then add these permissions on the tab Group and project:

| Resource | Permission | Needed for |
|---|---|---|
| Project, Pipeline, Job, Merge Request | Read | collecting failures and the report |
| Merge Request | Create | opening draft merge requests |
| CI Config | Validate | checking a fix that changes `.gitlab-ci.yml` |
| Code | Download, Push | pushing the fix from a pipeline; by hand git uses your own access to `origin` |

For a report only, the first row is enough. Leave out everything else, above all Merge Request: Merge. The token can never do
more than you can: you need the role Developer or higher. Merge requests opened with it are yours.

Without fine-grained tokens, use a project access token with the role Developer and the scope `read_api` for a report only, or
`api` and `write_repository` to open merge requests. It has its own bot user, but far wider rights.

To run by hand, type the token into the terminal in which you then run the commands below. This keeps it out of the shell history:

    read -rs CI_STABILIZER_GITLAB_TOKEN && export CI_STABILIZER_GITLAB_TOKEN
    export CI_STABILIZER_GITLAB_PROJECT_URL=https://gitlab.com/group/project

If GitLab answers 403, its message usually names the missing permission.

## Run by hand

With Pi, add your model once to `~/.pi/agent/models.json`:

    {"providers": {"company": {
      "baseUrl": "<address, usually ending in /v1>", "api": "openai-completions", "apiKey": "<key, or none>",
      "models": [{"id": "<model>", "contextWindow": 128000}]
    }}}

Then, in the project folder:

    S=.claude/skills/ci-stabilizer
    python3 $S/scripts/collect.py --since 7d        # or --since 24h, or --mr 123
    env -u CI_STABILIZER_GITLAB_TOKEN pi --print --no-session --no-approve --provider company --model <model> \
      --no-extensions --extension $S/assets/pi-guard.ts --no-skills --skill $S --tools read,bash,edit,write \
      "/skill:ci-stabilizer analyze only: .ci-stabilizer/failures.json is already collected." < /dev/null

The report is `.ci-stabilizer/report.md`, the fixes are in `.ci-stabilizer/fixes/`. Git ignores that folder. To open the draft
merge requests, check them first:

    python3 $S/scripts/publish.py --dry-run
    python3 $S/scripts/publish.py

## Run every night or every week

1. Copy [assets/ci-stabilizer.gitlab-ci.yml](ci-stabilizer/assets/ci-stabilizer.gitlab-ci.yml) to `.gitlab/ci-stabilizer.yml` and include it from `.gitlab-ci.yml`:

       include:
         - local: .gitlab/ci-stabilizer.yml

   Its `stage: test` must be one of your stages.
2. Create a [GitLab token](#gitlab-token) with all permissions of the table. Add it as the CI/CD variable
   `CI_STABILIZER_GITLAB_TOKEN`: masked, protected, **environment scope `ci-stabilizer`**. The job token cannot open
   merge requests. The environment scope keeps the token away from the job in which the model reads the logs; that
   job stops if it sees the token. It does not look for your other tokens: limit those to an environment too.
3. Add these CI/CD variables, protected:

   | Variable | Value |
   |---|---|
   | `CI_STABILIZER_MODEL_URL` | base address of the API, usually ending in `/v1` |
   | `CI_STABILIZER_MODEL` | the model's name in that API |
   | `CI_STABILIZER_MODEL_KEY` | the key, masked; leave it out if the model needs none |
   | `CI_STABILIZER_MODEL_API` | default `openai-completions`; also `openai-responses`, `anthropic-messages` |
   | `CI_STABILIZER_MODEL_CONTEXT` | context size in tokens, default `128000`; set the real one |

4. If your runners have no internet access, [build an image](#runners-without-internet-access) first.
5. Check the model: Build > Pipelines > New pipeline on the default branch, with `CI_STABILIZER_SCOPE` =
   `check-model`. The job `ci-stabilizer:check-model` tells whether the runner reaches the model and whether the model
   can use tools. It needs no GitLab token.
6. In Build > Pipeline schedules create a schedule on the default branch with the variable `CI_STABILIZER_SCOPE`:

   | Schedule | Cron | `CI_STABILIZER_SCOPE` |
   |---|---|---|
   | every night | `0 3 * * *` | `--since 24h` |
   | every week | `0 4 * * 1` | `--since 7d` |

   For one merge request, run a schedule by hand with `--mr 123`.
7. Your other jobs also run in a scheduled pipeline unless their `rules` say otherwise. To leave them out:

       rules:
         - if: $CI_STABILIZER_SCOPE
           when: never

Optional: `CI_STABILIZER_EXTRA`, text added to the prompt, such as `Write the report in Russian.`

The runner must start every job in a container (Docker or Kubernetes) and reach the model. Without your own image it
must also reach Docker Hub, `bun.sh`, GitHub and the npm registry. Pi has no permission prompts and no sandbox.
[assets/pi-guard.ts](ci-stabilizer/assets/pi-guard.ts) allows it only a few git commands, reading the project and
writing to `.ci-stabilizer/`. That lowers the risk of instructions hidden in a log, but only the runner's network rules
can really stop a job from reaching other systems.

### Runners without internet access

Put everything the jobs need into one image, described in [assets/pi.Dockerfile](ci-stabilizer/assets/pi.Dockerfile). Build it once on a computer with internet access and Docker, and push it to
the container registry of the project in which the pipeline runs:

    docker login <registry>
    docker build --platform linux/amd64 -t <registry>/<group>/<project>/ci-stabilizer:1 - < .claude/skills/ci-stabilizer/assets/pi.Dockerfile
    docker push <registry>/<group>/<project>/ci-stabilizer:1

Deploy > Container registry in the project shows the registry's address. For the login use an access token with the scopes
`read_registry` and `write_registry`. A fine-grained token cannot push images. Use `linux/arm64` if your runners are ARM.

Then add the CI/CD variable `CI_STABILIZER_IMAGE` with the full name of the image. All jobs use it and install nothing.
They still need to reach GitLab and the model. For a newer Pi, build with `--build-arg PI_VERSION=<version>` and a new tag.

## Use Claude instead of Pi

A backup for when your own model is not available. The logs and the code then go to Anthropic, and the runner needs internet
access. It never switches by itself.

1. Copy [assets/ci-stabilizer-claude.gitlab-ci.yml](ci-stabilizer/assets/ci-stabilizer-claude.gitlab-ci.yml) to
   `.gitlab/ci-stabilizer-claude.yml`, and include it after the first file:

       include:
         - local: .gitlab/ci-stabilizer.yml
         - local: .gitlab/ci-stabilizer-claude.yml

2. Add the CI/CD variable `ANTHROPIC_API_KEY`: masked, protected. `CI_STABILIZER_CLAUDE_MODEL` is optional, default `opus`.

To go back to Pi, remove the second line of the include.

By hand, start Claude Code in the project folder:

    /ci-stabilizer last 24 hours
    /ci-stabilizer last week
    /ci-stabilizer why is !123 red?
    /ci-stabilizer last week, report only, no merge requests

## What it never does

It never merges, never force-pushes, never touches your checkout, and opens at most 5 draft merge requests per run.
A fix that is already open, or was closed in the last 180 days, is not proposed again.

## Develop

    uv run --no-project --with pytest pytest tests
    bun test tests

[tests/shop_scenario.py](tests/shop_scenario.py) starts a fake GitLab with a week of failures whose causes are known; the cases in
[ci-stabilizer/evals](ci-stabilizer/evals/) were run against it:

    python tests/shop_scenario.py <empty dir>

[tests/exposed_scenario.py](tests/exposed_scenario.py) does the same for the case `exposed-by-new-change`: three merge requests that fail in code
they did not touch. It needs pytest:

    uv run --no-project --with pytest python tests/exposed_scenario.py <empty dir>

### Measure the verdicts of a model

[tests/verdict_eval.py](tests/verdict_eval.py) has 24 failures with a known right verdict. It works with any agent, because the agent only has
to write `verdicts.json`. With Pi and your own model (set up in `~/.pi/agent/models.json` as the provider `company`):

    python tests/verdict_eval.py prepare /tmp/run1
    cd /tmp/run1/shop && pi --print --no-session --provider company --model <name> "$(cat ../task.md)" < /dev/null
    cd - && python tests/verdict_eval.py grade /tmp/run1

Repeat it a few times, because the answers vary. `--no-skill` measures the model without the rules, `--skill <folder>`
another version of the skill, and `--cases tuning` the 12 cases that may be used to improve the rules.
