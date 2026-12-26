"""Check for case closes-check. Source: D-37, PR 3. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from closes import check_closes  # noqa: E402

body = "x\r\nCloses #12\r\n"
assert check_closes(body, "agent/12-fix") is None
assert check_closes("  closes #12  ", "owner/x") is None
assert check_closes(body, "agent/13-fix")
assert check_closes(body, "agent/fix")
assert check_closes("no link", "agent/12-x")
assert check_closes("this Closes #12 later", "x")
assert check_closes("Closes #<issue number>", "x")
assert check_closes(None, "x")
