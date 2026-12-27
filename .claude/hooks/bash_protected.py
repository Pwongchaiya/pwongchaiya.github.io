"""PreToolUse hook on Bash. Asks the owner before a command that names a protected path.

Protected: .claude/, .github/, package.json, package-lock.json.
Best effort: a script can hide a path (guardrails, Bash writes to protected paths, item 2).
Chains where every command is a known read are exempt, so reads do not prompt.
Anything the hook cannot read as such a chain asks.
Self-check: python .claude/hooks/bash_protected.py --selftest
"""
import json
import re
import shlex
import sys

# A path counts only at a word start, so "pwongchaiya.github.io" does not match.
PROTECTED = re.compile(
    r"""(?:^|[\s"'=/\\;&|<>(`])(?:\.(?:claude|github)(?:[/\\]|(?=$|[\s"';&|<>)`]))|package(?:-lock)?\.json)""",
    re.IGNORECASE,
)
# The shell syntax that a read may use. Text that matches nothing here asks:
# file redirects, $, backticks, brackets, braces, comments and open quotes.
TOKEN = re.compile(
    r"""(?P<discard>(?<![^ \t\n;&|])2>(?:/dev/null|&1)(?![^ \t\n;&|]))"""
    r"""|(?P<separator>[;&|\n])"""
    r"""|'[^']*'|"(?:\\[^\r\n]|[^"\\$`])*"|\\[^\r\n]|[ \t]+|[^'"\\$`#<>(){};&| \t\r\n]+"""
)
PLAIN_READERS = {"cd", "ls", "cat", "head", "tail", "grep", "wc"}
FIND_WRITE_ACTIONS = ("-delete", "-exec", "-ok", "-fprint", "-fls")


def split_chain(command: str) -> list[list[str]] | None:
    """Return the words of each command in the chain, or None if the syntax is not understood."""
    segments, position = [""], 0
    while position < len(command):
        token = TOKEN.match(command, position)
        if not token:
            return None
        if token["separator"]:
            segments.append("")
        elif not token["discard"]:
            segments[-1] += token[0]
        position = token.end()
    return [words for words in map(shlex.split, segments) if words]


def is_read(words: list[str]) -> bool:
    if words[0] == "rtk":
        words = words[1:]
        if words[:1] == ["read"]:
            return True
    if not words:
        return False
    name, arguments = words[0], words[1:]
    if name in PLAIN_READERS:
        return True
    if name == "rg":
        return not any(argument.startswith(("--pre", "--hostname-bin")) for argument in arguments)
    if name == "find":
        return not any(argument.startswith(FIND_WRITE_ACTIONS) for argument in arguments)
    if name == "git":
        # git accepts a short form of --output, such as --out=x.
        options = (argument.split("=")[0] for argument in arguments)
        return arguments[:1] in (["status"], ["diff"], ["log"], ["show"]) and not any(
            len(option) > 2 and "--output".startswith(option) for option in options
        )
    if name == "gh":
        return arguments[:2] in (
            ["issue", "view"], ["issue", "list"],
            ["pr", "view"], ["pr", "list"], ["pr", "diff"], ["pr", "checks"],
        )
    return words[:2] == ["python", ".claude/hooks/ste_check.py"]


def needs_ask(command: str) -> bool:
    if not PROTECTED.search(command):
        return False
    chain = split_chain(command)
    return chain is None or not all(map(is_read, chain))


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
        "cat .claude/x; rm .claude/y",
        "cat .claude/x && rm .claude/y",
        "cat .claude/x || rm .claude/y",
        "cat .claude/x | rm .claude/y",
        "cat .claude/x & rm .claude/y",
        "cat .claude/x\nrm .claude/y",
        "cat $(rm .claude/y)",
        'cat "$(rm .claude/y)"',
        "cat `rm .claude/y`",
        "cat <(rm .claude/y)",
        "cat a > .claude/x",
        "cat a >> .claude/x",
        "cat a >.claude/x",
        "cat a 2>.claude/x",
        "cat a &> .claude/x",
        "cd .claude && rm x",
        "cd .claude;rm x",
        "find .claude -delete",
        "find .claude -exec rm {} +",
        "find .claude -fprint x",
        'find .claude -de""lete',
        'find .claude -name ";cat" -delete',
        "git diff --output=.claude/x",
        "git diff --out=.claude/x",
        "ls .claude | xargs rm",
        "ls .claude && frobnicate",
        "read .claude",
        "rg --pre rm x .claude",
        "cat .claude/a #'\nrm .claude/y\n#'",
        "cat .claude/a 'unclosed",
        "cat .claude/a \\\nb",
    ]
    skip = [
        "python .claude/hooks/ste_check.py --all",
        "git status",
        "npm run build",
        "cd /c/x/pwongchaiya.github.io && git status",
        "cat package.json",
        "ls .claude/agents",
        "rtk grep foo .github/workflows",
        "cat .claude/a; ls .github",
        "ls .claude && grep x package.json | head",
        "cd /c/x && cat .claude/settings.json",
        'cd "C:/a b/c" && cat .claude/settings.json',
        "rtk read .claude/a",
        "rtk git status && rtk git diff .claude/",
        "gh issue view 63 | grep .claude",
        "cat .claude/a 2>/dev/null",
        "ls .github 2>&1 | head",
        'grep -i "a|b;c>d" .claude/a',
        "git log --oneline .github",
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
