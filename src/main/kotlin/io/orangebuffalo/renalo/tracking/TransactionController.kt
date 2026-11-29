package io.orangebuffalo.renalo.tracking

import io.micronaut.http.HttpResponse
import io.micronaut.http.annotation.Body
import io.micronaut.http.annotation.Controller
import io.micronaut.http.annotation.Delete
import io.micronaut.http.annotation.Get
import io.micronaut.http.annotation.Header
import io.micronaut.http.annotation.Patch
import io.micronaut.http.annotation.Post
import io.micronaut.http.annotation.QueryValue
import io.micronaut.security.annotation.Secured
import io.micronaut.security.authentication.Authentication
import io.orangebuffalo.renalo.auth.UserRoles
import io.orangebuffalo.renalo.recurrence.RecurrenceDescriptionFormatter
import io.orangebuffalo.renalo.recurrence.RecurrenceSchedule
import io.orangebuffalo.renalo.time.CLIENT_TIME_ZONE_HEADER
import io.orangebuffalo.renalo.time.TimeProvider
import io.orangebuffalo.renalo.time.parseClientTimeZone
import io.orangebuffalo.renalo.user.UserRepository
import java.time.LocalDate

@Controller("/api/tracking/transactions")
@Secured(UserRoles.USER)
class TransactionController(
    private val receipts: EntryWriteReceipts,
    private val userRepository: UserRepository,
    private val transactionService: TransactionService,
    private val timeProvider: TimeProvider,
) {
    @Get("/{type}")
    fun listTransactions(
        type: TransactionType,
        authentication: Authentication,
        @QueryValue from: LocalDate?,
        @QueryValue to: LocalDate?,
        @QueryValue categoryIds: String?,
        @QueryValue accountIds: String?,
        @QueryValue notes: String?,
    ): HttpResponse<*> {
        val user = userRepository.findByUsername(authentication.name)
            ?: return HttpResponse.unauthorized<Any>()
        val filter = parseTransactionFilter(from, to, categoryIds, accountIds, notes)
            ?: return HttpResponse.badRequest<Any>()

        return HttpResponse.ok(
            transactionService.listTransactions(
                user.id!!,
                type,
                filter,
            ).map { it.toResponse() },
        )
    }

    @Get("/{type}/{transactionId}")
    fun getTransaction(type: TransactionType, transactionId: Long, authentication: Authentication): HttpResponse<*> {
        val user = userRepository.findByUsername(authentication.name)
            ?: return HttpResponse.unauthorized<Any>()
        val transaction = transactionService.findTransaction(user.id!!, type, transactionId)
            ?: return HttpResponse.notFound<Any>()

        return HttpResponse.ok(transaction.toResponse())
    }

    @Post("/{type}")
    fun createTransaction(
        @Header("Idempotency-Key") key: String?,
        type: TransactionType,
        authentication: Authentication,
        @Body request: SaveTransactionRequest,
        @Header(CLIENT_TIME_ZONE_HEADER) timeZone: String?,
    ): HttpResponse<*> {
        val user = userRepository.findByUsername(authentication.name)
            ?: return HttpResponse.unauthorized<Any>()
        val clientTimeZone = parseClientTimeZone(timeZone) ?: return HttpResponse.badRequest<Any>()

        return receipts.apply(user.id!!, key, "$type/create", request) {
            when (val result = transactionService.createTransaction(user.id!!, type, request, timeProvider.today(clientTimeZone))) {
                is SaveTransactionResult.Saved -> HttpResponse.created(result.transaction.toResponse())
                SaveTransactionResult.BadRequest -> HttpResponse.badRequest<Any>()
            }
        }
    }

    @Patch("/{type}/{transactionId}")
    fun updateTransaction(
        @Header("Idempotency-Key") key: String?,
        type: TransactionType,
        transactionId: Long,
        authentication: Authentication,
        @Body request: SaveTransactionRequest,
        @Header(CLIENT_TIME_ZONE_HEADER) timeZone: String?,
    ): HttpResponse<*> {
        val user = userRepository.findByUsername(authentication.name)
            ?: return HttpResponse.unauthorized<Any>()
        val clientTimeZone = parseClientTimeZone(timeZone) ?: return HttpResponse.badRequest<Any>()
        return receipts.apply(user.id!!, key, "$type/$transactionId", request) {
            if (transactionService.findTransaction(user.id!!, type, transactionId) == null) return@apply HttpResponse.notFound<Any>()
            when (val result = transactionService.updateTransaction(
                user.id!!, type, transactionId, request, timeProvider.today(clientTimeZone),
            )) {
                is SaveTransactionResult.Saved -> HttpResponse.ok(result.transaction.toResponse())
                SaveTransactionResult.BadRequest -> HttpResponse.badRequest<Any>()
            }
        }
    }

    @Delete("/{type}/{transactionId}")
    fun deleteTransaction(
        type: TransactionType,
        transactionId: Long,
        authentication: Authentication,
        @Body request: DeleteTransactionRequest?,
    ): HttpResponse<*> {
        val user = userRepository.findByUsername(authentication.name)
            ?: return HttpResponse.unauthorized<Any>()

        return when (transactionService.deleteTransaction(user.id!!, type, transactionId, request)) {
            DeleteTransactionResult.Deleted -> HttpResponse.noContent<Any>()
            DeleteTransactionResult.NotFound -> HttpResponse.notFound<Any>()
            DeleteTransactionResult.BadRequest -> HttpResponse.badRequest<Any>()
        }
    }
}

internal fun parseTransactionFilter(
    from: LocalDate?,
    to: LocalDate?,
    categoryIds: String?,
    accountIds: String?,
    notes: String?,
    allowOpenEndedDates: Boolean = false,
    excludedCategoryIds: String? = null,
    excludedAccountIds: String? = null,
): TransactionDateFilter? {
    if ((!allowOpenEndedDates && (from == null) != (to == null)) || (from != null && to != null && from.isAfter(to))) {
        return null
    }
    val categoryIdFilter = parseIdFilter(categoryIds) ?: return null
    val excludedCategoryIdFilter = parseIdFilter(excludedCategoryIds) ?: return null
    val accountIdFilter = parseIdFilter(accountIds) ?: return null
    val excludedAccountIdFilter = parseIdFilter(excludedAccountIds) ?: return null
    if (categoryIdFilter.isNotEmpty() && excludedCategoryIdFilter.isNotEmpty()) {
        return null
    }
    if (accountIdFilter.isNotEmpty() && excludedAccountIdFilter.isNotEmpty()) {
        return null
    }
    return TransactionDateFilter(
        from = from,
        to = to,
        categoryIds = categoryIdFilter,
        excludedCategoryIds = excludedCategoryIdFilter,
        accountIds = accountIdFilter,
        excludedAccountIds = excludedAccountIdFilter,
        notesTokens = notes?.split(Regex("\\s+"))
            ?.map { it.trim() }
            ?.filter { it.isNotEmpty() }
            ?: emptyList(),
    )
}

private fun parseIdFilter(rawValue: String?): List<Long>? {
    if (rawValue.isNullOrBlank()) {
        return emptyList()
    }
    return rawValue.split(',')
        .map { it.trim() }
        .filter { it.isNotEmpty() }
        .map { it.toLongOrNull()?.takeIf { id -> id > 0 } ?: return null }
}

internal fun TransactionDetails.toResponse() = TransactionResponse(
    id = transaction.id ?: error("Transaction must be persisted before it can be returned"),
    trackingAccount = TransactionTrackingAccountResponse(
        id = account.id ?: error("Tracking account must be persisted before it can be returned"),
        name = account.name,
        currency = account.currency,
    ),
    category = TransactionCategorySummaryResponse(
        id = category.id,
        name = category.name,
    ),
    date = transaction.date,
    amountMinor = transaction.amountMinor,
    notes = transaction.notes,
    recurrence = recurrenceResponse(),
)

private fun TransactionDetails.recurrenceResponse(): TransactionRecurrenceResponse? {
    val rule = recurringRule ?: return null
    val instanceDate = transaction.recurringInstanceDate ?: return null
    return TransactionRecurrenceResponse(
        ruleId = rule.id ?: error("Recurring transaction rule must be persisted before it can be returned"),
        startDate = rule.startDate,
        endDate = rule.endDate,
        instanceDate = instanceDate,
        description = RecurrenceDescriptionFormatter.describe(
            RecurrenceSchedule(rule.recurrenceFrequency, rule.recurrenceInterval),
            rule.endDate,
        ),
    )
}

data class TransactionResponse(
    val id: Long,
    val trackingAccount: TransactionTrackingAccountResponse,
    val category: TransactionCategorySummaryResponse,
    val date: LocalDate,
    val amountMinor: Long,
    val notes: String?,
    val recurrence: TransactionRecurrenceResponse?,
)

data class TransactionRecurrenceResponse(
    val ruleId: Long,
    val startDate: LocalDate,
    val endDate: LocalDate?,
    val instanceDate: LocalDate,
    val description: String,
)

data class TransactionTrackingAccountResponse(
    val id: Long,
    val name: String,
    val currency: String,
)

data class TransactionCategorySummaryResponse(
    val id: Long,
    val name: String,
)
