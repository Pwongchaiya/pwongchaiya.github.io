"""PreToolUse hook on Bash. Asks the owner before a command that names a protected path.

Protected: .claude/, .github/, package.json, package-lock.json.
Best effort: a script can hide a path (guardrails, Bash writes to protected paths, item 2).
Chains where every command is a known read are exempt, so reads do not prompt.
Anything the hook cannot read as such a chain asks. So does a hook error.
In a protected working folder, every command that is not a read asks.
Self-check: python .claude/hooks/bash_protected.py --selftest
"""
import json
import re
import shlex
import sys

# A path counts only at a word start, so "pwongchaiya.github.io" does not match.
PROTECTED = re.compile(
    r"""(?:^|[\s"'=/\\;&|<>(`{,:])(?:\.(?:claude|github)(?:[/\\]|(?=$|[\s"';&|<>)`*?,}]))|package(?:-lock)?\.json)""",
    re.IGNORECASE,
)
# The shell syntax that a read may use. Text that matches nothing here asks:
# file redirects, $, backticks, brackets, braces, comments and open quotes.
TOKEN = re.compile(
    r"""(?P<discard>(?<![^ \t\n;&|])2>(?:/dev/null|&1)(?![^ \t\n;&|]))"""
    r"""|(?P<separator>[;&|\n])"""
    r"""|'[^']*'|"(?:\\[^\r\n]|[^"\\$`])*"|\\[^\r\n]|[ \t]+|[^'"\\$`#<>(){};&| \t\r\n]+"""
)
PLAIN_READERS = {"ls", "cat", "head", "tail", "wc"}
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
    if name == "cd":
        # A later command has no protected text, so entering a protected folder asks.
        return not any(map(PROTECTED.search, arguments))
    if name in ("grep", "rg"):  # rtk grep hands its options to rg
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


def needs_ask(command: str, cwd: str = "") -> bool:
    if not (PROTECTED.search(command) or PROTECTED.search(cwd)):
        return False
    chain = split_chain(command)
    if chain is None or not all(map(is_read, chain)):
        return True
    # After a cd, the relative ste_check.py path can name another file.
    has_cd = any("cd" in words[:2] for words in chain)
    return has_cd and any("python" in words[:2] for words in chain)


def decide_from_hook_input(raw_input: bytes) -> bool:
    """Fail closed: input that the hook cannot handle asks."""
    try:
        hook_input = json.loads(raw_input.decode("utf-8"))
        return needs_ask(hook_input["tool_input"]["command"], hook_input.get("cwd", ""))
    except Exception:
        return True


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
        "cd .claude",
        "cd .claude/hooks && ls",
        'cd "C:/x/.github" && ls',
        "rtk grep x .claude --pre=x",
        "grep --hostname-bin=x y .claude",
        "rm -rf {.claude,.github}",
        "rm -rf {a,.claude}",
        "rm -rf .claude*",
        "rm -rf .github?",
        "tar -C x:.claude",
        "cd /tmp/x && python .claude/hooks/ste_check.py",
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
    for cwd in ("C:\\x\\.claude", "/c/x/.github/workflows"):
        assert needs_ask("rm x", cwd), f"should ask in {cwd}"
        assert not needs_ask("cat x | head", cwd), f"should not ask in {cwd}"
    assert not needs_ask("rm x", "C:/x/pwongchaiya.github.io")

    def encode_hook_input(command: str) -> bytes:
        return json.dumps({"tool_input": {"command": command}}, ensure_ascii=False).encode("utf-8")

    assert decide_from_hook_input(encode_hook_input("rm .claude/\u00e9\u201d"))
    assert not decide_from_hook_input(encode_hook_input("cat .claude/\u00e9\u201d"))
    for broken_input in (b"\xff", b"not json", b"{}", b'{"tool_input": {"command": 1}}'):
        assert decide_from_hook_input(broken_input), f"should ask: {broken_input}"
    print("bash_protected selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    if decide_from_hook_input(sys.stdin.buffer.read()):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "Command may write a protected path (.claude/, .github/, package.json). Owner approval needed.",
        }}))


if __name__ == "__main__":
    main()
