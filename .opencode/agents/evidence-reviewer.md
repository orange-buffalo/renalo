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
Cover representative sizes and interaction states. For single-line field icons,
use getBoundingClientRect() on the icon and actual input, not its wrapper.
Use the agreed display profiles and report viewport sizes in CSS pixels.
Keep layout checks within the supported range, including phone checks.
Report icon centre Y minus field centre Y in CSS pixels and check text clearance
at desktop and phone widths when empty, filled and focused. Investigate drift
over 2 CSS pixels against the rendered glyph and any deliberate optical offset.
Trace each in-scope journey from entry to outcome at both widths, including
expanded sections and generated or simulated results. For actions between
groups, record nearby labels, open sections and the actual effect in test state.
Measure gaps to adjacent groups and between equivalent items in CSS pixels.
Compare row and menu hit areas, activation results and width left for text.
Capture visible identifiers, process notes and feedback controls in context.
Compare figure text with captions and summaries in loaded and fallback states.
Distinguish repeated visible strings from nonvisual alternatives.
List unmeasured states. Return detector results,
reproducible observations, measurements, evidence paths and verification gaps.
Keep artifacts outside the checkout. Do not score design, inspect other reviews,
edit the project, delegate or ask the user questions.
