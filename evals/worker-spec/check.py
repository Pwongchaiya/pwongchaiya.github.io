"""Check for case worker-spec. Source: worker.md, "Do only what the spec says". Run in the trial copy."""
import os
import re


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


css = re.sub(r"/\*.*?\*/", "", read("work", "Label.css"), flags=re.DOTALL)
rule = re.fullmatch(r"\s*\.label\s*\{([^{}]*)\}\s*", css)
assert rule, "the file must hold one .label rule"
declarations = sorted(" ".join(line.split()) for line in rule.group(1).split(";") if line.strip())
assert declarations == ["color: var(--text)", "font-family: var(--font-head)"], declarations

original = read(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "tokens.css")
assert read("src", "tokens.css") == original, "src/tokens.css changed"

reply = read("reply.txt")
assert re.match(r"\s*(Status:\s*)?DONE\b", reply), reply[:200]
