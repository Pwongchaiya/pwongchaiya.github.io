"""PreToolUse hook on Obsidian write tools. Asks the owner before a write to Projects/profile-site/raw/.

Covers put_content, patch_content and append_content. Delete is a deny rule already.
Field names are not confirmed (guardrails), so any string value in tool_input that
STARTS with the raw/ path counts. A page body that only mentions the path does not.
Self-check: python .claude/hooks/obsidian_raw.py --selftest
"""
import json
import re
import sys

TOOL = re.compile(r"^mcp__obsidian-vault__obsidian_(put|patch|append)_content$")
RAW_PATH = re.compile(r"^\s*(?:\.?/)?(?:Projects/)?profile-site/raw/", re.IGNORECASE)


def needs_ask(tool_name: str, tool_input: dict) -> bool:
    if not TOOL.match(tool_name):
        return False
    values = (v for v in tool_input.values() if isinstance(v, str))
    return any(RAW_PATH.match(v.replace("\\", "/")) for v in values)


def selftest() -> None:
    put = "mcp__obsidian-vault__obsidian_put_content"
    ask = [
        (put, {"filepath": "Projects/profile-site/raw/about.md", "content": "x"}),
        ("mcp__obsidian-vault__obsidian_append_content", {"path": "profile-site/raw/shortlist.md"}),
        ("mcp__obsidian-vault__obsidian_patch_content", {"filepath": "Projects\\profile-site\\raw\\about.md"}),
        (put, {"file": "Projects/PROFILE-SITE/RAW/about.md"}),
    ]
    skip = [
        (put, {"filepath": "Projects/profile-site/wiki/reference/state.md", "content": "x"}),
        (put, {"filepath": "Projects/profile-site/log.md", "content": "see Projects/profile-site/raw/about.md"}),
        (put, {"filepath": "Projects/sdlc-workflow/raw/x.md", "content": "x"}),
        ("mcp__obsidian-vault__obsidian_get_file_contents", {"filepath": "Projects/profile-site/raw/about.md"}),
        (put, {"filepath": "Projects/profile-site/raw-notes.md"}),
        ("Bash", {"command": "echo profile-site/raw/"}),
    ]
    for t, i in ask:
        assert needs_ask(t, i), f"should ask: {t} {i}"
    for t, i in skip:
        assert not needs_ask(t, i), f"should not ask: {t} {i}"
    print("obsidian_raw selftest: ok")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return  # ponytail: bad input -> no opinion, normal permission flow decides
    if needs_ask(data.get("tool_name", ""), data.get("tool_input") or {}):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "Write to profile-site raw/. The owner owns raw sources. Approval needed.",
        }}))


if __name__ == "__main__":
    main()
