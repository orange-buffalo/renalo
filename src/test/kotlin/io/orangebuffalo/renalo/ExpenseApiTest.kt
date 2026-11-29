package io.orangebuffalo.renalo

import io.kotest.assertions.json.shouldEqualJson
import io.kotest.matchers.collections.shouldContainExactly
import io.kotest.matchers.shouldBe
import io.micronaut.context.annotation.Property
import io.micronaut.test.extensions.junit5.annotation.MicronautTest
import io.orangebuffalo.renalo.recurrence.RecurrenceInterval
import io.orangebuffalo.renalo.test.IntegrationTestSupport
import io.orangebuffalo.renalo.tracking.DefaultCurrencyConversionSource
import io.orangebuffalo.renalo.test.TestTimeProvider
import io.orangebuffalo.renalo.tracking.Transaction
import io.orangebuffalo.renalo.tracking.TransactionType
import io.orangebuffalo.renalo.tracking.ExpenseCategory
import io.orangebuffalo.renalo.tracking.ExpenseCategoryRepository
import io.orangebuffalo.renalo.tracking.TransactionRepository
import io.orangebuffalo.renalo.tracking.RecurringTransactionRule
import io.orangebuffalo.renalo.tracking.RecurringTransactionRuleRepository
import io.orangebuffalo.renalo.tracking.RecurringTransactionRuleStatus
import io.orangebuffalo.renalo.tracking.RecurringTransactionGenerationService
import io.orangebuffalo.renalo.tracking.RecurringTransactionSkip
import io.orangebuffalo.renalo.tracking.RecurringTransactionSkipRepository
import io.orangebuffalo.renalo.tracking.TrackingAccount
import io.orangebuffalo.renalo.tracking.TrackingAccountRepository
import io.orangebuffalo.renalo.user.PasswordHasher
import io.orangebuffalo.renalo.user.User
import io.orangebuffalo.renalo.user.UserRepository
import io.orangebuffalo.renalo.user.UserType
import jakarta.inject.Inject
import org.junit.jupiter.api.Test
import java.time.LocalDate

@MicronautTest(transactional = false)
@Property(name = "micronaut.server.port", value = "-1")
class ExpenseApiTest : IntegrationTestSupport() {
    @Inject
    lateinit var userRepository: UserRepository

    @Inject
    lateinit var trackingAccountRepository: TrackingAccountRepository

    @Inject
    lateinit var expenseCategoryRepository: ExpenseCategoryRepository

    @Inject
    lateinit var expenseRepository: TransactionRepository

    @Inject
    lateinit var recurringExpenseRuleRepository: RecurringTransactionRuleRepository

    @Inject
    lateinit var recurringExpenseSkipRepository: RecurringTransactionSkipRepository

    @Inject
    lateinit var recurringExpenseGenerationService: RecurringTransactionGenerationService

    @Inject
    lateinit var passwordHasher: PasswordHasher

    @Test
    fun deduplicatesDeviceWritesAndRejectsMismatchedOwnerOrPayload() {
        val alice = saveUser("alice", UserType.USER)
        val bob = saveUser("bob", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Groceries")
        val path = "/api/tracking/transactions/EXPENSE"
        val token = api().login("alice", "password")
        val key = "${alice.id}:${java.util.UUID.randomUUID()}"
        val body = expenseJson(account, category, "2026-06-15", 1234, "Milk")
        fun post(data: String = body, ownerToken: String = token) =
            api().postJson(path, data, ownerToken, operationKey = key)
        post(ownerToken = api().login(bob.username, "password")).statusCode().shouldBe(400)
        post(body.replace("1234", "-1")).statusCode().shouldBe(400)
        val saved = post()
        saved.statusCode().shouldBe(201)
        post().statusCode().shouldBe(204)
        post(body.replace("Milk", "Other")).statusCode().shouldBe(409)
        val id = expenseRepository.findByUserIdAndTypeOrderByDateDesc(alice.id!!, TransactionType.EXPENSE).single().id
        saved.body().shouldEqualJson("""
            {"id":$id,"trackingAccount":{"id":${account.id},"name":"Main","currency":"AUD"},
             "category":{"id":${category.id},"name":"Groceries"},"date":"2026-06-15","amountMinor":1234,"notes":"Milk"}
        """)
    }

    @Test
    fun requiresRegularUserForExpenses() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Groceries")
        saveUser("admin", UserType.ADMIN)
        val userToken = api().login("alice", "password")
        val adminToken = api().login("admin", "password")
        val body = expenseJson(account, category, "2026-06-15", 1234, "Milk")

        api().get("/api/tracking/transactions/EXPENSE", null).statusCode().shouldBe(401)
        api().get("/api/tracking/transactions/EXPENSE", adminToken).statusCode().shouldBe(403)
        api().postJson("/api/tracking/transactions/EXPENSE", body, null).statusCode().shouldBe(401)
        api().postJson("/api/tracking/transactions/EXPENSE", body, adminToken).statusCode().shouldBe(403)
        api().get("/api/tracking/transactions/EXPENSE", userToken).statusCode().shouldBe(200)
    }

    @Test
    fun listsOnlyCurrentUsersExpensesWithAccountCurrencyAndCategory() {
        val alice = saveUser("alice", UserType.USER)
        val bob = saveUser("bob", UserType.USER)
        val account = saveAccount(alice, "Everyday", "AUD")
        val category = saveCategory(alice, "Groceries")
        val older = saveExpense(alice, account, category, "2026-06-14", 1200, "Bread")
        val newer = saveExpense(alice, account, category, "2026-06-15", 3400, null)
        val recurringRule = saveRecurringRule(alice, account, category, "2026-06-16", "2026-07-01")
        val recurring = saveExpense(
            alice,
            account,
            category,
            "2026-06-16",
            5600,
            "Rent",
            recurringRuleId = recurringRule.id,
            recurringInstanceDate = "2026-06-16",
        )
        saveExpense(bob, saveAccount(bob, "Bob account", "USD"), saveCategory(bob, "Bob category"), "2026-06-16", 999, "Hidden")

        val response = api().get("/api/tracking/transactions/EXPENSE", api().login("alice", "password"))

        response.statusCode().shouldBe(200)
        response.body().shouldEqualJson(
            """
                [
                  {
                    "id": ${recurring.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-16",
                    "amountMinor": 5600,
                    "notes": "Rent",
                    "recurrence": {
                      "ruleId": ${recurringRule.id},
                      "startDate": "2026-06-16",
                      "endDate": "2026-07-01",
                      "instanceDate": "2026-06-16",
                      "description": "Repeats weekly until 1 Jul 2026"
                    }
                  },
                  {
                    "id": ${newer.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-15",
                    "amountMinor": 3400
                  },
                  {
                    "id": ${older.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-14",
                    "amountMinor": 1200,
                    "notes": "Bread"
                  }
                ]
            """.trimIndent(),
        )
    }

    @Test
    fun filtersExpensesByInclusiveDateRange() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Everyday", "AUD")
        val category = saveCategory(alice, "Groceries")
        saveExpense(alice, account, category, "2026-05-31", 1100, "Previous")
        val first = saveExpense(alice, account, category, "2026-06-01", 1200, "First")
        val middle = saveExpense(alice, account, category, "2026-06-15", 3400, "Middle")
        val last = saveExpense(alice, account, category, "2026-06-30", 5600, "Last")
        saveExpense(alice, account, category, "2026-07-01", 7800, "Next")
        val token = api().login("alice", "password")

        val response = api().get("/api/tracking/transactions/EXPENSE?from=2026-06-01&to=2026-06-30", token)

        response.statusCode().shouldBe(200)
        response.body().shouldEqualJson(
            """
                [
                  {
                    "id": ${last.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-30",
                    "amountMinor": 5600,
                    "notes": "Last"
                  },
                  {
                    "id": ${middle.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-15",
                    "amountMinor": 3400,
                    "notes": "Middle"
                  },
                  {
                    "id": ${first.id},
                    "trackingAccount": {
                      "id": ${account.id},
                      "name": "Everyday",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${category.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-01",
                    "amountMinor": 1200,
                    "notes": "First"
                  }
                ]
            """.trimIndent(),
        )
    }

    @Test
    fun rejectsInvalidExpenseDateFilters() {
        val alice = saveUser("alice", UserType.USER)
        val token = api().login("alice", "password")

        api().get("/api/tracking/transactions/EXPENSE?from=2026-06-01", token).statusCode().shouldBe(400)
        api().get("/api/tracking/transactions/EXPENSE?to=2026-06-30", token).statusCode().shouldBe(400)
        api().get("/api/tracking/transactions/EXPENSE?from=2026-07-01&to=2026-06-30", token).statusCode().shouldBe(400)
    }

    @Test
    fun filtersExpensesByCategoryAccountAndNotesTokens() {
        val alice = saveUser("alice", UserType.USER)
        val main = saveAccount(alice, "Main", "AUD")
        val savings = saveAccount(alice, "Savings", "AUD")
        val groceries = saveCategory(alice, "Groceries")
        val rent = saveCategory(alice, "Rent")
        val matching = saveExpense(alice, main, groceries, "2026-06-15", 1200, "Coffee beans weekly")
        saveExpense(alice, savings, groceries, "2026-06-16", 3400, "Coffee beans weekly")
        saveExpense(alice, main, rent, "2026-06-17", 5600, "Coffee beans weekly")
        saveExpense(alice, main, groceries, "2026-06-18", 7800, "Coffee only")
        val token = api().login("alice", "password")

        val response = api().get(
            "/api/tracking/transactions/EXPENSE?categoryIds=${groceries.id}&accountIds=${main.id}&notes=coffee%20beans",
            token,
        )

        response.statusCode().shouldBe(200)
        response.body().shouldEqualJson(
            """
                [
                  {
                    "id": ${matching.id},
                    "trackingAccount": {
                      "id": ${main.id},
                      "name": "Main",
                      "currency": "AUD"
                    },
                    "category": {
                      "id": ${groceries.id},
                      "name": "Groceries"
                    },
                    "date": "2026-06-15",
                    "amountMinor": 1200,
                    "notes": "Coffee beans weekly"
                  }
                ]
            """.trimIndent(),
        )
    }

    @Test
    fun rejectsInvalidSecondaryExpenseFilters() {
        val alice = saveUser("alice", UserType.USER)
        val token = api().login("alice", "password")

        api().get("/api/tracking/transactions/EXPENSE?categoryIds=abc", token).statusCode().shouldBe(400)
        api().get("/api/tracking/transactions/EXPENSE?accountIds=-1", token).statusCode().shouldBe(400)
    }

    @Test
    fun createsUpdatesAndDeletesExpenseForCurrentUser() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val savings = saveAccount(alice, "Savings", "EUR")
        val groceries = saveCategory(alice, "Groceries")
        val rent = saveCategory(alice, "Rent")
        val unrelatedIncome = expenseRepository.save(
            Transaction(
                userId = alice.id!!,
                type = TransactionType.INCOME,
                trackingAccountId = account.id!!,
                categoryId = 1,
                date = LocalDate.parse("2020-01-01"),
                amountMinor = 99,
            ),
        )
        val token = api().login("alice", "password")

        val createResponse = api().postJson(
            "/api/tracking/transactions/EXPENSE",
            expenseJson(account, groceries, "2026-06-15", 1234, " Milk "),
            token,
        )

        createResponse.statusCode().shouldBe(201)
        val expense = expenseRepository.findByUserIdAndTypeOrderByDateDesc(alice.id!!, TransactionType.EXPENSE).single()
        expense.defaultCurrencyAmountMinor.shouldBe(1_234)
        expense.defaultCurrency.shouldBe("AUD")
        expense.defaultCurrencyConversionSource.shouldBe(DefaultCurrencyConversionSource.SAME_CURRENCY)
        expense.defaultCurrencyConversionTransferId.shouldBe(null)
        expenseRepository.findById(unrelatedIncome.id!!).get().defaultCurrency.shouldBe(null)
        createResponse.body().shouldEqualJson(
            """
                {
                  "id": ${expense.id},
                  "trackingAccount": {
                    "id": ${account.id},
                    "name": "Main",
                    "currency": "AUD"
                  },
                  "category": {
                    "id": ${groceries.id},
                    "name": "Groceries"
                  },
                  "date": "2026-06-15",
                  "amountMinor": 1234,
                  "notes": "Milk"
                }
            """.trimIndent(),
        )

        val updateResponse = api().patchJson(
            "/api/tracking/transactions/EXPENSE/${expense.id}",
            expenseJson(savings, rent, "2026-06-16", 2000, null),
            token,
        )

        updateResponse.statusCode().shouldBe(200)
        updateResponse.body().shouldEqualJson(
            """
                {
                  "id": ${expense.id},
                  "trackingAccount": {
                    "id": ${savings.id},
                    "name": "Savings",
                    "currency": "EUR"
                  },
                  "category": {
                    "id": ${rent.id},
                    "name": "Rent"
                  },
                  "date": "2026-06-16",
                  "amountMinor": 2000
                }
            """.trimIndent(),
        )
        expenseRepository.findById(expense.id!!).get().apply {
            trackingAccountId.shouldBe(savings.id)
            defaultCurrencyAmountMinor.shouldBe(null)
            defaultCurrency.shouldBe("AUD")
            defaultCurrencyConversionSource.shouldBe(DefaultCurrencyConversionSource.UNAVAILABLE)
            defaultCurrencyConversionTransferId.shouldBe(null)
        }

        api().delete("/api/tracking/transactions/EXPENSE/${expense.id}", token).statusCode().shouldBe(204)
        expenseRepository.findById(expense.id!!).isPresent.shouldBe(false)
    }

    @Test
    fun createsRecurringExpenseAndImmediatelyGeneratesOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val token = api().login("alice", "password")

        val createResponse = api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(
                account = account,
                category = category,
                date = "2099-06-01",
                amountMinor = 1234,
                notes = " Rent ",
                frequency = 2,
                interval = "WEEK",
                endDate = "2099-06-29",
            ),
            token,
        )

        createResponse.statusCode().shouldBe(201)
        val rule = recurringExpenseRuleRepository.findAll().single()
        val firstExpense = expenseRepository.findByRecurringRuleIdAndRecurringInstanceDate(rule.id!!, LocalDate.parse("2099-06-01"))!!
        createResponse.body().shouldEqualJson(
            """
                {
                  "id": ${firstExpense.id},
                  "trackingAccount": {
                    "id": ${account.id},
                    "name": "Main",
                    "currency": "AUD"
                  },
                  "category": {
                    "id": ${category.id},
                    "name": "Rent"
                  },
                  "date": "2099-06-01",
                  "amountMinor": 1234,
                  "notes": "Rent",
                  "recurrence": {
                    "ruleId": ${rule.id},
                    "startDate": "2099-06-01",
                    "endDate": "2099-06-29",
                    "instanceDate": "2099-06-01",
                    "description": "Repeats every 2 weeks until 29 Jun 2099"
                  }
                }
            """.trimIndent(),
        )
        rule.userId.shouldBe(alice.id)
        rule.trackingAccountId.shouldBe(account.id)
        rule.categoryId.shouldBe(category.id)
        rule.startDate.shouldBe(LocalDate.parse("2099-06-01"))
        rule.endDate.shouldBe(LocalDate.parse("2099-06-29"))
        rule.recurrenceFrequency.shouldBe(2)
        rule.recurrenceInterval.name.shouldBe("WEEK")
        rule.amountMinor.shouldBe(1234)
        rule.notes.shouldBe("Rent")
        expenseRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(rule.id!!).map { it.recurringInstanceDate }
            .shouldContainExactly(
                LocalDate.parse("2099-06-01"),
                LocalDate.parse("2099-06-15"),
                LocalDate.parse("2099-06-29"),
            )
    }

    @Test
    fun createsInitialRecurringScheduleTypes() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "General")
        val token = api().login("alice", "password")

        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(account, category, "2099-06-01", 100, null, 1, "DAY", "2099-06-03"),
            token,
        ).statusCode().shouldBe(201)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(account, category, "2099-06-04", 100, null, 1, "WEEK", "2099-06-18"),
            token,
        ).statusCode().shouldBe(201)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(account, category, "2099-06-05", 100, null, 2, "WEEK", "2099-07-03"),
            token,
        ).statusCode().shouldBe(201)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(account, category, "2099-06-30", 100, null, 1, "MONTH", "2099-08-31"),
            token,
        ).statusCode().shouldBe(201)

        val rules = recurringExpenseRuleRepository.findAll().sortedBy { it.startDate }
        rules.map { it.recurrenceFrequency to it.recurrenceInterval.name }
            .shouldContainExactly(
                1 to "DAY",
                1 to "WEEK",
                2 to "WEEK",
                1 to "MONTH",
            )
        rules.map { rule ->
            expenseRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(rule.id!!)
                .map { it.recurringInstanceDate }
        }.shouldContainExactly(
            listOf(
                LocalDate.parse("2099-06-01"),
                LocalDate.parse("2099-06-02"),
                LocalDate.parse("2099-06-03"),
            ),
            listOf(
                LocalDate.parse("2099-06-04"),
                LocalDate.parse("2099-06-11"),
                LocalDate.parse("2099-06-18"),
            ),
            listOf(
                LocalDate.parse("2099-06-05"),
                LocalDate.parse("2099-06-19"),
                LocalDate.parse("2099-07-03"),
            ),
            listOf(
                LocalDate.parse("2099-06-30"),
                LocalDate.parse("2099-07-30"),
                LocalDate.parse("2099-08-30"),
            ),
        )
    }

    @Test
    fun createsRecurringExpensesForPastTodayAndFutureStartDatesWithAndWithoutEndDate() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "General")
        val token = api().login("alice", "password")

        listOf(
            TestTimeProvider.DEFAULT_DATE.minusWeeks(2),
            TestTimeProvider.DEFAULT_DATE,
            TestTimeProvider.DEFAULT_DATE.plusWeeks(2),
        ).forEach { startDate ->
            listOf(null, startDate.plusWeeks(2)).forEach { endDate ->
                val existingRuleIds = recurringExpenseRuleRepository.findAll().mapNotNull { it.id }.toSet()

                api().postJson(
                    "/api/tracking/transactions/EXPENSE",
                    recurringExpenseJson(
                        account = account,
                        category = category,
                        date = startDate.toString(),
                        amountMinor = 100,
                        notes = "Start $startDate end ${endDate ?: "none"}",
                        frequency = 1,
                        interval = "WEEK",
                        endDate = endDate?.toString(),
                    ),
                    token,
                    "Pacific/Honolulu",
                ).statusCode().shouldBe(201)

                val rule = recurringExpenseRuleRepository.findAll().single { it.id !in existingRuleIds }
                rule.startDate.shouldBe(startDate)
                rule.endDate.shouldBe(endDate)
                val generatedDates = expenseRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(rule.id!!)
                    .map { it.recurringInstanceDate }
                if (endDate == null) {
                    rule.generatedUntil.shouldBe(TestTimeProvider.DEFAULT_DATE.minusDays(1).plusMonths(12))
                    generatedDates.take(3).shouldContainExactly(
                        startDate,
                        startDate.plusWeeks(1),
                        startDate.plusWeeks(2),
                    )
                    generatedDates.last()!!.isAfter(TestTimeProvider.DEFAULT_DATE.minusDays(1).plusYears(1)).shouldBe(false)
                } else {
                    generatedDates.shouldContainExactly(
                        startDate,
                        startDate.plusWeeks(1),
                        endDate,
                    )
                }
            }
        }
    }

    @Test
    fun readOnlyExpenseEndpointsDoNotGenerateRecurringExpenses() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val existing = saveExpense(alice, account, category, "2099-06-01", 5600, "Rent", rule.id, "2099-06-01")
        val token = api().login("alice", "password")

        api().get("/api/tracking/transactions/EXPENSE", token).statusCode().shouldBe(200)
        api().get("/api/tracking/transactions/EXPENSE/${existing.id}", token).statusCode().shouldBe(200)

        expenseRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(rule.id!!)
            .map { it.recurringInstanceDate }
            .shouldContainExactly(LocalDate.parse("2099-06-01"))
        recurringExpenseRuleRepository.findById(rule.id!!).get().generatedUntil.shouldBe(LocalDate.parse("2099-06-01"))
    }

    @Test
    fun updatesOnlySelectedRecurringExpenseOccurrence() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val first = saveExpense(alice, account, category, "2099-06-01", 5600, "Rent", rule.id, "2099-06-01")
        val selected = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08")
        val token = api().login("alice", "password")

        val response = api().patchJson(
            "/api/tracking/transactions/EXPENSE/${selected.id}",
            recurringExpenseEditJson(account, category, "2099-06-08", 6200, "Updated", "THIS_OCCURRENCE_ONLY"),
            token,
        )

        response.statusCode().shouldBe(200)
        response.body().shouldEqualJson(
            """
                {
                  "id": ${selected.id},
                  "trackingAccount": {
                    "id": ${account.id},
                    "name": "Main",
                    "currency": "AUD"
                  },
                  "category": {
                    "id": ${category.id},
                    "name": "Rent"
                  },
                  "date": "2099-06-08",
                  "amountMinor": 6200,
                  "notes": "Updated",
                  "recurrence": {
                    "ruleId": ${rule.id},
                    "startDate": "2099-06-01",
                    "endDate": "2099-06-15",
                    "instanceDate": "2099-06-08",
                    "description": "Repeats weekly until 15 Jun 2099"
                  }
                }
            """.trimIndent(),
        )
        expenseRepository.findById(selected.id!!).get().recurringLocked.shouldBe(true)
        expenseRepository.findById(first.id!!).get().amountMinor.shouldBe(5600)
        recurringExpenseRuleRepository.findById(rule.id!!).get().amountMinor.shouldBe(5600)
    }

    @Test
    fun updatesRecurringExpenseThisAndAllFollowingOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-29")
        saveExpense(alice, account, category, "2099-06-01", 5600, "Original", rule.id, "2099-06-01")
        val selected = saveExpense(alice, account, category, "2099-06-08", 5600, "Original", rule.id, "2099-06-08")
        val locked = saveExpense(alice, account, category, "2099-06-15", 7000, "Custom", rule.id, "2099-06-15", true)
        saveExpense(alice, account, category, "2099-06-22", 5600, "Original", rule.id, "2099-06-22")
        val token = api().login("alice", "password")

        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${selected.id}",
            recurringExpenseEditJson(account, category, "2099-06-08", 6200, "Updated", "THIS_AND_ALL_FOLLOWING_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(200)

        recurringExpenseRuleRepository.findById(rule.id!!).get().endDate.shouldBe(LocalDate.parse("2099-06-07"))
        val newRule = recurringExpenseRuleRepository.findAll().single { it.id != rule.id }
        newRule.startDate.shouldBe(LocalDate.parse("2099-06-08"))
        newRule.endDate.shouldBe(LocalDate.parse("2099-06-29"))
        newRule.recurrenceFrequency.shouldBe(1)
        newRule.recurrenceInterval.shouldBe(RecurrenceInterval.WEEK)
        newRule.amountMinor.shouldBe(6200)
        newRule.notes.shouldBe("Updated")
        val followingOccurrences = expenseRepository.findByRecurringRuleIdOrderByRecurringInstanceDate(newRule.id!!)
        followingOccurrences.map { it.recurringInstanceDate }
            .shouldContainExactly(
                LocalDate.parse("2099-06-08"),
                LocalDate.parse("2099-06-15"),
                LocalDate.parse("2099-06-22"),
                LocalDate.parse("2099-06-29"),
            )
        followingOccurrences.forEach { occurrence ->
            occurrence.defaultCurrencyAmountMinor.shouldBe(occurrence.amountMinor)
            occurrence.defaultCurrencyConversionSource.shouldBe(DefaultCurrencyConversionSource.SAME_CURRENCY)
        }
        expenseRepository.findById(selected.id!!).get().amountMinor.shouldBe(6200)
        expenseRepository.findById(locked.id!!).get().amountMinor.shouldBe(7000)
        expenseRepository.findById(locked.id!!).get().recurringRuleId.shouldBe(newRule.id)
    }

    @Test
    fun updatesSelectedLockedRecurringExpenseWhenUpdatingThisAndAllFollowingOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-29")
        saveExpense(alice, account, category, "2099-06-01", 5600, "Original", rule.id, "2099-06-01")
        val selectedLocked = saveExpense(alice, account, category, "2099-06-08", 7000, "Custom", rule.id, "2099-06-08", true)
        val otherLocked = saveExpense(alice, account, category, "2099-06-15", 8000, "Other custom", rule.id, "2099-06-15", true)
        saveExpense(alice, account, category, "2099-06-22", 5600, "Original", rule.id, "2099-06-22")
        val token = api().login("alice", "password")

        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${selectedLocked.id}",
            recurringExpenseEditJson(account, category, "2099-06-08", 6200, "Updated", "THIS_AND_ALL_FOLLOWING_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(200)

        recurringExpenseRuleRepository.findById(rule.id!!).get().endDate.shouldBe(LocalDate.parse("2099-06-07"))
        val newRule = recurringExpenseRuleRepository.findAll().single { it.id != rule.id }
        newRule.startDate.shouldBe(LocalDate.parse("2099-06-08"))
        newRule.amountMinor.shouldBe(6200)
        val updatedSelected = expenseRepository.findById(selectedLocked.id!!).get()
        updatedSelected.recurringRuleId.shouldBe(newRule.id)
        updatedSelected.amountMinor.shouldBe(6200)
        updatedSelected.notes.shouldBe("Updated")
        updatedSelected.recurringLocked.shouldBe(true)
        val unchangedOtherLocked = expenseRepository.findById(otherLocked.id!!).get()
        unchangedOtherLocked.recurringRuleId.shouldBe(newRule.id)
        unchangedOtherLocked.amountMinor.shouldBe(8000)
        unchangedOtherLocked.notes.shouldBe("Other custom")
    }

    @Test
    fun updatesAllUnlockedRecurringExpenseOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val first = saveExpense(alice, account, category, "2099-06-01", 5600, "Original", rule.id, "2099-06-01")
        val selected = saveExpense(alice, account, category, "2099-06-08", 5600, "Original", rule.id, "2099-06-08")
        val locked = saveExpense(alice, account, category, "2099-06-15", 7000, "Custom", rule.id, "2099-06-15", true)
        val token = api().login("alice", "password")

        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${selected.id}",
            recurringExpenseEditJson(account, category, "2099-06-08", 6200, "Updated", "ALL_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(200)

        recurringExpenseRuleRepository.findById(rule.id!!).get().amountMinor.shouldBe(6200)
        expenseRepository.findById(first.id!!).get().apply {
            amountMinor.shouldBe(6200)
            defaultCurrencyAmountMinor.shouldBe(6200)
            defaultCurrencyConversionSource.shouldBe(DefaultCurrencyConversionSource.SAME_CURRENCY)
        }
        expenseRepository.findById(selected.id!!).get().apply {
            notes.shouldBe("Updated")
            defaultCurrencyAmountMinor.shouldBe(6200)
            defaultCurrencyConversionSource.shouldBe(DefaultCurrencyConversionSource.SAME_CURRENCY)
        }
        expenseRepository.findById(locked.id!!).get().apply {
            amountMinor.shouldBe(7000)
            notes.shouldBe("Custom")
            defaultCurrency.shouldBe(null)
        }
    }

    @Test
    fun updatesSelectedLockedRecurringExpenseWhenUpdatingAllOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val first = saveExpense(alice, account, category, "2099-06-01", 5600, "Original", rule.id, "2099-06-01")
        val selectedLocked = saveExpense(alice, account, category, "2099-06-08", 7000, "Custom", rule.id, "2099-06-08", true)
        val otherLocked = saveExpense(alice, account, category, "2099-06-15", 8000, "Other custom", rule.id, "2099-06-15", true)
        val token = api().login("alice", "password")

        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${selectedLocked.id}",
            recurringExpenseEditJson(account, category, "2099-06-08", 6200, "Updated", "ALL_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(200)

        recurringExpenseRuleRepository.findById(rule.id!!).get().amountMinor.shouldBe(6200)
        expenseRepository.findById(first.id!!).get().amountMinor.shouldBe(6200)
        val updatedSelected = expenseRepository.findById(selectedLocked.id!!).get()
        updatedSelected.amountMinor.shouldBe(6200)
        updatedSelected.notes.shouldBe("Updated")
        updatedSelected.recurringLocked.shouldBe(true)
        val unchangedOtherLocked = expenseRepository.findById(otherLocked.id!!).get()
        unchangedOtherLocked.amountMinor.shouldBe(8000)
        unchangedOtherLocked.notes.shouldBe("Other custom")
    }

    @Test
    fun deletesOnlySelectedRecurringExpenseOccurrenceAndCreatesSkip() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val selected = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08", true)
        val remaining = saveExpense(alice, account, category, "2099-06-15", 5600, "Rent", rule.id, "2099-06-15")
        val token = api().login("alice", "password")

        api().deleteJson(
            "/api/tracking/transactions/EXPENSE/${selected.id}",
            recurringExpenseDeleteJson("THIS_OCCURRENCE_ONLY"),
            token,
        ).statusCode().shouldBe(204)

        expenseRepository.findById(selected.id!!).isPresent.shouldBe(false)
        expenseRepository.findById(remaining.id!!).isPresent.shouldBe(true)
        recurringExpenseSkipRepository.findByRecurringRuleIdAndRecurringInstanceDate(rule.id!!, LocalDate.parse("2099-06-08"))
            ?.recurringInstanceDate.shouldBe(LocalDate.parse("2099-06-08"))

        recurringExpenseGenerationService.generateForRule(recurringExpenseRuleRepository.findById(rule.id!!).get())
        expenseRepository.findByRecurringRuleIdAndRecurringInstanceDate(rule.id!!, LocalDate.parse("2099-06-08"))
            .shouldBe(null)
    }

    @Test
    fun deletesRecurringExpenseThisAndAllFollowingOccurrences() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-29")
        val before = saveExpense(alice, account, category, "2099-06-01", 5600, "Before", rule.id, "2099-06-01")
        val selected = saveExpense(alice, account, category, "2099-06-08", 5600, "Selected", rule.id, "2099-06-08")
        val lockedFollowing = saveExpense(alice, account, category, "2099-06-15", 7000, "Locked", rule.id, "2099-06-15", true)
        saveExpense(alice, account, category, "2099-06-22", 5600, "Following", rule.id, "2099-06-22")
        val preservedSkip = recurringExpenseSkipRepository.save(
            RecurringTransactionSkip(recurringRuleId = rule.id!!, recurringInstanceDate = LocalDate.parse("2099-06-01")),
        )
        val deletedSkip = recurringExpenseSkipRepository.save(
            RecurringTransactionSkip(recurringRuleId = rule.id!!, recurringInstanceDate = LocalDate.parse("2099-06-15")),
        )
        val token = api().login("alice", "password")

        api().deleteJson(
            "/api/tracking/transactions/EXPENSE/${selected.id}",
            recurringExpenseDeleteJson("THIS_AND_ALL_FOLLOWING_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(204)

        recurringExpenseRuleRepository.findById(rule.id!!).get().endDate.shouldBe(LocalDate.parse("2099-06-07"))
        expenseRepository.findById(before.id!!).isPresent.shouldBe(true)
        expenseRepository.findById(selected.id!!).isPresent.shouldBe(false)
        expenseRepository.findById(lockedFollowing.id!!).isPresent.shouldBe(false)
        recurringExpenseSkipRepository.findById(preservedSkip.id!!).isPresent.shouldBe(true)
        recurringExpenseSkipRepository.findById(deletedSkip.id!!).isPresent.shouldBe(false)
    }

    @Test
    fun deletesAllRecurringExpenseOccurrencesAndMarksRuleDeleted() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val first = saveExpense(alice, account, category, "2099-06-01", 5600, "First", rule.id, "2099-06-01")
        val locked = saveExpense(alice, account, category, "2099-06-08", 7000, "Locked", rule.id, "2099-06-08", true)
        val skip = recurringExpenseSkipRepository.save(
            RecurringTransactionSkip(recurringRuleId = rule.id!!, recurringInstanceDate = LocalDate.parse("2099-06-15")),
        )
        val token = api().login("alice", "password")

        api().deleteJson(
            "/api/tracking/transactions/EXPENSE/${first.id}",
            recurringExpenseDeleteJson("ALL_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(204)

        recurringExpenseRuleRepository.findById(rule.id!!).get().status.shouldBe(RecurringTransactionRuleStatus.DELETED)
        expenseRepository.findById(first.id!!).isPresent.shouldBe(false)
        expenseRepository.findById(locked.id!!).isPresent.shouldBe(false)
        recurringExpenseSkipRepository.findById(skip.id!!).isPresent.shouldBe(false)
    }

    @Test
    fun rejectsRecurringExpenseDateAndScheduleChanges() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val expense = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08")
        val token = api().login("alice", "password")

        listOf(
            recurringExpenseEditJson(account, category, "2099-06-09", 6200, "Updated", "THIS_OCCURRENCE_ONLY"),
            recurringExpenseEditWithRecurrenceJson(account, category, "2099-06-08", 6200, "Updated", 1, "WEEK", "2099-06-15"),
            recurringExpenseEditWithRecurrenceJson(account, category, "2099-06-08", 6200, "Updated", 2, "WEEK", "2099-06-15"),
            recurringExpenseEditWithRecurrenceJson(account, category, "2099-06-08", 6200, "Updated", 1, "MONTH", "2099-06-15"),
            recurringExpenseEditWithRecurrenceJson(account, category, "2099-06-08", 6200, "Updated", 1, "WEEK", "2099-06-29"),
        ).forEach { requestBody ->
            api().patchJson(
                "/api/tracking/transactions/EXPENSE/${expense.id}",
                requestBody,
                token,
            ).statusCode().shouldBe(400)
        }

        val unchangedRule = recurringExpenseRuleRepository.findById(rule.id!!).get()
        unchangedRule.startDate.shouldBe(LocalDate.parse("2099-06-01"))
        unchangedRule.endDate.shouldBe(LocalDate.parse("2099-06-15"))
        unchangedRule.recurrenceFrequency.shouldBe(1)
        unchangedRule.recurrenceInterval.shouldBe(RecurrenceInterval.WEEK)
        val unchangedExpense = expenseRepository.findById(expense.id!!).get()
        unchangedExpense.date.shouldBe(LocalDate.parse("2099-06-08"))
        unchangedExpense.amountMinor.shouldBe(5600)
        unchangedExpense.notes.shouldBe("Rent")
    }

    @Test
    fun rejectsRecurringExpenseEditsWithoutScope() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val expense = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08")
        val token = api().login("alice", "password")

        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${expense.id}",
            expenseJson(account, category, "2099-06-08", 6200, "Updated"),
            token,
        ).statusCode().shouldBe(400)

        val unchangedExpense = expenseRepository.findById(expense.id!!).get()
        unchangedExpense.amountMinor.shouldBe(5600)
        unchangedExpense.notes.shouldBe("Rent")
        unchangedExpense.recurringLocked.shouldBe(false)
    }

    @Test
    fun rejectsRecurringExpenseDeletesWithoutScope() {
        val alice = saveUser("alice", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val expense = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08")
        val token = api().login("alice", "password")

        api().delete("/api/tracking/transactions/EXPENSE/${expense.id}", token).statusCode().shouldBe(400)

        expenseRepository.findById(expense.id!!).isPresent.shouldBe(true)
        recurringExpenseSkipRepository.findByRecurringRuleId(rule.id!!).shouldBe(emptyList())
    }

    @Test
    fun rejectsRecurringExpenseEditsWithOtherUsersReferences() {
        val alice = saveUser("alice", UserType.USER)
        val bob = saveUser("bob", UserType.USER)
        val account = saveAccount(alice, "Main", "AUD")
        val category = saveCategory(alice, "Rent")
        val bobAccount = saveAccount(bob, "Bob account", "USD")
        val bobCategory = saveCategory(bob, "Bob category")
        val rule = saveRecurringRule(alice, account, category, "2099-06-01", "2099-06-15")
        val expense = saveExpense(alice, account, category, "2099-06-08", 5600, "Rent", rule.id, "2099-06-08")
        val token = api().login("alice", "password")

        listOf(
            recurringExpenseEditJson(bobAccount, category, "2099-06-08", 6200, "Updated", "THIS_OCCURRENCE_ONLY"),
            recurringExpenseEditJson(account, bobCategory, "2099-06-08", 6200, "Updated", "THIS_OCCURRENCE_ONLY"),
        ).forEach { requestBody ->
            api().patchJson(
                "/api/tracking/transactions/EXPENSE/${expense.id}",
                requestBody,
                token,
            ).statusCode().shouldBe(400)
        }
    }

    @Test
    fun rejectsInvalidAndOtherUsersExpenseReferences() {
        val alice = saveUser("alice", UserType.USER)
        val bob = saveUser("bob", UserType.USER)
        val aliceAccount = saveAccount(alice, "Main", "AUD")
        val aliceCategory = saveCategory(alice, "Groceries")
        val bobAccount = saveAccount(bob, "Bob account", "USD")
        val bobCategory = saveCategory(bob, "Bob category")
        val bobExpense = saveExpense(bob, bobAccount, bobCategory, "2026-06-15", 999, null)
        val bobRecurringRule = saveRecurringRule(bob, bobAccount, bobCategory, "2026-06-15", "2026-06-29")
        val bobRecurringExpense = saveExpense(
            bob,
            bobAccount,
            bobCategory,
            "2026-06-15",
            999,
            "Hidden recurring",
            recurringRuleId = bobRecurringRule.id,
            recurringInstanceDate = "2026-06-15",
        )
        val token = api().login("alice", "password")

        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            expenseJson(aliceAccount, aliceCategory, "2026-06-15", 0, null),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            expenseJson(aliceAccount, aliceCategory, "2026-06-15", -1, null),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(aliceAccount, aliceCategory, "2026-06-15", 0, null, 1, "WEEK", "2026-06-22"),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            expenseJson(bobAccount, aliceCategory, "2026-06-15", 1000, null),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            expenseJson(aliceAccount, bobCategory, "2026-06-15", 1000, null),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(aliceAccount, aliceCategory, "2026-06-15", 1000, null, 0, "WEEK", "2026-06-22"),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(aliceAccount, aliceCategory, "2026-06-15", 1000, null, 1, "WEEK", "2026-06-14"),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(bobAccount, aliceCategory, "2026-06-15", 1000, null, 1, "WEEK", "2026-06-22"),
            token,
        ).statusCode().shouldBe(400)
        api().postJson(
            "/api/tracking/transactions/EXPENSE",
            recurringExpenseJson(aliceAccount, bobCategory, "2026-06-15", 1000, null, 1, "WEEK", "2026-06-22"),
            token,
        ).statusCode().shouldBe(400)
        api().get("/api/tracking/transactions/EXPENSE/${bobExpense.id}", token).statusCode().shouldBe(404)
        api().patchJson(
            "/api/tracking/transactions/EXPENSE/${bobExpense.id}",
            expenseJson(aliceAccount, aliceCategory, "2026-06-15", 1000, null),
            token,
        ).statusCode().shouldBe(404)
        api().delete("/api/tracking/transactions/EXPENSE/${bobExpense.id}", token).statusCode().shouldBe(404)
        api().deleteJson(
            "/api/tracking/transactions/EXPENSE/${bobRecurringExpense.id}",
            recurringExpenseDeleteJson("ALL_OCCURRENCES"),
            token,
        ).statusCode().shouldBe(404)
    }

    private fun saveUser(username: String, type: UserType): User = userRepository.save(
        User(
            username = username,
            passwordHash = passwordHasher.hash("password"),
            type = type,
        ),
    )

    private fun saveAccount(user: User, name: String, currency: String): TrackingAccount = trackingAccountRepository.save(
        TrackingAccount(
            userId = user.id!!,
            name = name,
            currency = currency,
            initialBalanceMinor = 0,
            isDefault = name == "Main",
        ),
    )

    private fun saveCategory(user: User, name: String): ExpenseCategory = expenseCategoryRepository.save(
        ExpenseCategory(
            userId = user.id!!,
            name = name,
        ),
    )

    private fun saveExpense(
        user: User,
        account: TrackingAccount,
        category: ExpenseCategory,
        date: String,
        amountMinor: Long,
        notes: String?,
        recurringRuleId: Long? = null,
        recurringInstanceDate: String? = null,
        recurringLocked: Boolean = false,
    ): Transaction = expenseRepository.save(
        Transaction(
            userId = user.id!!,
                type = TransactionType.EXPENSE,
            trackingAccountId = account.id!!,
            categoryId = category.id!!,
            date = LocalDate.parse(date),
            amountMinor = amountMinor,
            notes = notes,
            recurringRuleId = recurringRuleId,
            recurringInstanceDate = recurringInstanceDate?.let { LocalDate.parse(it) },
            recurringLocked = recurringLocked,
        ),
    )

    private fun saveRecurringRule(
        user: User,
        account: TrackingAccount,
        category: ExpenseCategory,
        startDate: String,
        endDate: String?,
    ): RecurringTransactionRule = recurringExpenseRuleRepository.save(
        RecurringTransactionRule(
            userId = user.id!!,
                transactionType = TransactionType.EXPENSE,
            trackingAccountId = account.id!!,
            categoryId = category.id!!,
            startDate = LocalDate.parse(startDate),
            endDate = endDate?.let { LocalDate.parse(it) },
            recurrenceFrequency = 1,
            recurrenceInterval = RecurrenceInterval.WEEK,
            generatedUntil = LocalDate.parse(startDate),
            amountMinor = 5600,
            notes = "Rent",
        ),
    )

    private fun expenseJson(
        account: TrackingAccount,
        category: ExpenseCategory,
        date: String,
        amountMinor: Long,
        notes: String?,
    ) = """
        {
          "trackingAccountId": ${account.id},
          "categoryId": ${category.id},
          "date": "$date",
          "amountMinor": $amountMinor,
          "notes": ${notes?.let { "\"$it\"" } ?: "null"}
        }
    """.trimIndent()

    private fun recurringExpenseJson(
        account: TrackingAccount,
        category: ExpenseCategory,
        date: String,
        amountMinor: Long,
        notes: String?,
        frequency: Int,
        interval: String,
        endDate: String?,
    ) = """
        {
          "trackingAccountId": ${account.id},
          "categoryId": ${category.id},
          "date": "$date",
          "amountMinor": $amountMinor,
          "notes": ${notes?.let { "\"$it\"" } ?: "null"},
          "recurrence": {
            "frequency": $frequency,
            "interval": "$interval",
            "endDate": ${endDate?.let { "\"$it\"" } ?: "null"}
          }
        }
    """.trimIndent()

    private fun recurringExpenseEditJson(
        account: TrackingAccount,
        category: ExpenseCategory,
        date: String,
        amountMinor: Long,
        notes: String?,
        recurringEditScope: String,
    ) = """
        {
          "trackingAccountId": ${account.id},
          "categoryId": ${category.id},
          "date": "$date",
          "amountMinor": $amountMinor,
          "notes": ${notes?.let { "\"$it\"" } ?: "null"},
          "recurringEditScope": "$recurringEditScope"
        }
    """.trimIndent()

    private fun recurringExpenseEditWithRecurrenceJson(
        account: TrackingAccount,
        category: ExpenseCategory,
        date: String,
        amountMinor: Long,
        notes: String?,
        frequency: Int,
        interval: String,
        endDate: String?,
    ) = """
        {
          "trackingAccountId": ${account.id},
          "categoryId": ${category.id},
          "date": "$date",
          "amountMinor": $amountMinor,
          "notes": ${notes?.let { "\"$it\"" } ?: "null"},
          "recurringEditScope": "THIS_OCCURRENCE_ONLY",
          "recurrence": {
            "frequency": $frequency,
            "interval": "$interval",
            "endDate": ${endDate?.let { "\"$it\"" } ?: "null"}
          }
        }
    """.trimIndent()

    private fun recurringExpenseDeleteJson(recurringDeleteScope: String) = """
        {
          "recurringDeleteScope": "$recurringDeleteScope"
        }
    """.trimIndent()
}
