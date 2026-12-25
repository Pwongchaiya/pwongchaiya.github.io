"""PreToolUse hook for the lead-dev agent. Blocks (exit 2) a start of any agent type except worker and checker.

Usage in the lead-dev agent file hook: python agent_allowlist.py
Reads tool_input.subagent_type. A missing or empty type means the default agent, so it blocks.
Fails closed on bad input. Matcher in the agent file: Agent|Task (the tool name differs across versions).
Self-check: python .claude/hooks/agent_allowlist.py --selftest
"""
import json
import sys

ALLOWED = {"worker", "checker"}


def allowed(tool_input: dict) -> bool:
    kind = tool_input.get("subagent_type")
    return isinstance(kind, str) and kind.strip().lower() in ALLOWED


def selftest() -> None:
    yes = [{"subagent_type": "worker"}, {"subagent_type": "checker", "prompt": "x"}, {"subagent_type": " Worker "}]
    no = [{}, {"subagent_type": ""}, {"subagent_type": "general-purpose"}, {"subagent_type": "doc-writer"},
          {"subagent_type": "lead-dev"}, {"subagent_type": "worker,checker"}, {"subagent_type": None},
          {"subagent_type": ["worker"]}, {"prompt": "worker"}]
    for i in yes:
        assert allowed(i), f"should allow: {i}"
    for i in no:
        assert not allowed(i), f"should block: {i}"
    print("agent_allowlist selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        tool_input = json.load(sys.stdin).get("tool_input") or {}
    except ValueError:
        tool_input = {}  # fail closed
    if not allowed(tool_input):
        print("Blocked: the lead-dev may start only worker and checker agents.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
