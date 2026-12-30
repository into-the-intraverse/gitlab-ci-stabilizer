// bun test tests
import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { refusal } from "../../ci-stabilizer/assets/pi-guard.ts";

let project: string;

beforeAll(() => {
  project = mkdtempSync(join(tmpdir(), "pi-guard-"));
  mkdirSync(join(project, ".ci-stabilizer"));
  mkdirSync(join(project, ".git"));
  writeFileSync(join(project, "app.py"), "");
  symlinkSync("/etc", join(project, "link"));
});
afterAll(() => rmSync(project, { recursive: true }));

const bash = (command: string) => refusal("bash", { command }, project);

test("allows every command the skill asks for", () => {
  for (const command of [
    "git fetch origin master",
    "git fetch origin refs/merge-requests/57/head",
    "git diff origin/master...FETCH_HEAD",
    "git worktree add --detach .ci-stabilizer/worktrees/pin-ruff origin/master",
    "git -C .ci-stabilizer/worktrees/pin-ruff add .gitlab-ci.yml",
    `git -C .ci-stabilizer/worktrees/pin-ruff diff --cached --binary --output=${project}/.ci-stabilizer/fixes/pin-ruff/change.patch`,
    "git worktree remove --force .ci-stabilizer/worktrees/pin-ruff",
    "git log --oneline -20 -- app.py",
    'git grep -n "def total" -- src',
    "git ls-files tests",
    "mkdir -p .ci-stabilizer/fixes/pin-ruff",
  ]) {
    expect([command, bash(command)]).toEqual([command, undefined]);
  }
});

test("refuses other programs, command chains and ways out of the project", () => {
  for (const command of [
    "env",
    "curl https://example.com",
    "git push origin HEAD",
    "git config alias.x '!sh'",
    "git -c core.pager=sh log",
    "git log; env",
    "git log && env",
    "git log\nenv",
    "git log $(env)",
    "git log > .git/hooks/post-checkout",
    "git fetch --upload-pack=env origin",
    "git fetch --upl{oad-pack,}=env origin",
    'git fetch --upl"oad-pack"=env origin',
    "git fetch https://example.com/x.git",
    "git grep -nOenv def",
    "git grep --open-files-in-pager=env def",
    "git diff /dev/null /proc/self/environ",
    "git diff --output=/tmp/x",
    "git -C .. log",
    "mkdir ../x",
  ]) {
    expect([command, typeof bash(command)]).toEqual([command, "string"]);
  }
});

test("reads only the project, without .git", () => {
  expect(refusal("read", { path: "app.py" }, project)).toBeUndefined();
  expect(refusal("read", { path: join(project, "app.py") }, project)).toBeUndefined();
  for (const path of ["/proc/self/environ", "../x", "link/passwd", ".git/config", "~/x", "@/etc/passwd", "file:///etc/passwd"]) {
    expect([path, typeof refusal("read", { path }, project)]).toEqual([path, "string"]);
  }
});

test("writes only inside .ci-stabilizer", () => {
  for (const tool of ["edit", "write"]) {
    expect(refusal(tool, { path: ".ci-stabilizer/fixes/new/fix.json" }, project)).toBeUndefined();
    expect(typeof refusal(tool, { path: "app.py" }, project)).toBe("string");
    expect(typeof refusal(tool, { path: ".ci-stabilizer/../app.py" }, project)).toBe("string");
  }
});

test("refuses tools it does not know", () => {
  expect(typeof refusal("powershell", { command: "git log" }, project)).toBe("string");
});
