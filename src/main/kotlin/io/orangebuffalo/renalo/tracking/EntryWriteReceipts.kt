package io.orangebuffalo.renalo.tracking

import io.micronaut.json.JsonMapper
import io.micronaut.http.HttpResponse
import io.micronaut.http.HttpStatus
import io.micronaut.transaction.annotation.Transactional
import jakarta.inject.Singleton
import java.security.MessageDigest
import java.util.UUID
import javax.sql.DataSource

/** An acknowledged device write can be replayed after a lost HTTP response. */
@Singleton
open class EntryWriteReceipts(
    private val dataSource: DataSource,
    private val projections: TransactionDefaultCurrencyService,
    private val mapper: JsonMapper,
) {
    @Transactional
    open fun apply(
        userId: Long, key: String?, target: String, request: Any, write: () -> HttpResponse<*>,
    ): HttpResponse<*> {
        if (key == null) return write()
        val parts = key.split(':')
        if (parts.size != 2 || parts[0] != userId.toString()) return HttpResponse.badRequest<Any>()
        val operation = try {
            UUID.fromString(parts[1])
        } catch (_: IllegalArgumentException) {
            return HttpResponse.badRequest<Any>()
        }
        val fingerprint = MessageDigest.getInstance("SHA-256")
            .digest(mapper.writeValueAsBytes(listOf(target, request)))
        projections.lockForUser(userId)
        return dataSource.connection.use { db ->
            db.prepareStatement("SELECT fingerprint FROM entry_write_receipts WHERE user_id = ? AND operation_id = ?").use {
                it.setLong(1, userId)
                it.setObject(2, operation)
                it.executeQuery().use { rows ->
                    if (rows.next()) return if (rows.getBytes(1).contentEquals(fingerprint)) {
                        HttpResponse.noContent<Any>()
                    } else {
                        HttpResponse.status<Any>(HttpStatus.CONFLICT)
                    }
                }
            }
            val response = write()
            if (response.code() in 200..299) {
                db.prepareStatement("INSERT INTO entry_write_receipts (user_id, operation_id, fingerprint) VALUES (?, ?, ?)").use {
                    it.setLong(1, userId)
                    it.setObject(2, operation)
                    it.setBytes(3, fingerprint)
                    it.executeUpdate()
                }
            }
            response
        }
    }
}
