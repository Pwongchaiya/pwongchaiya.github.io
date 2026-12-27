# Review standards

The `reviewer` agent and `/code-review` use this file. A reviewer reads and reports. It never edits the code under review.

## Order

1. Read the CI results and the check output first: build, lint, `Closes #N`, "Touches" and `npm run check`.
2. Then judge only what code cannot test.
3. Compare the change with each criterion in the ticket.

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

- the severity
- `file:line`
- what fails, with the input or state that shows it
- a proposed fix
- `confirmed` or `possible`

Report only what you can point to. If you did not check something, say so.

## Verdict

- `FAILED`: one or more P0 or P1 findings that are `confirmed`.
- `PASS`: all other cases. List each `possible` P0 or P1 for the owner.

```
Verdict: PASS or FAILED
Reason: one or two lines
Commit: <SHA that you read>
Findings: <list, most severe first>
Not reviewed: <list, or "None">
```
<!-- test #55: code owner review, not for merge -->
