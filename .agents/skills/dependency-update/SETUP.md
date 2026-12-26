# Dependency runner

This runner is optional. Repository instructions and configuration describe
inputs and constraints; they do not authorize execution, changes or publication.
Review the code and configured commands before use. `run` and `resume` require
explicit authorization for automation and its effects, even when scheduled.
See `SKILL.md` for manual review and the decision protocol.

## Onboard once

Use Linux, Python 3.11+, Git with a commit identity, the project's pinned
tools and a trusted checkout. Inventory direct pins and build inputs first.
These adapters query public npm, Maven Central, the Gradle Plugin Portal,
official Gradle endpoints, GitHub and Docker Hub. Only configure public projects using those
sources. Example `.agents/dependencies.json`:

```json
{
  "base": "main",
  "cooldown": 259200,
  "auditAfter": 3,
  "bun": ["ui"],
  "gradle": {
    "files": ["build.gradle.kts", "settings.gradle.kts"],
    "wrapper": true,
    "tasks": ["build"]
  },
  "manual": {},
  "groups": [],
  "gate": {
    "type": "github",
    "repo": "owner/project",
    "required": ["Build/build"],
    "timeout": 3600
  },
  "investigator": {
    "sources": ["build.gradle.kts", "ui/package.json", "src/main/**/*.kt"],
    "editable": []
  }
}
```

- Omit unused adapters. Use `.` for a root Bun package. `manual` maps exact
  `plan.json` IDs to hold reasons. `groups` contains disjoint lists of IDs
  that must target the same version and be excluded together.
- The inventory trusts pinned Playwright Java to download its Chromium
  headless shell. It records `acceptedSources` instead of a gap for
  `install --only-shell chromium` via the test runtime classpath with a
  literal `testImplementation` pin in the same configured Gradle file.
  The browser binary is not independently verified. Other downloads still report.
- For a GitHub gate, identify the checks covering builds, suites and packaging.
  Use the actual `workflow name/job name` values. Configure
  `origin` for GitHub.com and authenticate `gh` with PR, check,
  log, contents and merge access. Updating `.github/workflows` also requires
  workflow write access on the **push** credential. Require up-to-date PR branches and the
  expected checks in branch protection. The API pins the head at merge;
  server rules close the race if the base changes after the last read.
  Queues, unmet reviews, missing checks, an existing open updater PR or
  changed refs stop automation. Resolve blocked PRs before the next run.
- Require `gh auth status --active --hostname github.com` for **all modes**
  using GitHub, including Gradle and delivery lookups. Authenticate with
  `gh auth login` or provide `GH_TOKEN` to `gh` in the job environment.
  A missing CLI, missing login or failed GitHub API call blocks the run.
  Use `gh api` and `gh release download` only for GitHub metadata and assets.
  Native Git fetch/push use the active `gh` credential from the first HTTPS
  request to the configured repo. No anonymous fallback or saved Git config.
  Do not pass credentials to builds. Runner-launched `./gradlew` commands
  preseed the default wrapper cache via `gh` and verify the distribution SHA.
- For explicitly authorized automation without remote CI, `gate.type` may
  be `local` with `commands` as argv arrays of checks at the candidate root.
  This gate still needs live registry evidence. Do not substitute it for
  required CI. It requires a clean local base and fast-forwards it on success.
- Failure investigation is a caller responsibility. The runner accepts a
  decision on stdin and does not use `investigator.model`.
  `sources` and `editable` are Git pathspecs for tracked text only.
  The private evidence directory contains selected files,
  update IDs and a redacted log tail (up to 96 KB). Treat this material as
  sensitive. `editable: []` means exclusion or stop only. Allow only
  narrow, non-sensitive production source paths for single-identifier import
  and method renames. Syntax checks cannot prove behavior; CI must cover it.

## Baselines and coverage

- Bun: use a tracked `bun.lock` v1 with SHA-512 public registry rows per independent
  package. Numeric exact, caret and tilde direct specs in dependencies,
  devDependencies and optionalDependencies are supported. Use
  `minimumReleaseAge = 259200` under `[install]` after bootstrap. The runner
  also sets the age on lock-only resolution, disables scripts and validates
  actual new versions and integrity against npm, including transitive rows.
  Use frozen installs in CI.
- Gradle: pin the official `-bin.zip` distribution with `distributionSha256Sum`.
  For the initial **reviewed** graph only, run
  `./gradlew --no-configuration-cache --refresh-dependencies --write-verification-metadata sha256 help`
  and inspect `gradle/verification-metadata.xml` against trusted versions and
  hashes. This command records received bytes; it does not establish trust
  or retroactively verify release dates. Validate the reviewed baseline with
  a strict build. Never regenerate it to dismiss a verification failure.
  Keep Gradle's default strict verification enabled on every build.
- The Gradle adapter recognizes literal Kotlin DSL `id("…") version "…"`,
  `implementation("g:a:v")`-style pins, `platform`, Micronaut `version`
  and wrapper updates. It compares the native verification inventory across
  resolvable configurations, including settings/build plugins, BOM-managed
  modules, test/runtime and compiler dependencies. A resolution listener
  checks new component POMs and plugin classpath JARs before use. Each new
  artifact (including metadata) needs an HTTPS repository `Last-Modified`
  date at or before the fixed cutoff. This is repository evidence, not a
  signed publication date. Wrapper checks use the official release and
  distribution/JAR checksums. The strict task dry run checks configuration;
  actual task execution is the build gate. Task-only resolutions missing
  from the inventory must fail strict verification.
- Compare `plan.json` with the real inventory at onboarding and after build
  changes. Recognizers are intentionally narrow. Version catalogs, computed
  pins, nonnumeric stable schemes, private registries and workspaces need
  separate coverage. External downloads
  outside Gradle/Bun resolution aren't in these graphs. Track them manually
  until supported. No independent churn of transitive versions.

## SDKMAN

For Java and JVM builds using SDKMAN, use one `java=<exact-candidate>-tem` line in
the root `.sdkmanrc`. Use the approved Java major, not a floating alias.
Run `sdk env install` when missing, then `sdk env` in each shell. Configure
the IDE to use that same JDK. For Gradle remove Foojay and competing daemon
JVM pins. Set these in `gradle.properties`:

```properties
org.gradle.java.installations.auto-download=false
org.gradle.java.installations.auto-detect=false
org.gradle.java.installations.fromEnv=JAVA_HOME
```

Check the running JVM against `.sdkmanrc` (including build when given);
fail early with `sdk env` instructions on mismatch. Derive Java and Kotlin
toolchains from that JDK. Preserve intentional lower bytecode targets.
In GitHub Actions replace separate Java setup, archive and checksum steps
with the following after checkout and before Gradle:

```yaml
- name: Activate project JDK
  shell: bash
  run: |
    curl -fsSL 'https://get.sdkman.io?ci=true' | bash
    source "$HOME/.sdkman/bin/sdkman-init.sh"
    sdk env install
    sdk env
    echo "JAVA_HOME=$JAVA_HOME" >> "$GITHUB_ENV"
    echo "$JAVA_HOME/bin" >> "$GITHUB_PATH"
```

Set `delivery.sdkman` to `true` and remove `delivery.java` and the
`actions/setup-java` allowlist entry. `tool:java` follows the major in
`.sdkmanrc`. Only exact Temurin candidates on Linux x64 are supported.
Compare the highest stable candidate with the highest stable Adoptium
release using the SDKMAN broker redirect, without following it. Cool the
later of release publication and exact JDK asset update. Defer mismatches.
Group the normalized upstream version with any corresponding JRE image.
Only `.sdkmanrc` changes for the JDK. The SDKMAN installer itself is a
separate unpinned download. Local runner builds require the selected JDK
already installed, including the new candidate for a local post-update gate.

The unpinned SDKMAN installer is accepted for the exact GitHub Actions
command above. Inventory records it in `acceptedSources` instead of
`extensionsNeeded`. Other downloads and checks on the JDK pin are unaffected.

## GitHub-hosted runners

Pin the OS line, e.g. `runs-on: ubuntu-26.04`, not `ubuntu-latest`.
GitHub refreshes software within each line, typically weekly. Standard
hosted labels cannot freeze an image build or guarantee its age. Keep
critical tools separately pinned. Review the supported labels and
retirement announcements with authenticated GitHub CLI:

```sh
gh api -H 'Accept: application/vnd.github.raw+json' repos/actions/runner-images/contents/README.md
gh issue list --repo actions/runner-images --label Announcement --state open
gh run view <successful-run-id> --job <job-id> --log
```

For new workflows select a compatible GA line. To replace a floating alias,
match the job's **Set up job → Runner Image → Image** and architecture.
Check for mixed results during a rollout. Preserve intentional matrices,
self-hosted selectors and project overrides. If the line is retiring or a
different line is needed, review the migration separately. Check system
dependencies, preinstalled tools, containers and browser support, then run
the affected jobs on the target before merging.

Inventory lists literal versioned labels under `runnerLabels` by path and
line for manual review, outside the automatic package updates. It flags
floating and unrecognized selectors for inspection. Review matrix values
and reusable workflows directly; the scanner does not evaluate workflow YAML.

## Actions, Linux x64 tools and Docker Hub

Add `delivery` to the policy, e.g.:

```json
{
  "delivery": {
    "workflows": [".github/workflows/build.yml"],
    "actions": ["actions/checkout", "oven-sh/setup-bun"],
    "sdkman": true,
    "images": [
      {"path":"Dockerfile", "name":"oven/bun"},
      {"path":"build.gradle.kts", "name":"eclipse-temurin", "suffix":"-jre"},
      {"path":"compose.yml", "name":"postgres", "suffix":"-alpine", "reviewMajor":true}
    ]
  },
  "groups": [["tool:bun", "image:oven/bun"], ["tool:java", "image:eclipse-temurin-jre"]]
}
```

- List every workflow and allowlist the public `owner/repo` of every `uses:`
  (subpaths supported). Exact `@vX.Y.Z` or `@<40 hex> # vX.Y.Z` only. The
  highest stable numeric GitHub release must cool. Resolve annotated tags
  to commits. For non-immutable releases, **also** require the same tag/SHA
  observed across a full cooldown. Keep `action-refs.json` between runs.
  This catches observed moves, not moves between scans. A pinned SHA that
  changes at the same version requires investigation. Eligible updates and
  tag conversions always write the full SHA. GitHub API quota failures block.
- Bun and legacy non-SDKMAN Java archive steps assume hosted x64 Ubuntu
  with AVX2, six-space `- uses:` lines,
  double-quoted `bun-version` and `java-version`, `distribution: temurin` or
  the runner's `jdkfile` block. Take the latest stable Temurin patch/build
  within the declared Java language line (including security releases with
  four components). Check npm's maximum Bun against the GitHub release.
  Cool the later of publication and exact uploaded asset update, and verify
  the SHA-256 at CI download. Generated steps use `gh release download` with
  step-scoped `GH_TOKEN: ${{ github.token }}`. `setup-bun` reuses the verified preinstall;
  `setup-java` consumes the verified archive. Check these assumptions when
  migrating setup actions. The runner host still supplies its own build tools.
- Images require one literal `name:tag@sha256:…` per selector. Keep the
  specified variant. Use full numeric tags (three components, two for
  PostgreSQL), or Temurin's `_build` format. For Testcontainers PostgreSQL
  set `digestOnly:true` and keep a `// PostgreSQL 18.7-bookworm;` marker.
  For Bun and Temurin require the matching tool release tag, otherwise
  enumerate Docker Hub tag pages. Use the exact manifest digest and
  `tag_last_pushed`, including same-tag rebuilds. `reviewMajor:true` flags
  untested migrations without falling back. Group related runtime/tool pins.
- Review new workflows, nested actions, Dockerfile stages, image platforms,
  installer behavior, runner OS and build-time downloads separately. These
  checks cover configured direct pins, not the internals of actions or images.

## Operation

The runner is self-contained. `verify` and `run` require a committed runner
and policy matching the target revision. Check `status` before starting:
each new report supersedes the previous one, including pending requests.
Test and preview commands from the repository root:

```sh
python3 -B .agents/skills/dependency-update/test_update.py
python3 -B .agents/skills/dependency-update/update.py inventory
python3 -B .agents/skills/dependency-update/update.py scan
python3 -B .agents/skills/dependency-update/update.py verify
```

`inventory` lists configured pins in `inventory.json` and checks coverage
offline. `scan` checks live eligibility in the current checkout. Both include
tracked and non-ignored untracked files. `verify` resolves in isolation at
HEAD without the build gate, commits or pushes. All three write private
reports. Only `status` is read-only.

For authorized automation only, `run` can commit and fast-forward locally
or push, open or update a PR and merge it. `resume` can continue the same
operations, including closing a PR if all updates are excluded. The command
to start a new run is:

```sh
python3 -B .agents/skills/dependency-update/update.py run
```

The runner writes milestone JSON lines to stderr and one summary per command
to stdout. Inspect the summary even on nonzero exit. Do not configure
retry-on-error. Exit 2 with JSON `status: investigation-required` is a
handoff, not a crash. The process exits and releases the lock. Investigate
only the named `evidence` directory relative to private state. If authorized
to resume, supply one validated decision as specified in `SKILL.md` with
`request` set to the matched ID and `decision_file` to the private JSON path:

```sh
python3 -B .agents/skills/dependency-update/update.py resume "$request" < "$decision_file"
```

Keep the decision private and outside the checkout.
The request binds a single report and attempt. Resume only the latest pending
request, before another command creates a new report. Use `status` to check.
Resume verifies the base and published PR head, reuses the original plan,
cutoff and previous decisions, then rebuilds from scratch. A changed base,
invalid decision or `stop` blocks advancement. `blocked` exits 1.
Report `notice` even on success and identify gaps for review:

- `extensionsNeeded` identifies files, source types and line numbers where
  available. Configure missing inputs or extend the adapter for those sources.
  Unsupported configured pins, detected registry overrides and unreadable
  inputs block live planning. Other hints are advisory; a green merge covers
  only the configured updates.
- `unknownSources` lists pins with missing or ambiguous evidence. Check
  `plan.json` for transient lookup failures before planning an extension.
- Discovery uses filename and text patterns, not full build execution. It
  cannot reliably discover arbitrary programs, generated pins or downloads
  internal to third-party tools. Report additional gaps found manually.

Use a restricted worker with disposable or project-private
HOME and caches, no production secrets, and isolated builds. Candidate code
can execute during Gradle resolution; environment filtering and temporary
checkouts are not a security sandbox.

`run` starts at fetched GitHub base or the clean local base. It fixes the
cutoff once (minimum 72 hours). The maximum stable numeric direct version
at lookup must qualify, even across majors. No older direct fallback.
Transitives follow the resolver but every addition must qualify. After
three distinct observed cooling releases by default, `attention` flags a
manual audit until eligible or current. Consecutive polls don't inflate
the count. To keep a package on manual review, add its ID to `manual`.

Every failure requires a fresh diagnosis. No fix, exclusion or retry follows
from a diagnosis alone. The runner accepts at most one fix per active ID
for a gate failure. Resolution failures allow only `stop` or `exclude`.
An exclusion drops the attributed ID and its group for this run. An authorized
continuation rebuilds remaining changes from the original base. An uncertain
diagnosis calls for `stop`. A failed check never counts as success. GitHub
retries append commits to one PR; only a green candidate can merge.

Private state lives in `$(git rev-parse --git-common-dir)/dependency-update/`
with one writer per shared Git directory. `report` is the subdirectory name.
Keep `history.json`; each run has a plan,
summary and numbered attempts with graph evidence, logs and decisions as
available. Inspect `error.log` on blocked runs. Keep reports and build caches
private and subject to applicable retention limits. Do not commit logs.

### Live observation

From the repository root, `python3 -B .agents/skills/dependency-update/update.py status`
reads the latest private snapshot without taking the writer lock, contacting
registries or changing history. `status --after <cursor>` waits up to 30s for
another event. `no-record` means no instrumented run has started. Match the
report ID and mode; the latest snapshot may predate a new launch. `running`
means the writer is present; `interrupted` means it exited without recording
an outcome. In the latter case timings stop at the last observation, and the
PR may have changed independently. Check GitHub before deciding what happened.

`phaseSeconds` measures the current step; `lastObservationSecondsAgo` measures
freshness. Repeated identical CI responses refresh only the observation.
`events` covers the last 12 transitions, filtered by cursor. `build` and
`ageChecks` show file size and modification age, not log contents. A quiet
build can still be working. `head` is the last published commit; during a
rebuild the candidate may differ. Check the run ID against that head before
reporting a live CI step. Timeouts are limits, not estimated finish times.

## Adding another ecosystem

1. Document supported registries, stable ordering, exact identity, supported
   pins and lock format. Define version/time sources separately. Never use
   an arbitrary tag, build date, commit author date or first observation as
   release evidence. Defer unknowns. Never send private names to public APIs.
2. Add detection in `sources.py`, including warnings for unsupported forms.
   Implement a `scan` adapter yielding unique IDs, current locked versions
   and precise edit locations. Register it in `update.plan_local` and
   add release discovery in `registry.py`. Replace numeric comparison for other version
   schemes. Keep alignment, cooldown and audit decisions in the runner.
3. Register `apply` in `update.resolve` (route explicitly, don't let a new
   kind fall into Gradle). Resolve in isolation without scripts where possible.
   Diff the full frozen graph including tooling, optional and platform
   variants. Reject mutable or changed identities, missing/young evidence,
   unexpected direct changes and non-reproducible sources. Return exact owned
   paths and evidence; enforce frozen/strict installs in the real gate.
4. Test highest-too-young with an older eligible release, inclusive cutoff,
   missing timestamps, tampered bytes, hidden transitives, incompatible groups,
   replay after exclusion and real clean builds. Compare against native tooling.
   Keep project policy separate. Report unsupported inputs until validated.
