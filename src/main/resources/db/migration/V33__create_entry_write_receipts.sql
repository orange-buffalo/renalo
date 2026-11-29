CREATE TABLE entry_write_receipts (
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    operation_id UUID NOT NULL,
    fingerprint BYTEA NOT NULL,
    PRIMARY KEY (user_id, operation_id)
);
