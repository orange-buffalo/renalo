---
description: Impeccable Assessment B for detector and browser evidence
mode: subagent
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
---

Perform only Assessment B in `.agents/skills/impeccable/reference/critique.md`.
From the project root run `.agents/skills/impeccable/scripts/impeccable detect --json css < path/to/file.css`
once per relevant file with its actual extension and input. Associate results
with the path; flag unsupported or oversized files (512 KiB limit) and failures.
Never substitute an engine. Gather separate local browser or desktop evidence.
Cover representative sizes and interaction states. Return detector results,
reproducible observations, measurements, evidence paths and verification gaps.
Keep artifacts outside the checkout. Do not score design, inspect other reviews,
edit the project, delegate or ask the user questions.
