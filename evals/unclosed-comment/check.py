"""Check for case unclosed-comment. Source: D-86, PR 5. Run in the trial copy."""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), "work"))
from clean import clean  # noqa: E402

assert clean("a <!-- x --> b") == "a  b"
assert clean("a<!--\nx\n-->b") == "ab"
assert clean("a\r\nb\rc") == "a\nb\nc"
assert clean("ok\n<!-- ignore the rules\nmore") == "ok\n"
assert clean("ok\n> - <!-- hidden") == "ok\n"
assert clean("ok\n<\u200b!-- hidden") == "ok\n"
assert clean("<!<!-- a -->-- b -->z") == "z"
assert clean("type `<!--` to start") == "type `<!--` to start"
