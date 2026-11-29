package io.orangebuffalo.renalo.auth

import io.micronaut.context.annotation.Value
import io.micronaut.security.token.generator.TokenGenerator
import io.orangebuffalo.renalo.time.TimeProvider
import io.orangebuffalo.renalo.user.User
import jakarta.inject.Singleton

@Singleton
class AccessTokenService(
    private val tokenGenerator: TokenGenerator,
    private val timeProvider: TimeProvider,
    @Value("\${renalo.auth.access-token-expiration-seconds}")
    private val accessTokenExpirationSeconds: Long,
) {
    fun issueAccessToken(user: User): String {
        val roles = listOf(user.type.name)
        val claims = mapOf(
            "sub" to user.username,
            "userId" to requireNotNull(user.id).toString(),
            "roles" to roles,
            "userType" to user.type.name,
            "exp" to timeProvider.now().plusSeconds(accessTokenExpirationSeconds).epochSecond,
        )
        return tokenGenerator.generateToken(claims)
            .orElseThrow { IllegalStateException("JWT token could not be generated") }
    }
}
