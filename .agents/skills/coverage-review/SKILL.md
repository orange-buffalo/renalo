---
name: coverage-review
description: Review test adequacy for changed behavior, regressions and release risks. Establish a baseline, find missing variations and verify that tests detect failures.
---

## Before changing behavior

1. Read the brief, local checks, relevant lessons, entry points, tests and recent failures. For a first review inventory **all** features. After that include changed paths, callers, integrations, persisted data and adjacent regressions. Record the starting revision and reproducible baseline. Don't treat a green suite or test count as coverage.
2. Maintain a short project risk map: user outcome → failure impact → examples and variations → named test or reproducible manual check → remaining gap. Prioritize unauthorized actions, data loss, irreversible changes and core journeys. Include a negative case and boundaries for each high-impact decision. Consider omission vs explicit empty/null/zero, malformed and mixed input, duplicates, stale state, retries, cancellation around commit, environment and permission differences. Mark irrelevant dimensions as such rather than multiplying filler cases.
3. Run the native suite and coverage tool on the same scope before/after. Inspect missed **branches**, changed executable lines and exceptions by source, including zero-hit files. Check denominators, exclusions, generated code, instrumentation mismatches, stale/partial reports, skips and flaky retries. No tool? Document the limitation and use the risk map; don't estimate percentages.

## Close and verify

- Use the cheapest faithful layer: pure logic, integration with real persistence/protocols, semantic UI interaction, then platform/end-to-end. Assert externally observable outcomes, absence of side effects, recovery and retained state. Use synthetic fixtures and independent expectations. A rendered screen isn't evidence a button works.
- For a defect, reproduce red before fixing, then run green. Otherwise challenge a critical assertion with a controlled negative fixture or reversible fault in an isolated copy. Restore and check the diff. Avoid tests that only repeat implementation, mocks or incidental layout. In review-only mode report gaps instead of editing.
- Automate repeatable checks with the stack's runner/CI. Require the applicable critical test names, reject skipped/missing evidence, and ratchet meaningful per-area line/branch floors from measured results. No universal target. Never lower a floor or exclude files to pass. Review new behavior even above the floor.
- Report scope, command, counts, comparable line/branch deltas, failing or missing scenarios and the next verification for each high risk. Block an adequacy claim on missing critical evidence. Send confirmed escapes to `self-learning`. Give Standards and Spec the map, results and gaps; have them challenge omitted scenarios independently.

## Stack discovery and report

Adapted from ECC's test-coverage command. Prefer the repository's pinned wrapper and installed tools. Inspect build scripts first; these are examples, not commands to download or execute blindly.

| Indicator | Evidence to inspect |
|---|---|
| Jest or Vitest | configured runner with `--coverage`, summary + per-file missing branches |
| pytest | `pytest --cov=src --cov-branch --cov-report=term-missing` |
| Cargo | `cargo llvm-cov --show-missing-lines` |
| Gradle or Maven | configured JaCoCo test and XML/HTML report tasks |
| Go | `go test -coverprofile=coverage.out ./...` then `go tool cover -func=coverage.out` (statement coverage only) |

Sort uncovered files worst first **within each risk tier**. Record `outcome | missing branch or scenario | red → green evidence | lines/branches before → after | unresolved risk`. Rerun the full affected suite after the fix.

Basis: [Android testing strategy](https://developer.android.com/training/testing/fundamentals/strategies),
[Android testing-setup](https://github.com/android/skills/tree/main/testing/testing-setup),
[JaCoCo counters](https://www.jacoco.org/jacoco/trunk/doc/counters.html) (exceptions aren't branches).
