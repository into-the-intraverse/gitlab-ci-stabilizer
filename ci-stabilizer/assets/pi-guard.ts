// Pi has no permission prompts, so this extension limits its tools to what the analysis needs.
// It mirrors --allowedTools in ci-stabilizer.gitlab-ci.yml. It is a second line of defence, not a sandbox:
// the job must still run in a container that reaches only GitLab and the model.

import { realpathSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";

const GIT_COMMANDS = new Set([
  "add", "blame", "diff", "fetch", "grep", "log", "ls-files", "rev-parse", "show", "status", "worktree",
]);
// Options that make git run another program. Git accepts any unique beginning of a long option.
const GIT_PROGRAM_OPTIONS = /^(?:--upl|--exec|--ext|--textc|--op|-[a-zA-Z]*O)/;
const HOW = `Run one plain command per call: mkdir, or git ${[...GIT_COMMANDS].join("|")}.`;

export default function (pi: any) {
  pi.on("tool_call", (event: any, ctx: any) => {
    const reason = refusal(event.toolName, event.input, ctx.cwd);
    return reason ? { block: true, reason } : undefined;
  });
}

/** Why the call is not allowed, or undefined when it is. */
export function refusal(tool: string, input: any, cwd: string): string | undefined {
  if (tool === "bash") return commandRefusal(String(input.command), cwd);
  if (tool === "read") {
    // .git/config may hold the job token.
    const allowed = isInside(cwd, input.path, cwd) && !isInside(join(cwd, ".git"), input.path, cwd);
    return allowed ? undefined : "Read only files of this project, and nothing in .git/.";
  }
  if (tool === "edit" || tool === "write") {
    return isInside(join(cwd, ".ci-stabilizer"), input.path, cwd) ? undefined : "Write only inside .ci-stabilizer/.";
  }
  return `The tool ${tool} is not allowed.`;
}

function commandRefusal(command: string, cwd: string): string | undefined {
  // Without these characters the shell can only run the one command that is checked below.
  if (/[;&|<>`$(){}\\\n\r]/.test(command)) return `No pipes, redirects, variables or command chains. ${HOW}`;
  const words = command.trim().split(/\s+/).map((word) => word.replace(/["']/g, ""));
  if (words.some((word) => leavesProject(word, cwd))) return "Use only paths inside this project.";
  if (words[0] === "mkdir") return undefined;
  if (words[0] !== "git") return HOW;
  const [subcommand, ...rest] = words.slice(words[1] === "-C" ? 3 : 1);
  if (!GIT_COMMANDS.has(subcommand)) return HOW;
  if (rest.some((word) => GIT_PROGRAM_OPTIONS.test(word))) return "This git option is not allowed.";
  if (subcommand === "fetch" && rest.find((word) => !word.startsWith("-")) !== "origin") {
    return "Fetch only from origin, and write options as --name=value.";
  }
  return undefined;
}

/** True for `/etc/x`, `../x`, `--output=/etc/x` and `-f/etc/x`. `git diff` would print such a file. */
function leavesProject(word: string, cwd: string): boolean {
  const path = word.replace(/^(?:--[\w-]+=|-[a-zA-Z]+(?=\/))/, "");
  return /(?:^|\/)\.\.(?:\/|$)/.test(path) || (path.startsWith("/") && !isInside(cwd, path, cwd));
}

function isInside(folder: string, path: unknown, cwd: string): boolean {
  // Pi itself accepts these prefixes; none of them is needed here.
  if (typeof path !== "string" || /^[@~]|^file:/.test(path)) return false;
  const fromFolder = relative(realPath(folder), realPath(resolve(cwd, path)));
  return fromFolder !== ".." && !fromFolder.startsWith("../") && !fromFolder.startsWith("/");
}

/** Resolves symbolic links, also for a file that does not exist yet. */
function realPath(path: string): string {
  try {
    return realpathSync(path);
  } catch {
    const parent = dirname(path);
    return parent === path ? path : join(realPath(parent), basename(path));
  }
}
