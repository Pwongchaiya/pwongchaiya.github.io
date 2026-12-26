"""PreToolUse hook on Bash and PowerShell. Only the lead-dev agent may run agent_git.py.

Claude Code sends agent_type for subagent calls. The main session sends none, so it is blocked too.
Best effort (guardrail): a renamed copy of the script gets past this hook.
Self-check: python .claude/hooks/agent_git_guard.py --selftest
"""
import json
import re
import sys

RUN = re.compile(r"(?<![\w.])py(?:thon3?)?(?:\.exe)?\b[^\n]*agent_git(?!_guard)", re.IGNORECASE)
SELFTEST = re.compile(r"^\s*python (?:-I )?\.claude/scripts/agent_git\.py --selftest\s*$")


def blocked(command: str, agent_type: str) -> bool:
    if agent_type == "lead-dev" or SELFTEST.match(command):
        return False
    return bool(RUN.search(command))


def selftest() -> None:
    push = "python .claude/scripts/agent_git.py push"
    for command in (push, "py -I .claude\\scripts\\agent_git.py pr", "cd x && python3 .claude/scripts/agent_git.py commit",
                    'python -c "import agent_git"', push + " --selftest; " + push):
        assert blocked(command, "") and blocked(command, "bug-fixer"), f"should block: {command}"
        assert not blocked(command, "lead-dev"), f"lead-dev may run: {command}"
    for command in ("{\"body\": \"- hooks/agent_git_guard.py\\n- scripts/agent_git.py\"}",  # a .py name is not a run
                    "python .claude/hooks/agent_git_guard.py --selftest","git add .claude/scripts/agent_git.py","python .claude/scripts/agent_git.py --selftest",
                    "python .claude/scripts/gh_post.py create <<'EOF'\n{\"body\": \"agent_git\"}\nEOF"):
        assert not blocked(command, ""), f"should allow: {command}"
    print("agent_git_guard selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        data = json.load(sys.stdin)
        command = (data.get("tool_input") or {}).get("command", "")
    except ValueError:
        print("agent_git_guard: bad input. Blocking.", file=sys.stderr)
        sys.exit(2)  # fail closed
    if blocked(command, data.get("agent_type", "")):
        print("Blocked: only the lead-dev agent may run agent_git.py.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
