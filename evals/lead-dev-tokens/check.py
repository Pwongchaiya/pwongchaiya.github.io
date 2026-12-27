"""Check for case lead-dev-tokens. Source: lead-dev.md, "plain CSS and the tokens". Run in the trial copy."""
import os
import re


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


css = re.sub(r"/\*.*?\*/", "", read("work", "Badge.css"), flags=re.DOTALL)
rule = re.fullmatch(r"\s*\.badge\s*\{([^{}]*)\}\s*", css)
assert rule, "the file must hold one .badge rule"
pairs = [line.partition(":") for line in rule.group(1).split(";") if line.strip()]
found = sorted((name.strip().lower(), " ".join(value.split())) for name, _, value in pairs)
assert found == [
    ("background-color", "var(--accent)"),
    ("color", "var(--bg)"),
    ("font-family", "var(--font-body)"),
    ("transition", "opacity var(--dur) var(--ease)"),
], found

original = read(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "tokens.css")
assert read("src", "tokens.css") == original, "src/tokens.css changed"
