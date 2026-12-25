---
name: renalo-dependency-update
description: >
  Comprehensive manual Renalo dependency audit and upgrade including CI pins,
  containers and compatibility migrations beyond the scheduled runner.
compatibility: "requires: gh CLI, git, Java 25, Bun 1.3+, Gradle wrapper, repository write access"
---

# Renalo Dependency Update Skill

For scheduled or explicitly automated maintenance use only
`.opencode/skills/dependency-update/SKILL.md`. The scripted lane covers Gradle,
plugins, wrapper, JVM dependencies, UI and documentation Bun locks with their
transitives, GitHub Actions, Bun and Temurin 25 archives and Docker Hub digest
pins. Keep PostgreSQL major changes to the Compose example under manual
migration review. It may commit bounded mechanical fixes and exclude incompatible
updates automatically. Its policy is `.opencode/dependencies.json`. Keep
documentation on TypeScript 6. The manual procedure below covers the remaining
surfaces and larger migrations; use it separately from scheduled runs.

Use this skill when the user asks to update, upgrade, refresh, or audit all dependencies in Renalo. This is an end-to-end workflow: discover stable releases, update every dependency surface, make compatibility fixes, verify the repository, publish a pull request, wait for CI, squash-merge when CI passes, and investigate failures without pushing remediation until the user reviews it.

Do not use this skill for a request limited to one named dependency.

## Safety Rules

- Preserve unrelated user changes. Start from a clean worktree; if it is not clean, stop and ask how to proceed.
- Never push directly to `main`, use destructive Git commands, use plain `--force`, or commit secrets.
- Select the highest stable version first, across majors. Defer the whole direct update if it is less than 72 hours old, incompatible or its age is unknown. Never substitute an older version or a prerelease.
- Update direct dependencies, build plugins and tools, lockfiles, container base images, and pinned GitHub Actions. Do not intentionally rewrite transitive lockfile versions back to older releases.
- Read release notes and migration guides for major upgrades and for any upgrade that fails compilation or tests.
- Compatibility work must preserve existing behavior unless the dependency explicitly removed it and the user approves a behavioral change.
- Follow `AGENTS.md`, including formatting, documentation, testing, and generated-file rules.
- Never finish after creating the pull request without waiting for its CI checks to complete.
- Never merge a pull request with pending, skipped, cancelled, or failed required checks.
- If CI fails, do not commit or push the remediation until the user has reviewed the failure analysis and proposed fix and explicitly approved proceeding.

## 1. Preconditions And Branch

Run:

```bash
gh auth status --active --hostname github.com
gh repo view --json nameWithOwner,url,defaultBranchRef
git rev-parse --is-inside-work-tree
git status --short --branch
git log --oneline --decorate -n 10
python3 -B -c 'import sys; sys.path.insert(0, ".opencode/skills/dependency-update"); import gh_client; gh_client.transport("orange-buffalo/renalo", "fetch", "--no-tags", "refs/heads/main:refs/remotes/origin/main")'
```

Require an authenticated GitHub session, the `orange-buffalo/renalo` repository, `main` as the default branch, and a clean worktree. Use `gh api` for GitHub metadata and `gh release download` for release assets. Use the active `gh` credential for Git transfers. Stop on authentication failure; never fall back to anonymous GitHub access.

### In OpenCode

Leave the original checkout on its current branch and commit, even when starting on a feature branch. Record its `git rev-parse --show-toplevel`. Confirm both tools below are available. In `execute`, create a dedicated worktree (use a unique name suffix on collision):

```js
return await tools.opencode.worktree_create({ name: "update-dependencies" })
```

In a second `execute` call, move the current session using the exact `directory` returned above:

```js
return await tools.opencode.session_move({ directory: "<returned absolute directory>" })
```

If either tool is unavailable or fails, stop and report the problem and any created worktree path. Never fall back to switching branches in the original checkout.

In a **separate tool call** after the move takes effect, verify that `git rev-parse --show-toplevel` matches the returned directory and differs from the original. Check `git status --short --branch` and `git branch --show-current`: require a clean worktree on a new, non-`main` branch with no remote namesake (check with `gh api`). Stop on any mismatch.

Only in the new worktree, require `git merge-base --is-ancestor HEAD origin/main` to succeed, then run `git merge --ff-only origin/main`. Use the actual generated branch and stay in this worktree for all remaining steps, including CI fixes and merge.

### Outside OpenCode only

If currently on `main`, fast-forward it and create a descriptive branch:

```bash
git merge --ff-only origin/main
git switch -c chore/update-dependencies
```

If `chore/update-dependencies` already exists locally or remotely, choose a unique suffix rather than deleting or overwriting it. If already on a non-main branch, confirm it contains no unrelated commits before using it; otherwise stop and ask the user.

## 2. Inventory Every Dependency Surface

Inspect at least:

- `build.gradle.kts`, `settings.gradle.kts`, `gradle.properties`, and `gradle/wrapper/gradle-wrapper.properties`.
- `ui/package.json` and `ui/bun.lock`.
- `docs/user/package.json`, `docs/user/bun.lock`, and `docs/user/Dockerfile`.
- `.github/workflows/**` for pinned GitHub Actions, runtime versions, and images.
- All other `package.json`, lockfiles, Gradle files, Dockerfiles, workflow files, and explicit version strings found by repository search.

Run `python3 -B .opencode/skills/dependency-update/update.py inventory` offline.
Report every `extensionsNeeded` location, `unknownSources` ID from the live
scan and additional uncovered source to the user, even when nothing updates.
Identify the adapter or policy change needed so the user can schedule it.
Record current versions before editing. Include Java, Bun, and other tool versions only when they are actually pinned by the repository.

## 3. Discover Stable Updates

Record the update run's start time in UTC and use that time minus 72 hours as a fixed release cutoff throughout discovery, installation, and final verification. A release published exactly at the cutoff is eligible.

Use multiple sources rather than trusting one report:

```bash
python3 -B .opencode/skills/dependency-update/update.py scan
(cd ui && bun outdated)
(cd docs/user && bun outdated)
```

Also check:

- `https://services.gradle.org/versions/current` for the Gradle wrapper.
- Gradle Plugin Portal Maven metadata for every plugin.
- Maven Central metadata for explicitly versioned JVM dependencies and BOMs.
- The applicable package registry for Bun packages.
- Official registries for Docker image tags.
- Official GitHub Action releases for pinned action majors.

The Gradle report can miss newer framework BOMs or plugins and can suggest unstable versions. Independently verify its output. A managed dependency with no version is updated through the Micronaut platform; do not add unnecessary explicit versions.

Use exact release evidence (registry, Maven repository artifact timestamps, Gradle or official GitHub releases). Verify actual image digests and action commits. Mutable tags, build timestamps and commit dates alone do not prove publication age.

Record current, highest stable, publication time, source and decision. If `2.4.0` is one day old and `2.3.0` is five days old, retain `2.2.0`. Never downgrade to enforce age.

## 4. Apply All Updates

Use the runner's Gradle adapter for the selected changes. Review the SHA-256 verification delta, including new POM, module, plugin, runtime and test artifacts. Use `gradle.delta` against the original baseline and fixed cutoff for manual graph changes. Do not accept blindly regenerated metadata or turn off verification. Pin the official distribution and wrapper JAR checksums when regenerating the wrapper:

```bash
./gradlew wrapper --gradle-version <selected-age-eligible-gradle>
```

Update both Bun projects' manifests to their selected age-eligible versions, preserving the existing range/pin policy, then regenerate their lockfiles:

```bash
(cd ui && bun install)
(cd docs/user && bun install)
```

Use `--lockfile-only --ignore-scripts --minimum-release-age=<elapsed-seconds-since-cutoff>` on both installs above. Check every new lock entry with `bun.delta` before frozen installation. Defer a direct update that requires an uncooled transitive version.

Update container tags and GitHub Actions to the selected age-eligible releases.
Use full commit SHAs with `# vX.Y.Z` comments and digest-pinned images. Keep
Testcontainers digest-only with its `// PostgreSQL X.Y-bookworm;` marker.
Preserve archive checksums and tool/image alignment. Follow the runner's
`SETUP.md` rules for movable tags and same-version rebuilds.

Rerun the reports. Account for every retained direct version, including cooling releases, missing dates, compatibility holds and grouped updates.

## 5. Compatibility And Verification

Fix compile, lint, type, build, and test failures caused by upgrades. Search release notes before changing application code, and use the smallest behavior-preserving migration.

After UI source changes, run `bun run format` from `ui/`. Then run the broad verification justified by this cross-cutting task:

```bash
(cd ui && bun run check && bun run test && bun run build)
(cd docs/user && bun install --frozen-lockfile && bun run check && bun run build)
./gradlew build
./gradlew --no-configuration-cache jibBuildTar
docker build --build-arg RENALO_DOCS_SITE_URL=http://localhost --tag renalo-docs:dependency-update docs/user
```

When frontend behavior or rendering code changes, inspect relevant Playwright trace screenshots as required by `AGENTS.md`. Dependency-only lockfile or manifest changes do not require new product documentation.

## 6. Review Merge Readiness

Review the final diff before publishing the pull request. Confirm that every change belongs to the dependency update, required compatibility work, generated dependency files, or dependency-tooling documentation.

Do not publish while there is known unresolved runtime or migration risk. Resolve it first or ask the user for guidance. This pre-publication review is not a reason to leave a green pull request open: once the PR is published and every required CI check passes, squash-merge it as described below.

## 7. Commit And Publish Pull Request

Inspect the complete diff and recent history before committing:

```bash
git status --short
git diff --stat
git diff
git log --oneline --decorate -n 10
```

Stage only intended files and commit with a Conventional Commit message, normally:

```bash
git add <intended-files>
git commit -m "chore(deps): update dependencies"
```

Rebase and push safely:

```bash
python3 -B -c 'import sys; sys.path.insert(0, ".opencode/skills/dependency-update"); import gh_client; gh_client.transport("orange-buffalo/renalo", "fetch", "--no-tags", "refs/heads/main:refs/remotes/origin/main")'
git rebase origin/main
python3 -B -c 'import sys; sys.path.insert(0, ".opencode/skills/dependency-update"); import gh_client; gh_client.transport("orange-buffalo/renalo", "push", "HEAD:refs/heads/" + sys.argv[1])' "$(git branch --show-current)"
```

Create a PR against `main` with a Conventional Commit title. Use a temporary Markdown file for the body. Summarize dependency groups, compatibility changes, and intentionally retained versions. Do not invent validation claims or issue links.

```bash
gh pr create --base main --head "$(git branch --show-current)" --title "chore(deps): update dependencies" --body-file <body-file>
```

If a PR already exists for the branch, update it instead of creating a duplicate.

## 8. Wait For CI And Remediate Failures

Always wait for all PR checks:

```bash
gh pr checks <pr-number> --watch
```

If every required check passes, proceed immediately to step 9.

For each failure:

1. Inspect `gh pr checks`, `gh run view <run-id>`, and `gh run view <run-id> --log-failed`.
2. Reproduce the smallest relevant failure locally.
3. Fix only the root cause related to the dependency update.
4. Run the relevant local verification.
5. Inspect the remediation diff and report the CI root cause, fix, and local verification to the user.
6. Stop and wait for explicit user approval. Do not commit or push the remediation while waiting.
7. After approval, commit the fix as a new commit; do not amend.
8. Use the authenticated push above. If a rebase requires `--force-with-lease`, verify the exact previous branch SHA with `gh api` and supply the explicit lease to `gh_client.transport`.
9. Wait for all new checks with `gh pr checks <pr-number> --watch`.
10. If any new check fails, repeat this investigation, fix, and user-review gate before the next push.

Never hide a failure by disabling a check, weakening a test, or excluding an affected dependency. If a failure is unrelated, flaky after a confirmed passing retry, or cannot be safely resolved, leave the PR open and report it to the user. Retrying a failed check is also a new CI attempt; explain why a retry is appropriate and wait for user approval before triggering it.

## 9. Squash-Merge Green Pull Request

Only after `gh pr checks` reports that every required check has completed successfully, squash-merge the pull request. In OpenCode, add `--repo orange-buffalo/renalo` to both merge commands below so branch deletion is remote-only. Never check out `main` or remove the session's worktree during cleanup.

```bash
gh pr merge <pr-number> --squash --delete-branch
```

If branch protection requires queued or delayed merging, use squash auto-merge and wait for the final state:

```bash
gh pr merge <pr-number> --auto --squash --delete-branch
gh pr view <pr-number> --json state,mergeStateStatus,url
```

Wait until GitHub reports the pull request state as `MERGED`. If GitHub refuses the merge for any reason, inspect the merge state and required checks; do not bypass branch protection or merge requirements.

## 10. Final Report

Report:

- The PR URL and final state.
- Major dependency groups and notable version changes.
- The fixed UTC release cutoff, selected releases' age evidence, and newer versions deferred by the cooling-off period.
- Compatibility changes made.
- CI outcome and any unresolved failures.
- Whether the PR was squash-merged or remains open awaiting CI remediation approval.

Do not claim the update is complete until the PR checks have finished. Do not claim it was merged until GitHub reports the PR state as `MERGED`.
