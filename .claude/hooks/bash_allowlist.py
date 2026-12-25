"""PreToolUse hook for the worker and checker agents. Blocks (exit 2) any Bash command not on the allowlist.

Usage in an agent file hook: python bash_allowlist.py worker   (or: checker)
worker:  npm run build, npm run lint, npm run check, git status, git diff
checker: npm run check
npm commands take no arguments. git takes plain arguments, but never --output or --ext-diff.
Any shell operator, redirect, substitution or newline blocks the command.
Best effort (guardrails): an allowed script can still run anything it contains.
Self-check: python .claude/hooks/bash_allowlist.py --selftest
"""
import json
import os
import re
import sys

ALLOW = {
    "worker": ["npm run build", "npm run lint", "npm run check", "git status", "git diff"],
    "checker": ["npm run check"],
}
OPERATORS = re.compile(r"[;&|<>`$(){}\n\r\\]")
GIT_ARGS = re.compile(r"^[\w@./:=,~^-]*$")
GIT_BAD = ("--output", "--ext-diff")


CD_PREFIX = re.compile(r"""^cd\s+(?:"([^"]+)"|'([^']+)'|(\S+))\s+&&\s+(.+)$""", re.DOTALL)


def same_dir(a: str, b: str) -> bool:
    def n(p: str) -> str:
        p = re.sub(r"^/([a-zA-Z])/", lambda m: m.group(1) + ":/", p.replace("\\", "/"))
        return p.rstrip("/").lower()
    return bool(a and b) and n(a) == n(b)


def allowed(command: str, role: str, project: str = "") -> bool:
    cmd = command.strip()
    m = CD_PREFIX.match(cmd)
    if m and same_dir(m.group(1) or m.group(2) or m.group(3), project):
        cmd = m.group(4).strip()  # agents add `cd <project> &&` on their own. Only the exact project dir passes
    if cmd.startswith("rtk "):
        cmd = cmd[4:]
    if OPERATORS.search(cmd):
        return False
    for prefix in ALLOW[role]:
        if cmd == prefix:
            return True
        if prefix.startswith("git ") and cmd.startswith(prefix + " "):
            args = cmd[len(prefix):].split()
            if all(GIT_ARGS.match(a) and not a.startswith(GIT_BAD) for a in args):
                return True
    return False


def selftest() -> None:
    yes_worker = [
        "npm run build", "npm run lint", "npm run check", "git status", "git diff",
        "git diff --stat", "git diff HEAD~1 -- src/App.tsx", "git status --short", "rtk git status",
    ]
    no_worker = [
        "", "ls", "npm run build; rm -rf x", "npm run build && git push", "npm run build > out.txt",
        "npm run build -- --x", "npm install", "npx playwright test", "node script.js",
        "git push", "git commit -m x", "git diff --output=x.txt", "git diff --ext-diff",
        "git diff $(whoami)", "git diff `id`", "git status\nrm x", "git diff | tee x", "git -C .. status",
        "git add .", "gh pr list",
    ]
    yes_checker = ["npm run check", "rtk npm run check"]
    no_checker = ["npm run build", "git status", "npm run check; ls", "npm run check --silent"]
    proj = "C:/proj/site"
    cd_yes = ['cd "C:/proj/site" && npm run check', "cd /c/proj/site && git status", 'cd "C:\\proj\\site\\" && npm run check']
    cd_no = ['cd "C:/other" && npm run check', "cd .. && npm run check", 'cd "C:/proj/site" && npm run check && ls',
             'cd "C:/proj/site" && rm -rf x', 'cd "C:/proj/site/sub" && npm run check', "cd && npm run check"]
    for c in cd_yes:
        assert allowed(c, "worker", proj), f"should allow cd to project: {c!r}"
    assert allowed(cd_yes[0], "checker", proj) and not allowed(cd_yes[1], "checker", proj), "checker cd case"
    for c in cd_no:
        assert not allowed(c, "worker", proj), f"should block cd form: {c!r}"
    assert not allowed(cd_yes[0], "worker", ""), "no project dir: cd must stay blocked"
    for c in yes_worker:
        assert allowed(c, "worker"), f"worker should allow: {c!r}"
    for c in no_worker:
        assert not allowed(c, "worker"), f"worker should block: {c!r}"
    for c in yes_checker:
        assert allowed(c, "checker"), f"checker should allow: {c!r}"
    for c in no_checker:
        assert not allowed(c, "checker"), f"checker should block: {c!r}"
    print("bash_allowlist selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    if role not in ALLOW:
        print(f"bash_allowlist: unknown role {role!r}. Blocking.", file=sys.stderr)
        sys.exit(2)  # fail closed: a mis-wired hook must not open the allowlist
    try:
        data = json.load(sys.stdin)
        command = (data.get("tool_input") or {}).get("command", "")
    except ValueError:
        data, command = {}, ""  # fail closed
    project = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd", "")
    if not allowed(command, role, project):
        print(f"Blocked: this command is not on the {role} Bash allowlist.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
