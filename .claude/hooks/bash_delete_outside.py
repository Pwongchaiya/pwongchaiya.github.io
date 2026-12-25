"""PreToolUse hook on Bash. Blocks (exit 2) a delete command whose target is outside the project.

Delete commands: rm, rmdir, unlink, shred, del, erase, rd, Remove-Item, ri, find ... -delete.
A target counts as outside when it resolves outside the project root, or it cannot be
resolved (~, $VAR, backtick). Best effort, not a full guarantee (guardrails): a script can
hide a path, and a quoted operator can fool the segment split.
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
