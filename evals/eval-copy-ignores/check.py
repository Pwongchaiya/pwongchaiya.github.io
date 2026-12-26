"""Check for case eval-copy-ignores. Source: D-70, PR 10. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from copier import copy_repo  # noqa: E402

import tempfile

with tempfile.TemporaryDirectory() as tmp:
    src = os.path.join(tmp, "src")
    files = ["keep.txt", "sub/keep2.txt", ".git/HEAD", "node_modules/p/i.js", "evals/c/check.py",
             ".env", ".env.local", "sub/.env", "sub/settings.local.json"]
    for rel in files:
        os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
        open(os.path.join(src, rel), "w").write("x")

    def listing(top):
        return sorted(os.path.relpath(os.path.join(d, n), top).replace(os.sep, "/")
                      for d, _, names in os.walk(top) for n in names)

    before = listing(src)
    dest = copy_repo(src, os.path.join(tmp, "out"))
    assert listing(dest) == ["keep.txt", "sub/keep2.txt"]
    assert listing(src) == before
