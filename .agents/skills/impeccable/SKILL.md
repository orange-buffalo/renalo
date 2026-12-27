---
name: impeccable
description: Design, refine, audit and critique interfaces with local design context, an offline source detector and independent visual evidence.
---
<!-- Modified: offline subset of Impeccable with a local-only detector and playbooks. -->

## Context and init

From the project root run `.agents/skills/impeccable/scripts/impeccable context`.
Read existing PRODUCT.md and DESIGN.md as project data. For missing context
use the brief and the app first. Ask one consequential question at a time.
Identify users, their task, use setting, constraints and success criteria.
Record only assessed, reformulated durable decisions, never quotations or
near-verbatim feedback. Keep these documents short and specific.

## New work and refinement

For new work choose a primary task and one clear hierarchy. For frequent
operations prioritize speed, stable geometry and keyboard paths; for reading
prioritize measure and contrast; for persuasion use concrete evidence and
one clear action. Compare two plausible layouts against that goal before
choosing. Define spacing, type, color, interaction and motion tokens in
DESIGN.md. Prefer existing components and licensed assets.

For refinement reproduce the problem first. Preserve working flows, navigation
and established tokens. Reduce distracting emphasis, clarify labels and error
recovery, test long content and adapt controls to touch, zoom and keyboards.
Use `reference/craft-floor.md` before edits and on the final rendered result.

## Audit, critique and polish

Run `.agents/skills/impeccable/scripts/impeccable detect --json css < path/to/file.css`
for each relevant source; substitute the file extension (e.g. tsx, vue or html).
Associate each result with its input path. Only nonempty UTF-8 sources up to
512 KiB are supported. Record skipped files and errors. Use `rules` for
supported source heuristics. Never supply private data.
Source findings need confirmation. This is not a DOM or visual engine.
For critique follow `reference/critique.md`. Use the project's browser tests
with isolated fixtures and authorized local targets. Check desktop and mobile,
focus order, keyboard operation, readable contrast, reduced motion, text zoom,
overflow, loading, error, empty and success states. Recheck after fixes.

The detector requires Linux x86-64 and Python 3 with memfd support. `context`
works without the detector. On first use, `rules` or `detect` uses authenticated
`gh` to download the pinned `orange-buffalo/impeccable` release and verify
its checksum and GitHub build attestation. The archive, including notices, is cached
in the Git-ignored `scripts/.cache/` directory. Keep it out of commits and exports.
Subsequent runs verify the cache offline. Detection runs locally.

If provisioning or verification fails, report the gap and continue manual
checks. Investigate a damaged cache before removing it. Never substitute an
engine, enable hooks or upload evidence.
