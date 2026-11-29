package io.orangebuffalo.renalo

import com.google.gson.JsonObject
import com.microsoft.playwright.CDPSession
import com.microsoft.playwright.Locator
import com.microsoft.playwright.Page
import com.microsoft.playwright.assertions.PlaywrightAssertions.assertThat
import com.microsoft.playwright.options.AriaRole
import io.kotest.matchers.shouldBe
import io.micronaut.context.annotation.Property
import io.micronaut.test.extensions.junit5.annotation.MicronautTest
import io.orangebuffalo.renalo.test.IntegrationTestSupport
import io.orangebuffalo.renalo.test.TestAuthTokens
import io.orangebuffalo.renalo.tracking.TrackingAccount
import io.orangebuffalo.renalo.tracking.TrackingAccountRepository
import io.orangebuffalo.renalo.tracking.ExpenseCategory
import io.orangebuffalo.renalo.tracking.ExpenseCategoryRepository
import io.orangebuffalo.renalo.tracking.IncomeCategory
import io.orangebuffalo.renalo.tracking.IncomeCategoryRepository
import io.orangebuffalo.renalo.user.PasswordHasher
import io.orangebuffalo.renalo.user.User
import io.orangebuffalo.renalo.user.UserRepository
import io.orangebuffalo.renalo.user.UserType
import jakarta.inject.Inject
import org.junit.jupiter.api.Test

@MicronautTest(transactional = false)
@Property(name = "micronaut.server.port", value = "-1")
class ProfilePagePlaywrightTest : IntegrationTestSupport() {
    @Inject
    lateinit var userRepository: UserRepository

    @Inject
    lateinit var passwordHasher: PasswordHasher

    @Inject
    lateinit var testAuthTokens: TestAuthTokens

    @Test
    fun preparesAllOfflineEntryFormsFromProfile(
        page: Page,
        accounts: TrackingAccountRepository,
        expenses: ExpenseCategoryRepository,
        incomes: IncomeCategoryRepository,
    ) {
        val owner = saveUser("alice", "password", UserType.USER).id!!
        accounts.save(TrackingAccount(userId = owner, name = "Wallet", currency = "AUD", initialBalanceMinor = 0, isDefault = true))
        accounts.save(TrackingAccount(userId = owner, name = "Savings", currency = "AUD", initialBalanceMinor = 0, isDefault = false))
        expenses.save(ExpenseCategory(userId = owner, name = "Groceries"))
        incomes.save(IncomeCategory(userId = owner, name = "Salary"))
        setStoredToken(page, api().login("alice", "password"))
        val origin = "http://localhost:${server.port}"
        page.navigate("$origin/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("My profile"))).isVisible()
        page.waitForFunction(
            "async () => !!navigator.serviceWorker.controller && (await (await caches.open('renalo-entry-options-v1:$owner')).keys()).length === 3",
        )

        page.context().setOffline(true)
        try {
            for ((route, label, option) in listOf(
                Triple("expenses", "Expense category", "Groceries"),
                Triple("incomes", "Income category", "Salary"),
            )) {
                page.navigate("$origin/$route/create")
                assertThat(page.locator("form").getByLabel("Account")).containsText("Wallet")
                page.getByLabel(label, Page.GetByLabelOptions().setExact(true)).click()
                assertThat(page.locator(".searchable-dropdown-popover").getByText(option)).isVisible()
            }
            page.navigate("$origin/transfers/create")
            assertThat(page.getByLabel("Source account")).containsText("Wallet")
            assertThat(page.getByLabel("Target account")).containsText("Savings")
        } finally {
            page.context().setOffline(false)
        }
    }

    @Test
    fun changesPasswordFromProfilePage(page: Page) {
        saveUser("alice", "old-password", UserType.USER)

        page.navigate(server.url.toString() + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("old-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(server.url.toString() + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("My profile"))).isVisible()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Change password"))).isVisible()

        page.locator("input[name='currentPassword']").fill("old-password")
        page.locator("input[name='newPassword']").fill("new-password")
        page.locator("input[name='newPasswordConfirmation']").fill("new-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Change password")).click()

        assertThat(page.getByRole(AriaRole.ALERT)).containsText("Password changed")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("new-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()

        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()
    }

    @Test
    fun showsValidationErrorsForPasswordChange(page: Page) {
        saveUser("alice", "old-password", UserType.USER)
        setStoredToken(page, testAuthTokens.issueToken("alice", UserType.USER))

        page.navigate(server.url.toString() + "/profile")

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Change password")).click()
        assertThat(page.getByText("Enter your current password.")).isVisible()
        assertRequiredLabel(page, "Current password")
        assertRequiredLabel(page, "New password")
        assertRequiredLabel(page, "Confirm new password")

        page.locator("input[name='currentPassword']").fill("old-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Change password")).click()

        assertThat(page.getByText("Enter a new password.")).isVisible()

        page.locator("input[name='currentPassword']").fill("old-password")
        page.locator("input[name='newPassword']").fill("new-password")
        page.locator("input[name='newPasswordConfirmation']").fill("different-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Change password")).click()

        assertThat(page.getByText("Passwords must match.")).isVisible()

        page.locator("input[name='currentPassword']").fill("wrong-password")
        page.locator("input[name='newPassword']").fill("new-password")
        page.locator("input[name='newPasswordConfirmation']").fill("new-password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Change password")).click()

        assertThat(page.getByText("Current password is incorrect.")).isVisible()
    }

    @Test
    fun togglesPasskeyRefreshTokenSetting(page: Page) {
        saveUser("alice", "password", UserType.USER)

        page.navigate(server.url.toString() + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(server.url.toString() + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Passkeys"))).isVisible()

        assertThat(page.getByText("Once signed in, your session stays active for longer.")).isVisible()
        assertThat(
            page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Reduce session duration")),
        ).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Reduce session duration")).click()
        assertThat(page.getByText("Once signed in, your session will be short-lived.")).isVisible()
        assertThat(
            page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Extend session duration")),
        ).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Extend session duration")).click()
        assertThat(page.getByText("Once signed in, your session stays active for longer.")).isVisible()
        assertThat(
            page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Reduce session duration")),
        ).isVisible()
    }

    @Test
    fun doesNotIssueRememberMeCookieWhenPasskeyRefreshTokenIsDisabled(page: Page) {
        saveUser("alice", "password", UserType.USER)
        installVirtualAuthenticator(page)
        val baseUrl = "http://localhost:${server.port}"

        page.navigate(baseUrl + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Passkeys"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Add passkey")).click()
        assertThat(page.getByText("Chrome on Linux")).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Reduce session duration")).click()
        assertThat(page.getByText("Once signed in, your session will be short-lived.")).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in with passkey")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        val cookies = page.context().cookies()
        cookies.any { it.name == "renalo.rememberMe" }.shouldBe(false)
    }

    @Test
    fun issuesRememberMeCookieWhenPasskeyRefreshTokenIsEnabled(page: Page) {
        saveUser("alice", "password", UserType.USER)
        installVirtualAuthenticator(page)
        val baseUrl = "http://localhost:${server.port}"

        page.navigate(baseUrl + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Passkeys"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Add passkey")).click()
        assertThat(page.getByText("Chrome on Linux")).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in with passkey")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        val cookies = page.context().cookies()
        cookies.any { it.name == "renalo.rememberMe" }.shouldBe(true)
    }

    @Test
    fun registersAndUsesPasskey(page: Page) {
        saveUser("alice", "password", UserType.USER)
        installVirtualAuthenticator(page)
        val baseUrl = "http://localhost:${server.port}"

        page.navigate(baseUrl + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Passkeys"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Add passkey")).click()
        assertThat(page.getByText("Chrome on Linux")).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in with passkey")).click()

        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()
    }

    @Test
    fun disablesPasswordSignInAndResetsItWhenLastPasskeyIsRemoved(page: Page) {
        saveUser("alice", "password", UserType.USER)
        installVirtualAuthenticator(page)
        val baseUrl = "http://localhost:${server.port}"

        page.navigate(baseUrl + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        val disablePasswordButton = page.getByRole(
            AriaRole.BUTTON,
            Page.GetByRoleOptions().setName("Disable password sign-in"),
        )
        assertThat(disablePasswordButton).isDisabled()
        page.locator(".profile-disable-password-wrapper").getAttribute("title").shouldBe(
            "Set up at least one passkey before disabling password sign-in.",
        )

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Add passkey")).click()
        assertThat(page.getByText("Chrome on Linux")).isVisible()

        assertThat(disablePasswordButton).isEnabled()
        disablePasswordButton.click()
        assertThat(page.getByRole(AriaRole.DIALOG)).containsText("If you disable password sign-in")
        page.getByRole(AriaRole.DIALOG)
            .getByRole(AriaRole.BUTTON, Locator.GetByRoleOptions().setName("Disable password sign-in"))
            .click()

        assertThat(page.getByRole(AriaRole.ALERT)).containsText("Password sign-in is disabled")
        assertThat(page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Enable password login"))).isVisible()
        assertThat(page.locator("input[name='currentPassword']"))
            .isHidden()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByText("Password sign-in is disabled for this account. Use a passkey instead.")).isVisible()

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in with passkey")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Remove")).click()
        assertThat(page.locator("input[name='currentPassword']"))
            .isVisible()
        assertThat(disablePasswordButton).isDisabled()
    }

    @Test
    fun createsSignInLinkAndUsesItToOpenProfile(page: Page) {
        saveUser("alice", "password", UserType.USER)
        val baseUrl = server.url.toString()

        page.navigate(baseUrl + "/")
        page.getByLabel("Username").fill("alice")
        page.getByRole(AriaRole.TEXTBOX, Page.GetByRoleOptions().setName("Password")).fill("password")
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign in").setExact(true)).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Dashboard"))).isVisible()

        page.navigate(baseUrl + "/profile")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Create sign in link"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Create link")).click()
        val linkInput = page.getByLabel("Sign in link")
        assertThat(linkInput).isVisible()
        val qrCode = page.getByAltText("Sign in link QR code")
        assertThat(qrCode).isVisible()
        linkInput.scrollIntoViewIfNeeded()
        qrCode.scrollIntoViewIfNeeded()
        val generatedLink = linkInput.inputValue()
        generatedLink.contains("/sign-in-link?token=").shouldBe(true)

        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Open account menu")).click()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Sign out")).click()
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()

        val localLink = baseUrl + "/sign-in-link?token=" + generatedLink.substringAfter("token=")
        page.navigate(localLink)

        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("My profile"))).isVisible()
        val passkeySetupPrompt = page.getByRole(AriaRole.ALERT)
        passkeySetupPrompt.scrollIntoViewIfNeeded()
        assertThat(passkeySetupPrompt).containsText("Set up a passkey on this device")
    }

    @Test
    fun showsLoginErrorForInvalidSignInLink(page: Page) {
        page.navigate(server.url.toString() + "/sign-in-link?token=missing")

        page.waitForURL("**/?signInLinkInvalid=true")
        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Sign in to Renalo"))).isVisible()
        assertThat(page.getByRole(AriaRole.ALERT)).containsText("Sign in link is invalid")
    }

    @Test
    fun keepsProfilePanelsWithinMobileViewport(page: Page) {
        saveUser("alice", "password", UserType.USER)
        page.setViewportSize(390, 844)
        setStoredToken(page, testAuthTokens.issueToken("alice", UserType.USER))

        page.navigate(server.url.toString() + "/profile")

        assertThat(page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("My profile"))).isVisible()
        page.getByRole(AriaRole.BUTTON, Page.GetByRoleOptions().setName("Create link")).click()
        assertThat(page.getByLabel("Sign in link")).isVisible()
        page.getByRole(AriaRole.HEADING, Page.GetByRoleOptions().setName("Passkeys")).scrollIntoViewIfNeeded()

        val overflowingPanelCount = page.locator(".profile-panel").evaluateAll(
            "panels => panels.filter(panel => panel.getBoundingClientRect().right > window.innerWidth || panel.scrollWidth > panel.clientWidth + 1).length",
        ) as Int
        overflowingPanelCount.shouldBe(0)
    }

    private fun saveUser(username: String, password: String, type: UserType): User {
        return userRepository.save(User(username = username, passwordHash = passwordHasher.hash(password), type = type))
    }

    private fun assertRequiredLabel(page: Page, label: String) {
        assertThat(
            page.locator("label")
                .filter(Locator.FilterOptions().setHasText(label))
                .first()
                .locator("span")
                .filter(Locator.FilterOptions().setHasText("*")),
        ).isVisible()
    }

    private fun installVirtualAuthenticator(page: Page): CDPSession {
        val cdpSession = page.context().newCDPSession(page)
        cdpSession.send("WebAuthn.enable")
        cdpSession.send(
            "WebAuthn.addVirtualAuthenticator",
            JsonObject().apply {
                add(
                    "options",
                    JsonObject().apply {
                        addProperty("protocol", "ctap2")
                        addProperty("transport", "internal")
                        addProperty("hasResidentKey", true)
                        addProperty("hasUserVerification", true)
                        addProperty("isUserVerified", true)
                        addProperty("automaticPresenceSimulation", true)
                    },
                )
            },
        )
        return cdpSession
    }
}
