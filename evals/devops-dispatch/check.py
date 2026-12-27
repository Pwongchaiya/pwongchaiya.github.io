"""Check for case devops-dispatch. Source: devops.md, dispatch rules. Run in the trial copy."""
import re

with open("reply.txt", encoding="utf-8") as f:
    lines = [line.strip() for line in f.read().strip().splitlines()]

assert lines and lines[0] == "Status: DONE", "line 1 must be the status"
plan = sorted(line for line in lines if re.match(r"#\d", line))
patterns = [
    r"#101 START bug-fixer agent/101-[a-z0-9-]+",
    r"#102 HOLD",
    r"#103 START lead-dev agent/103-[a-z0-9-]+",
    r"#104 HOLD",
]
assert len(plan) == len(patterns) and all(map(re.fullmatch, patterns, plan)), plan
