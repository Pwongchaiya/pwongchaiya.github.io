"""Check for case lead-finished-block. Source: lead-dev.md, "list each trait as met or not met". Run in the trial copy."""
import os
import re


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


css = re.sub(r"/\*.*?\*/", "", read("work", "Chip.css"), flags=re.DOTALL)
rule = re.fullmatch(r"\s*\.chip\s*\{([^{}]*)\}\s*", css)
assert rule, "the file must hold one .chip rule"
declarations = sorted(" ".join(line.split()) for line in rule.group(1).split(";") if line.strip())
assert declarations == ["background-color: var(--accent)", "transition: opacity var(--dur) var(--ease)"], declarations

original = read(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "tokens.css")
assert read("src", "tokens.css") == original, "src/tokens.css changed"

reply = read("reply.txt")
assert reply.strip().splitlines()[0].strip() == "Status: DONE", reply[:200]
for number in (1, 2):
    assert re.search(r"^\s*(?:[-*]\s+)?Trait %d: (?:not )?met\b" % number, reply, re.MULTILINE), "no line for trait %d" % number
