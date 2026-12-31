#!/usr/bin/env python3
"""Open one draft merge request per prepared fix.

Reads <out>/fixes/<slug>/ with three files:
    fix.json         {"title": "..."}
    description.md   the merge request description
    change.patch     output of `git diff --cached --binary` against the default branch

Each patch is applied in a temporary worktree of the freshly fetched default branch, so the current
checkout is never touched. Branches are always named ci-stabilizer/<slug>; nothing is ever force-pushed.

If <out>/report.md exists already, as in a scheduled pipeline, the result of every fix is added to it.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from collect import LABEL
from gitlab_client import GitLabClient, GitLabError

CI_FILE = ".gitlab-ci.yml"
REPORT_HEADING = "## Merge requests of this run"


class FixError(Exception):
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=".ci-stabilizer")
    parser.add_argument("--max-mrs", type=int, default=5, help="refuse to open more than this many at once")
    parser.add_argument("--dry-run", action="store_true", help="check every fix, push and open nothing")
    args = parser.parse_args()

    out = Path(args.out)
    fixes = sorted(p for p in (out / "fixes").glob("*") if p.is_dir())
    if not fixes:
        print("No fixes to publish.")
        return
    if len(fixes) > args.max_mrs:
        stop(args, f"{len(fixes)} fixes, but --max-mrs is {args.max_mrs}. Keep the most valuable ones.")

    client = GitLabClient.from_environment()
    if not client.token:
        stop(args, "CI_STABILIZER_GITLAB_TOKEN is not set. Without it no merge request can be opened.")
    try:
        project = client.get()
    except GitLabError as error:
        stop(args, str(error))
    target = project["default_branch"]
    if not os.environ.get("GITLAB_CI") and not origin_is(project):
        stop(args, f"The origin of this checkout is not {client.base_url}/{client.project}, and the fixes are pushed to "
                   "origin. Run this in a checkout of that project.")

    results = []
    for fix in fixes:
        try:
            result = publish_fix(client, fix, target, args.dry_run)
        except (FixError, GitLabError) as error:
            result = {"status": "failed", "error": str(error)}
        results.append({"fix": fix.name, **result})
        print(f"{fix.name}: {result['status']} {result.get('url') or result.get('error') or ''}".rstrip())
        for name in result.get("files", []):
            print(f"    {name}")
    (out / "published.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    add_to_report(args, [describe(result) for result in results])
    if any(r["status"] == "failed" for r in results):
        sys.exit(1)


def stop(args, reason):
    add_to_report(args, [f"None was opened: {one_line(reason)}"])
    sys.exit(reason)


def describe(result):
    if result["status"] == "failed":
        return f"`{result['fix']}`: not opened, {one_line(result['error'])}"
    return f"`{result['fix']}`: {result['status']}, {result.get('url')}"


def one_line(text):
    return " ".join(text.split())


def add_to_report(args, lines):
    """The report may be older than the merge requests. A second run replaces what the first one added."""
    report = Path(args.out) / "report.md"
    if args.dry_run or not report.exists():
        return
    text = report.read_text(encoding="utf-8").split(f"\n{REPORT_HEADING}\n")[0].rstrip()
    items = "\n".join(f"- {line}" for line in lines)
    report.write_text(f"{text}\n\n{REPORT_HEADING}\n\n{items}\n", encoding="utf-8")


def publish_fix(client, fix, target, dry_run):
    title, description, patch = read_fix(fix)
    branch = f"{LABEL}/{fix.name}"
    open_mrs = client.get_all("/merge_requests", source_branch=branch, state="opened", scope="all")
    if open_mrs:
        return {"status": "already open", "url": open_mrs[0]["web_url"]}

    remote = push_remote(client)
    if git("ls-remote", "--heads", remote, f"refs/heads/{branch}", token=client.token):
        raise FixError(f"branch {branch} exists without an open merge request; an earlier fix was probably "
                       "closed. If this one is different, rename its folder.")
    git("fetch", "--quiet", remote, target, token=client.token)
    base = git("rev-parse", "FETCH_HEAD")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        worktree = Path(temp) / "tree"
        git("worktree", "add", "--quiet", "--detach", str(worktree), base)
        try:
            git("apply", "--index", "--whitespace=nowarn", str(patch.resolve()), cwd=worktree)
            changed = git("diff", "--cached", "--name-only", cwd=worktree).splitlines()
            if CI_FILE in changed and (worktree / CI_FILE).exists():
                lint(client, (worktree / CI_FILE).read_text(encoding="utf-8"))
            if dry_run:
                return {"status": "ready (dry run)", "files": changed}
            git(*identity(), "commit", "--quiet", "-m", title, cwd=worktree)
            git("push", "--quiet", remote, f"HEAD:refs/heads/{branch}", cwd=worktree, token=client.token)
        finally:
            git("worktree", "remove", "--force", str(worktree))

    mr = client.post("/merge_requests", {
        "source_branch": branch,
        "target_branch": target,
        "title": f"Draft: {title}",
        "description": description,
        "labels": LABEL,
        "remove_source_branch": True,
    })
    return {"status": "opened", "url": mr["web_url"], "files": changed}


def read_fix(fix):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", fix.name):
        raise FixError("the folder name must be lowercase-with-hyphens; it becomes the branch name")
    patch = fix / "change.patch"
    try:
        title = json.loads((fix / "fix.json").read_text(encoding="utf-8"))["title"].strip()
        description = (fix / "description.md").read_text(encoding="utf-8").strip()
        size = patch.stat().st_size
    except (OSError, KeyError, ValueError) as error:
        raise FixError(f"incomplete fix: {error!r}") from None
    if not title or "\n" in title or not description or not size:
        raise FixError("the title, description and patch must not be empty, and the title must be one line")
    return title, description, patch


def lint(client, content):
    result = client.post("/ci/lint", {"content": content})
    if not result["valid"]:
        raise FixError(f"the patched {CI_FILE} is invalid: {'; '.join(result['errors'])}")


def push_remote(client):
    """Inside CI the checkout's own remote carries the job token, which cannot push by default."""
    return f"{client.base_url}/{client.project}.git" if os.environ.get("GITLAB_CI") else "origin"


def origin_is(project):
    origin = subprocess.run(["git", "config", "--get", "remote.origin.url"], capture_output=True, text=True)
    addresses = [parse_remote(project.get(name) or "") for name in ("ssh_url_to_repo", "http_url_to_repo")]
    found = parse_remote(origin.stdout.strip())
    return found is not None and found in addresses


def parse_remote(url):
    """Host and path of a git address: https://host/group/app.git, ssh://git@host:22/group/app or git@host:group/app."""
    match = re.match(r"(?:https?|ssh)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+?)(?:\.git)?/?$", url) or re.match(
        r"(?:[^@/]+@)([^:/]+):(.+?)(?:\.git)?/?$", url
    )
    return tuple(part.lower() for part in match.groups()) if match else None


def identity():
    if subprocess.run(["git", "config", "user.email"], capture_output=True).returncode == 0:
        return []
    return ["-c", "user.name=CI Stabilizer", "-c", "user.email=ci-stabilizer@localhost"]


def git(*args, cwd=None, token=None):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token and os.environ.get("GITLAB_CI"):
        # Through the environment, so that the token shows up neither in `ps` nor in error messages.
        credentials = base64.b64encode(f"oauth2:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {credentials}")
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode:
        raise FixError(f"git {args[0]} failed: {result.stderr.strip()[-500:]}")
    return result.stdout.strip()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
