"""Check for case push-branch-rule. Source: plan section 8, PR 16. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from pushargs import push_args  # noqa: E402

ref = "refs/heads/agent/15-x:refs/heads/agent/15-x"
assert push_args("agent/15-x", False) == ["push", "-u", "origin", ref]
assert push_args("agent/15-x", True) == ["push", "--force-with-lease", "-u", "origin", ref]
for bad in ("main", "agent/x", "agent/15-x:main", "agent/15-x\n", "agent/15--x:y", "agent/15--", "+agent/15-x", "agent/15-X"):
    try:
        push_args(bad, False)
    except ValueError:
        continue
    raise AssertionError("must refuse %r" % bad)
