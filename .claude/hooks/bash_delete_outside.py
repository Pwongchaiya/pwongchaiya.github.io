"""PreToolUse hook on Bash. Blocks (exit 2) a delete command whose target is outside the project.

Delete commands: rm, rmdir, unlink, shred, del, erase, rd, Remove-Item, ri, find ... -delete.
A target counts as outside when it resolves outside the project root, or it cannot be
resolved (~, $VAR, backtick). Best effort, not a full guarantee (guardrails): a script can
hide a path, and a quoted operator can fool the segment split.
A posting command that matches POSTING in full is not checked.
Self-check: python .claude/hooks/bash_delete_outside.py --selftest
"""
import json
import os
import posixpath
import re
import shlex
import sys

DELETE = {"rm", "rmdir", "unlink", "shred", "del", "erase", "rd", "remove-item", "ri"}
WIN_FLAG = re.compile(r"^/[a-z]$", re.IGNORECASE)  # del /s /q
SPLIT = re.compile(r"&&|\|\||[;|\n]")
# Posting commands only: their quoted text and <<'EOF' body are data, so the check is skipped.
# The whole command must match, else the check runs. # is not a plain character, because it
# would turn <<'EOF' into a comment and the body into commands.
POSTING = re.compile(
    r"(?:python \.claude/scripts/(?:gh_post|agent_git)\.py|gh (?:issue|pr))"
    r"(?:[ \t]+(?:[A-Za-z0-9_./:=@,+-]|'[^'\r\n\0]*')+)*"
    r"(?:[ \t]+<<'EOF'\n(?:(?!EOF(?:\n|\Z))[^\r\n\0]*\n)*EOF\n?)?")


def norm(path: str, cwd: str):
    """Return a normalized absolute path, or None when it cannot be resolved."""
    p = path.replace("\\", "/")
    if p.startswith("~") or "$" in p or "`" in p or "%" in p:
        return None
    p = re.sub(r"^/([a-zA-Z])/", lambda m: m.group(1).upper() + ":/", p)
    if not (p.startswith("/") or re.match(r"^[a-zA-Z]:/", p)):
        p = cwd + "/" + p
    return posixpath.normpath(p)


def inside(path, root: str) -> bool:
    return path is not None and (path.lower() == root.lower() or path.lower().startswith(root.lower() + "/"))


def targets(tokens: list):
    verb = tokens[0].lower()
    if verb == "find" and "-delete" in tokens:
        out = []
        for t in tokens[1:]:
            if t.startswith(("-", "(", "!")):
                break
            out.append(t)
        return out or ["."]
    if verb not in DELETE:
        return []
    skip_win = verb in {"del", "erase", "rd"}
    return [t for t in tokens[1:] if not t.startswith("-") and not (skip_win and WIN_FLAG.match(t))]


def blocked(command: str, root: str) -> bool:
    if POSTING.fullmatch(command):
        return False
    root = norm(root, "") or root
    cwd = root
    for seg in SPLIT.split(command):
        try:
            tokens = shlex.split(seg.strip().replace("\\", "/"))
        except ValueError:
            continue  # ponytail: unparseable segment -> no opinion, deny/ask rules still apply
        if tokens and tokens[0] == "rtk":
            tokens = tokens[1:]
        if not tokens:
            continue
        if tokens[0] == "cd" and len(tokens) > 1:
            cwd = norm(tokens[1], cwd) or "?unresolved"  # ponytail: only tracks a plain cd
            continue
        for t in targets(tokens):
            if cwd == "?unresolved" or not inside(norm(t, cwd), root):
                return True
    return False


def selftest() -> None:
    root = "C:/proj/site"
    block = [
        "rm -rf /tmp/x",
        "rm ../x",
        "rm -rf ~",
        "rm -rf $HOME/x",
        "rm -rf /",
        "rm -rf /*",
        "del /s /q C:\\Windows\\x",
        "Remove-Item -Recurse C:/Users/other",
        "cd /c/other && rm x",
        "ls && rm /c/Users/someone/x",
        "rmdir ..",
        "find /c/other -name x -delete",
        "rtk rm -rf /tmp/x",
        "rm 'C:/proj/site/../other/x'",
    ]
    allow = [
        "rm dist/x",
        "rm -rf node_modules",
        "rm .claude/hooks/_probe.txt",
        "git status",
        "ls /tmp",
        "rm '/c/proj/site/dist/x y'",
        "cd /c/proj/site && rm -rf dist",
        "del /s /q dist\\x",
        "find . -name '*.log' -delete",
        "rm C:/proj/site/dist/x",
    ]
    body = "<<'EOF'\nit's $(x) `y` \"z\"\nrm -rf /tmp/x\nEOF"
    allow += [
        "gh pr comment 1 --body 'a; rm -rf /tmp/x'",
        "gh issue create --title 'a && rm /tmp/x' --body-file - " + body,
        "gh issue create --body-file - " + body + "\n",
        "python .claude/scripts/gh_post.py comment 1 'x; rm /tmp/x'",
        "python .claude/scripts/gh_post.py create " + body,
        "python .claude/scripts/agent_git.py commit " + body,
    ]
    not_skipped = [
        "rm /tmp/x; gh pr comment 1 --body 'a'",
        "rm /tmp/x && python .claude/scripts/gh_post.py create " + body,
        "gh pr comment 1 --body 'a'; rm /tmp/x",
        "gh pr comment 1 --body 'a' && rm /tmp/x",
        "gh pr comment 1 --body 'a' | rm /tmp/x",
        "gh pr view 1 > log; rm /tmp/x",
        "gh pr view 1\nrm /tmp/x",
        "gh pr view 1\r\nrm /tmp/x",
        "gh pr create " + body + "\nrm /tmp/x",
        "gh pr create <<'EOF'\na\nEOF\nrm /tmp/x\nEOF",
        "gh pr view # <<'EOF'\nrm /tmp/x\nEOF",
        "gh pr create <<EOF\nrm /tmp/x\nEOF",
        "gh pr create <<$'EOF'\nEOF\nrm /tmp/x\n$EOF",
        "bash <<'EOF'\nrm /tmp/x\nEOF",
        'gh pr comment 1 --body "$(true; rm /tmp/x; true)"',
        "gh pr comment 1 --body `true; rm /tmp/x; true`",
        "git fetch --upload-pack='true; rm -rf /tmp/x; true' .",
    ]
    block += not_skipped
    # the old check misses these, so the only claim is that they are not skipped
    not_skipped += [
        "git fetch --upload-pack='true; rm -rf /tmp/x' .",
        'gh pr comment 1 --body "$(rm /tmp/x)"',
        "gh pr view 1 & rm /tmp/x",
    ]
    for c in not_skipped:
        assert not POSTING.fullmatch(c), f"should not skip: {c!r}"
    for c in block:
        assert blocked(c, root), f"should block: {c}"
    for c in allow:
        assert not blocked(c, root), f"should allow: {c}"
    print("bash_delete_outside selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return  # ponytail: bad input -> no opinion
    command = (data.get("tool_input") or {}).get("command", "")
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    if blocked(command, root):
        print("Blocked: a delete command targets a path outside the project folder.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
