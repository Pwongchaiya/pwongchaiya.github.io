# Docs style

Applies to every doc and every chat reply. Site copy is the exception. It stays natural.

- ASD-STE100 at about 80%. Active voice. Instructions 20 words or fewer. Other sentences 25 or fewer.
- One instruction per sentence. One term for one thing. No semicolons. No marketing adjectives.
- Keep a normal word or a longer sentence when the rule hurts clarity.
- Wiki pages follow Diataxis. One page has one purpose: explanation, reference, how-to or tutorial.
- Add a Mermaid diagram only when it is clearer than a table. Add one sentence under it that says what it shows.
- Never show the same content as a diagram and as a numbered list or table on one page. Use one of them.
- A hook (`.claude/hooks/ste_check.py`) checks a wiki page after an Obsidian MCP write (put, patch or append) in this project. It does not check Write or Edit tool writes, or writes from other sessions. Run `python .claude/hooks/ste_check.py --all` after each writer to catch those. It reports hits. Fix them through the doc-writer. Check the hook itself with `python .claude/hooks/ste_check.py --selftest`.
