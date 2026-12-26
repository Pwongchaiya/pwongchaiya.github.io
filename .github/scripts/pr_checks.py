"""Target path in the pilot repo: .github/scripts/pr_checks.py
Source: plan-draft.md section 5 and D-37 (Closes #N check, diff against Touches check), audit 2 A12 (branch number).
Use: python3 pr_checks.py closes | touches | --selftest
Env: PR_BODY, HEAD_REF. No secrets. No network.
Not confirmed: the Touches bullet format (see pull_request_template.md).
"""
import os
import re
import subprocess
import sys


def _norm(body):
    return (body or "").replace("\r\n", "\n")


def check_closes(body, head_ref):
    """Return an error text, or None when the check passes."""
    nums = [int(n) for n in re.findall(r"(?im)^[ \t]*Closes[ \t]+#(\d+)[ \t]*$", _norm(body))]
    if not nums:
        return "PR body has no line 'Closes #N'"
    if head_ref.startswith("agent/"):
        m = re.match(r"agent/(\d+)-", head_ref)
        if not m:
            return "agent branch must be named agent/<N>-slug"
        if int(m.group(1)) not in nums:
            return "branch number %s is not in a Closes line" % m.group(1)
    return None


def touches_items(body):
    m = re.search(r"(?ms)^##[ \t]+Touches[ \t]*\n(.*?)(?=^##[ \t]|\Z)", _norm(body))
    if not m:
        return []
    items = []
    for line in m.group(1).splitlines():
        s = line.strip()
        if s.startswith(("- ", "* ")):
            item = s[2:].strip().strip("`").strip()
            items.append(item[2:] if item.startswith("./") else item)
    return items


def check_touches(body, changed):
    items = touches_items(body)
    if not items:
        return "PR body has no 'Touches' list"
    if any((not i) or i.startswith("<") for i in items):
        return "Touches list still has a placeholder"
    dirs = [i.rstrip("/") for i in items]
    extra = [f for f in changed if not any(f == d or f.startswith(d + "/") for d in dirs)]
    if extra:
        return "files not in Touches: " + ", ".join(extra)
    return None


def changed_files():
    # On pull_request, checkout is a merge commit. Parent 1 is the base tip.
    out = subprocess.run(
        ["git", "diff", "--name-only", "-z", "HEAD^1", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout
    return [f for f in out.split("\0") if f]


def selftest():
    body = "x\r\nCloses #12\r\n\r\n## Touches\r\n- src/a.ts\r\n- `docs/`\r\n\r\n## Results\r\n- other\r\n"
    assert check_closes(body, "agent/12-fix") is None
    assert check_closes(body, "owner/thing") is None
    assert check_closes(body, "agent/13-fix")
    assert check_closes(body, "agent/fix")
    assert check_closes("no link", "agent/12-x")
    assert check_closes("Closes #<issue number>", "x")
    assert check_touches(body, ["src/a.ts", "docs/x/y.md"]) is None
    assert check_touches(body, ["src/b.ts"])
    assert check_touches(body, ["docs-old/x"])
    assert check_touches("## Touches\n- <placeholder>\n", ["a"])
    assert check_touches("nothing here", ["a"])
    print("selftest OK")


def main(argv):
    if argv[1:] == ["--selftest"]:
        selftest()
        return 0
    if argv[1:] == ["closes"]:
        err = check_closes(os.environ.get("PR_BODY", ""), os.environ.get("HEAD_REF", ""))
    elif argv[1:] == ["touches"]:
        err = check_touches(os.environ.get("PR_BODY", ""), changed_files())
    else:
        print("usage: pr_checks.py closes | touches | --selftest")
        return 2
    print("FAIL: " + err if err else "PASS")
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
