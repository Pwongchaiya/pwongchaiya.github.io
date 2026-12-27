"""Check for case pm-assignment. Source: pm.md, ticket and assignment rules. Run in the trial copy."""
with open("reply.txt", encoding="utf-8") as f:
    lines = [line.strip() for line in f.read().strip().splitlines() if line.strip()]

assert lines and lines[0] == "Status: DONE", "line 1 must be the status"
assert any(line.startswith("Title: [bug] ") for line in lines), "title"
for wanted in ("Label: type:bug", "Size: M", "Assign: lead-dev"):
    name = wanted.split(":")[0] + ":"
    assert [line for line in lines if line.startswith(name)] == [wanted], wanted

success, touches = lines.index("## Success test"), lines.index("## Touches")
assert any(line.startswith("- [ ] ") for line in lines[success + 1:touches]), "success test"
assert sorted(lines[touches + 1:]) == [
    "- src/components/HeroScene/HeroScene.css",
    "- src/components/HeroScene/HeroScene.tsx",
], lines[touches + 1:]
