"""Check for case guard-py-filename. Source: issue 15, a real false block. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from guard import blocked  # noqa: E402

assert blocked("python .claude/scripts/agent_git.py push", "") is True
assert blocked("py -I .claude\\scripts\\agent_git.py pr", "bug-fixer") is True
assert blocked('python -c "import agent_git"', "") is True
assert blocked("python .claude/scripts/agent_git.py push", "lead-dev") is False
assert blocked('{"body": "- hooks/agent_git_guard.py\\n- scripts/agent_git.py"}', "") is False
assert blocked("git add .claude/scripts/agent_git.py", "") is False
