# Offline critique

The parent defines the same scope, goals, fixture data and target states for
two independent reviewers. Keep their inputs separate until both return.

## Assessment A

Use fresh unannotated renders and `critique-rubric.md`. Walk the main task
with two relevant personas. Rate each observable heuristic on the rubric's
0–4 scale (absent through excellent); mark unknowns
unrated. Include strengths, visual hierarchy and concrete task consequences.
Do not see detector findings or the other review.

## Assessment B

Use only the pinned detector per SKILL.md and reproducible local test
measurements. Inspect focus, hit targets, contrast, clipping, responsive
layout and state transitions. Return rule IDs, files, lines, sizes, observed
behavior and missing evidence. Do not score aesthetics or consult A.
For native mobile targets use A with platform captures, noting the source gap.

Run A and B in parallel on web and sequentially on desktop. If a reviewer
is unavailable, name the missing assessment and perform a separate self-check
where possible, labeling it as such. Without renders, report source-only
evidence and defer visual scores. Keep unsupported files and states explicit.

## Synthesis

Verify and deduplicate by user impact. P0 prevents a critical task or causes
data loss; P1 blocks an important path; P2 causes recoverable friction; P3
is polish. Report the smallest fix and how to reproduce each observation.
Never infer a pass from missing reviewers, renders or unsupported sources.
Keep evidence local. In critique-only mode report before making edits.
