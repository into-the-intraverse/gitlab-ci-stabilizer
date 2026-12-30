# Fixes by cause

Each entry: how it looks, what removes the cause, what only hides it.

## Service not ready (database, queue, browser)
- **Looks like:** connection refused or reset in the first seconds; passes on retry.
- **Fix:** wait for readiness in the script, with a limit and a clear error: `pg_isready -h db`,
  `curl --fail --retry 30 --retry-connrefused --retry-delay 1 <health url>`, or a short loop in the language the image
  already has. Check that the tool exists in the job's image. GitLab waits for a service's port only for a limited
  time and starts the job anyway.
- **Hides it:** `sleep 10`, `retry: 2`.

## Flaky test
- **Looks like:** one test fails now and then on unrelated branches.
- **Fix the source of chance:** real time and sleeps → pass in a clock or wait for a condition; order or shared state →
  isolate the state; random data → fix the seed; ports and temp files → let the system choose; unordered results → sort
  or compare as sets; real external service → a local fake.
- **Hides it:** skip, rerun plugins, a wider tolerance without a reason. If you cannot find the source, report it.

## Test that breaks others (exposed by a new or moved test)
- **Looks like:** a new test fails every time in the full run and passes alone; the values it sees come from another test.
- **Fix the test that leaks**, not the one that fails: restore globals, environment, files and database rows
  (`monkeypatch`, fixtures with cleanup).
- **Hides it:** renaming or reordering tests, resetting the state in the new test only.

## Something outside changed (unpinned version)
- **Looks like:** from some moment every branch fails the same way, with no related commit. Compare the installed
  versions in the last passing log and the first failing one, if you have both.
- **Fix:** pin the last version that worked (tool, image tag or digest, lockfile). Upgrading is separate work.
- **Hides it:** disabling the new rule or check, `allow_failure`.

## Registry limits and downloads
- **Looks like:** `429`, `toomanyrequests`, `ETIMEDOUT`, `ECONNRESET`, 5xx while pulling an image or package.
- **Fix:** GitLab's dependency proxy (`${CI_DEPENDENCY_PROXY_GROUP_IMAGE_PREFIX}/python:3.12`, group projects only) or a
  mirror; `cache:` for packages; the package manager's own retry setting.
- **Hides it:** `retry` on the whole job. A retry against a rate limit also uses up more of the limit.

## Runner lost, system failure
- **Looks like:** `failure_reason` is not `script_failure`: `runner_system_failure`, `runner_interrupted`, a stuck job.
- **Fix:** this is the one place for `retry`, limited to those reasons:

  ```yaml
  retry:
    max: 2
    when: [runner_system_failure, stuck_or_timeout_failure]
  ```

  GitLab 19.1 split these into finer reasons (`runner_interrupted`, `runner_external_dependency_failure`,
  `no_updates_running`, ...). An older server rejects names it does not know, so use those you see in `failures.json`.
  A single case in a week needs no change: report it. If it is always the same runner, name it for its owner.

## Out of memory or disk
- **Looks like:** exit code 137, `Killed`, `No space left on device`.
- **Fix:** fewer parallel workers, smaller artifacts and caches, cleanup of what the job creates; or a bigger runner by
  `tags`. First check that the change under test did not cause the growth.

## Timeout
- **First** decide between slow and stuck. Compare `duration` with passing runs. Stuck at the same place on one merge
  request is a logic error.
- **Fix:** what is slow (cache, split with `parallel`), or a per-test timeout, so that the log names the test.
- **Hides it:** a bigger job timeout, unless passing runs are already close to the limit.

## Jobs that disturb each other
- **Looks like:** fails only when two pipelines run at once: shared environment, bucket, database, cache key.
- **Fix:** a name per pipeline (`$CI_PIPELINE_ID`), `resource_group` for what cannot be shared, a cache key per job.

## Missing artifact or dependency between jobs
- **Looks like:** a file is missing, depending on which job finished first, or an old artifact expired.
- **Fix:** declare it in `needs:` with `artifacts: true`; make `expire_in` longer than a manual job may wait.
