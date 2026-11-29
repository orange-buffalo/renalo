package io.orangebuffalo.renalo.test

import io.kotest.matchers.shouldBe
import io.kotest.matchers.string.shouldNotBeBlank
import io.micronaut.runtime.server.EmbeddedServer
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse

class ApiTestClient(
    private val server: EmbeddedServer,
) {
    private val httpClient = HttpClient.newHttpClient()

    fun login(username: String, password: String): String {
        val response = postJson(
            "/api/create-auth-token",
            """
                {"username":"$username","password":"$password"}
            """.trimIndent(),
            null,
        )

        response.statusCode().shouldBe(200)
        val token = extractToken(response.body())
        token.shouldNotBeBlank()
        return token
    }

    fun extractToken(responseBody: String): String {
        val match = tokenRegex.find(responseBody)
        (match != null).shouldBe(true)
        return match!!.groupValues[1]
    }

    fun get(path: String, token: String?, timeZone: String? = null): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path)).GET()
        addTimeZone(builder, timeZone)
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun postJson(path: String, body: String, token: String?, timeZone: String? = null, operationKey: String? = null): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body))
        if (operationKey != null) builder.header("Idempotency-Key", operationKey)
        addTimeZone(builder, timeZone)
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun post(path: String, token: String?): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .POST(HttpRequest.BodyPublishers.noBody())
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun postWithCookie(path: String, cookie: String): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .header("Cookie", cookie)
            .POST(HttpRequest.BodyPublishers.noBody())
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun postWithCookie(path: String, cookie: String, token: String): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .header("Cookie", cookie)
            .header("Authorization", "Bearer $token")
            .POST(HttpRequest.BodyPublishers.noBody())
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun patchJson(path: String, body: String, token: String?, timeZone: String? = null, operationKey: String? = null): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .header("Content-Type", "application/json")
            .method("PATCH", HttpRequest.BodyPublishers.ofString(body))
        if (operationKey != null) builder.header("Idempotency-Key", operationKey)
        addTimeZone(builder, timeZone)
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun delete(path: String, token: String?): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path)).DELETE()
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    fun deleteJson(path: String, body: String, token: String?): HttpResponse<String> {
        val builder = HttpRequest.newBuilder(URI.create(server.url.toString() + path))
            .header("Content-Type", "application/json")
            .method("DELETE", HttpRequest.BodyPublishers.ofString(body))
        if (token != null) {
            builder.header("Authorization", "Bearer $token")
        }
        return httpClient.send(builder.build(), HttpResponse.BodyHandlers.ofString())
    }

    companion object {
        private val tokenRegex = Regex("\"token\"\\s*:\\s*\"([^\"]+)\"")
    }

    private fun addTimeZone(builder: HttpRequest.Builder, timeZone: String?) {
        if (timeZone != null) {
            builder.header("X-Time-Zone", timeZone)
        }
    }
}
