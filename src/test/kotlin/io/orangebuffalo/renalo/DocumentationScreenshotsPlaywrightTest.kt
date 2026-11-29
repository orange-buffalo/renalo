package io.orangebuffalo.renalo

import com.microsoft.playwright.Locator
import com.microsoft.playwright.Page
import com.microsoft.playwright.assertions.PlaywrightAssertions.assertThat
import com.microsoft.playwright.options.AriaRole
import com.microsoft.playwright.options.ScreenshotAnimations
import com.microsoft.playwright.options.ScreenshotCaret
import io.micronaut.context.annotation.Property
import io.micronaut.test.extensions.junit5.annotation.MicronautTest
import io.orangebuffalo.renalo.recurrence.RecurrenceInterval
import io.orangebuffalo.renalo.test.IntegrationTestSupport
import io.orangebuffalo.renalo.test.TestAuthTokens
import io.orangebuffalo.renalo.test.TestTimeProvider
import io.orangebuffalo.renalo.tracking.AccountAdjustment
import io.orangebuffalo.renalo.tracking.AccountAdjustmentRepository
import io.orangebuffalo.renalo.tracking.DashboardChartFilterMode
import io.orangebuffalo.renalo.tracking.DashboardChartPreset
import io.orangebuffalo.renalo.tracking.DashboardChartPresetRepository
import io.orangebuffalo.renalo.tracking.ExpenseCategory
import io.orangebuffalo.renalo.tracking.ExpenseCategoryRepository
import io.orangebuffalo.renalo.tracking.FundsTransfer
import io.orangebuffalo.renalo.tracking.FundsTransferRepository
import io.orangebuffalo.renalo.tracking.IncomeCategory
import io.orangebuffalo.renalo.tracking.IncomeCategoryRepository
import io.orangebuffalo.renalo.tracking.RecurringTransactionRule
import io.orangebuffalo.renalo.tracking.RecurringTransactionRuleRepository
import io.orangebuffalo.renalo.tracking.RecurringTransactionRuleStatus
import io.orangebuffalo.renalo.tracking.TrackingAccount
import io.orangebuffalo.renalo.tracking.TrackingAccountRepository
import io.orangebuffalo.renalo.tracking.Transaction
import io.orangebuffalo.renalo.tracking.TransactionRepository
import io.orangebuffalo.renalo.tracking.TransactionType
import io.orangebuffalo.renalo.tracking.TransactionTimeSeriesGranularity
import io.orangebuffalo.renalo.user.PasswordHasher
import io.orangebuffalo.renalo.user.User
import io.orangebuffalo.renalo.user.UserActivationToken
import io.orangebuffalo.renalo.user.UserActivationTokenRepository
import io.orangebuffalo.renalo.user.UserRepository
import io.orangebuffalo.renalo.user.UserType
import jakarta.inject.Inject
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable
import java.nio.file.Files
import java.nio.file.Path
import java.time.Instant
import java.time.LocalDate
import java.util.Comparator
import java.util.regex.Pattern

@MicronautTest(transactional = false)
@Property(name = "micronaut.server.port", value = "-1")
@Property(name = "renalo.ai-chat.enabled", value = "true")
@Property(name = "renalo.ai-chat.litellm.max-context-tokens", value = "150")
@EnabledIfEnvironmentVariable(named = "RENALO_DOCUMENTATION_SCREENSHOTS", matches = "(?i:true|1)")
class DocumentationScreenshotsPlaywrightTest : IntegrationTestSupport() {
    @Inject
    lateinit var userRepository: UserRepository

    @Inject
    lateinit var passwordHasher: PasswordHasher

    @Inject
    lateinit var testAuthTokens: TestAuthTokens

    @Inject
    lateinit var userActivationTokenRepository: UserActivationTokenRepository

    @Inject
    lateinit var trackingAccountRepository: TrackingAccountRepository

    @Inject
    lateinit var expenseCategoryRepository: ExpenseCategoryRepository

    @Inject
    lateinit var incomeCategoryRepository: IncomeCategoryRepository

    @Inject
    lateinit var transactionRepository: TransactionRepository

    @Inject
    lateinit var recurringTransactionRuleRepository: RecurringTransactionRuleRepository

    @Inject
    lateinit var fundsTransferRepository: FundsTransferRepository

    @Inject
    lateinit var accountAdjustmentRepository: AccountAdjustmentRepository

    @Inject
    lateinit var dashboardChartPresetRepository: DashboardChartPresetRepository

    @Test
    fun capturesApplicationFeatureTour(page: Page) {
        val fixture = createGuitaristBudgetFixture()

        DocumentationLayout.entries.forEach { layout ->
            page.setViewportSize(layout.width, layout.height)
            captureFeatureTour(page, fixture, layout)
        }
    }

    @Test
    fun capturesOfflineEntries(page: Page) {
        val fixture = createGuitaristBudgetFixture()
        val user = fixture.musician
        val token = api().login(user.username, "stage-door-password")
        setStoredToken(page, token)
        for (layout in DocumentationLayout.entries) {
            page.setViewportSize(layout.width, layout.height)
            page.navigate("http://localhost:${server.port}/expenses/create")
            page.getByLabel("Category").click()
            page.locator(".searchable-dropdown-popover .searchable-dropdown-option").first().click()
            page.locator("input[name='amount']").fill("12.50")
            page.context().setOffline(true)
            try {
                assertThat(page.getByText("You can still save entries on this device.", Page.GetByTextOptions().setExact(false))).isVisible()
                capture(page, layout, "46-offline-form")
                page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Create expense")).click()
                assertThat(page.getByText("Reconnect to browse and filter your history.")).isVisible()
                page.clock().fastForward(11_000)
                assertThat(page.getByLabel("Dismiss notification")).hasCount(0)
                page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
                assertThat(page.getByText("Offline · 1 pending entry")).isVisible()
                capture(page, layout, "45-offline-queue")
            } finally {
                page.context().setOffline(false)
            }
            page.waitForFunction("() => !Object.keys(localStorage).some(k => k.startsWith('renalo.entry-outbox'))")
        }
    }

    private fun captureFeatureTour(page: Page, fixture: DocumentationFixture, layout: DocumentationLayout) {
        clearAuthentication(page)
        page.navigate(server.url.toString() + "/")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()
        capture(page, layout, "01-login")

        page.navigate(server.url.toString() + "/activate-account?token=documentation-activation-token")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Set your password"))).isVisible()
        capture(page, layout, "02-account-activation")

        authenticate(page, testAuthTokens.issueToken(fixture.musician.username, UserType.USER))
        page.navigate(server.url.toString() + "/tracking")
        assertThat(page.locator("[data-testid='dashboard-account-card']").first()).isVisible()
        assertThat(
            page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Expenses").setExact(true)),
        ).isVisible()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Expenses by category"))).isVisible()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Income").setExact(true))).isVisible()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Income by category"))).isVisible()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Net Worth"))).isVisible()
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName(Pattern.compile("Maximize (Expenses|Income) chart")))).hasCount(2)
        assertThat(
            page.getByRole(
                AriaRole.BUTTON,
                Page.GetByRoleOptions().setName(Pattern.compile("Maximize (Expenses|Income) by category chart")),
            ),
        ).hasCount(2)
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Maximize Net Worth chart"))).isVisible()
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName(Pattern.compile("Configure (expenses|income) chart")))).hasCount(2)
        capture(page, layout, "03-dashboard")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Last 12 months").setExact(true)).click()
        val dashboardDateDialog = page.getByRole(AriaRole.DIALOG, Page.GetByRoleOptions().setName("Date range filter"))
        assertThat(dashboardDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Last 5 years"))).isVisible()
        assertThat(dashboardDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Next month"))).hasCount(0)
        capture(page, layout, "31-dashboard-date-range")
        dashboardDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Cancel")).click()

        page.locator("[data-testid='expense-category-chart']").scrollIntoViewIfNeeded()
        page.waitForTimeout(1_600.0)
        val expenseCategoryChart = page.locator("[data-testid='expense-category-chart']")
        expenseCategoryChart.locator(".recharts-pie-sector path").first()
            .dispatchEvent("pointerover", mapOf("pointerType" to "mouse"))
        assertThat(expenseCategoryChart.locator("[data-testid='transaction-category-chart-row']").first())
            .hasAttribute("data-highlighted", "true")
        capture(page, layout, "27-dashboard-expenses-by-category")

        expenseCategoryChart.getByRole(
            AriaRole.BUTTON,
            Locator.GetByRoleOptions().setName("Maximize Expenses by category chart"),
        ).click()
        val maximizedExpenseCategoryChart = page.getByRole(
            AriaRole.DIALOG,
            Page.GetByRoleOptions().setName("Expenses by category chart"),
        )
        assertThat(maximizedExpenseCategoryChart).isVisible()
        capture(page, layout, "30-dashboard-expenses-by-category-fullscreen")
        maximizedExpenseCategoryChart.getByRole(
            AriaRole.BUTTON,
            Locator.GetByRoleOptions().setName("Close Expenses by category chart"),
        ).click()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("2 more")).click()
        assertThat(page.getByRole(AriaRole.DIALOG, Page.GetByRoleOptions().setName("More expense categories"))).isVisible()
        capture(page, layout, "28-dashboard-expense-category-overflow")
        page.keyboard().press("Escape")

        val incomeCategoryChart = page.locator("[data-testid='income-category-chart']")
        incomeCategoryChart.scrollIntoViewIfNeeded()
        page.waitForTimeout(1_600.0)
        incomeCategoryChart.locator(".recharts-pie-sector path").first()
            .dispatchEvent("pointerover", mapOf("pointerType" to "mouse"))
        assertThat(incomeCategoryChart.locator("[data-testid='transaction-category-chart-row']").first())
            .hasAttribute("data-highlighted", "true")
        capture(page, layout, "29-dashboard-income-by-category")

        page.locator("[data-chart-title='Net Worth']").scrollIntoViewIfNeeded()
        page.waitForTimeout(1_600.0)
        assertThat(page.locator("[data-chart-title='Net Worth'] .recharts-line path")).isVisible()
        capture(page, layout, "26-dashboard-net-worth")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Configure expenses chart")).click()
        assertThat(page.getByRole(AriaRole.MENUITEM, Page.GetByRoleOptions().setName(Pattern.compile("Everyday spending.*Current")))).isVisible()
        capture(page, layout, "24-dashboard-chart-views-menu")

        page.getByRole(AriaRole.MENUITEM, Page.GetByRoleOptions().setName("Edit current preset")).click()
        val chartPresetDialog = page.getByRole(AriaRole.DIALOG, Page.GetByRoleOptions().setName("Edit expenses chart preset"))
        assertThat(chartPresetDialog).isVisible()
        assertThat(chartPresetDialog.getByLabel("Preset name")).hasValue("Everyday spending")
        assertThat(chartPresetDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName(Pattern.compile("Category filter")))).containsText("Exclude")
        capture(page, layout, "25-dashboard-chart-view-dialog")
        chartPresetDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Close preset editor")).click()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Record new").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.MENUITEM)).hasText(arrayOf("Expense", "Income", "Transfer", "Refund"))
        capture(page, layout, "04-dashboard-record-new")
        page.getByRole(AriaRole.MENUITEM, Page.GetByRoleOptions().setName("Refund").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Record refund"))).isVisible()

        page.navigate(server.url.toString() + "/expenses")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Expenses"))).isVisible()
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Grouping: Group by date"))).isVisible()
        assertThat(page.locator("[data-testid^='expense-group-date-']").first()).containsText("Today")
        assertThat(page.locator("[data-testid^='expense-group-date-']").first()).containsText("58.98 AUD")
        if (layout == DocumentationLayout.MOBILE) {
            assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Show chart"))).hasAttribute(
                "aria-pressed",
                "false",
            )
            assertThat(page.locator("[data-testid='transaction-time-series-chart']")).not().isVisible()
            page.locator("[data-testid^='expense-row-']").first().click()
        } else {
            assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Spending trend"))).isVisible()
            page.waitForTimeout(1_600.0)
        }
        capture(page, layout, "05-expenses-overview")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("June 2099").setExact(true)).click()
        val overviewDateDialog = page.getByRole(AriaRole.DIALOG, Page.GetByRoleOptions().setName("Date range filter"))
        assertThat(overviewDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Next month"))).hasCount(0)
        overviewDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("All time")).click()
        assertThat(overviewDateDialog.getByRole(AriaRole.ALERT)).isVisible()
        capture(page, layout, "32-overview-large-date-range-warning")
        overviewDateDialog.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Cancel")).click()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("More filters")).click()
        assertThat(page.getByRole(AriaRole.DIALOG, Page.GetByRoleOptions().setName("More filters"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Category").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Category").setExact(true))).isVisible()
        capture(page, layout, "06-expense-filters")

        page.navigate(server.url.toString() + "/expenses/create")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Add expense"))).isVisible()
        selectDropdown(page, "Category", "Guitar gear")
        page.locator("input[name='amount']").fill("89.00")
        page.getByLabel("Notes").fill("Fresh strings and a setup before Friday's show")
        page.locator(".transaction-recurring-checkbox").click()
        assertThat(page.getByLabel("Repeat")).isVisible()
        if (layout == DocumentationLayout.MOBILE) {
            page.locator(".transaction-recurrence-section").scrollIntoViewIfNeeded()
        }
        capture(page, layout, "07-expense-recurring-form")

        page.navigate(server.url.toString() + "/expenses/refund")
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Currency").setExact(true))).containsText("AUD")
        capture(page, layout, "40-expense-refund-form")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Search period").setExact(true)).click()
        assertThat(page.locator(".searchable-dropdown-popover").getByText("Full history")).isVisible()
        capture(page, layout, "41-expense-refund-period")
        page.keyboard().press("Escape")
        page.locator("input[name='refundAmount']").fill("29.99")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Find matches")).click()
        page.getByRole(AriaRole.RADIOGROUP).locator("label p").first().click()
        assertThat(page.getByRole(AriaRole.ALERT)).containsText("2 expenses will be permanently deleted.")
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        capture(page, layout, "42-expense-refund-selection")
        val refundRule = recurringTransactionRuleRepository.findByUserIdAndTransactionTypeAndStatus(
            fixture.musician.id!!, TransactionType.EXPENSE, RecurringTransactionRuleStatus.ACTIVE,
        ).single()
        recurringTransactionRuleRepository.update(refundRule.copy(startDate = today.minusMonths(1)))
        val earlierPayment = transactionRepository.save(
            transactionRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(refundRule.id!!).first().copy(
                id = null, date = today.minusMonths(1), recurringInstanceDate = today.minusMonths(1),
            ),
        )
        page.locator("input[name='refundAmount']").fill("59.98")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Find matches")).click()
        page.getByRole(AriaRole.RADIOGROUP).locator("label p").first().click()
        assertThat(page.getByRole(AriaRole.ALERT)).containsText("3 expenses will be permanently deleted.")
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        capture(page, layout, "44-expense-refund-series")
        transactionRepository.deleteById(earlierPayment.id!!)
        recurringTransactionRuleRepository.update(refundRule)
        page.locator("input[name='refundAmount']").fill("0.01")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Find matches")).click()
        assertThat(page.getByText("No matching expenses. Try a longer period or check the amount and currency.")).isVisible()
        capture(page, layout, "43-expense-refund-empty")

        page.navigate(server.url.toString() + "/incomes")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Incomes"))).isVisible()
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Grouping: Group by date"))).isVisible()
        assertThat(page.locator("[data-testid^='income-group-date-']").first()).containsText("Today")
        assertThat(page.locator("[data-testid^='income-group-date-']").first()).containsText("750.00 AUD")
        if (layout == DocumentationLayout.MOBILE) {
            assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Show chart"))).hasAttribute(
                "aria-pressed",
                "false",
            )
            assertThat(page.locator("[data-testid='transaction-time-series-chart']")).not().isVisible()
            page.locator("[data-testid^='income-row-']").first().click()
        } else {
            assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Earnings trend"))).isVisible()
            page.waitForTimeout(1_600.0)
        }
        capture(page, layout, "08-incomes-overview")

        page.navigate(server.url.toString() + "/incomes/create")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Add income"))).isVisible()
        selectDropdown(page, "Income category", "Gig fees")
        page.locator("input[name='amount']").fill("950.00")
        page.getByLabel("Notes").fill("Saturday night headline set at The Voltage Room")
        capture(page, layout, "09-income-form")

        page.navigate(server.url.toString() + "/transfers")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Transfers"))).isVisible()
        if (layout == DocumentationLayout.MOBILE) {
            page.locator("[data-testid^='funds-transfer-row-']").first().click()
        }
        capture(page, layout, "10-transfers-overview")

        page.navigate(server.url.toString() + "/transfers/create")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Add transfer"))).isVisible()
        selectDropdown(page, "Source account", "Everyday")
        selectDropdown(page, "Target account", "European tour")
        page.locator("input[name='sourceAmount']").fill("350.00")
        page.locator("input[name='targetAmount']").fill("210.00")
        assertThat(page.locator("input[name='exchangeRate']")).isVisible()
        capture(page, layout, "11-transfer-cross-currency-form")

        page.navigate(server.url.toString() + "/chat")
        assertThat(page.locator(".ai-chat-panel")).isVisible()
        val messageInput = page.getByRole(
            AriaRole.TEXTBOX,
            Page.GetByRoleOptions().setName("Message").setExact(true),
        )
        if (layout == DocumentationLayout.DESKTOP) {
            if (page.getByLabel("New conversation").isEnabled) {
                page.getByLabel("New conversation").click()
            }
            messageInput.fill("Summarize my recent expenses")
            page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Send message")).click()
        } else {
            page.getByLabel("Select conversation").click()
            page.getByRole(AriaRole.MENUITEMRADIO, Page.GetByRoleOptions().setName("Financial overview")).click()
        }
        val answerHeading = page.getByRole(
            AriaRole.HEADING,
            Page.GetByRoleOptions().setName("Spending snapshot"),
        )
        assertThat(answerHeading).isVisible()
        assertThat(page.getByText("Calculated category totals", Page.GetByTextOptions().setExact(true))).isVisible()
        assertThat(page.getByText(Pattern.compile("240 tokens$"))).isVisible()
        answerHeading.scrollIntoViewIfNeeded()
        capture(page, layout, "33-ai-chat-answer")

        if (layout == DocumentationLayout.DESKTOP) {
            page.getByLabel("New conversation").click()
            messageInput.fill("Show a chart of spending this month")
            page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Send message")).click()
        } else {
            page.getByLabel("Select conversation").click()
            page.getByRole(AriaRole.MENUITEMRADIO, Page.GetByRoleOptions().setName("Monthly spending review")).click()
        }
        val chartHeading = page.getByRole(
            AriaRole.HEADING,
            Page.GetByRoleOptions().setName("Expenses by category"),
        )
        assertThat(chartHeading).isVisible()
        assertThat(page.getByText(Pattern.compile("360 tokens$"))).isVisible()
        chartHeading.scrollIntoViewIfNeeded()
        capture(page, layout, "35-ai-chat-chart")

        page.getByLabel("Maximize Expenses by category chart").click()
        val chartDialog = page.getByRole(
            AriaRole.DIALOG,
            Page.GetByRoleOptions().setName("Expenses by category chart"),
        )
        assertThat(chartDialog).isVisible()
        page.mouse().move(1.0, 1.0)
        capture(page, layout, "36-ai-chat-chart-fullscreen")
        chartDialog.getByLabel("Close Expenses by category chart").click()
        assertThat(chartDialog).not().isVisible()

        page.getByRole(
            AriaRole.BUTTON,
            Page.GetByRoleOptions().setName(Pattern.compile("^Context 80% full")),
        ).click()
        assertThat(page.getByText("Context 80% full", Page.GetByTextOptions().setExact(true))).isVisible()
        capture(page, layout, "37-ai-chat-context")
        page.keyboard().press("Escape")

        page.getByLabel("Select conversation").click()
        assertThat(page.getByRole(AriaRole.MENUITEMRADIO, Page.GetByRoleOptions().setName("Monthly spending review")))
            .isVisible()
        assertThat(page.getByRole(AriaRole.MENUITEMRADIO, Page.GetByRoleOptions().setName("Financial overview")))
            .isVisible()
        capture(page, layout, "38-ai-chat-conversations")
        page.keyboard().press("Escape")

        val completedTurnCount = page.locator(".ai-chat-turn-metrics").count()
        messageInput.fill("Change topic to compare net worth over time")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Send message")).click()
        val recommendation = page.getByRole(AriaRole.ALERT)
        assertThat(recommendation).containsText("This looks like a different topic")
        assertThat(recommendation.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Continue in a new chat")))
            .isVisible()
        assertThat(recommendation.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Continue here")))
            .isVisible()
        capture(page, layout, "39-ai-chat-topic-change")
        recommendation.getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Continue here")).click()
        assertThat(recommendation).not().isVisible()
        assertThat(page.locator(".ai-chat-turn-metrics")).hasCount(completedTurnCount + 1)

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        assertThat(page.getByRole(AriaRole.MENUITEM, Page.GetByRoleOptions().setName("Settings"))).isVisible()
        capture(page, layout, "34-account-menu")
        page.keyboard().press("Escape")

        page.navigate(server.url.toString() + "/settings")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Tracking accounts"))).isVisible()
        capture(page, layout, "12-settings-accounts")

        page.navigate(server.url.toString() + "/settings?tab=expense-categories")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Expense categories"))).isVisible()
        capture(page, layout, "13-settings-expense-categories")

        page.navigate(server.url.toString() + "/settings?tab=income-categories")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Income categories"))).isVisible()
        capture(page, layout, "14-settings-income-categories")

        page.navigate(server.url.toString() + "/settings?tab=import")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Toshl").setExact(true))).isVisible()
        capture(page, layout, "15-settings-toshl-import")

        page.navigate(server.url.toString() + "/settings/accounts/${fixture.tourFund.id}/adjustments")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Adjustments — Tour fund"))).isVisible()
        capture(page, layout, "16-account-adjustments")

        page.navigate(server.url.toString() + "/settings/accounts/${fixture.tourFund.id}/merge")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Merge Tour fund"))).isVisible()
        capture(page, layout, "17-account-merge")

        page.navigate(server.url.toString() + "/settings/expense-categories/${fixture.guitarGear.id}/merge")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Merge Guitar gear"))).isVisible()
        capture(page, layout, "18-category-merge")

        page.navigate(server.url.toString() + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("My profile"))).isVisible()
        capture(page, layout, "19-profile-security")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Create link")).click()
        assertThat(page.getByAltText("Sign in link QR code")).isVisible()
        page.getByLabel("Sign in link").scrollIntoViewIfNeeded()
        capture(page, layout, "20-profile-sign-in-link")

        authenticate(page, testAuthTokens.issueToken(fixture.admin.username, UserType.ADMIN))
        page.navigate(server.url.toString() + "/user-management")
        assertThat(page.getByRole(AriaRole.GRID, Page.GetByRoleOptions().setName("Users"))).isVisible()
        capture(page, layout, "21-user-management")

        page.navigate(server.url.toString() + "/user-management/create")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Create user"))).isVisible()
        page.getByLabel("Username").fill("tour.manager")
        capture(page, layout, "22-create-user")

        page.navigate(server.url.toString() + "/user-management/${fixture.inactiveDrummer.id}")
        assertThat(page.getByRole(AriaRole.ALERT)).containsText("Activation required")
        capture(page, layout, "23-edit-inactive-user")
    }

    private fun createGuitaristBudgetFixture(): DocumentationFixture {
        val musician = saveUser("maya.riff", UserType.USER)
        val admin = saveUser("admin", UserType.ADMIN)
        saveUser("amp.tech", UserType.USER)
        saveUser("bassline", UserType.USER)
        val inactiveDrummer = saveUser("drummer", UserType.USER, active = false)
        saveUser("keys.and.synths", UserType.USER)
        saveUser("sound.engineer", UserType.USER, active = false)
        userActivationTokenRepository.save(
            UserActivationToken(
                userId = inactiveDrummer.id!!,
                token = "documentation-activation-token",
                expiresAt = Instant.parse("2099-06-15T08:00:00Z"),
            ),
        )

        val everyday = saveAccount(musician, "Everyday", "AUD", 125_000, isDefault = true)
        val tourFund = saveAccount(musician, "Tour fund", "AUD", 250_000)
        val europeanTour = saveAccount(musician, "European tour", "EUR", 80_000)
        saveAccount(musician, "Cash tin", "AUD", 15_000, archived = true)

        val guitarGear = saveExpenseCategory(musician, "Guitar gear")
        val studioHire = saveExpenseCategory(musician, "Studio hire")
        val travel = saveExpenseCategory(musician, "Tour travel")
        val promotion = saveExpenseCategory(musician, "Promotion")
        val software = saveExpenseCategory(musician, "Music software")
        val insurance = saveExpenseCategory(musician, "Insurance")
        val webHosting = saveExpenseCategory(musician, "Web hosting")
        val equipmentHire = saveExpenseCategory(musician, "Equipment hire")
        val meals = saveExpenseCategory(musician, "Meals")
        val memberships = saveExpenseCategory(musician, "Memberships")
        saveExpenseCategory(musician, "Old rehearsal costs", archived = true)

        val gigFees = saveIncomeCategory(musician, "Gig fees")
        val teaching = saveIncomeCategory(musician, "Guitar lessons")
        val royalties = saveIncomeCategory(musician, "Royalties")
        val merch = saveIncomeCategory(musician, "Merch sales")
        saveIncomeCategory(musician, "Old sponsorship", archived = true)

        val historicalIncomeAmounts = listOf(
            68_000L, 92_000L, 74_000L, 115_000L, 79_000L, 104_000L, 88_000L, 128_000L, 81_000L, 109_000L, 96_000L,
        )
        val historicalExpenseAmounts = listOf(
            42_000L, 101_000L, 68_000L, 47_000L, 93_000L, 56_000L, 104_000L, 62_000L, 99_000L, 77_000L, 58_000L,
        )
        val historicalIncomeCategories = listOf(gigFees, teaching, royalties, merch)
        val historicalExpenseCategories = listOf(studioHire, travel, promotion, guitarGear)
        historicalIncomeAmounts.zip(historicalExpenseAmounts).forEachIndexed { index, (incomeAmount, expenseAmount) ->
            val month = today.minusMonths((11 - index).toLong())
            saveTransaction(
                musician,
                if (index % 3 == 0) tourFund else everyday,
                historicalIncomeCategories[index % historicalIncomeCategories.size],
                TransactionType.INCOME,
                month.withDayOfMonth(8),
                incomeAmount,
                "Live shows, lessons, and music sales",
            )
            saveTransaction(
                musician,
                if (index % 4 == 0) tourFund else everyday,
                historicalExpenseCategories[index % historicalExpenseCategories.size],
                TransactionType.EXPENSE,
                month.withDayOfMonth(20),
                expenseAmount,
                "Recording, touring, and promotion costs",
            )
        }

        saveTransaction(musician, everyday, gigFees, TransactionType.INCOME, today, 75_000, "Friday headline set — The Voltage Room")
        saveTransaction(musician, everyday, teaching, TransactionType.INCOME, today.minusDays(2), 32_000, "Four private guitar lessons")
        saveTransaction(musician, everyday, royalties, TransactionType.INCOME, today.minusDays(8), 18_345, "Streaming and radio royalties")
        saveTransaction(musician, tourFund, merch, TransactionType.INCOME, today.plusDays(14), 42_500, "Limited-edition tour shirts")

        saveTransaction(musician, everyday, guitarGear, TransactionType.EXPENSE, today, 2_899, "Strings, picks, and a quick setup")
        saveTransaction(musician, everyday, studioHire, TransactionType.EXPENSE, today.minusDays(1), 8_500, "Evening rehearsal with the full band")
        saveTransaction(musician, tourFund, travel, TransactionType.EXPENSE, today.minusDays(4), 12_900, "Van fuel for the coastal run")
        saveTransaction(musician, everyday, promotion, TransactionType.EXPENSE, today.minusDays(6), 4_500, "Poster printing and promoted posts")
        saveTransaction(musician, everyday, insurance, TransactionType.EXPENSE, today.minusDays(3), 2_700, "Instrument insurance")
        saveTransaction(musician, everyday, webHosting, TransactionType.EXPENSE, today.minusDays(5), 1_900, "Band website hosting")
        saveTransaction(musician, tourFund, equipmentHire, TransactionType.EXPENSE, today.minusDays(7), 1_600, "Backline hire")
        saveTransaction(musician, everyday, meals, TransactionType.EXPENSE, today.minusDays(9), 1_300, "Rehearsal dinner")
        saveTransaction(musician, everyday, memberships, TransactionType.EXPENSE, today.minusDays(10), 900, "Industry membership")

        dashboardChartPresetRepository.save(
            DashboardChartPreset(
                userId = musician.id!!,
                name = "Everyday spending",
                transactionType = TransactionType.EXPENSE,
                categoryFilterMode = DashboardChartFilterMode.EXCLUDE,
                categoryIds = listOf(software.id!!),
                accountFilterMode = DashboardChartFilterMode.INCLUDE,
                accountIds = emptyList(),
                granularity = TransactionTimeSeriesGranularity.AUTO,
                isActive = true,
            ),
        )

        val softwareRule = recurringTransactionRuleRepository.save(
            RecurringTransactionRule(
                userId = musician.id!!,
                transactionType = TransactionType.EXPENSE,
                trackingAccountId = everyday.id!!,
                categoryId = software.id!!,
                startDate = today,
                endDate = today.plusMonths(3),
                recurrenceFrequency = 1,
                recurrenceInterval = RecurrenceInterval.MONTH,
                status = RecurringTransactionRuleStatus.ACTIVE,
                generatedUntil = today.plusMonths(1),
                amountMinor = 2_999,
                notes = "Amp simulator subscription",
            ),
        )
        saveTransaction(
            musician,
            everyday,
            software,
            TransactionType.EXPENSE,
            today,
            2_999,
            "Amp simulator subscription",
            softwareRule,
        )
        saveTransaction(
            musician,
            everyday,
            software,
            TransactionType.EXPENSE,
            today.plusMonths(1),
            2_999,
            "Amp simulator subscription",
            softwareRule,
        )

        fundsTransferRepository.save(
            FundsTransfer(
                userId = musician.id!!,
                sourceAccountId = everyday.id!!,
                targetAccountId = tourFund.id!!,
                sourceAmountMinor = 30_000,
                targetAmountMinor = 30_000,
                date = today.minusDays(3),
            ),
        )
        fundsTransferRepository.save(
            FundsTransfer(
                userId = musician.id!!,
                sourceAccountId = everyday.id!!,
                targetAccountId = europeanTour.id!!,
                sourceAmountMinor = 35_000,
                targetAmountMinor = 21_000,
                date = today.minusDays(5),
            ),
        )
        accountAdjustmentRepository.save(
            AccountAdjustment(
                userId = musician.id!!,
                trackingAccountId = tourFund.id!!,
                adjustmentAmountMinor = 12_500,
                date = today.minusDays(7),
            ),
        )
        accountAdjustmentRepository.save(
            AccountAdjustment(
                userId = musician.id!!,
                trackingAccountId = tourFund.id!!,
                adjustmentAmountMinor = -4_000,
                date = today.minusDays(2),
            ),
        )

        return DocumentationFixture(
            musician = musician,
            admin = admin,
            inactiveDrummer = inactiveDrummer,
            tourFund = tourFund,
            guitarGear = guitarGear,
        )
    }

    private fun saveUser(username: String, type: UserType, active: Boolean = true): User = userRepository.save(
        User(
            username = username,
            passwordHash = passwordHasher.hash("stage-door-password"),
            type = type,
            active = active,
        ),
    )

    private fun saveAccount(
        user: User,
        name: String,
        currency: String,
        initialBalanceMinor: Long,
        isDefault: Boolean = false,
        archived: Boolean = false,
    ): TrackingAccount = trackingAccountRepository.save(
        TrackingAccount(
            userId = user.id!!,
            name = name,
            currency = currency,
            initialBalanceMinor = initialBalanceMinor,
            isDefault = isDefault,
            archived = archived,
        ),
    )

    private fun saveExpenseCategory(user: User, name: String, archived: Boolean = false): ExpenseCategory =
        expenseCategoryRepository.save(ExpenseCategory(userId = user.id!!, name = name, archived = archived))

    private fun saveIncomeCategory(user: User, name: String, archived: Boolean = false): IncomeCategory =
        incomeCategoryRepository.save(IncomeCategory(userId = user.id!!, name = name, archived = archived))

    private fun saveTransaction(
        user: User,
        account: TrackingAccount,
        category: Any,
        type: TransactionType,
        date: LocalDate,
        amountMinor: Long,
        notes: String,
        recurringRule: RecurringTransactionRule? = null,
    ): Transaction = transactionRepository.save(
        Transaction(
            userId = user.id!!,
            type = type,
            trackingAccountId = account.id!!,
            categoryId = when (category) {
                is ExpenseCategory -> category.id!!
                is IncomeCategory -> category.id!!
                else -> error("Unsupported documentation category")
            },
            date = date,
            amountMinor = amountMinor,
            defaultCurrencyAmountMinor = amountMinor,
            defaultCurrency = "AUD",
            notes = notes,
            recurringRuleId = recurringRule?.id,
            recurringInstanceDate = recurringRule?.let { date },
        ),
    )

    private fun selectDropdown(page: Page, label: String, option: String) {
        page.getByLabel(label).click()
        page.locator(".searchable-dropdown-popover")
            .getByText(option, Locator.GetByTextOptions().setExact(true))
            .click()
    }

    private fun clearAuthentication(page: Page) {
        if (page.url().startsWith(server.url.toString())) {
            page.evaluate("window.localStorage.clear(); window.sessionStorage.clear();")
        }
    }

    private fun authenticate(page: Page, token: String) {
        page.evaluate(
            """
                token => {
                    window.localStorage.setItem('renalo.authToken', token);
                    window.sessionStorage.setItem('renalo.testStoredTokenSeeded', 'true');
                }
            """.trimIndent(),
            token,
        )
    }

    private fun capture(page: Page, layout: DocumentationLayout, name: String) {
        page.locator("body").waitFor()
        page.evaluate("document.fonts.ready")
        Files.createDirectories(screenshotRoot.resolve(layout.directory))
        page.screenshot(
            Page.ScreenshotOptions()
                .setPath(screenshotRoot.resolve(layout.directory).resolve("$name.png"))
                .setAnimations(ScreenshotAnimations.DISABLED)
                .setCaret(ScreenshotCaret.HIDE),
        )
    }

    @org.junit.jupiter.api.BeforeAll
    fun resetScreenshotDirectory() {
        if (Files.exists(screenshotRoot)) {
            Files.walk(screenshotRoot).use { paths ->
                paths.sorted(Comparator.reverseOrder()).forEach(Files::delete)
            }
        }
        Files.createDirectories(screenshotRoot)
    }

    private val today = TestTimeProvider.DEFAULT_DATE
    private val screenshotRoot: Path = Path.of("build", "documentation-screenshots")
}

private enum class DocumentationLayout(
    val directory: String,
    val width: Int,
    val height: Int,
) {
    DESKTOP("desktop", 1100, 875),
    MOBILE("mobile", 390, 844),
}

private data class DocumentationFixture(
    val musician: User,
    val admin: User,
    val inactiveDrummer: User,
    val tourFund: TrackingAccount,
    val guitarGear: ExpenseCategory,
)
