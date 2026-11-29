package io.orangebuffalo.renalo

import io.kotest.assertions.json.shouldEqualJson
import io.kotest.matchers.shouldBe
import io.micronaut.context.annotation.Property
import io.micronaut.test.extensions.junit5.annotation.MicronautTest
import io.orangebuffalo.renalo.test.IntegrationTestSupport
import io.orangebuffalo.renalo.user.PasswordHasher
import io.orangebuffalo.renalo.user.User
import io.orangebuffalo.renalo.user.UserRepository
import io.orangebuffalo.renalo.user.UserType
import jakarta.inject.Inject
import org.junit.jupiter.api.Test

@MicronautTest(transactional = false)
@Property(name = "micronaut.server.port", value = "-1")
@Property(name = "renalo.public-url", value = "https://renalo.example")
class SystemSettingsApiTest : IntegrationTestSupport() {
    @Inject
    lateinit var userRepository: UserRepository

    @Inject
    lateinit var passwordHasher: PasswordHasher

    @Test
    fun reachabilityCanBeVerifiedWithoutAnActiveSession() {
        val response = api().get("/api/reachability", null)
        response.statusCode().shouldBe(204)
        response.body().shouldBe("")
        response.headers().firstValue("Cache-Control").orElse("").shouldBe("no-store")
        response.headers().firstValue("X-Renalo-Reachable").orElse("").shouldBe("1")
    }

    @Test
    fun returnsSystemSettingsForAuthenticatedUser() {
        saveUser("alice", "password", UserType.USER)
        val token = api().login("alice", "password")

        val response = api().get("/api/system-settings", token)

        response.statusCode().shouldBe(200)
        response.body().shouldEqualJson(
            """
                {
                  "publicUrl": "https://renalo.example",
                  "aiChatEnabled": false
                }
            """.trimIndent(),
        )
    }

    @Test
    fun requiresAuthenticationForSystemSettings() {
        api().get("/api/system-settings", null).statusCode().shouldBe(401)
    }

    private fun saveUser(username: String, password: String, type: UserType): User {
        return userRepository.save(User(username = username, passwordHash = passwordHasher.hash(password), type = type))
    }
}
