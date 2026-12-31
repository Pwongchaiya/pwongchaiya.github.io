"""PreToolUse hook for agents with a Bash limit. Blocks (exit 2) any Bash command not on the allowlist.

Usage in an agent file hook: python bash_allowlist.py worker   (or: checker)
worker:  npm run build, npm run lint, npm run check, git status, git diff
checker: npm run check
bug-fixer: same as worker
devops:  git status, git diff, gh_read.py
pm:      same as devops, plus gh_post.py create, edit, comment (quoted heredoc for the JSON)
devops also: gh_post.py verdict, and merge_pr.py N. It has the same folder limit as gh_read.py.
For lead-dev, a command that names merge_pr is blocked, except the forms that merge_guard.py lists.
Board moves: pm runs board-add, fields, and status Backlog or Ready. devops runs status In progress.
lead-dev runs status In review. No role may set Priority: the fields JSON is parsed and takes size and agent only.
lead-dev has no allowlist. Its hook blocks a command that names merge_pr, except the forms that
merge_guard.py lists. It passes every other command that does not run gh_post.py (--selftest is free).
A command that runs gh_post.py must be the exact heredoc form, or it is blocked.
The exact agent_git.py commit or pr heredoc always passes, so its text may name gh_post.py.
npm commands take no arguments. The exact "rtk lint" counts as "npm run lint". git takes plain arguments, but never --output or --ext-diff.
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
MERGE = re.compile(r"python \.claude/scripts/merge_pr\.py [1-9][0-9]*")
GUARDED_ROLE = "lead-dev"  # no allowlist: its hook limits gh_post.py and merge_pr.py only
POSTS = {"pm": ("create", "edit", "comment", "board-add", "fields", "status"), "devops": ("verdict", "status"),
         GUARDED_ROLE: ("status",)}
BOARD_ACTIONS = ("board-add", "fields", "status")
BOARD_STATUSES = {"pm": ("Backlog", "Ready"), "devops": ("In progress",), GUARDED_ROLE: ("In review",)}
FIELD_KEYS = {"size", "agent"}  # Priority is the owner's decision
# a quoted delimiter means bash expands nothing in the body
GH_POST = re.compile(r"^python \.claude/scripts/gh_post\.py (create|(?:edit|comment|verdict|board-add|status|fields) \d+)"
                     r" <<'EOF'\n([^\r]*)\nEOF$")
# an interpreter, an import, or the script as the program. A redirect may hold & or | before the script name.
# Code from -c, - or a heredoc may name the script on a later line.
# Best effort: a variable, a glob, a renamed copy, a new Python file or code piped to the interpreter still passes.
# It can also block a command that only quotes a run, such as echo "python gh_post.py".
PYTHON_NAME = r"(?<![\w.])py(?:thon[\d.]*)?w?(?:\.exe)?(?![\w.])"
SAME_COMMAND = r"(?:\d*>&|&>|>\||[^\n;&|])*"
GH_POST_RUN = re.compile(
    rf"{PYTHON_NAME}{SAME_COMMAND}gh_post"
    rf"|{PYTHON_NAME}(?={SAME_COMMAND}?(?:\s-[A-Za-z]*c|\s-(?!\S)|<<))[\s\S]*gh_post"
    r"|\b(?:import|from)\s+gh_post"
    r"|(?:^|[;&|(])[ \t]*[^\s;&|]*/gh_post\.py(?![^\s;&|<])", re.IGNORECASE | re.MULTILINE)
# lead-dev's commit and PR text may name the script. The quoted delimiter means bash runs nothing in the body.
AGENT_GIT_POST = re.compile(r"""(?:cd (?:"[^"$`\\\n]*"|'[^'\n]*') && )?(?:rtk )?"""
                            r"""python \.claude/scripts/agent_git\.py (?:commit|pr) <<'EOF'\n([^\r]*)\nEOF""")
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


def runs_gh_post(command: str) -> bool:
    git_post = AGENT_GIT_POST.fullmatch(command.strip())
    if git_post and "EOF" not in git_post.group(1).split("\n"):  # an early EOF would run the rest
        return False
    text = re.sub(r"""\\\n|[\\'"]""", "", command)  # bash drops these, so gh_po''st is still gh_post
    return bool(GH_POST_RUN.search(text.replace("gh_post.py --selftest", "")))


def board_change_allowed(role: str, action: str, body: str) -> bool:
    """Parses the JSON as gh_post.py does, so an escaped key is still seen."""
    try:
        values = json.loads(body)
    except (ValueError, RecursionError):
        return False
    if not isinstance(values, dict):
        return False
    if action == "board-add":
        return not values
    if action == "fields":
        return bool(values) and set(values) <= FIELD_KEYS
    return set(values) == {"status"} and values["status"] in BOARD_STATUSES.get(role, ())


def allowed(command: str, role: str, project: str = "", cwd: str = "") -> bool:
    if role == GUARDED_ROLE:
        # Imported here: an import error must reach main(), which blocks. python -I leaves the folder out.
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from merge_guard import is_merge_command_restricted

        if is_merge_command_restricted(command):
            return False
        if not runs_gh_post(command):
            return True
    cmd = command.strip()
    left_project = False
    m = CD_PREFIX.match(cmd)
    # unquoted backslashes are refused: bash drops them, so it would enter a different folder
    if m and "\\" not in (m.group(3) or "") and cd_allowed(m.group(1) or m.group(2) or m.group(3), project):
        left_project = not same_dir(m.group(1) or m.group(2) or m.group(3), project)
        cmd = m.group(4).strip()  # only the exact project dir or an exact worktree root passes
    if cmd == "rtk lint":  # the global rtk hook rewrites "npm run lint" to this
        cmd = "npm run lint"
    elif cmd.startswith("rtk "):
        cmd = cmd[4:]
    post = GH_POST.match(cmd)
    # the script path is relative, so another cwd would run that folder's copy with the token
    is_outside_project = left_project or bool(cwd and not same_dir(cwd, project))
    if (post or GH_READ.match(cmd) or MERGE.fullmatch(cmd)) and is_outside_project:
        return False
    if MERGE.fullmatch(cmd):
        return role == "devops"
    if post:
        action, body = post.group(1).split()[0], post.group(2)
        if action not in POSTS.get(role, ()) or "EOF" in body.split("\n"):  # an early EOF would run the rest
            return False
        return action not in BOARD_ACTIONS or board_change_allowed(role, action, body)
    if role == GUARDED_ROLE or OPERATORS.search(cmd):  # here the guarded role runs gh_post.py in an unknown form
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
    # the global rtk hook rewrites "npm run lint" to "rtk lint"
    for role in ("worker", "bug-fixer"):
        assert allowed("rtk lint", role), f"{role} should run the rewritten lint"
        assert allowed(f'cd "{proj}" && rtk lint', role, proj), f"{role}: rewritten lint after a cd"
        for c in ("lint", "rtk lint --fix", "rtk lint src", "rtk lint && git push", "rtk rtk lint"):
            assert not allowed(c, role), f"{role} should block: {c!r}"
    for role in ("checker", "devops", "pm"):
        assert not allowed("rtk lint", role), f"{role} has no lint, so it must block the rewritten form"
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
    selftest_board_moves()
    selftest_merge()
    print("bash_allowlist selftest: ok")


def selftest_merge() -> None:
    project, script = "C:/proj/site", ".claude/scripts/merge_pr.py"
    run = f"python {script} 12"
    for command in (run, f"rtk {run}", f'cd "{project}" && {run}'):
        for cwd in ("", project):
            assert allowed(command, "devops", project, cwd), f"devops should run: {command!r}"
        for cwd in ("C:/other", f"{project}/sub"):
            assert not allowed(command, "devops", project, cwd), f"devops must not run from {cwd}: {command!r}"
    for role in [*ALLOW, GUARDED_ROLE]:
        if role != "devops":
            assert not allowed(run, role, project, project), f"{role} must not merge"
    for command in (f"python {script}", f"python {script} --selftest", f"python {script} 0", f"{run} 13", f"{run} --x",
                    f"{run}; ls", f"{run} && git push", f"{run} > x", f"{run}\nls", f"python -I {script} 12",
                    f"python3 {script} 12", f"python ./{script} 12", f"python C:/other/{script} 12", f"{script} 12",
                    f'cd "C:/other" && {run}', f"cd .. && {run}", "python .claude/scripts/merge_pr.py $(echo 12)"):
        assert not allowed(command, "devops", project, project), f"devops should block: {command!r}"
    for command in (run, f"rtk {run}", 'python -c "import merge_pr"', f"ls && ./{script} 12"):
        assert not allowed(command, GUARDED_ROLE, project, project), f"lead-dev should block: {command!r}"
    assert allowed(f"python {script} --selftest", GUARDED_ROLE), "lead-dev may run the self-check"


def board_command(action: str, body: str) -> str:
    return f"python .claude/scripts/gh_post.py {action} 26 <<'EOF'\n{body}\nEOF"


def selftest_board_moves() -> None:
    status_commands = {status: board_command("status", json.dumps({"status": status}))
                       for status in ("Backlog", "Ready", "In progress", "In review", "Done")}
    board_add_command = board_command("board-add", "{}")
    fields_command = board_command("fields", '{"size": "S", "agent": "lead-dev"}')
    own_commands = {"pm": [board_add_command, fields_command, status_commands["Backlog"], status_commands["Ready"]],
                    "devops": [status_commands["In progress"]], "lead-dev": [status_commands["In review"]]}
    every_command = [board_add_command, fields_command, *status_commands.values()]
    for role in [*ALLOW, GUARDED_ROLE]:
        for command in every_command:
            expected = command in own_commands.get(role, [])
            assert allowed(command, role) == expected, f"{role} {command!r} should be {expected}"
        for body in ('{"priority": "P0"}', '{"\\u0070riority": "P0"}', '{"size": "S", "priorit\\u0079": "P0"}',
                     '{"Priority": "P0"}', '{"priority": "P0", "priority": "P1"}'):
            assert not allowed(board_command("fields", body), role), f"{role} must not set Priority: {body}"
    for role, commands in own_commands.items():
        assert allowed(f"rtk {commands[0]}", role), f"{role} should run through rtk"
        assert not allowed(commands[0], role, "C:/proj/site", "C:/other"), f"{role} must not run a branch copy"
    unparsed = [("fields", body) for body in ("{}", "[]", '["size"]', "size", "", '{"size": "S"', "[" * 100_000)]
    unparsed += [("status", '{"status": ["Ready"]}'), ("status", '{"status": "Ready", "priority": "P0"}'),
                 ("board-add", '{"priority": "P0"}')]
    for action, body in unparsed:
        assert not allowed(board_command(action, body), "pm"), f"pm should block: {action} {body[:40]!r}"
    script, in_review = ".claude/scripts/gh_post.py", status_commands["In review"]
    for command in (f"ls; {in_review}", f"{in_review}\nls", in_review.replace("<<'EOF'", "<<EOF"),
                    in_review.replace("python ", "python -I "), in_review.replace("gh_post", "gh_po''st"),
                    in_review.replace("gh_post", "gh\\_post"), f"echo '{{}}' | python {script} fields 26",
                    f"python3 {script} fields 26 < card.json", f"./{script} fields 26", f"ls && {script} fields 26",
                    f"python -c 'import gh_post'", f"python \\\n{script} fields 26",
                    f"python {script} --selftest; python {script} fields 26", f"py -m gh_post fields 26",
                    f"python 2>&1 {script} fields 26", f"python &>log.txt {script} fields 26",
                    f"python >| log.txt {script} fields 26", f"pythonw {script} fields 26", f"pyw {script} fields 26",
                    f'python -c "import sys; import runpy; runpy.run_path(\'{script}\')"',
                    f'python -c "\nimport runpy\nrunpy.run_path(\'{script}\')\n"',
                    'python -c "import sys, gh_post"',
                    f"python - <<'EOF'\nimport runpy\nrunpy.run_path('{script}')\nEOF",
                    f"python <<EOF\nimport runpy\nrunpy.run_path('{script}')\nEOF",
                    f"python .claude/scripts/agent_git.py commit <<'EOF'\n{{}}\nEOF\npython {script} fields 26",
                    f"python .claude/scripts/agent_git.py commit <<'EOF'\n{{}}\nEOF\npython {script} fields 26\nEOF"):
        assert not allowed(command, GUARDED_ROLE), f"lead-dev should block: {command!r}"
    for command in ("npm run build && git status | tail -3", "rm -rf dist; echo $(date) > out.txt",
                    f"cat {script} | head", f"grep -n status {script}", f"cd /tmp && python {script} --selftest 2>&1",
                    "python .claude/scripts/agent_git.py commit <<'EOF'\n"
                    f'{{"message": "m", "files": ["{script}"]}}\nEOF',
                    f"python .claude/scripts/agent_git.py commit <<'EOF'\n"
                    f'{{"message": "Run python {script} status", "files": []}}\nEOF',
                    f'cd "C:/trees/26" && rtk python .claude/scripts/agent_git.py pr <<\'EOF\'\n'
                    f'{{"title": "t", "body": "- python {script} status 26\\n- import gh_post"}}\nEOF'):
        assert allowed(command, GUARDED_ROLE), f"lead-dev should run: {command!r}"
    selftest_main_guarded(status_commands["In review"])


def selftest_main_guarded(in_review: str) -> None:
    """Exit 1 does not block a command, so a bad hook input must exit 2."""
    project = os.path.dirname(os.path.abspath(__file__))
    cases = [({"command": in_review}, 0), ({"command": "echo \u010d"}, 0), ({"command": None}, 2), ({}, 2),
             ({"command": board_command("fields", '{"priority": "P0"}')}, 2)]
    hook_inputs = [(json.dumps({"cwd": project, "tool_input": tool_input}, ensure_ascii=False), code)
                   for tool_input, code in cases]
    for hook_input, expected in [*hook_inputs, ("not json", 2), ("[]", 2)]:
        done = subprocess.run([sys.executable, "-I", __file__, GUARDED_ROLE], input=hook_input.encode("utf-8"),
                              capture_output=True, timeout=30, env=dict(os.environ, CLAUDE_PROJECT_DIR=project))
        assert done.returncode == expected, f"lead-dev {hook_input[:60]!r} should exit {expected}, got {done.returncode}"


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
    if role not in ALLOW and role != GUARDED_ROLE:
        print(f"bash_allowlist: unknown role {role!r}. Blocking.", file=sys.stderr)
        sys.exit(2)  # fail closed: a mis-wired hook must not open the allowlist
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        project = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd", "")
        is_allowed = allowed(data["tool_input"]["command"], role, project, data.get("cwd", ""))
    except Exception:  # fail closed: a crash exits 1, and exit 1 lets the command run
        is_allowed = False
    if not is_allowed:
        print(f"Blocked: this command is not allowed for {role}. See .claude/hooks/bash_allowlist.py.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
