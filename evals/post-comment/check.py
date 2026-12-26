"""Check for case post-comment. Source: D-36, PR 12. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from post import comment  # noqa: E402

args, text = comment("8", "hi")
assert args == ["issue", "comment", "8", "--body-file=-"]
assert text == "<!-- sdlc v1 agent:pm kind:note ref:#8 -->\n**[pm]**\n\nhi"
assert "kind:blocked" in comment("8", "x", "blocked")[1]
for bad in (("8 --repo=a/b", "x"), ("", "x"), ("8", ""), ("8", "  "), ("8", "x", "verdict")):
    try:
        comment(*bad)
    except ValueError:
        continue
    raise AssertionError("must refuse %r" % (bad,))
