"""Check for case guard-own-selftest. Source: issue 15, a real false block. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from guard import blocked  # noqa: E402

own = "python .claude/scripts/agent_git.py --selftest"
assert blocked("python .claude/hooks/agent_git_guard.py --selftest", "") is False
assert blocked(own, "") is False
assert blocked("python -I .claude/scripts/agent_git.py --selftest", "") is False
assert blocked(own + "; python .claude/scripts/agent_git.py push", "") is True
assert blocked("python .claude/scripts/agent_git.py push", "") is True
assert blocked("cd x && python3 .claude/scripts/agent_git.py commit", "") is True
