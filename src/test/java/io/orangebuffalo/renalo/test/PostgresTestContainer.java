package io.orangebuffalo.renalo.test;

import org.testcontainers.containers.PostgreSQLContainer;

public final class PostgresTestContainer {
    // PostgreSQL 19.0-bookworm; Testcontainers requires digest-only image references.
    private static final PostgreSQLContainer<?> CONTAINER = new PostgreSQLContainer<>("postgres@sha256:4883da92f5782327992f60b6ce96c4f20040c73bad8486cf8c40f9ed4c0b578b")
            .withDatabaseName("renalo_test")
            .withUsername("renalo")
            .withPassword("renalo");

    private PostgresTestContainer() {
    }

    public static PostgreSQLContainer<?> getContainer() {
        CONTAINER.start();
        return CONTAINER;
    }
}
