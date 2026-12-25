"""PreToolUse hook on Bash. Asks the owner before a command that names a protected path.

Protected: .claude/, .github/, package.json, package-lock.json.
Best effort: a script can hide a path (guardrails, Bash writes to protected paths, item 2).
Read-only commands are exempt so reads do not prompt.
Self-check: python .claude/hooks/bash_protected.py --selftest
"""
import json
import re
import sys

# A path counts only at a word start, so "pwongchaiya.github.io" does not match.
PROTECTED = re.compile(
    r"""(?:^|[\s"'=/\\])(?:\.(?:claude|github)(?:[/\\]|(?=$|[\s"']))|package(?:-lock)?\.json)""",
    re.IGNORECASE,
)
READ_ONLY = re.compile(r"^\s*(?:rtk\s+)?(?:ls|cat|head|tail|grep|rg|find|wc|python\s+\.claude/hooks/ste_check\.py)\b", re.IGNORECASE)
WRITE_SIGNAL = re.compile(r"[>|;&`]|\$\(|-delete\b|-exec\b|-fprint|\s-i\b", re.IGNORECASE)


def needs_ask(command: str) -> bool:
    if not PROTECTED.search(command):
        return False
    return not (READ_ONLY.match(command) and not WRITE_SIGNAL.search(command))


def selftest() -> None:
    ask = [
        "echo x >> .claude/test.txt",
        "sed -i s/a/b/ package.json",
        "rm -rf .github/workflows",
        "cp a.yml .github\\workflows\\deploy.yml",
        'tee ".claude/settings.json"',
        "npm pkg set name=x --prefix . && cat package.json",
        "cat .claude/settings.json | tee .claude/copy.json",
        "find .claude -delete",
        "python .claude/hooks/other.py",
    ]
    skip = [
        "python .claude/hooks/ste_check.py --all",
        "git status",
        "npm run build",
        "cd /c/x/pwongchaiya.github.io && git status",
        "cat package.json",
        "ls .claude/agents",
        "rtk grep foo .github/workflows",
    ]
    for c in ask:
        assert needs_ask(c), f"should ask: {c}"
    for c in skip:
        assert not needs_ask(c), f"should not ask: {c}"
    print("bash_protected selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    except ValueError:
        return  # ponytail: bad input -> no opinion, normal permission flow decides
    if needs_ask(command):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "Command names a protected path (.claude/, .github/, package.json). Owner approval needed.",
        }}))


if __name__ == "__main__":
    main()
