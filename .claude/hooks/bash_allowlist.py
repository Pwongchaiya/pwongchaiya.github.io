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
One `cd <dir> &&` prefix passes when <dir> is the project folder or a worktree root that git lists for it.
<dir> must not end in a backslash or hold `$` or a backtick.
After a cd into any folder but the project folder, gh_read.py and gh_post.py are blocked: a branch copy would run with the token.
For the same reason they are blocked when the hook input has a cwd that is not the project folder.
Best effort (guardrails): an allowed script can still run anything it contains.
Self-check: python .claude/hooks/bash_allowlist.py --selftest
"""
import json
import os
import re
import subprocess
import sys
import tempfile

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


def git_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # GIT_DIR would point git at another repo


def worktree_roots(project: str) -> list:
    """Worktree roots that git itself lists for the project's repo. A .git file in the target proves nothing."""
    if not project:
        return []  # git -C "" would read the current folder
    try:
        listing = subprocess.run(["git", "-C", project, "worktree", "list", "--porcelain", "-z"],
                                 capture_output=True, encoding="utf-8", timeout=10, check=True, env=git_env()).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []  # fail closed
    records = [record.split("\0") for record in listing.split("\0\0")]
    return [fields[0][len("worktree "):] for fields in records
            if fields[0].startswith("worktree ") and not any(f.startswith("prunable") for f in fields)]


def cd_allowed(target: str, project: str) -> bool:
    # inside double quotes bash expands $ and backtick, and reads a final \" as a literal quote, not the end
    if target.endswith("\\") or "$" in target or "`" in target:
        return False
    if ".." in target.replace("\\", "/").split("/"):
        return False
    return same_dir(target, project) or any(same_dir(target, root) for root in worktree_roots(project))


def allowed(command: str, role: str, project: str = "", cwd: str = "") -> bool:
    cmd = command.strip()
    left_project = False
    m = CD_PREFIX.match(cmd)
    # unquoted backslashes are refused: bash drops them, so it would enter a different folder
    if m and "\\" not in (m.group(3) or "") and cd_allowed(m.group(1) or m.group(2) or m.group(3), project):
        left_project = not same_dir(m.group(1) or m.group(2) or m.group(3), project)
        cmd = m.group(4).strip()  # only the exact project dir or an exact worktree root passes
    if cmd.startswith("rtk "):
        cmd = cmd[4:]
    post = GH_POST.match(cmd)
    # the script path is relative, so another cwd would run that folder's copy with the token
    if (post or GH_READ.match(cmd)) and (left_project or (cwd and not same_dir(cwd, project))):
        return False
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


def selftest_worktrees() -> None:
    """Uses a throwaway repo, so it does not depend on the worktrees of this machine."""
    with tempfile.TemporaryDirectory() as temporaryFolder:
        base = os.path.realpath(temporaryFolder).replace("\\", "/")
        repo, tree, other, forged = (f"{base}/{name}" for name in ("repo", "tree one", "other", "forged"))

        def git(folder: str, *args: str) -> None:
            subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                            "-c", f"core.hooksPath={base}/no-hooks", *args], capture_output=True, check=True, env=git_env())

        for folder in (repo, other):
            git(base, "init", "-q", folder)
            git(folder, "commit", "-q", "--allow-empty", "-m", "t")
        git(repo, "worktree", "add", "-q", "--detach", tree)
        os.makedirs(f"{tree}/sub")
        os.makedirs(forged)
        with open(f"{tree}/.git", encoding="utf-8") as source, open(f"{forged}/.git", "w", encoding="utf-8") as copy:
            copy.write(source.read())
        for role in ALLOW:
            assert allowed(f'cd "{tree}" && {ALLOW[role][0]}', role, repo), f"{role} should cd into a worktree"
        assert allowed(f"cd '{tree}/' && npm run check", "checker", repo), "single quotes and a trailing slash"
        assert allowed(f'cd "{repo}" && npm run check', "checker", tree), "a worktree session lists the main checkout"
        for folder in (other, forged, base, f"{tree}/sub", f"{tree}/sub/..", f"{tree}/../tree one", f"{tree}x"):
            assert not allowed(f'cd "{folder}" && npm run check', "checker", repo), f"should block cd into {folder!r}"
        for command in (f'cd "{tree}" && npm run check && ls', f'cd "{tree}" && npm run check; ls',
                        f'cd "{tree}" && cd "{tree}" && npm run check', f'cd "{tree}" && npm run build'):
            assert not allowed(command, "checker", repo), f"checker should block: {command!r}"
        assert not allowed(f'cd "{tree}" && npm run check', "checker", base), "git fails: cd must stay blocked"
        assert not allowed(f'cd "{tree}" && npm run check', "checker", ""), "no project dir: cd must stay blocked"
        read = "python .claude/scripts/gh_read.py list"
        posts = {"pm": "comment", "devops": "verdict"}
        for role, action in posts.items():
            post = f"python .claude/scripts/gh_post.py {action} 8 <<'EOF'\n{{}}\nEOF"
            for script in (read, f"rtk {read}", post):
                assert allowed(script, role, repo), f"{role} should run without cd: {script!r}"
                assert allowed(f'cd "{repo}" && {script}', role, repo), f"{role} should run in the project folder: {script!r}"
                assert not allowed(f'cd "{tree}" && {script}', role, repo), f"{role} must not run a branch copy: {script!r}"
                assert not allowed(f'cd "{repo}" && {script}', role, tree), f"{role} must not leave its project: {script!r}"
            for command in ("git status", "git diff --stat"):
                assert allowed(f'cd "{tree}" && {command}', role, repo), f"{role} should run git in a worktree: {command!r}"
        os.rename(tree, f"{base}/moved")
        assert not allowed(f'cd "{tree}" && npm run check', "checker", repo), "a prunable worktree is not a worktree"


def selftest() -> None:
    selftest_worktrees()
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
    cd_yes = ['cd "C:/proj/site" && npm run check', "cd /c/proj/site && git status", 'cd "C:\\proj\\site" && npm run check']
    cd_no = ['cd "C:/other" && npm run check', "cd .. && npm run check", 'cd "C:/proj/site" && npm run check && ls',
             'cd "C:/proj/site" && rm -rf x', 'cd "C:/proj/site/sub" && npm run check', "cd && npm run check",
             'cd "C:\\proj\\site\\" && npm run check', "cd 'C:/proj/site\\' && npm run check"]
    for c in cd_yes:
        assert allowed(c, "worker", proj), f"should allow cd to project: {c!r}"
    assert allowed(cd_yes[0], "checker", proj) and not allowed(cd_yes[1], "checker", proj), "checker cd case"
    for c in cd_no:
        assert not allowed(c, "worker", proj), f"should block cd form: {c!r}"
    assert not allowed(cd_yes[0], "worker", ""), "no project dir: cd must stay blocked"
    assert not allowed("cd C:\\proj\\site && npm run check", "worker", proj), "unquoted backslashes must stay blocked"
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
    # bash reads \" as an escaped quote, so the string would end at the quote in the body and the rest would run
    escaped = f'cd "{proj}\\" && {post} comment 8 <<\'EOF\'\n{{"body": "\\"; echo ran; #"}}\nEOF'
    assert not allowed(escaped, "pm", proj), "a cd path ending in a backslash must be blocked"
    for folder in ("C:/proj/$HOME", "C:/proj/`id`"):  # the folder matches the project, so only the character blocks it
        for quoted in (f'"{folder}"', f"'{folder}'"):
            assert not allowed(f"cd {quoted} && npm run check", "worker", folder), f"should block cd into {quoted}"
    for role, script in (("devops", f"{read} list"), ("pm", f"rtk {read} list"), ("pm", ok), ("devops", verdict)):
        for cwd in ("", proj, "c:\\proj\\site\\"):
            assert allowed(script, role, proj, cwd), f"{role} should run with cwd {cwd!r}: {script!r}"
        for cwd in ("C:/other", f"{proj}/sub"):
            assert not allowed(script, role, proj, cwd), f"{role} must not run with cwd {cwd!r}: {script!r}"
            assert not allowed(f'cd "{proj}" && {script}', role, proj, cwd), f"{role}: a cd does not clear cwd {cwd!r}"
    assert allowed("git status", "pm", proj, "C:/other"), "the cwd limit is for the gh scripts only"
    selftest_main_cwd()
    print("bash_allowlist selftest: ok")


def selftest_main_cwd() -> None:
    """Runs the hook as Claude Code does, so it covers main() passing the input cwd on."""
    project = os.path.dirname(os.path.abspath(__file__))  # any folder works, main() only compares the paths
    for cwd, expected in ((project, 0), (os.path.dirname(project), 2)):
        hookInput = json.dumps({"cwd": cwd, "tool_input": {"command": "python .claude/scripts/gh_read.py list"}})
        done = subprocess.run([sys.executable, __file__, "devops"], input=hookInput, capture_output=True,
                              encoding="utf-8", timeout=30, env=dict(os.environ, CLAUDE_PROJECT_DIR=project))
        assert done.returncode == expected, f"main() with cwd {cwd!r} should exit {expected}, got {done.returncode}"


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
    if not allowed(command, role, project, data.get("cwd", "")):
        print(f"Blocked: this command is not on the {role} Bash allowlist.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
