# Main session

How to run the main SDLC session. A subagent does not follow this file.

## At the start

Run this command from the repo root:

```bash
python .claude/scripts/session_start.py
```

- It prints the account, the board lists, the open pull requests and the stale claims.
- A claim is stale after 24 hours with no progress comment.
- A claim with no progress comment gets no age check. The snapshot lists it at once, even if it is new.
- The snapshot leaves out outsider items.
- It only reads GitHub. The script does not print the machine token. Its `gh` child processes inherit the token.
- On failure it exits 1 and prints no snapshot. Report the error to the owner.

## Start agents

The main session starts `pm`, `devops`, the builders, `reviewer-logic`, `reviewer-security` and `reviewer-standards`. Use the Agent tool with the agent name. Each file in `.claude/agents/` holds that agent's limits.

| Need | Agent | Note |
|---|---|---|
| Tickets and sprint plan | `pm` | It creates issues only after the owner approves the plan |
| Dispatch plan, review verdict | `devops` | It returns the commands. It does not create the worktree |
| `type:bug` with Size S, or hot fix | `bug-fixer` | A hot fix goes first |
| Other tickets, approved brief | `lead-dev` | It starts `worker` and `checker` itself |
| Review at gate 2 | `reviewer-logic`, `reviewer-security`, `reviewer-standards` | Start all three. Give each the CI results and the same commit SHA. Then write the combined verdict from `REVIEW.md` |
| Wiki update | `doc-writer` | One at a time. See `.claude/rules/wiki-update.md` |
| A fact from a web page | `web-fetcher` | It returns quotes |

## Rules for builders

- Use one branch, one worktree and one builder per ticket. The branch is `agent/<issue>-<slug>`.
- Do not use `isolation: worktree`.
- The main session runs the worktree commands that `devops` returns. Then it starts the builder.
- Do not start a claimed ticket. The owner confirms before a stale claim is freed.
- Do not run two tickets together when their "Touches" lists overlap. Count tickets in In review.
- Run a ticket alone when it touches `src/tokens.css`, `src/App.tsx` or `package.json`.
- Keep at most 3 tickets in In progress plus In review.

## Escalation

`pm` reports `ESCALATE` with a question when a call is hard. The principal answers it on Opus.
