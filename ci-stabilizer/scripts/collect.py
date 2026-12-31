#!/usr/bin/env python3
"""Collect failed GitLab CI jobs, their logs and the evidence needed to tell flaky from broken.

    collect.py --since 24h
    collect.py --since 7d
    collect.py --mr 123

Writes <out>/failures.json and <out>/logs/<job id>.log. Only reads from GitLab.
"""

import argparse
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import job_log
from gitlab_client import GitLabClient, GitLabError

LABEL = "ci-stabilizer"
KNOWN_FIX_DAYS = 180
WORKERS = 8
READ_PERMISSIONS = "Read for Project, Pipeline, Job and Merge Request (or the scope read_api)"
NO_TOKEN = f"CI_STABILIZER_GITLAB_TOKEN is not set. To collect failures it needs {READ_PERMISSIONS}."


def main():
    args = parse_args()
    client = GitLabClient.from_environment(args.project)
    now = datetime.now(timezone.utc)
    since = None if args.mr else now - args.since
    out = prepare_output(Path(args.out))

    try:
        project = client.get()
        default_branch = project["default_branch"]
        pipelines = mr_pipelines(client, args.mr) if args.mr else recent_pipelines(client, since)
        with ThreadPoolExecutor(WORKERS) as pool:
            jobs = [job for batch in pool.map(lambda p: pipeline_jobs(client, p), pipelines) for job in batch]
        known_fixes = known_fix_mrs(client, now)
    except GitLabError as error:
        sys.exit(f"{error}\n{access_hint(client, error)}")

    failed = [j for j in jobs if j["status"] == "failed" and (since is None or finished_at(j) >= since)]
    failed.sort(key=finished_at, reverse=True)
    analysed, skipped = failed[: args.max_jobs], failed[args.max_jobs :]
    with ThreadPoolExecutor(WORKERS) as pool:
        logs = list(pool.map(lambda j: save_log(client, j, out), analysed))
    if analysed and all(log["error"] for log in logs):
        hint = f"The token needs {READ_PERMISSIONS}, and its owner the Developer role." if client.token else NO_TOKEN
        sys.exit(f"Could not read any job log. First error: {logs[0]['error']}\n{hint}")

    groups = group_failures(analysed, logs, jobs, default_branch)
    add_passing_logs(client, groups, jobs, out)
    result = {
        "project": client.project,
        "project_url": project.get("web_url"),
        "default_branch": default_branch,
        "scope": f"merge request !{args.mr}" if args.mr else f"since {since:%Y-%m-%d %H:%M} UTC",
        "collected_at": now.isoformat(timespec="seconds"),
        "totals": {
            "pipelines": len(pipelines),
            "jobs": len(jobs),
            "failed_jobs": len(failed),
            "failed_jobs_not_analysed": len(skipped),
        },
        "known_fix_mrs": known_fixes,
        "groups": groups,
    }
    (out / "failures.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print_summary(result, out)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--since", type=parse_duration, help="how far back to look: 24h, 7d")
    scope.add_argument("--mr", type=lambda v: int(v.lstrip("!")), help="one merge request, all its pipelines")
    parser.add_argument("--project", help="group/name; default: CI_PROJECT_PATH or the origin remote")
    parser.add_argument("--out", default=".ci-stabilizer")
    parser.add_argument("--max-jobs", type=int, default=300, help="download at most this many logs, newest first")
    return parser.parse_args()


def parse_duration(value):
    match = re.fullmatch(r"(\d+)([hd])", value)
    if not match:
        raise argparse.ArgumentTypeError("use a number with h or d, like 24h or 7d")
    return timedelta(hours=int(match[1]) * (24 if match[2] == "d" else 1))


def prepare_output(out):
    """Start clean, but remove only what a previous run of this skill wrote."""
    out.mkdir(parents=True, exist_ok=True)
    for name in ("logs", "fixes"):
        shutil.rmtree(out / name, ignore_errors=True)
    for name in ("failures.json", "report.md", "published.json"):
        (out / name).unlink(missing_ok=True)
    (out / "logs").mkdir()
    (out / ".gitignore").write_text("*\n")
    return out


def recent_pipelines(client, since):
    params = {"updated_after": since.isoformat(timespec="seconds").replace("+00:00", "Z")}
    # Successful pipelines matter too: a job that passed on retry leaves its pipeline green.
    # Child pipelines are only listed when asked for by source.
    found = client.get_all("/pipelines", **params) + client.get_all("/pipelines", source="parent_pipeline", **params)
    return list({p["id"]: p for p in found}.values())


def mr_pipelines(client, iid):
    queue, found = client.get_all(f"/merge_requests/{iid}/pipelines"), {}
    while queue:
        pipeline = queue.pop()
        if pipeline["id"] in found:
            continue
        found[pipeline["id"]] = pipeline
        for bridge in client.get_all(f"/pipelines/{pipeline['id']}/bridges"):
            child = bridge.get("downstream_pipeline")
            if child and child.get("project_id") == pipeline.get("project_id"):
                queue.append(child)
    return list(found.values())


def pipeline_jobs(client, pipeline):
    jobs = client.get_all(f"/pipelines/{pipeline['id']}/jobs", include_retried="true")
    for job in jobs:
        job["sha"], job["ref"] = pipeline["sha"], pipeline["ref"]
    return jobs


def known_fix_mrs(client, now):
    """Fixes proposed earlier, so that a nightly run does not propose them again."""
    after = (now - timedelta(days=KNOWN_FIX_DAYS)).isoformat(timespec="seconds").replace("+00:00", "Z")
    fields = ("iid", "title", "state", "source_branch", "merged_at", "web_url", "description")
    found = client.get_all("/merge_requests", labels=LABEL, state="all", scope="all", updated_after=after)
    return [{field: mr.get(field) for field in fields} for mr in found]


def finished_at(job):
    return datetime.fromisoformat((job.get("finished_at") or job["created_at"]).replace("Z", "+00:00"))


def save_log(client, job, out):
    try:
        text = job_log.redact(job_log.clean(client.get_text(f"/jobs/{job['id']}/trace")))
    except GitLabError as error:
        return {"path": None, "error": str(error), "lines": []}
    path = out / "logs" / f"{job['id']}.log"
    path.write_text(text, encoding="utf-8")
    return {"path": path.as_posix(), "error": None, "lines": job_log.error_lines(text)}


def base_name(job_name):
    """`test 3/10` and `test: [py312, linux]` are both the job `test`."""
    return re.sub(r"(?: \d+/\d+|: \[.*\])$", "", job_name)


def group_failures(failed, logs, all_jobs, default_branch):
    same_commit, per_job, per_job_default = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for job in all_jobs:
        if job["status"] in ("success", "failed"):
            same_commit[job["name"], job["sha"]][job["status"]] += 1
            per_job[base_name(job["name"])][job["status"]] += 1
            if job["ref"] == default_branch:
                per_job_default[base_name(job["name"])][job["status"]] += 1

    members = defaultdict(list)
    for job, log in zip(failed, logs):
        key = (base_name(job["name"]), job.get("failure_reason"), job_log.signature(log["lines"][-3:]))
        members[key].append((job, log))

    groups = []
    ordered = sorted(members.items(), key=lambda item: -len(item[1]))
    for number, ((name, reason, _), items) in enumerate(ordered, 1):
        commits = {(job["name"], job["sha"]) for job, _ in items}
        groups.append(
            {
                "id": f"G{number}",
                "job": name,
                "failure_reason": reason,
                "error_lines": items[0][1]["lines"],
                "failures": len(items),
                "refs": sorted({job["ref"] for job, _ in items}),
                "commits_passed_without_change": sum(same_commit[c]["success"] > 0 for c in commits),
                "commits_failed_every_retry": sum(
                    same_commit[c]["success"] == 0 and same_commit[c]["failed"] > 1 for c in commits
                ),
                "commits_run_once": sum(sum(same_commit[c].values()) == 1 for c in commits),
                "job_runs_in_scope": dict(per_job[name]),
                "job_runs_on_default_branch": dict(per_job_default[name]),
                "jobs": [describe_job(job, log) for job, log in items],
            }
        )
    return groups


def add_passing_logs(client, groups, all_jobs, out):
    """Give every group a passing run to compare with, if possible the last one before it started to fail."""
    chosen = {}
    for group in groups:
        passed = [j for j in all_jobs if j["status"] == "success" and base_name(j["name"]) == group["job"]]
        first_failure = min(finished_at(job) for job in group["jobs"])
        before = [j for j in passed if finished_at(j) < first_failure]
        if passed:
            chosen[group["id"]] = max(before or passed, key=finished_at)
    unique = list({job["id"]: job for job in chosen.values()}.values())
    with ThreadPoolExecutor(WORKERS) as pool:
        logs = dict(zip((job["id"] for job in unique), pool.map(lambda j: save_log(client, j, out), unique)))
    for group in groups:
        job = chosen.get(group["id"])
        group["passing_job"] = describe_job(job, logs[job["id"]]) if job else None


def describe_job(job, log):
    mr = re.match(r"refs/merge-requests/(\d+)/", job["ref"])
    return {
        "id": job["id"],
        "name": job["name"],
        "url": job.get("web_url"),
        "ref": job["ref"],
        "mr": int(mr[1]) if mr else None,
        "sha": job["sha"],
        "created_at": job["created_at"],
        "finished_at": job.get("finished_at"),
        "duration": job.get("duration"),
        "allow_failure": job.get("allow_failure"),
        "runner": (job.get("runner") or {}).get("description"),
        "log": log["path"],
        "log_error": log["error"],
    }


def access_hint(client, error):
    if not client.token:
        return NO_TOKEN
    if error.status in (401, 403):
        return f"CI_STABILIZER_GITLAB_TOKEN was rejected: expired, or it lacks access to this project or {READ_PERMISSIONS}."
    if error.status == 404:
        return f"No such project or merge request, or the token cannot see it: {client.project}"
    return ""


def print_summary(result, out):
    totals = result["totals"]
    print(f"{result['project']}, {result['scope']}: {totals['failed_jobs']} failed of {totals['jobs']} jobs "
          f"in {totals['pipelines']} pipelines -> {out / 'failures.json'}")
    if totals["failed_jobs_not_analysed"]:
        print(f"WARNING: {totals['failed_jobs_not_analysed']} older failures were NOT analysed (--max-jobs).")
    for group in result["groups"]:
        last = group["error_lines"][-1] if group["error_lines"] else f"({group['failure_reason']})"
        print(f"  {group['id']:>4} {group['job']}: {group['failures']} failures on {len(group['refs'])} refs, "
              f"{group['commits_passed_without_change']} commits passed on re-run | {last[:120]}")
    for mr in result["known_fix_mrs"]:
        print(f"  known fix !{mr['iid']} [{mr['state']}] {mr['title']}")


if __name__ == "__main__":
    # A Windows console is often not UTF-8, and logs may hold any character.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
