package io.orangebuffalo.renalo.test;

import org.testcontainers.containers.PostgreSQLContainer;

public final class PostgresTestContainer {
    // PostgreSQL 18.7-bookworm; Testcontainers requires digest-only image references.
    private static final PostgreSQLContainer<?> CONTAINER = new PostgreSQLContainer<>("postgres@sha256:d010eedf02d9fddccef1645e12d6ea4154b2b412606e130bc2149740613fcbc0")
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
