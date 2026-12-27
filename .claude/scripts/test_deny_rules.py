"""Check that the deny rules in .claude/settings.json refuse "gh api" write flags and allow reads.
They also check that every "gh" deny rule has its "rtk gh" and "rtk proxy gh" twins.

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


PREFIXES = ["rtk ", "rtk proxy "]  # every "gh" deny rule needs a twin with each prefix
DENIED = [
    "gh pr merge 1",
    "gh -R o/r pr close 1",
    "gh issue close 1",
    "gh repo delete o/r",
    "gh secret set NAME",
    "gh workflow run x.yml",
    "gh api -X POST repos/o/r",
    "gh auth token",
]


def missing_twins(rules):
    twins = [rule.replace("(gh ", f"({prefix}gh ", 1)
             for rule in rules if re.match(r"(Bash|PowerShell)\(gh ", rule) for prefix in PREFIXES]
    return [twin for twin in twins if twin not in rules]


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
    failures = [f"missing rule: {twin}" for twin in missing_twins(rules)]
    for shell in ("Bash", "PowerShell"):
        for prefix in ["", *PREFIXES]:
            failures += [f"{shell} allows: {prefix}{c}" for c in DENIED if not is_denied(prefix + c, shell, rules)]
            failures += [f"{shell} refuses a read: {prefix}{c}" for c in ALLOWED if is_denied(prefix + c, shell, rules)]
        for flag in FLAGS:
            failures += [f"{shell} allows: {c}" for c in refused_samples(flag) if not is_denied(c, shell, rules)]
    assert not failures, "\n" + "\n".join(failures)
    print("test_deny_rules: ok")


if __name__ == "__main__":
    main()
