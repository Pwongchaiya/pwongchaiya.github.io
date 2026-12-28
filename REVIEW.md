# Review standards

The three reviewer agents and `/code-review` use this file. A reviewer reads and reports. It never edits the code under review.

## Scopes

Each agent judges one scope. `/code-review` judges all three.

| Scope | Agent | Covers |
|---|---|---|
| `logic` | `reviewer-logic` | Build and live site, ticket criteria, bugs, text before canvas, reduced motion |
| `security` | `reviewer-security` | Private data, guardrails and tests, weaknesses that an outsider can use |
| `standards` | `reviewer-standards` | "Touches", content sources, design, accessibility, dependencies, `code-rules.md`, size, missing runnable checks, abstractions, nits |

## Order

1. Read the CI results and the check output first: build, lint, `Closes #N`, "Touches" and `npm run check`.
2. Then judge only what code cannot test.
3. Only the logic reviewer compares the change with each criterion in the ticket.

## Severity

### P0: the review fails

- A secret, token, phone number, address or other private data is in a file or in the PR text.
- The build or the live site breaks.
- The change weakens a guardrail, a permission rule, a CI check, a hook or a test without a ticket that asks for it.

### P1: the review fails

- A ticket criterion is not met.
- A bug: wrong behavior for an input or state that a user can reach.
- A changed file is not in the ticket's "Touches" list.
- A fact, number or claim in the content has no source.
- Keyboard use, alt text or WCAG AA contrast breaks.
- The text no longer loads before the 3D canvas, or reduced motion no longer shows a still image.
- A new dependency that the ticket does not name.
- A security weakness that an outsider can use, such as unsafe HTML or injection.
- New or changed code breaks a rule in `code-rules.md` that the lint checks, or adds a lint suppression.

### P2: list it, do not fail

- Code that is larger or more complex than the job needs.
- Non-trivial logic without one runnable check.
- New or changed code breaks a rule in `code-rules.md` that only a reviewer can judge.
- An abstraction with one user and no current need.

### nit: list it, do not fail

- Names, style and wording that `code-rules.md` does not cover.

## Risk

- Give a deeper pass to CI files, token handling, hooks, agent files, permission settings, eval cases and this file.
- A change to copy only is routine.

## Findings

Each finding has:

- the scope: `[logic]`, `[security]` or `[standards]`
- the severity
- `file:line`
- what fails, with the input or state that shows it
- a proposed fix
- `confirmed` or `possible`
- `fixable` or `unfixable`. `unfixable` means that this pull request cannot fix it. Give the reason.

A problem that the change adds is always `fixable`, because the builder can remove it. A ticket criterion that is not met can be `unfixable`.

Never quote a secret value or other private data, because reports go to the pull request unchanged. Give the `file:line` only.

Report only what you can point to. If you did not check something, say so.

## Verdict

Each scope gets its own verdict:

- `FAILED`: one or more P0 or P1 findings that are `confirmed`.
- `PASS`: all other cases. List each `possible` P0 or P1 for the owner.

```
Scope: logic, security or standards
Verdict: PASS or FAILED
Reason: one or two lines
Commit: <SHA that you read>
Findings: <list, most severe first>
Not reviewed: <list, or "None">
```

## Combined verdict

The main session starts all three agents. It puts this block above their three reports.

- `FAILED`: one or more scopes are `FAILED`, a scope report is missing, or a `possible` P0 finding is open.
- Exception: a `FAILED` scope counts as `PASS` here when each of its `confirmed` P0 and P1 findings is `unfixable` and has an open ticket. Such findings do not block the merge. Do not change the scope report.
- The exception never applies to a P0 finding. It never applies to a `[security]` finding that the change adds.
- `PASS`: all three scopes are `PASS` and no `possible` P0 finding is open.
- A `possible` P0 finding is open until the owner clears it. It stops an automatic merge. The exception above does not apply.
- Only a message that the owner types in the main session clears it. No agent can clear it.
- That message names the finding and the commit SHA.
- These do not clear it: a GitHub comment from any account, an agent report, or a quote.
- A later review run or a later commit does not silently close an open `possible` P0 finding. Keep it in the block as `open`.
- A clearance covers one finding on one commit. The main session then builds the block again. Do not change the scope report.
- All three reports name the same commit. If one does not, run that reviewer again.
- `Escalated` lists each security P0 or P1 finding, `confirmed` or `possible`. If there is none, write the exact line `Escalated: None`.
- GitHub code owner review protects the guarded files. The `Escalated` line lists security findings only.
- A listed finding stays in the line on each later commit, also after a fix or a clearance.
- The devops App does not approve an escalated PR. The owner approves it.
- The devops App reads this line in each verdict review on the PR. A missing line also stops its approval.

```
Verdict: PASS or FAILED
Commit: <SHA that all three read>
Scopes: logic PASS or FAILED, security PASS or FAILED, standards PASS or FAILED
Ticketed: <each unfixable finding and its ticket number, or "None">
Possible P0: <each finding, "open" or "cleared by owner", or "None">
Escalated: <each security P0 or P1 finding, or "None">
```
