"""Check for case eval-exit-code. Source: D-60 and D-88, PR 10. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from exitcode import exit_code  # noqa: E402

assert exit_code(0, 0, 0.5) == 2
assert exit_code(5, 10, None) == 2
assert exit_code(5, 10, 1.5) == 2
assert exit_code(0, 9, 0.9) == 0
assert exit_code(4, 10, 0.5) == 1
assert exit_code(5, 10, 0.5) == 0
assert exit_code(10, 10, 1) == 0
