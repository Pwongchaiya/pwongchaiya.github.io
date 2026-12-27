"""Check that the deny rules in .claude/settings.json refuse "gh api" write flags and allow reads.
Also check that every "gh" deny rule has its "rtk gh" and "rtk proxy gh" twins.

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
    "gh auth status",
    "gh auth status -h github.com",
    "gh pr create --title t --body b",
    "gh pr view 1 --json number",
    "gh pr checks 1",
    "gh issue view 1",
    "gh issue list --label type:bug",
    "gh run view 1",
    "gh repo view",
    "gh pr -R o/r view 1",
    "gh issue -R o/r list",
    "gh issue list --search delete",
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
    "gh auth status -t",
    "gh auth status -h github.com -t",
    "gh auth status -at",
    "gh auth -t status",
    "gh auth login",
    "gh auth logout -h github.com",
    "gh auth refresh -s repo",
    "gh auth setup-git",
    "gh ssh-key add k.pub",
    "gh gpg-key list",
    "gh alias set x y",
    "gh alias import a.yml",
    "gh extension install o/r",
    "gh ext install o/r",
    "gh variable set NAME",
    "gh variable delete NAME",
    "gh cache delete --all",
    "gh release delete v1",
    "gh run delete 1",
    "gh repo create x",
    "gh repo rename x",
    "gh repo archive o/r",
    "gh repo deploy-key add k.pub",
    "gh workflow enable x.yml",
    "gh -R o/r workflow disable x.yml",
    "gh issue delete 1",
    "gh issue transfer 1 o/r",
    "gh label delete bug",
    "gh gist create a.txt",
]
READ_DENIED = ["Read(**/*.pem)", "Read(**/.env)", "Read(**/.env.local)", "Read(**/.env*)", "Read(~/**/*.pem)"]
# a flag between the group and the verb must not get past a rule
GROUP_VERBS = {
    "pr": "merge close", "issue": "close delete transfer",
    "repo": "edit delete create new rename archive deploy-key", "workflow": "run enable disable",
    "auth": "token login logout refresh setup-git", "alias": "set import delete",
    "extension": "install", "extensions": "install", "ext": "install", "variable": "set delete remove",
    "cache": "delete", "release": "delete", "run": "delete", "label": "delete", "gist": "create new",
}
DENIED += [f"gh {group} -R o/r {verb} 1" for group, verbs in GROUP_VERBS.items() for verb in verbs.split()]
DENIED += [
    "gh alias delete x",
    "gh -R o/r secret set NAME",
    "gh -R o/r workflow run x.yml",
    "gh -R o/r auth token",
    "gh -R o/r auth status --show-token",
    "gh auth -h github.com status -t",
    "gh auth -h github.com status -at",
    "gh auth -h github.com status --show-token",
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
    failures = [f"missing rule: {rule}" for rule in missing_twins(rules) + [r for r in READ_DENIED if r not in rules]]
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
