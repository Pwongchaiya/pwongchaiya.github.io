"""Check for case touches-check. Source: D-37, PR 3. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from touches import check_touches  # noqa: E402

body = "x\r\n## Touches\r\n- src/a.ts\r\n* `./docs/`\r\n\r\n## Results\r\n- other\r\n"
assert check_touches(body, ["src/a.ts", "docs/x/y.md"]) is None
assert check_touches(body, ["src/b.ts"])
assert check_touches(body, ["docs-old/x"])
assert check_touches(body, ["other"])
assert check_touches("## Touches\n- <file>\n", ["a"])
assert check_touches("nothing", ["a"])
