# Wiki update rule

Context for the site lives in the Obsidian wiki `Projects/profile-site/`. Keep it current.

- Delegate wiki writing to the `doc-writer` agent. Give it the facts. Do not write wiki pages yourself.
- Call it when a component is approved, a decision changes, or I give a new fact.
- Call it when I say "done for today" and project files changed.
- Check its report. If it says "not confirmed", ask me.
- Procedure for the agent: `Projects/profile-site/wiki/how-to/finish-build-step.md`.
- Start one doc-writer at a time. Never start two together.
- After each run, run `python .claude/hooks/ste_check.py --all`. It checks style, properties and links on every wiki page. Open one changed page and read it.
- Do not trust the agent's report alone. The check is yours.
