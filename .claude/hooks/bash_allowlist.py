"""PreToolUse hook for agents with a Bash limit. Blocks (exit 2) any Bash command not on the allowlist.

Usage in an agent file hook: python bash_allowlist.py worker   (or: checker)
worker:  npm run build, npm run lint, npm run check, git status, git diff
checker: npm run check
bug-fixer: same as worker
devops:  git status, git diff, gh_read.py
pm:      same as devops, plus gh_post.py create, edit, comment (quoted heredoc for the JSON)
devops also: gh_post.py verdict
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
    "devops": ["git status", "git diff"],
    "pm": ["git status", "git diff"],
}
ALLOW["bug-fixer"] = ALLOW["worker"]
GH_READ = re.compile(r"^python \.claude/scripts/gh_read\.py (list|(issue|pr) \d+)$")
GH_READ_ROLES = ("devops", "pm")
POSTS = {"pm": ("create", "edit", "comment"), "devops": ("verdict",)}
# a quoted delimiter means bash expands nothing in the body
GH_POST = re.compile(r"^python \.claude/scripts/gh_post\.py (create|(?:edit|comment|verdict) \d+) <<'EOF'\n([^\r]*)\nEOF$")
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
    post = GH_POST.match(cmd)
    if post:
        return post.group(1).split()[0] in POSTS.get(role, ()) and "EOF" not in post.group(2).split("\n")  # an early EOF would run the rest
    if OPERATORS.search(cmd):
        return False
    if role in GH_READ_ROLES and GH_READ.match(cmd):
        return True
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
    read = "python .claude/scripts/gh_read.py"
    for c in [f"{read} list", f"{read} issue 8", f"{read} pr 10", "git status"]:
        assert allowed(c, "devops"), f"devops should allow: {c!r}"
    for c in [f"{read} issue", f"{read} pr 1; ls", f"{read} list --x", "npm run build", "gh issue list"]:
        assert not allowed(c, "devops"), f"devops should block: {c!r}"
    assert allowed("npm run build", "bug-fixer") and not allowed(f"{read} list", "bug-fixer"), "bug-fixer case"
    assert not allowed("git commit -m x", "bug-fixer"), "bug-fixer must not commit"
    post = "python .claude/scripts/gh_post.py"
    ok = f"{post} comment 8 <<'EOF'\n{{\"body\": \"a; $(x) `y`\"}}\nEOF"
    assert allowed(ok, "pm") and allowed(f"{read} list", "pm"), "pm should post and read"
    assert not allowed(ok, "devops"), "only pm may comment"
    verdict = f"{post} verdict 10 <<'EOF'\n{{}}\nEOF"
    assert allowed(verdict, "devops") and not allowed(verdict, "pm") and not allowed(verdict, "bug-fixer"), "verdict is devops only"
    for c in [f"{post} comment 8 <<EOF\n$(id)\nEOF", f"{post} comment 8 <<'EOF'\n{{}}\nEOF\nrm x\nEOF",
              f"{post} comment 8 <<'EOF'\n{{}}\nEOF\nls", f"{post} close 8 <<'EOF'\n{{}}\nEOF",
              f"{post} comment 8; ls", "gh issue create"]:
        assert not allowed(c, "pm"), f"pm should block: {c!r}"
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
