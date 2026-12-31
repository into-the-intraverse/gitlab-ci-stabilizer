import json
import sys

import collect
import pytest


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["collect.py", *args])
    collect.main()
    with open(".ci-stabilizer/failures.json", encoding="utf-8") as file:
        return json.load(file)


def find(result, job, text=""):
    return [g for g in result["groups"] if g["job"] == job and text in " ".join(g["error_lines"])]


def test_week_groups_failures_by_cause(checkout, monkeypatch):
    result = run(monkeypatch, "--since", "7d")
    postgres, = find(result, "integration-tests")
    assert postgres["failures"] == 4
    assert len(postgres["refs"]) == 3
    assert postgres["commits_passed_without_change"] == 3
    assert postgres["commits_failed_every_retry"] == 0

    discount, = find(result, "unit-tests", "140.0 == 135.0")
    assert (discount["failures"], discount["refs"]) == (3, ["refs/merge-requests/52/head"])
    assert (discount["commits_passed_without_change"], discount["commits_run_once"]) == (0, 3)

    lint, = find(result, "lint")
    assert lint["commits_failed_every_retry"] == 3
    assert lint["job_runs_on_default_branch"]["failed"] == 2
    assert [m["iid"] for m in result["known_fix_mrs"]] == [41]


def test_last_passing_log_before_the_failures_is_saved(checkout, monkeypatch):
    lint, = find(run(monkeypatch, "--since", "7d"), "lint")
    passing = lint["passing_job"]
    assert passing["finished_at"] < min(job["finished_at"] for job in lint["jobs"])
    assert "ruff-0.14.9" in (checkout / passing["log"]).read_text(encoding="utf-8")


def test_window_leaves_out_older_failures(checkout, monkeypatch):
    result = run(monkeypatch, "--since", "24h")
    assert {g["job"] for g in result["groups"]} == {"build-image"}


def test_one_merge_request(checkout, monkeypatch):
    result = run(monkeypatch, "--mr", "!57")
    group, = result["groups"]
    assert group["jobs"][0]["mr"] == 57
    assert group["failure_reason"] == "job_execution_timeout"
    assert group["commits_failed_every_retry"] == 2


def test_child_pipelines_are_included(checkout, scenario, monkeypatch):
    gitlab = scenario.gitlab
    child = next(p for p in gitlab.pipelines if p["ref"].endswith("/57/head"))
    gitlab.mr_pipelines[57] = [p for p in gitlab.mr_pipelines[57] if p is not child]
    parent = gitlab.mr_pipelines[57][0]
    child["source"] = "parent_pipeline"
    gitlab.bridges[parent["id"]] = [{"downstream_pipeline": child}]
    assert run(monkeypatch, "--mr", "57")["totals"]["failed_jobs"] == 4
    assert run(monkeypatch, "--since", "7d")["totals"]["pipelines"] == len(gitlab.pipelines)


def test_logs_are_saved_without_secrets(checkout, monkeypatch):
    group, = run(monkeypatch, "--since", "24h")["groups"]
    log = (checkout / group["jobs"][0]["log"]).read_text(encoding="utf-8")
    assert "Bearer [REDACTED]" in log
    assert "abcdefghijklmnop" not in log
    assert "\x1b" not in log


def test_limit_is_reported(checkout, monkeypatch, capsys):
    result = run(monkeypatch, "--since", "7d", "--max-jobs", "2")
    assert result["totals"]["failed_jobs_not_analysed"] == result["totals"]["failed_jobs"] - 2
    assert "NOT analysed" in capsys.readouterr().out


def test_missing_log_is_recorded_not_fatal(checkout, scenario, monkeypatch):
    lost = next(j for jobs in scenario.gitlab.jobs.values() for j in jobs if j["failure_reason"] == "runner_system_failure")
    del scenario.gitlab.traces[lost["id"]]
    group, = find(run(monkeypatch, "--since", "7d"), "package")
    assert "404" in group["jobs"][0]["log_error"]


def test_no_readable_log_at_all_is_an_error(checkout, scenario, monkeypatch):
    scenario.gitlab.traces.clear()
    with pytest.raises(SystemExit, match="Could not read any job log"):
        run(monkeypatch, "--since", "7d")


def test_missing_token_says_what_is_needed(checkout, monkeypatch):
    monkeypatch.delenv("CI_STABILIZER_GITLAB_TOKEN")
    with pytest.raises(SystemExit, match="CI_STABILIZER_GITLAB_TOKEN is not set.*Merge Request"):
        run(monkeypatch, "--since", "7d")


def test_output_directory_is_ignored_by_git(checkout, monkeypatch):
    import subprocess
    run(monkeypatch, "--since", "24h")
    assert subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout == ""


@pytest.mark.parametrize("name, base", [("test 3/10", "test"), ("test: [py312, linux]", "test"), ("e2e 2", "e2e 2")])
def test_base_name(name, base):
    assert collect.base_name(name) == base
