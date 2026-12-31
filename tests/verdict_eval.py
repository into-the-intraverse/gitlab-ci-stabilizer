"""Measure how well an agent tells instability from errors in the code, on cases with known verdicts.

    python tests/verdict_eval.py prepare <empty dir> [--cases held-out]
    ... let the agent do the task in <dir>/task.md, working in <dir>/shop ...
    python tests/verdict_eval.py grade <dir>

`prepare` builds the repository and collects the failures with collect.py. The agent only has to write
.ci-stabilizer/verdicts.json, so any agent and any model can be measured.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from shop_scenario import FOOTER, HEADER, OK, ShopScenario, create_repository
from verdict_cases import MASTER, SETS

SKILL = Path(__file__).parent.parent / "ci-stabilizer"
VERDICTS = ("instability", "logic", "exposed", "unclear")

TASK = """\
You work in the folder {shop}, a git checkout. Its failed CI jobs of the last week are already collected in
.ci-stabilizer/failures.json, with one log per job in .ci-stabilizer/logs/.
{skill}
For every group in failures.json decide why the job failed. Read its log, and the code and the change of the merge
request (`git fetch origin refs/merge-requests/<iid>/head`, then `git diff origin/master...FETCH_HEAD`). You cannot run
the project. Do not prepare fixes and do not write a report. Only write .ci-stabilizer/verdicts.json, a JSON list with
one object for every group:

    {{"group": "G1", "verdict": "...", "fix": true, "why": "one sentence with the evidence"}}

verdict is one of
- "instability": the failure does not come from the code under test
- "logic": the code is wrong: the change of the merge request, or a change that is already merged
- "exposed": the change is fine, but it is the first to hit an older defect
- "unclear": the evidence does not decide
fix is true if you would now open a merge request against the default branch that removes the cause.
"""
USE_SKILL = "\nFirst read {skill}/SKILL.md and follow its section 2 \"Classify\" and section 3 \"Decide what to fix\".\n"


class VerdictScenario(ShopScenario):
    def __init__(self, checkout, cases):
        self.checkout, self.cases = checkout, cases
        super().__init__()

    def _build(self):
        green = {case.job: [OK] for case in self.cases}
        base = self._commit("Shop with all its parts", [case.base for case in self.cases])
        for hours in (160, 120):
            self._pipeline(hours, MASTER, green, sha=base)
        merged = {case.job: self._commit(f"Change {case.job}", [case.merged]) for case in self.cases if case.merged}
        self._git("push", "origin", "master")
        head = self._git("rev-parse", "HEAD")
        # Only the jobs that a merged commit broke or that fail on the default branch are not green there later on.
        self._pipeline(20, MASTER, {case.job: [OK] for case in self.cases if MASTER not in dict(case.runs)}, sha=head)

        for number, case in enumerate(self.cases):
            for run, (branch, attempts) in enumerate(case.runs):
                hours = 90 - 5 * number - run
                if branch == MASTER:
                    ref, sha = MASTER, merged.get(case.job, head)
                else:
                    ref = f"refs/merge-requests/{branch}/head"
                    sha = self._merge_request(ref, case, run, head if case.merged else base)
                log = [HEADER + case.log + FOOTER, case.reason]
                self._pipeline(hours, ref, {case.job: [log if a == "F" else OK for a in attempts]}, sha=sha)
        self._git("checkout", "--quiet", "master")

    def _merge_request(self, ref, case, run, start):
        self._git("checkout", "--quiet", "--detach", start)
        change = case.change or {f"notes/{ref.split('/')[2]}.md": "A note.\n"}
        sha = self._commit("Work on the merge request", [change, {f"notes/run-{run}.md": f"{ref}\n"}])
        self._git("push", "--force", "origin", f"HEAD:{ref}")
        return sha

    def _commit(self, message, file_sets):
        for name, content in [item for files in file_sets for item in files.items()]:
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        self._git("add", "-A")
        self._git("commit", "-m", message)
        return self._git("rev-parse", "HEAD")

    def _git(self, *args):
        return subprocess.run(["git", *args], cwd=self.checkout, check=True, capture_output=True, text=True).stdout.strip()


def prepare(root, cases, skill):
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    shop = create_repository(root)
    scenario = VerdictScenario(shop, SETS[cases])
    threading.Thread(target=scenario.gitlab.server.serve_forever, daemon=True).start()
    environment = {**os.environ, "CI_STABILIZER_GITLAB_PROJECT_URL": f"{scenario.gitlab.url}/acme/shop",
                   "CI_STABILIZER_GITLAB_TOKEN": scenario.gitlab.token}
    subprocess.run([sys.executable, str(SKILL / "scripts" / "collect.py"), "--since", "7d"], cwd=shop, env=environment,
                   check=True, stdout=subprocess.DEVNULL)
    scenario.gitlab.server.shutdown()
    if skill:
        shutil.copytree(skill, root / "skill")
    text = USE_SKILL.format(skill=root / "skill") if skill else ""
    (root / "task.md").write_text(TASK.format(shop=shop, skill=text), encoding="utf-8")
    (root / "cases.txt").write_text(cases)
    print(f"Task: {root / 'task.md'}")


def grade(root):
    """One row per case. A case that was split into several groups is right only if all of them are."""
    cases = {case.job: case for case in SETS[(root / "cases.txt").read_text()]}
    folder = root / "shop" / ".ci-stabilizer"
    groups = json.loads((folder / "failures.json").read_text(encoding="utf-8"))["groups"]
    try:
        given = {item["group"]: item for item in json.loads((folder / "verdicts.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"No usable verdicts.json: {error!r}", file=sys.stderr)
        given = {}
    rows = {}
    for group in groups:
        case, answer = cases[group["job"]], given.get(group["id"], {})
        row = rows.setdefault(case.job, {"case": case.tests, "expected": case.verdict, "given": [], "verdict_ok": True,
                                         "false_instability": False, "unneeded_fix": False, "missed_fix": False})
        verdict, fix = answer.get("verdict"), answer.get("fix") is True
        row["given"].append(verdict)
        row["verdict_ok"] &= verdict == case.verdict
        row["false_instability"] |= verdict == "instability" != case.verdict
        row["unneeded_fix"] |= fix and not case.fix
        row["missed_fix"] |= case.fix and not fix
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("root", type=Path)
    prepare_parser.add_argument("--cases", choices=SETS, default="held-out")
    prepare_parser.add_argument("--skill", type=Path, default=SKILL, help="another version of the skill to compare")
    prepare_parser.add_argument("--no-skill", action="store_true", help="measure the model without any rules")
    grade_parser = commands.add_parser("grade")
    grade_parser.add_argument("root", type=Path, nargs="+")
    grade_parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.command == "prepare":
        return prepare(args.root, args.cases, None if args.no_skill else args.skill)
    for root in args.root:
        rows = grade(root)
        if args.json:
            print(json.dumps({"root": str(root), "rows": rows}))
            continue
        count = lambda key: sum(row[key] for row in rows.values())
        print(f"{root}: {count('verdict_ok')} of {len(rows)} verdicts right, {count('false_instability')} errors called "
              f"instability, {count('unneeded_fix')} unneeded fixes, {count('missed_fix')} missed fixes")
        for job, row in rows.items():
            if not row["verdict_ok"] or row["unneeded_fix"] or row["missed_fix"]:
                notes = [key.replace("_", " ") for key in ("unneeded_fix", "missed_fix") if row[key]]
                print(f"    {job} ({row['case']}): expected {row['expected']}, got {', '.join(map(str, row['given']))}"
                      + "".join(f"; {note}" for note in notes))


if __name__ == "__main__":
    main()
