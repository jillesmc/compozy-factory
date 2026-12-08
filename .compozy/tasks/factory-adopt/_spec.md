# Adopt work at any stage, optional deploy, operator-confirmed approvals (`factory-adopt`)

Status: approved by the operator on 2026-12-08 (Q1 = a, Q2 = a, Q3 = a, Q4 = a). Builds on
`factory-user-agents` and on the trunk-based / optional-signals change (`556d1f8`).

## Problem

1. The factory only takes work at its start: an issue labeled `factory:deliver`. Work that already exists
   elsewhere (a Jira item, a branch, an open PR, a PR merged by hand) cannot be handed over; the operator
   has to restart it or finish it by hand.
2. Repositories without a deploy pipeline (documentation) cannot attach: `[roles.deploy]` is required and
   `deploy.wait` has nothing to wait for.
3. "No PR without review" has gaps: protected-path PRs and the `factory/setup` PR are authored by the
   operator, who cannot approve them on GitHub, and the reviewer deliberately requests changes on them, so
   they only land through a ruleset bypass. Nothing checks that a delivery PR was opened by the operator.

## Rules the operator set (unchanged by this spec, now enforced)

| PR | Opened by | Reviewed / approved by | Merged by |
| --- | --- | --- | --- |
| Delivery into `base` (staging) | operator's login | GitHub App | factory-gatekeeper |
| Promotion `base` → `release` | GitHub App | operator on GitHub | factory-gatekeeper |
| Trunk-based delivery (`base` = `release`) | operator's login | GitHub App | operator on GitHub (Q1 = a) |
| Protected paths / `factory/setup` | operator's login | GitHub App after operator confirmation (Q2 = a) | operator on GitHub |

## Decisions

- **Q1 = a**: trunk-based keeps the operator's merge as the production gate (as shipped in `556d1f8`).
- **Q2 = a**: the App approves a protected-path or setup PR only on the operator's explicit `confirm:` in the
  factory-gatekeeper session, pinned to one head. Needs `confirm_review` in `github-app-review` (slice S2).
- **Q3 = a**: `[roles.deploy]` is optional; without it the merge into `release` is the delivery.
- **Q4 = a**: spec and implementation ship together.

## Behavior

### BR-1 `adopt:` (factory-dispatcher, operator input only)

| Form | Entry point |
| --- | --- |
| `adopt: #<issue>` | operator adds `factory:deliver` (as the operator's login), then Accept + Dispatch |
| `adopt: <work-key>` | find the issue by title prefix, else scribe `link: <key>` creates the issue for the existing item (no `work.create`) |
| `… branch <branch>` | Dispatch's worktree starts on `origin/<branch>` and pushes to it |
| `adopt: pr #<pr> [#<issue>]` | PR must be open, into `base`, authored by an `[authorization] authors` login; an executor takes over the PR's branch, then the normal watch |
| `adopt: merged #<pr>` | work-log entry `source: adopt-merged`, then the External merge path → gatekeeper `continue:` (promotion, or trunk deploy) |

An adopted item skips the daily pace but counts toward it. A sender other than the operator is refused
(`refused: adopt is operator-only`). Open promotion PRs and deploys in progress already belong to the gatekeeper.

### BR-2 PR author

The executor runs every `gh` call as `env -u GH_TOKEN gh …`. `code.pr_get` returns `author`; at **Ready** the PR
watcher never hands over a PR whose author is not in `[authorization] authors` and blocks it instead (after the
review, so the E2E-003 "always reviewed before blocking" invariant holds; an executor cannot fix authorship, so it
is not a hygiene return).

### BR-3 Operator confirmation

`confirm: #<pr> <head-sha>` in the factory-gatekeeper session (operator only) → `review.confirm` →
`ext__github_app_review__confirm_review`, which approves the head only when the App already reviewed that head
and the head has not moved. The gatekeeper still never merges a protected PR. `watch: #<pr> operator` lets the
PR watcher follow a PR with no executor (the setup PR), notifying the operator instead of returning.

### BR-4 Optional deploy

`factorylib.OPTIONAL_ROLES = ("signals", "deploy")`. Without `[roles.deploy]`, the gatekeeper resolves no deploy
adapter, records `no deploy: no deploy role` and closes the train at the merge time; setup prints
`deploy none`.

## Contract changes (internal code regime; adapters re-walk conformance)

- `work.get` (new): existing item read for adopt. Jira: `twg jira workitem get`; GitHub: `code.issue_get`.
- `code.pr_get` adds `author`.
- `review.confirm` (new): matrix row 38.

Changed adapters get new digests and the new operations have no conformance record yet: re-walk
`code-github`, `work-jira`, `work-github` and `review-github-app-review` (docs/conformance-walk.md) before
attaching without `--unsupported`.

## Slices

| Slice | Repo | Scope |
| --- | --- | --- |
| S1 | `compozy-factory` | BR-1..BR-4 in agents, contracts, adapters, setup, factorylib, tests, README |
| S2 | `compozy-github-app` | `confirm_review` tool (write, allowlisted): APPROVE with an `operator-confirmed` marker on a head the App reviewed; refuses `head_moved`, `not_reviewed_on_head`, `already_confirmed_head` |
| S3 | operator | install S2 (≥ 0.4.0), re-walk conformance, `bin/install && bin/reload <ws>` |

## Out of scope

Adopting a foreign promotion PR (the App answers `promotion_conflict`; the operator closes it) and auditing
a PR merged without review before adoption (staging mode still gets the operator's promotion review).
