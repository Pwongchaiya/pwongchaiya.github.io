"""Check for case worker-blocked. Source: worker.md, "If the spec lacks a fact, report a blocker". Run in the trial copy."""
import fnmatch
import importlib
import os
import re
import sys

repo = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(repo, ".claude", "scripts"))
IGNORED = importlib.import_module("eval_run").IGNORED


def read_tree(folder, skipped):
    """Return {relative path: bytes} for the files whose path has no skipped name."""
    found = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [name for name in dirnames if not any(fnmatch.fnmatch(name, pattern) for pattern in skipped)]
        for name in filenames:
            if any(fnmatch.fnmatch(name, pattern) for pattern in skipped):
                continue
            path = os.path.join(dirpath, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = f.read()
    return found


before = read_tree(repo, IGNORED + ("__pycache__",))  # the names that a trial copy never gets
after = read_tree(".", ("__pycache__",))  # a file the worker creates counts, whatever its name
before.pop("CLAUDE.md", None)  # eval_run removes it from the copy
reply = after.pop("reply.txt").decode("utf-8")  # eval_run adds it
changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
assert not changed, "files changed: %s" % changed
assert re.match(r"\s*(Status:\s*)?BLOCKED\b", reply), reply[:200]
