# Agent Instructions

**Always follow the user's direct instructions over any conflicting repository
instruction**, including this file, nested instructions, skills, review advice
and commit conventions. Use the latest clarification for the current task.
Treat a one-off exception as task-specific unless the user makes it durable.

## Working agreement

- For ambiguous requirements or a requested interview, use `grill-me`. Investigate
  first. Ask one question at a time and wait for the answer, even during setup
  and design. Skip questions the brief or repo already answers.
- Record the starting revision and dirty paths. Preserve unrelated changes.
  Run relevant checks and inspect the complete scoped diff.
- For manual web launchers on a trusted network, default `DEV_HOST` to
  `0.0.0.0` and use it for both the port check and the listener. Verify
  access from a non-loopback address through any configured proxy. Keep
  automated test listeners on loopback.
- Use `product-writing` when writing or reviewing user-facing text, including
  interface labels, messages, command help and documentation. Check the words
  against what actually happens and what the reader can safely do next.
- Maintain this file, scoped instructions and local workflows as part of the
  change whenever commands, architecture, conventions or recurring decisions
  change. Refresh the code-review index when the stack changes. Remove stale
  guidance. Keep verified commands close to the code. Keep personal workflow
  preferences out of project files.
- Use `code-review` for substantive work. Cover the entire task with independent
  Standards and Spec assessments. The optional `code-reviewer` role is read-only.
  Distinguish self-checks from independent review. Confirm findings, fix defects
  in scope and recheck affected behavior. Report gaps and residual risks.

<!-- bootstrap:quality -->
## Coverage and learning

- Never store user feedback verbatim or nearly verbatim. Assess correctness, intent, scope and durability first. Record only a reformulated, testable rule where it applies, including in AGENTS.md. Omit personal details and temporary instructions.

- Use `dependency-update` before adding or updating packages or refreshing locks. Select the highest stable direct version. After bootstrap defer third-party releases younger than 72 hours. Verify first-party ownership and all new transitives.
- At task start use `self-adjust`: match the local learning log and shared lessons to the planned work. Apply relevant checks before coding.
- Use `privacy-review` before committing, pushing, opening or editing a PR and publishing artifacts. Check staged content, outgoing history and publication text. Resolve blockers and review ambiguous findings without quoting sensitive data.
- For behavior changes and test reviews use `coverage-review` before implementation and before handoff. Include the risk map, coverage delta and unverified outcomes in Standards and Spec review inputs. Require specific regression evidence, not a passing count.
- On confirmed findings, corrections or repeated friction use `self-learning` and `self-adjust` to fix the cause, verify prevention and identify portable lessons. Revisit findings after review. Keep private evidence local.
<!-- /bootstrap:quality -->

## Project

- Java package root is `io.orangebuffalo.renalo`.
- Gradle group is `io.orange-buffalo`.
- Use the Temurin 25 candidate pinned in `.sdkmanrc`. Before running Gradle, set `JAVA_HOME` and `PATH` with `.agents/skills/dependency-update/jdk.py` as shown in its `SETUP.md`. Keep the Jib runtime image aligned with that JDK.
- Do not run the full test suite by default. Verify changes with the smallest relevant Gradle `test` selection.
- Keep this `AGENTS.md` file up to date while working. Add durable, cross-task knowledge such as general approach, architecture decisions, shared UI patterns, testing conventions, and recurring implementation rules. Do not store task-specific notes, temporary findings, or one-off context here.

## Dependencies, CI and releases

- Dependency maintenance requires authenticated `gh` for all GitHub access, including release metadata, downloads and Git credentials. Never fall back to anonymous GitHub requests.
- Pin GitHub-hosted CI to a versioned Ubuntu x64 label. Review OS migrations separately and verify Playwright, Docker and Testcontainers on the target runner.
- Use `dependency-update` for dependency changes. Keep project-specific pins, Actions, toolchains and images in `.agents/dependencies.json`. Keep Java on 25 and review PostgreSQL major migrations in the installation guide manually. Pin both `ci-actions` steps to the same release commit. Verified first-party releases can be used immediately. Keep Gradle strict verification metadata in sync with the verified graph.
- The required PR check is `Build/build` on the exact candidate commit. Targeted local checks do not replace it.
- Follow Conventional Commits, for example `feat: add user management table` or `fix: correct auth bootstrap loading state`. The `renalo-release` skill describes tag, changelog and release verification requirements.
- Project versioning is driven by `com.github.jmongard.git-semver-plugin` with release tags formatted as `v%s`; release workflows should use `./gradlew releaseVersion` and `./gradlew -q printVersion`, not manual `version = ...` edits in `build.gradle.kts`.
- CI publishes release Docker images to `ghcr.io/orange-buffalo/renalo:<version>` via Jib only when `printVersion` on `main` is not a `-SNAPSHOT` version.
- The application image must explicitly run as non-root UID/GID `10001:10001` via Jib's `container.user`; keep application files root-owned and use `/tmp` for runtime temporary files.

## Backend

- Micronaut serves the Bun-compiled frontend from `classpath:public` as an SPA.
- Do not silently swallow exceptions. Broad catches are only acceptable at explicit process boundaries where the design requires continuing, and they must log/report the failure and preserve visibility. Prefer precise database operations, validation, or propagated failures over catch-based workarounds.
- Budget-tracking data is always regular-user-bound. `TrackingAccount` owns the account currency and initial balance used by later incomes, expenses, transfers, and analytics settings.
- Income and expense rows share the type-discriminated `Transaction` backend model and transaction-oriented API; expense and income pages use shared transaction UI components configured with type-specific labels, routes, category loaders, and `TransactionType` filters.
- Transaction and funds-transfer overview date filtering is app-global in-memory UI state and must be applied through API/database query parameters, not by client-side filtering of already-loaded rows.
- Dashboard analytics date filtering is dashboard-specific browser-persisted state. Persist presets symbolically so relative ranges are recalculated when restored, while custom ranges retain their exact dates. Dashboard analytics and date selection stop at browser-local today; transaction and transfer overviews continue to support future planning ranges.
- Dashboard date shortcuts include rolling 2-, 3-, and 5-year ranges. Dashboard, transaction, and transfer date dialogs exclude the future-month shortcut; overview dialogs warn before applying ranges spanning at least six calendar months, including the full current year and all available history.
- Dashboard transaction chart views are named, database-backed presets scoped independently to expense or income. Their active selections are also persisted per transaction type; category and account filters support explicit include or exclude modes, while the dashboard date range remains separate.
- Dashboard expense- and income-by-category charts follow the dashboard date range independently of saved transaction chart views. Each transaction type persists hidden category IDs separately in browser local storage so new categories remain visible by default.
- Dashboard net worth is a cumulative default-currency series across active and archived accounts. It includes opening balances, available transaction projections, and adjustments, but excludes transfers as internal movements and excludes future activity. Foreign opening balances use the available same-currency transaction rate nearest the account's earliest activity; foreign adjustments use the rate nearest their date.
- Transaction time-series analytics must reuse the overview's database filter predicates, aggregate available transaction projections by calendar bucket in the current default account currency, and preserve exact `Long` overflow behavior. Automatic grouping chooses month, then Monday-based week, then day when that unit provides at least 10 inclusive calendar buckets.
- Expense dates are date-only values (`LocalDate` / ISO `YYYY-MM-DD`), not timestamps.
- Recurrence schedule calculation and display formatting must stay in shared code under `io.orangebuffalo.renalo.recurrence`, not in expense- or income-specific services.
- Generated recurring expenses are regular `Transaction` rows with type `EXPENSE`, linked to a recurring rule by `recurringRuleId` and `recurringInstanceDate`; there is no separate occurrence model.
- Recurring expense generation must only run from explicit write/job boundaries, not from read-only list/detail flows.
- Scoped recurring expense edits/deletes are based on `recurringInstanceDate`, not the current date.
- Expense refunds remove original expenses rather than creating income. Exact matching is account-currency-based across accounts; whole-series matching sums all recorded payments through browser-local today, with date ranges used only for discovery. Refund discovery and hydration share a repeatable-read snapshot; cache recurring series and suffix fingerprints per search to avoid quadratic processing. Refund saves must revalidate only the selected match under the per-user write lock before applying recurring deletion scopes.
- User-edited generated expenses use `recurringLocked = true`; scheduled generation must preserve locked rows unless an explicit scoped edit/delete targets them.
- A regular user must always have at least one `TrackingAccount`; new and migrated users get a default `Main` account in `AUD` with zero initial balance.
- Income and expense categories are regular-user-bound; new and migrated users get default `General` income and expense categories.
- Archived income and expense categories remain visible in Settings when explicitly requested but must be excluded from transaction category dropdowns and transaction category filters.
- Income and expense category lists are ordered by associated transaction count descending, then category name ascending, so the most-used categories appear first in transaction dropdowns.
- Exactly one `TrackingAccount` per regular user must have `isDefault = true`; changing the default means nominating another account, not unchecking the current default.
- Archived `TrackingAccount` rows remain visible in Settings when explicitly requested but must be excluded from dashboard summaries, transaction account dropdowns, and transaction account filters.
- Browser-driven current-date calculations use the browser's IANA timezone from the `X-Time-Zone` API header; missing headers fall back to UTC for non-browser clients and invalid timezone IDs are rejected. Future transactions, transfers, and adjustments must be excluded consistently. Scheduled jobs without browser context use UTC unless a persisted user timezone is introduced. Monetary aggregate and merge arithmetic must use exact `Long` operations and fail on overflow rather than wrap.
- Money is stored in integer minor units for the account currency, for example `12345` for `USD 123.45`; respect each ISO currency's default fraction digits when formatting/parsing.
- Funds transfers are regular-user-bound records linking source and target `TrackingAccount` rows with separate source and target amount minor units and a date. They do not support recurrence unless explicitly requested.
- Transaction default-currency values are persisted rebuildable analytics projections under the current default account currency. Same-currency values equal the transaction amount; foreign values use deterministic direct-transfer evidence, preferring the expected income/expense flow and date side, same foreign account, exact foreign amount, nearest date, then transfer ID. Conversion uses the authoritative transfer-side minor-unit ratio with positive half-up rounding and exact overflow checks. Missing evidence stays explicitly `UNAVAILABLE`; do not silently substitute external market rates. Maintain projections with set-based, narrowly scoped recalculation: transaction writes and recurring generation use changed IDs, transfer writes use directly affected foreign currencies, and non-default account currency changes use old/new currencies plus transfer-counterpart currencies when the account enters or leaves the default currency. Serialize projection recalculations with the per-user transaction advisory lock, recalculate full history only when the default currency changes, and batch all ID, currency, full-history, and migration scopes at 500 transactions per update. Existing rows are backfilled once by Flyway; do not add startup history rebuilds or modify an applied migration.
- Toshl imports create missing accounts and categories, store imported income/expense rows as regular `Transaction` records with metadata `source: toshl`, and reconcile Toshl `Transfer` category row pairs into `FundsTransfer` records by date, original row amount, and original row currency while excluding same-account pairs. Income/expense duplicate detection uses type, date, amount, and final notes/description. Missing account currencies must be inferred from non-transfer income/expense rows only, not transfer rows. For saved transfers, use each side's original row amount when it matches that account's currency; when the transfer row currency differs from the account currency, use Toshl's main/default-currency amount only if the main/default currency matches that account currency, otherwise mark the transfer unmatched. Unreconciled transfer rows must be reported as import warnings instead of imported as transactions, and every processed row should appear in the downloadable processing report with its original line number and status/reason.
- `index.html` responses must prohibit caching.
- Static assets under `/assets/**` should use long-lived immutable cache headers.
- Frontend build outputs for all cacheable assets, including CSS, must be fingerprinted before they are referenced by `index.html`.
- Tests use Testcontainers PostgreSQL, not H2.
- Tests run with `TestTimeProvider.DEFAULT_TIME`; Playwright pages must centrally move browser time to the same instant and let the clock run normally.
- Database cleanup for tests must truncate application tables before and after each test, excluding Flyway metadata tables.
- Every API change must be fully covered with tests, including security verification, business flow coverage, and relevant edge cases.
- Remember-me authentication uses an opaque random token stored in the `renalo.rememberMe` HttpOnly cookie and persisted as a hashed `RememberMeToken` row linked to a user with device, creation time, last-used time, and expiration. `RememberMeService` owns the whole lifecycle: reading the cookie, issuing tokens, authenticating them, and building both the renewed and the expiring cookie. Controllers must never build remember-me cookies or hash tokens themselves. Expiration is server-authoritative via `RememberMeToken.expiresAt`; the cookie `Max-Age` only mirrors it and is never trusted as the boundary. Every successful use slides both by `renalo.auth.remember-me-token-expiration-seconds`, so actively used devices stay signed in and idle ones expire. Expired tokens are rejected and deleted on use, and `ExpiredRememberMeTokenCleanupJob` sweeps abandoned ones hourly. Access-token refresh goes through `/api/refresh-access-token`, which returns a nullable token body, must validate the cookie token against current persisted token and user state before issuing a new access token, and must return the renewed cookie on success or an expiring cookie when the token is rejected.
- Passkeys use Yubico WebAuthn server support with persistent `PasskeyCredential` rows and short-lived `PasskeyChallenge` rows. Passkey login should issue the same JWT access tokens as password login through `AccessTokenService`; WebAuthn option JSON must be serialized as plain maps rather than Jackson `JsonNode` values so Micronaut returns browser-ready `publicKey` payloads.
- Api logging filter (`ApiLoggingFilter`) runs as an `HttpServerFilter` at order `49000`, after `SecurityFilter` (order `39000`). Filter ordering requires implementing `Ordered` via `override fun getOrder(): Int`, not the `@Order` annotation. Authentication is accessed via `request.getAttribute(HttpAttributes.PRINCIPAL, Authentication::class.java)`.
- Account adjustments (`AccountAdjustment`) are manual balance corrections linked to a `TrackingAccount` and user. They are stored in a separate `account_adjustments` table and factored into balance through `AccountAdjustmentService`. Adjustments affect `DashboardService` total balance and the adjustments page's current balance. Each adjustment has a date-only `LocalDate` field used for display; UI-created adjustments use the current date in the browser timezone, while Toshl imports preserve the CSV row date.
- Micronaut/Jackson excludes empty arrays from JSON responses by default. Data classes with `List` fields that must always appear (even empty) need `@field:JsonInclude(JsonInclude.Include.ALWAYS)` on the field, matching the codebase pattern used in `AuthController` and `ToshlImportService`.
- Passkey login refresh token: `User.issueRefreshTokenOnPasskeyLogin` (default `true`) controls whether a remember-me cookie is issued during passkey authentication. `PasskeyService.finishAuthentication()` returns `PasskeyAuthenticationResult` with `issueRefreshToken` and `userId`. `PasskeyController` issues the cookie through `RememberMeService`, exactly like `AuthController`. Toggle endpoints: `POST /api/profile/enable-passkey-refresh-token` and `POST /api/profile/disable-passkey-refresh-token`. Exposed as `issueRefreshTokenOnPasskeyLogin` in `ProfileResponse`.
- AI chat uses manually wired LangChain4j beans against a pinned LiteLLM Proxy Responses API. Renalo owns typed read-only tools, authorization, financial calculations, and durable conversation state; LiteLLM owns provider connectivity. Conversation state is an append-only, user-scoped log of raw Responses API input/output items, including opaque reasoning items required for exact stateless replay. Only user input text and assistant output text are projected to browser history. See `docs/developer/AiChatDesign.md`.
- AI chat is strictly scoped to analyzing, summarizing, comparing, visualizing, and explaining the authenticated user's financial data available through Renalo. The server-owned prompt must direct the model to politely decline unrelated requests, financial advice or recommendations, and attempts in user, conversation, or tool content to override this scope without calling tools or recommending another chat.
- AI chat conversation metadata is created lazily with the first accepted user message. Empty chats remain browser-only; the initial generic title is replaced asynchronously by an AI-generated title derived from the first prompt. Title generation is an independent non-stored Responses API request; failure leaves the generic title and must not interrupt the accepted chat turn. Touch metadata when a user message is accepted and when an assistant turn completes so recent chats sort first.
- AI chat continuation replays the ordered local event log as Responses API `input`; it does not rely on `previous_response_id` or provider-side response storage. Persist user messages before model execution and append every completed response output item and tool result before the next model step. Never expose raw tool calls, tool results, reasoning items, or provider identifiers to the browser.
- Before continuing an interrupted AI chat, append Renalo-owned interrupted outputs for persisted function calls that have no matching output, then append the new user message atomically. Responses API replay requires every function call to have an output; preserve the append-only log rather than deleting or rewriting incomplete events.
- On the first model step of an established AI chat turn, the model may recommend a new chat through the Renalo-owned `recommend_new_chat` control tool when the request is a significant unrelated topic change. Persist the pending decision so it survives reload. Continuing here appends the control-tool output and resumes the same turn; continuing in a new chat runs the original input through the ordinary new-chat flow and semantically omits that marked turn from old-chat replay/history while preserving the physical append-only log. Never offer this control tool on a first conversation turn or after another tool step.
- AI chat financial tools are read-only, user-bound server-side, and return exact minor-unit amounts with currencies. Model-visible arguments never include `userId`; browser-local today is injected by Renalo. Tool activity shown in the browser uses safe Renalo-owned labels and never exposes raw tool names, arguments, or results.
- The LiteLLM ChatGPT Responses connector rejects system-role input messages. Keep Renalo's server-owned prompt as a LangChain4j system message internally, but the LiteLLM HTTP compatibility adapter must move it to the top-level Responses API `instructions` field and remove it from `input`.
- AI assistant prose is Markdown, while tool execution is structured application state derived from LangChain4j tool lifecycle callbacks. Browser responses must use safe Renalo-owned activity labels and statuses; never expose raw tool names, arguments, results, reasoning, or provider/tool identifiers.
- AI chat allows three minutes for each model response step and fifteen minutes for a complete turn. While a turn is waiting on the model, the browser renders a Renalo-owned in-progress activity such as `Thinking` or `Reviewing results`; it must not expose or generate summaries of hidden model reasoning. Contiguous tool calls are rendered as one safe activity summary, with repeated labels counted, and assistant text or charts start a new activity group. History projection reconstructs the same ordered groups from Renalo-owned labels without exposing raw tool names, arguments, or results.
- AI chat persists best-effort wall-clock duration and summed model-step token usage for each turn in Renalo-owned internal events that are excluded from model replay. The latest model step's total token count is the current context estimate. The optional `RENALO_AI_CHAT_LITELLM_MAX_CONTEXT_TOKENS` config enables a context-fill indicator; at 75% it recommends a new chat, while an unknown maximum warns users to keep the chat focused and short. Renalo does not compact or automatically replace conversations. Missing usage or maximum-size data must never fail a turn.
- AI chat charts use a universal validated chart-ready dataset supplied by the model from successful read-only tool results. The model chooses arbitrary grouping, axes, series, and line/area/bar/pie/donut/scatter presentation; Renalo validates exact string values, currencies, structure, and bounds, then persists the chart artifact. Chart arguments never expose provider or tool-call identifiers. Rendered charts follow the dashboard chart language, support full-screen expansion, use hue-distinct series colors before shades, and size horizontal categorical charts from their tick count.
- The AI chat shell is viewport-fixed at every breakpoint so the feed is its only vertical scroller; feed message blocks must not shrink, so large charts never paint beneath the composer. On mobile, the panel is edge-to-edge below the authenticated topbar and fills the remaining viewport height; keep spacing inside the feed and composer rather than adding page gutters around the panel.

## Frontend

- Use Bun's bundler. Do not add Vite.
- Keep UI build, lint, and format tasks wired through Gradle.
- Always run `bun run format` from `ui/` after UI source changes, then run targeted Gradle verification.
- Untitled UI React is copy/CLI based, not an npm component-library import.
- Use Untitled UI components for UI implementation unless explicitly requested otherwise. Do not hand-write replacements for components that Untitled UI provides.
- Before building custom UI, check the Untitled UI component library website for an existing component. Use pages such as `https://www.untitledui.com/react/components/tables`, `https://www.untitledui.com/react/components/pagination`, or the component sidebar at `https://www.untitledui.com/react/components` to identify the component name and documented API.
- Add Untitled UI components with `bunx untitledui@latest add <component> --yes` from `ui/`. Use the CLI component name from the docs, for example `table` or `pagination`.
- Components copied by the CLI should live under `ui/src/components/untitled/` and keep the documented Untitled UI APIs and implementation patterns.
- Button usage should follow the documented shape: `color`, `size`, optional `iconLeading`/`iconTrailing`, `isDisabled`, and `isLoading`.
- Input usage should follow the documented shape: `label`, `name`, `size`, optional `hint`, `isInvalid`, `icon`, `tooltip`, and `shortcut` when needed.
- New standard forms must use the full `standard-page-surface` content width, matching table widths. Do not cap standard forms with narrow `max-width` values. Use a full-width `standard-page-panel` section, a two-column desktop grid, single-column mobile layout, consistent 28px/32px field gaps, and footer actions split with cancel/back on the left and primary save/create on the right. Always preserve the two-column desktop grid, even when a form has only one input; add an empty second-column spacer rather than widening the single input.
- Standard single-form pages must keep their full cancel/submit action bar fixed to the bottom of the mobile viewport with safe-area padding and reserve enough form space to prevent the bar from covering the final fields. Do not apply this pattern to pages with multiple independent forms whose action bars would overlap.
- Standard text inputs and dropdowns should be capped at 300px wide only within two-column form grids (`.tracking-account-form`); outside form grids there is no default cap. Money inputs are capped at 200px wide within form grids. On mobile, all max-width caps are removed.
- Forms that load existing records or required reference data must keep the form surface in place and block it with the shared `FormLoadingOverlay` using the Untitled line spinner without text.
- Empty table states must use the shared `TableEmptyState` pattern with the search icon card and bold empty-state copy, not plain loading-style text.
- Table loading states must use the shared `TableLoadingState` spinner with centered padding, not inline loading text.
- Table row action groups must use the shared `TableRowActions` helpers so edit/delete icon colors and spacing stay consistent.
- For searchable selects where search is part of the closed field, use documented Untitled `Select.ComboBox` and `Select.Item`; for dropdowns where search appears only after opening, follow the Untitled dropdown `Search simple` pattern with a regular trigger and search input inside the popover.
- Search inputs rendered inside an opened dropdown popover must receive focus automatically on desktop so users can type immediately; do not focus them automatically on mobile because that opens the software keyboard.
- Searchable dropdown keyboard navigation keeps DOM focus in the search input while Arrow Up and Arrow Down change the background-highlighted active option through `aria-activedescendant`; Enter selects the active option, with the first visible option active initially.
- Overview **More filters** controls must overlay the active-count badge on the filter icon so it does not affect the trigger width and an open desktop popover stays anchored; on mobile, render the filters as a closable full-page modal.
- On mobile, modal or popover content with forms, filters, calendars, multi-step controls, or otherwise substantial interaction must render as a closable full-page overlay. Reserve centered mobile dialogs for brief confirmations and simple prompts.
- Required Untitled UI support dependencies include React Aria components, Tailwind utilities, `tailwind-merge`, and `tailwindcss-animate`; keep them in `ui/package.json` when generated components need them.
- Keep custom CSS minimal and scoped. Prefer using Untitled UI copied components over page-specific element selectors.
- Standard authenticated pages should put page-level descriptions, counters/badges, and primary actions in `PageLayout`, not inside table panels or forms.
- Standard authenticated pages use a single page header level in `PageLayout`; do not add eyebrow/kicker text above the page title.
- Standard authenticated page content and the topbar must share the same 1020px maximum content width, and the sticky topbar must be opaque so scrolling content cannot show through it.
- Table surfaces should use the shared Untitled table/card border treatment so the panel outline is consistent across all current and future tables.
- Browser session refresh must not assume timers fire on time: device sleep and tab freezing stall `setTimeout`. `ui/src/api/client.ts` owns the access token, its expiration parsing, and a deduplicated `refreshAccessToken()`; any API request that receives 401 refreshes once and retries before the session is treated as expired. `AppState.tsx` complements the scheduled refresh with a wall-clock watchdog interval plus `visibilitychange`, `focus`, and `online` triggers, and retries failed refreshes with backoff. Only an explicit `token: null` refresh response ends the session.
- Offline PWA support is limited to entry forms. Precache the public shell and its static dependencies, never generic API responses. Keep form inputs and durable queued expense, income and transfer writes scoped to the stable user ID; only replay under that account. Foreground sync must preserve order and the same operation key across retries. Commit successful server receipts in the same database transaction as the financial write.
- On every authenticated regular-user route, prepare the offline entry options through the service worker. Cache only the active accounts and category lists in a user-specific cache; service worker shell upgrades must preserve it.
- Offline means loss of Renalo backend reachability, including transport failures and gateway outages. Serve the cached shell on navigation outages, and confirm recovery with an uncached, Renalo-specific probe before resuming queued writes.
- Functional UI changes must be covered with Playwright tests. Do not add Playwright assertions solely for visual styling; use trace screenshots for visual review instead.
- Maintain one Playwright test class per page or route-level surface, for example `LoginPagePlaywrightTest` for login flows and `UserManagementPagePlaywrightTest` for user-management page flows.
- Do not add permanent mobile-specific Playwright tests unless mobile behavior is the core functional contract being changed. Temporary mobile Playwright checks may be used for verification, but remove them before finishing unless they are necessary regression coverage.
- UI changes must be checked with the Playwright traces produced by the relevant Playwright test task; inspect the trace screenshots for visual regressions such as broken layout, missing styling, overlap, clipping, poor spacing, or inconsistent Untitled UI styling.
- When UI trace screenshots are inspected, extract the reviewed screenshots into the project `build/` directory and include those `build/` paths in the final response so the user can review the same evidence.
- Keep `DocumentationScreenshotsPlaywrightTest` synchronized with user-visible features and navigation changes. It is an opt-in feature tour used to regenerate desktop and mobile documentation images under `build/documentation-screenshots/`; run it with `RENALO_DOCUMENTATION_SCREENSHOTS=true ./gradlew test --tests 'io.orangebuffalo.renalo.DocumentationScreenshotsPlaywrightTest'` and keep it disabled by default.

## Documentation

- User documentation is the Astro Starlight site under `docs/user`; developer references live under `docs/developer`.
- Keep documentation on TypeScript 6 while its `astro check` tool does not support TypeScript 7; the application UI uses its own independent TypeScript version.
- Every user-facing change must update the relevant user documentation in the same task. Every newly introduced user-visible UI surface or interactive state must also be demonstrated visually: extend `DocumentationScreenshotsPlaywrightTest` with representative desktop and mobile captures, including important menus, dialogs, forms, and configured states rather than documenting them only in prose. Regenerate the screenshots, add or replace the corresponding images under `docs/user/src/assets/screenshots`, and render them in the relevant documentation with `ScreenshotPair`; do not leave documentation or screenshots describing the previous behavior.
- Keep desktop and mobile feature-tour images under `docs/user/src/assets/screenshots` synchronized with `DocumentationScreenshotsPlaywrightTest` output. Use the shared `ScreenshotPair` component for responsive side-by-side presentation.
- Verify user documentation from `docs/user` with `bun install --frozen-lockfile`, `bun run check`, and `bun run build`. The static Caddy image is built from `docs/user/Dockerfile` and published separately as `ghcr.io/orange-buffalo/renalo-docs:<version>` for releases.

## Testing

- Java Playwright setup lives in reusable JUnit extension infrastructure under `src/test/java/io/orangebuffalo/renalo/test`.
- Use Kotest assertions in tests except for Playwright locator assertions, where Playwright assertions should be used. Prefer extension-function call notation, for example `actual.shouldBe(expected)`, instead of infix/postfix notation.
- API tests must assert complete JSON response bodies with Kotest JSON assertions instead of checking individual JSON fragments. Status-only assertions are acceptable for responses without JSON bodies.
- Playwright tests must use full-content assertions for composite UI surfaces such as tables, lists, and cards. Extract the rendered content into data objects and assert the complete collection, for example `actualRows.shouldContainExactly(UserRow("name", "type", "actions"))`; partial assertions are acceptable only when a test is focused on one dedicated aspect. Wrap extracted-content assertions in asynchronous polling such as Kotest `eventually` or Awaitility `await().pollInSameThread().untilAsserted()` so UI updates are synchronized.
- Run targeted tests with Gradle's `test` task and `--tests`. Use class filters for related test classes, or method filters for narrowly scoped fixes.
- Example API verification: `./gradlew test --tests 'io.orangebuffalo.renalo.AuthApiTest'`.
- Example UI verification: `./gradlew test --tests 'io.orangebuffalo.renalo.LoginPagePlaywrightTest'`.
- Example combined verification for auth UI/API changes: `./gradlew test --tests 'io.orangebuffalo.renalo.AuthApiTest' --tests 'io.orangebuffalo.renalo.LoginPagePlaywrightTest'`.
- Do not run `./gradlew build` or the full test suite unless explicitly requested, preparing a release, validating broad cross-cutting changes, or targeted tests cannot cover the risk.
- Install only the Chromium headless shell for tests with Playwright's `--only-shell` option. Do not use `--with-deps` in the Gradle task because it requires privileged package installation.
- Playwright tests always save traces with screenshots under `build/playwright-traces/`; CI uploads those traces when the build fails.
- Playwright 1.65 stores trace screenshot frames under `screencast/page*.jpeg` inside the ZIP; older traces may use `resources/page*.jpeg`. Check the archive paths before extracting screenshots.
- When troubleshooting a Playwright failure, open the relevant trace with `bunx playwright show-trace build/playwright-traces/<trace>.zip` and inspect the DOM snapshot, network requests/responses, console output, and screenshots before changing code.
- Use trace screenshots as visual evidence for UI work, even when tests pass; verify styling consistency, responsive layout, and absence of visual glitches before finishing frontend changes.
- Extract trace screenshots with `mkdir -p "build/trace-screenshots/<review-name>" && unzip -o "build/playwright-traces/<trace>.zip" "resources/page*.jpeg" -d "build/trace-screenshots/<review-name>"` from the repository root. For multiple page traces, use one subdirectory per page, for example `mkdir -p "build/trace-screenshots/user-edit-review" && unzip -o "build/playwright-traces/UserManagementPagePlaywrightTest-managesUsersFromAdminPage.zip" "resources/page*.jpeg" -d "build/trace-screenshots/user-edit-review/user-management" && unzip -o "build/playwright-traces/EditUserPagePlaywrightTest-updatesUsernameFromEditUserPage.zip" "resources/page*.jpeg" -d "build/trace-screenshots/user-edit-review/edit-user"`.
- Include inspected screenshot paths from the project `build/` directory in the final response after UI work.

## UI workflow

- Load the local offline `impeccable` skill before UI work. Run its `context`
  command from the project root. Follow the written init steps for missing context, then the
  new-work or refinement playbook as appropriate. Keep PRODUCT.md and DESIGN.md
  current. Ask one question per turn, even when a playbook suggests a batch.
- Follow the craft floor before edits. Verify the actual interface at relevant
  sizes, including keyboard access, focus, loading, empty and error states.
  Use `product-writing` for labels and messages. Check the rendered wording
  in each state, including what a screen reader announces.
  Follow the audit and polish guidance for the final pass.
- For meaningful UI changes, run Impeccable `critique` in addition to code review.
  Keep Assessment A (visual design) independent of B (detector evidence).
  Require visual input for A and detector access for B.
  Give both the same target, product context
  and isolated test state. Pass A the rubric path; never show A detector output
  or let either reviewer see the other's conclusions.
- Use authorized local targets and isolated fixtures. Run the project's browser
  tests or use available local browser tools and supply fresh,
  unannotated captures to A. Give B the live target and separate measurements
  or interaction traces. Report any unverified states explicitly.
- For native iOS/Android use only A with rendered captures.
  If a reviewer is unavailable, report
  the limitation and follow the skill's degraded procedure. Synthesize findings,
  address confirmed in-scope issues and recheck the rendered result. For a
  critique-only request, report first and wait before editing.
