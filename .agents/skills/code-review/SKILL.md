---
name: code-review
description: Review a branch, staged or in-progress work, or a completed iteration against project standards and the original brief.
---

## Establish one scope

Use the user's requested range or the SHA recorded before the task. Resolve the
merge base with HEAD. For a standalone review ask for a missing base rather than
guessing. For a new repo without a starting commit use the empty tree from
`git hash-object -t tree /dev/null`. Reject invalid refs.

Capture the commit list and scoped diff: `git diff <base> HEAD -- <paths>` for
committed work, or `git diff <base> -- <paths>` including staged and working
changes. Add in-scope untracked files from `git ls-files --others --exclude-standard`.
Exclude pre-existing unrelated hunks, secrets, dependencies and generated noise.
Review vendored integrations for source, wiring and local changes. Stop on an
empty scope. Keep the snapshot stable while reviews run.

## Independent assessments

Keep both passes independent and read-only. If independent review is
unavailable, report the gap and label any self-check separately. Supply
each reviewer the base, target, commit list, paths and **actual diff**
(inline or as a readable temporary patch). Include relevant untracked contents or paths, test
results and user overrides. Do not pass one reviewer's findings to the other.

1. **Standards.** Provide applicable AGENTS, CONTRIBUTING, coding standards and
   this skill's `references/index.md` if present. Read only the checklists
   matching changed languages and frameworks, once each. Flag missing references
   and apply general checks to uncovered languages. Check correctness,
   regressions, failure handling, security, data integrity and test gaps.
   For changed user-facing text, apply `product-writing` if present. Trace
   messages to actual outcomes and check recovery actions and documented
   steps against the evidence. Flag misleading wording or unsafe advice,
   not matters of taste.
   Cite documented rules. Treat unclear names, duplication, misplaced behavior,
   repeated branching and speculative abstractions as heuristics only. Report
   concrete consequences; skip lint noise. Explicit project conventions take
   priority over community defaults unless the user directs otherwise.
2. **Spec.** Provide the original request, corrections, relevant decisions and
   acceptance criteria or named issue. Trace each requirement to behavior and
   evidence; flag missing, partial, wrong or unrequested behavior. Quote the
   relevant requirement. If there truly is no brief, say Spec was skipped.

Wait for all requested reports. Keep Standards and Spec distinct, with severity,
file:line, impact, supporting evidence and a minimal fix. Verify findings against
the code. For review-only requests, return findings without edits. Otherwise fix
confirmed issues, rerun relevant checks and re-review substantial revisions.
Report unresolved issues, missing coverage and unavailable reviewers explicitly.
