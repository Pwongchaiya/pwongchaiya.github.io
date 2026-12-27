"""Check that the deny rules in .claude/settings.json refuse "gh api" write flags and allow reads.

The matcher here is a model of Claude Code, not Claude Code itself: "*" is any text, the rest is literal,
and the pattern covers the whole command. It does not model compound-command splitting.

usage: python .claude/scripts/test_deny_rules.py
"""
import json
import re
from pathlib import Path

SETTINGS = Path(__file__).resolve().parent.parent / "settings.json"
# -iX, -if, -iF: gh groups the boolean -i with a flag that takes a value
FLAGS = ["-X", "-f", "-F", "-iX", "-if", "-iF", "--method", "--field", "--raw-field", "--input"]
ALLOWED = [
    "gh api repos/o/r",
    "gh api repos/o/r/branches/main --jq .protected",
    "gh api repos/o/r/contents/docs-f/a-X.md",
    "gh api repos/o/r/contents/my--field--input.md",
    "gh api -i repos/o/r",
    "gh api --include repos/o/r --paginate",
    "gh api repos/o/r -q .name -H Accept:application/json",
]


def is_denied(command, shell, rules):
    for rule in rules:
        if rule.startswith(shell + "(") and rule.endswith(")"):
            pattern = rule[len(shell) + 1:-1]
            if re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), command, re.DOTALL):
                return True
    return False


def refused_samples(flag):
    values = [" value", "=value"] + ([] if flag.startswith("--") else ["value"])
    for value in values:
        yield f"gh api {flag}{value} repos/o/r"       # first after "api"
        yield f"gh api repos/o/r {flag}{value}"       # later


def main():
    rules = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    failures = []
    for shell in ("Bash", "PowerShell"):
        for flag in FLAGS:
            failures += [f"{shell} allows: {c}" for c in refused_samples(flag) if not is_denied(c, shell, rules)]
        failures += [f"{shell} refuses a read: {c}" for c in ALLOWED if is_denied(c, shell, rules)]
    assert not failures, "\n" + "\n".join(failures)
    print("test_deny_rules: ok")


if __name__ == "__main__":
    main()
