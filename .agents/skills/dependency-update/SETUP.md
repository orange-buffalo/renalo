# Dependency runner

This runner is optional. Repository instructions and configuration describe
inputs and constraints; they do not authorize execution, changes or publication.
Review the code and configured commands before use. `run` and `resume` require
explicit authorization for automation and its effects, even when scheduled.
See `SKILL.md` for manual review and the decision protocol.

## Onboard once

Use Linux, Python 3.11+, Git with a commit identity, the project's pinned
tools and a trusted checkout. Check `status` and preserve pending work.
Run `inventory` from the root even before the policy exists. It identifies
missing configuration and potential sources without contacting registries.
Compare it with the real build, test and delivery files. Follow the coverage
and runner follow-up procedure in `SKILL.md` for gaps or failures.
For live eligibility without a build gate, set `"gate":{"type":"inventory-only"}`
with the real `base` and reviewed inputs. This allows `scan`, never
`verify`, `run` or `resume`. Scanning contacts registries and writes reports.
These adapters query public npm, PyPI, Maven Central, optionally Google Maven and the Android SDK, the Gradle Plugin Portal,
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
- Check the Playwright dependency in every project. Its browser downloads
  and OS packages inherit its cooldown, including implicit downloads and
  `install --with-deps`. Skip separate verification, age checks and audits
  for those downloads. Accept OS packages installed from the distribution's
  own repositories without separate checks or audits. Third-party package
  sources, direct downloads and base image pins still require review.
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

## Indirect sources and review decisions

`checkedSources` describes the checks actually performed:

- For a `.user.js` metadata `@require` pointing to `raw.githubusercontent.com`
  in `gate.repo`, use a full ancestor commit and a regular script whose
  contents match both the index and checkout. This compares local Git
  objects, not network availability. Fetch missing history before reviewing
  gaps. Other URLs require integration.
- For a Testcontainers PostgreSQL JDBC URL, list the YAML files under
  `delivery.postgresJdbc`. Each needs one literal `url: jdbc:tc:postgresql:17.2:///db`
  matching the configured `image:postgres` version. Inventory compares tags;
  live planning also checks the installed tag's digest and publication
  time against the image pin and cutoff. Inspect `jdbcTag` in `plan.json`.
  Review image changes together; the runner won't update only one selector.

### Testcontainers and native images

Extract the actual helper tags from the selected Testcontainers version and
project overrides once, including conditional helpers. Check which helpers
the code uses. Record their exact Docker Hub manifest digests, for example:

```json
{
  "delivery": {
    "testcontainers": {
      "version": "2.0.5",
      "selectors": "<fingerprint from inventory after checking the list>",
      "images": [
        "testcontainers/ryuk:0.14.0@sha256:<64 hex digits>",
        "alpine:3.17@sha256:<64 hex digits>",
        "alpine/socat:1.7.4.3-r0@sha256:<64 hex digits>"
      ]
    },
    "images": [
      {"path": "build.gradle.kts", "name": "ghcr.io/graalvm/native-image-community", "tag": "25i6-25.0.5.1-ol9"}
    ]
  }
}
```

Omit unused entries. Include Socat for exposed Compose services. Add other
reviewed public Docker Hub helpers with numeric `x.y.z` tags and exact
digests to the same list (for example `testcontainers/sshd` for host port
exposure). Keep private names out of this public registry lookup. Refresh
the list when changing the library, configuration or code that selects
helpers. The list records what runs; it doesn't override the library.
Inventory checks literal Gradle pins for the core library and `2.x.y`
`testcontainers-*` modules, even when the modules bring in core transitively.
BOMs and platforms alone don't establish helper use. Check the resolved
core version before recording the list. Inventory checks exposed Compose
services for Socat in files using explicit, aliased, wildcard or fully
qualified Testcontainers `ComposeContainer` references. It also recognizes
simple `testcontainers.properties` overrides.
Changes to recognized selection sites, classpath properties or CI overrides
require a `selectorReview`. Inspect the changed inputs, including removed
helpers. Review dynamic selectors and environment overrides outside the
repo separately. Unknown substitutions or untracked images still require
coverage review. Don't approve a fingerprint just to clear a report.
`scan` compares installed tags and the highest stable tags, including
four-part Socat releases with numeric `-r` revisions, by digest and age.

Micronaut-selected native defaults inherit the plugin's cooldown. Check
explicit overrides separately. For a literal `graalImage.set` digest use
the corresponding release tag above, matching the Java and Oracle Linux
lines. The scanner compares the public OCI manifest with the pin. A new
digest requires an exact GitHub Packages timestamp via authenticated `gh`
with `read:packages`. Missing evidence defers it; build time doesn't qualify.

### Applying a helper update

1. Check the eligible tag and manifest digest in `plan.json`. For a known
   Testcontainers property, `helperOverrides` gives the key and **tag-only**
   value. For example, use `tinyimage.container.image=alpine:3.25.1` or
   `socat.container.image=alpine/socat:1.8.1.3` in `testcontainers.properties`.
   Testcontainers can reject a combined tag and digest. Keep the full
   `name:tag@sha256:…` in `delivery.testcontainers.images`. Investigate
   conflicting digests before editing. Preserve stronger existing pins;
   check other selector formats against the library before changing them.
2. Locate each consuming test runtime. A separate Gradle source set can
   inherit test dependencies without inheriting test resources. Put the
   override on the consuming classpath and verify the resolved image with
   the installed library's image substitution or the running container.
   Check the property file actually loaded and run the affected tests.
3. Run `inventory`. Correct any line-specific `selectorReview` findings
   and verify the helper list against all selection sites. Only then copy
   the `Refresh Testcontainers helper list` fingerprint to
   `delivery.testcontainers.selectors`. Run `inventory` and `scan` again.
   Confirm the review cleared and the intended tags and digests match.
   During an authorized update do this in the same session. Only escalate
   actual unsupported sources, not an expected fingerprint change.

Eligible helper, builder, Python and Android SDK changes appear in `agentUpdates`. They aren't
auto-applied or eligible for alignment groups. `verify` covers only the
automatic subset. If there is none, or if `run` finds any eligible pin
requiring edits, the runner returns `agent-updates-required` before writing
any candidate. On an authorized `run`, continue manually with all eligible
items in this report's `plan.json`, using the same base and cutoff. If the
base changed or manual edits are out of scope, report the pending work.
An outstanding `selectorReview` also stops `verify` and `run` before
resolution, even if there are no eligible upgrades. A preview stays read-only.
For each eligible image, investigate any change of digest at the same tag,
confirm the publisher and verify the new identity. For a new tag or pin,
change the actual selector (for example a classpath `testcontainers.properties`
override or the builder digest) and tracking entry together. Verify the
resolved image, run affected tests and rescan. Remove obsolete records.
Complete the configured gate and authorized delivery for the whole batch.
For unsupported selectors, `reviewedSources` can still map a path and
source kind to a reviewed `fingerprint` and nonempty `check`. Matching
entries appear in `manualSources`; changed declarations require review.

## Baselines and coverage

- Bun: use a tracked `bun.lock` v1 or v2 with SHA-512 public registry rows per independent
  package. Numeric exact, caret and tilde direct specs in dependencies,
  devDependencies and optionalDependencies are supported. Use
  `minimumReleaseAge = 259200` under `[install]` after bootstrap. The runner
  also sets the age on lock-only resolution, disables scripts and validates
  actual new versions and integrity against npm, including transitive rows.
  Use frozen installs in CI.
- In a configured Bun root, `packageManager: "bun@1.4.4"` is an exact
  `tool:bun` pin. Keep all such pins and any configured Bun workflow
  version aligned. The same npm, GitHub release, archive and age checks
  apply. A single `engines` minimum such as `{"node": ">=22.12.0"}` or
  `{"bun": ">=1.3.0"}` is a compatibility constraint. Check the installed
  runtime against it when testing. Exact pins, other ranges and mixed
  declarations need separate review.
- For a direct `electron` dependency, map each Bun root to the targets
  you actually package, for example `"electron": {".": ["linux-x64",
  "linux-arm64"]}`. Compare this list with the packaging scripts. Review
  other platforms, mirrors, custom downloads and overrides separately.
  Inventory reports `electronTargets` without contacting GitHub. With
  authenticated `gh`, a live scan verifies both the locked and highest
  stable versions. Check `electronArchives` on the Bun item in `plan.json`.
  The archive bytes must match the official GitHub asset SHA-256,
  `SHASUMS256.txt` and the checksums in the integrity-verified npm package.
  The runner caches ZIPs by digest in the private `electron-archives`
  directory beside the reports and rehashes them on reuse. Remove unused
  ZIPs between runs. Electron's npm release sets the cooldown. Missing
  evidence defers the pin. Smoke-test the actual packaged application:
  another installer can use a different cache or distribution.
- Gradle: pin the official `-bin.zip` distribution with `distributionSha256Sum`.
  For the initial **reviewed** graph only, run
  `./gradlew --no-configuration-cache --refresh-dependencies --write-verification-metadata sha256 help`
  and inspect `gradle/verification-metadata.xml` against trusted versions and
  hashes. This command records received bytes; it does not establish trust
  or retroactively verify release dates. Validate the reviewed baseline with
  a strict build, including native packaging. `help` can miss detached
  configurations. Verify any task-only artifacts against the publisher and
  add only their exact hashes. Never regenerate the baseline to dismiss
  a verification failure.
  Keep Gradle's default strict verification enabled on every build.
- The Gradle adapter recognizes literal Kotlin DSL `id("…")` and `kotlin("…")`
  plugins with `version "…"` or `version ("…")`, `implementation("g:a:v")`-style
  pins, `platform`, ktlint `version.set("…")`, Micronaut `version("…")` and
  wrapper updates. A root Micronaut `version.set(micronautVersion)` reads
  `val micronautVersion: String by project` from a literal `micronautVersion=…`
  in `gradle.properties`. Repeated Maven coordinates in one file must agree
  and update together. It compares the native verification inventory across
  resolvable configurations, including settings/build plugins, BOM-managed
  modules, test/runtime and compiler dependencies. A resolution listener
  checks new component POMs and plugin classpath JARs before use. Each new
  artifact (including metadata) needs an HTTPS repository `Last-Modified`
  date at or before the fixed cutoff. This is repository evidence, not a
  signed publication date. Wrapper checks use the official release and
  distribution/JAR checksums. The strict task dry run checks configuration;
  actual task execution is the build gate. Task-only resolutions missing
  from the inventory must fail strict verification.
- For Android builds, include `settings.gradle.kts`, the root build and
  each module build in `gradle.files`. Set `gradle.googleMaven` to `true`
  only for public coordinates. This sends lookups to Google Maven first,
  then Maven Central, then the Gradle Plugin Portal for plugin markers
  and plugin classpath components. For manual `gradle.delta` checks pass
  `google=True` and `plugins` with the resolved plugin classpath coordinates
  (`group:name:version`). For each added file the runner verifies the
  SHA-256 and date together at the repository supplying the component POM.
  For components with `.module` metadata in the verification inventory,
  the runner checks its SHA-256 before resolving logical artifact names.
  It accepts a unique mapping within that directory or the matching
  Guava JRE-to-Android sibling JAR. The actual artifact must still pass
  the same hash and age checks.
  Use matching `repositories` blocks in `pluginManagement` and
  `dependencyResolutionManagement`: put `google()` and `mavenCentral()`
  on separate lines in that order. End only the plugin list with
  `gradlePluginPortal()`. Require `repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)`
  before the dependency repositories. Other repository blocks, block
  comments and multiline strings in settings need review. Single-line
  non-interpolated `Regex` literals are supported. Only a 404 permits
  trying the next repository for a component.
  Set `ANDROID_HOME` to the installed SDK for isolated Gradle builds.
- Put `buildToolsVersion = "X.Y.Z"` on its own line. With `googleMaven`
  enabled, the scanner selects the highest stable Android Build Tools
  release in Google's SDK catalog. It verifies the Linux archive size
  and catalog checksum, records SHA-256 and checks its `Last-Modified`
  date. For an authorized update, confirm plugin compatibility, install
  the verified SDK package, edit the literal pin and run the Android gate.
  This is an agent edit, not an automatic SDK installation.
- The scanner tracks `jacoco { toolVersion = "…" }` or `jacoco.toolVersion = "…"` via
  `org.jacoco:org.jacoco.agent`. Verify the matching report libraries in
  the resolved graph. It keeps Guava's `-android` track, recognizes
  `org.json:json` dates (`YYYYMMDD`) and audits existing AndroidX
  `-alphaNN`, `-betaNN` and `-rcNN` pins until a stable successor exists.
  A stable release with the same numeric version qualifies. Never update
  to a newer preview or roll back to an older stable version.
- Compare `plan.json` with the real inventory at onboarding and after build
  changes. Recognizers are intentionally narrow. Version catalogs, computed
  pins, nonnumeric stable schemes, private registries and workspaces need
  separate coverage. External downloads
  outside Gradle/Bun resolution aren't in these graphs. Track them manually
  until supported. No independent churn of transitive versions.

## Python wheel locks and standalone Android SDKs

Configure Python locks, Android installers or both for reviewed public inputs:

```json
{
  "python": {
    "version": "3.12",
    "glibc": "2.36",
    "platforms": ["linux/amd64", "linux/arm64"],
    "inputs": ["requirements.in", "test-requirements.in"]
  },
  "androidArchives": ["scripts/sdk.sh", "scripts/tools.py"],
  "androidInstallerReviews": {"scripts/tools.py": "<reviewed file SHA-256>"}
}
```

- Pin public PyPI distributions as `name[extra]==X.Y.Z` or `name==X.Y`
  with numeric versions. List included files first. A relative
  `-r requirements.in` includes an earlier input in the same directory.
  Each adjacent `.lock` lists the resolved distributions without extras,
  exact versions and `--hash=sha256:…` wheel hashes. Included rows and
  shared pins must agree. Do not use alternate indexes or direct URLs.
- Live scans compare every locked hash with non-yanked PyPI wheel metadata.
  Lock-only rows check the installed release; only direct inputs get upgrade
  candidates. For the newest stable release the cutoff covers all non-yanked
  wheels. Require compatible wheels for each target (CPython, pure Python
  or supported manylinux tags) and review any unknown metadata. This does
  not resolve extras or prove that the transitive graph is complete.
  When authorized, resolve from the changed inputs with binary-only pip on
  each target, constrain the test graph to production, regenerate both locks
  and verify the graph, hashes and all new upload dates at the original cutoff.
  Install with `--require-hashes --only-binary=:all:` and run affected tests.
  Docker detection expects `COPY path/requirements.lock ./` immediately
  followed by `RUN pip install` with both flags and `-r requirements.lock`.
- For Google SDK archives list shell installers using `set -euo pipefail`,
  a simple setup, consecutive literal HTTPS `curl` downloads and an immediate
  `sha256sum -c` here-document before unpacking, or Python scripts
  with literal `REPO` and `PACKAGES` tuples of (filename, SHA-256, destination).
  The live scan reads Google's stable catalogs and streams archive bytes,
  potentially several GB, without extraction or execution. Check the catalog
  checksum and size, installed SHA-256, and candidate `Last-Modified` date.
  For every Python installer review the entire script, including dynamic
  sources and subprocesses. Verify each download comes from the declared
  source and any checksum mismatch stops execution before extraction or use.
  Only then record the file's `sha256sum` in `androidInstallerReviews`.
  A missing or changed fingerprint reopens coverage and stops automatic
  updates. Review changes before replacing it, including after pin edits.
  Static hints cannot establish runtime behavior.
  Keep the pinned Android API and Build Tools major. Review Linux x64
  emulator builds, platform tools and default x86_64 system images separately.
  Align any Gradle Build Tools pin. Change URLs, hashes and selectors together
  on an authorized update and follow the project's device and test restrictions.

## SDKMAN

For Java and JVM builds using SDKMAN, use one `java=<exact-candidate>-tem` line in
the root `.sdkmanrc`. Use the approved Java major, not a floating alias.
In each build shell and after changing the pin, run from the repository root:

```sh
JAVA_HOME="$(python3 -B .agents/skills/dependency-update/jdk.py)" || exit 1
export JAVA_HOME PATH="$JAVA_HOME/bin:$PATH"
java -version
./gradlew --version  # Gradle projects: check launcher and daemon JVMs
```

The helper and local runner automatically use `sdk install java` for the
exact missing candidate. They require SDKMAN at `$SDKMAN_DIR` or
`$HOME/.sdkman`. Set `SDKMAN_DIR` before isolating HOME. For projects
without the helper, initialize SDKMAN, run `sdk env install` and `sdk env`
after reviewing the file. Resolve installation errors before building;
never substitute another JDK or relax the project's version check. Configure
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
On GitHub-hosted Ubuntu x64, use the shared actions after checkout and
before the build. Replace `COMMIT` and `vX.Y.Z` with the full SHA and tag
of one verified stable release, and supply the exact Bun release and
`bun-linux-x64.zip` SHA-256. Omit either step when unused.

```yaml
      - uses: orange-buffalo/ci-actions/setup-java@COMMIT # vX.Y.Z
      - uses: orange-buffalo/ci-actions/setup-bun@COMMIT # vX.Y.Z
        with:
          bun-version: "VERSION"
          bun-sha256: "DIGEST"
```

Set `delivery.sdkman` to `true` and remove `delivery.java` and the
`actions/setup-java` allowlist entry. `tool:java` follows the major in
`.sdkmanrc`. Only exact Temurin candidates on Linux x64 are supported.
Compare the highest stable candidate with the highest stable Adoptium
release using the SDKMAN broker redirect, without following it. Cool the
later of release publication and exact JDK asset update. Defer mismatches.
Group the normalized upstream version with any corresponding JRE image.
Only `.sdkmanrc` changes for the JDK. The SDKMAN installer itself is a
separate unpinned download. Inventory and scan do not install a JDK.

For legacy inline SDKMAN setup, inventory records the standard installer
in `acceptedSources`. With the shared action, review the installer inside
the pinned action. Keep one literal Bun input pair per workflow in the
order shown. Both inputs update together without an extra download step.

## Major updates and focused local checks

For every major change, read the publisher's release and migration notes
across skipped majors. Follow each selector into its consumers. Search
deployment instructions, templates and commented production examples for
the old version, paths, defaults and the names of copied files. Record
whether users keep data across restarts, how they back up and migrate it,
and what a rollback requires. Fix affected examples together or defer the
upgrade. A dependency update never authorizes changing live data.

The live scan lists `majorReviews` for images with `reviewMajor` and for
PostgreSQL automatically. `references` are documentation leads, not a complete
consumer list. PostgreSQL 18+ images use versioned `PGDATA` by default.
Check `/var/lib/postgresql` mounts, explicit overrides and old data volumes.
An image change alone cannot upgrade a database.

Choose checks for the affected paths. Preserve mandatory project gates.

| Change | Local evidence before CI |
| --- | --- |
| Package or lock | Frozen install, graph diff and focused tests of affected imports |
| JVM plugin, library or JDK | Strict artifact verification and compile the consuming source set; test changed APIs |
| CI action or build tool | Validate workflow syntax and affected setup or build command |
| Database or service image | Validate Compose and run a database-backed test using the local selector, without CI overrides |
| Container helper or native builder | Verify each runtime selector and exercise the affected proxy, container or build |
| Browser driver | Run a representative browser test against the selected driver |

Use CI for full suites it covers. Expand local testing for missing CI
coverage, a concrete failure or a required project check.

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
line. Live scans report `runnerLifecycle` for each distinct label. `listed`
means the label appears in the available images table with no detected
warning. This is a title-based screen, not a guarantee of future support.
For `review`, inspect the listed announcement numbers in `actions/runner-images`.
Check `unlisted` and `unknown` manually using the commands above; missing
evidence does not authorize a label change. Inventory flags
floating and unrecognized selectors for inspection. Review matrix values
and reusable workflows directly; the scanner does not evaluate workflow YAML.

## Actions, Linux x64 tools and Docker Hub

### Adopt existing sources

1. Match inventory locations to workflow and composite `uses:` lines, job
   containers and services, Dockerfile stages, Compose, Jib and test fixtures.
   Merge the keys below into `delivery`, preserving existing adapters and
   groups. Include every workflow path and public action repository, even
   when several steps use the same action. For `owner/repo/subpath`, list
   `owner/repo`. Review setup actions against the supported tool syntax below.
2. For a moving ref like `actions/checkout@v7`, use authenticated `gh api
   repos/actions/checkout/git/ref/tags/v7` and the exact release tag to
   establish the same commit, following annotated tags. Check release dates
   and mutable tag observations below. Once verified, replace the alias with
   `actions/checkout@<full commit> # vX.Y.Z`. Never guess a patch version.
3. For `postgres:17`, inspect the Docker Hub `library/postgres` tag metadata
   to match the manifest digest, variant and exact numeric tag. Check the
   exact tag's push time. Once verified, use `postgres:17.X@sha256:<digest>`.
   List each file containing that selector in `images` (including workflow
   YAML). Identical pins and options across files update together. Keep
   `reviewMajor:true` for data migrations.
4. If identity, age or compatibility is unclear, leave that source for manual
   review. Keep unsupported files out of the adapter until migrated. Track
   dynamic references, private registries and computed downloads explicitly.
   Run `inventory` again and compare `inventory.json` IDs **and paths** with
   the real inputs. Run `scan` for approved public sources and inspect
   `plan.json` for `action:` and `image:` IDs. Verify the candidate and
   relevant CI jobs before claiming full integration.

Example policy fragment:

```json
{
  "delivery": {
    "workflows": [".github/workflows/build.yml"],
    "actions": ["actions/checkout", "orange-buffalo/ci-actions"],
    "firstPartyActions": {"orange-buffalo/ci-actions": 4532247},
    "sdkman": true,
    "images": [
      {"path":"Dockerfile", "name":"oven/bun"},
      {"path":"build.gradle.kts", "name":"eclipse-temurin", "suffix":"-jre"},
      {"path":"compose.yml", "name":"postgres", "suffix":"-alpine", "reviewMajor":true}
    ]
  },
  "groups": [
    ["action:orange-buffalo/ci-actions/setup-java", "action:orange-buffalo/ci-actions/setup-bun"],
    ["tool:bun", "image:oven/bun"], ["tool:java", "image:eclipse-temurin-jre"]
  ]
}
```

- List every workflow and allowlist the public `owner/repo` of every `uses:`
  (subpaths supported). Exact `@vX.Y.Z` or `@<40 hex> # vX.Y.Z` only. The
  highest stable numeric third-party GitHub release must cool. Resolve annotated tags
  to commits. For mutable third-party releases, **also** require the same tag/SHA
  observed across a full cooldown. Keep `action-refs.json` between runs.
  This catches observed moves, not moves between scans. A pinned SHA that
  changes at the same version requires investigation. Eligible updates and
  tag conversions always write the full SHA. GitHub API quota failures block.
- Use `firstPartyActions` only for repositories the project publisher owns.
  Map the exact repository to its numeric GitHub owner ID. Confirm ownership
  with authenticated `gh api repos/OWNER/REPO` before adding an entry. Omit
  this setting for third-party repositories. The runner verifies the canonical
  name, owner and non-fork status before skipping both age checks. Keep the
  two action IDs grouped when using both. Bun and Temurin still have their
  own release, checksum or broker, and age checks.
- Legacy Bun and non-SDKMAN Java archive steps assume hosted x64 Ubuntu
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
  PostgreSQL and Ubuntu), or Temurin's `_build` format. For Testcontainers PostgreSQL
  set `digestOnly:true` and keep a `// PostgreSQL 18.7-bookworm;` marker.
  For Ubuntu, check Canonical's supported releases (`changelogs.ubuntu.com/meta-release`),
  keep LTS images on LTS and review release migrations. Docker Hub can
  list development tags ahead of release. For Bun and Temurin require the
  matching tool release tag. For other numeric Docker Hub images
  query the public Docker Registry v2 tag list with an anonymous pull token.
  An incomplete list blocks selection. Check Docker Hub's exact manifest digest and
  `tag_last_pushed`, including same-tag rebuilds. `reviewMajor:true` flags
  untested migrations without falling back. Group related runtime/tool pins.
- For Debian Bookworm slim use `{"path":"Dockerfile","name":"debian",
  "fixedTag":"bookworm-slim","platforms":["linux/amd64","linux/arm64"]}`.
  Pin `debian:bookworm-slim@sha256:…` in the Dockerfile. Only digest
  refreshes of that tag are eligible. Review distribution changes separately.
  Declare at least one required platform. The scanner checks that exact
  tag directly. The index and each required platform must pass the cooldown.
  Other named channels are unsupported.
- For numeric Docker Hub tags, `versionLine` such as `"3.12"` keeps a
  three-part pin on its required major and minor. Set `platforms` on each
  image to the required subset of `["linux/amd64","linux/arm64"]`.
  Check the index and each platform digest and push time. The latest push
  controls eligibility. An installed index still cooling requires review.
  Missing or ambiguous platform data defers the pin.
  Keep a script's image in a single literal assignment and quote its use.
  For a local test stage, build the exact tag first and pass `--pull=never`
  to `docker run` so a missing build cannot fall back to a registry.
- When tests inject a locally built image into Compose, trace its producer
  first. For a literal `image: ${APP_IMAGE}`, set `delivery.composeBuildOutputs`
  to `{"test/compose.yml":"APP_IMAGE"}` with the exact path and variable.
  This records a local output under `acceptedSources`. Other variables,
  defaults and external images still need review.
- Review new workflows, nested actions, Dockerfile stages, image platforms,
  installer behavior, runner OS and build-time downloads separately. These
  checks cover configured direct pins, not the internals of actions or images.

## Operation

Before a GitHub `run` or `resume`, verify the sibling `privacy-review/scan.py`
or set `DEPENDENCY_PRIVACY_SCANNER` to an absolute path to a trusted compatible
Python scanner. Before each push the runner checks the branch, exact PR title
and body, and outgoing commits. A missing scanner, finding or incomplete
check stops publication. Review the candidate locally before continuing.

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
- `unknownSources` lists deferred pins with missing or ambiguous evidence.
  Check `plan.json` for transient lookup failures. These alone don't trigger
  `complete-coverage`. Report them even if no follow-up is requested.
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
