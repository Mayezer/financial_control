ALTER TABLE finance.receipt_attempts DROP CONSTRAINT receipt_attempts_status_check;
ALTER TABLE finance.receipt_attempts ADD CONSTRAINT receipt_attempts_status_check
    CHECK (status IN ('PROCESSING', 'VALIDATED', 'FAILED', 'INTERRUPTED', 'COMPLETED'));
ALTER TABLE finance.receipt_attempts DROP CONSTRAINT receipt_attempts_stage_check;
ALTER TABLE finance.receipt_attempts ADD CONSTRAINT receipt_attempts_stage_check
    CHECK (stage IN ('READING_VALIDATING', 'AWAITING_PUBLICATION', 'GENERATING', 'PUBLISHING'));
ALTER TABLE finance.receipt_attempts ADD UNIQUE (id, batch_id);

CREATE TABLE finance.receipt_spreadsheets (
    batch_id uuid PRIMARY KEY REFERENCES finance.receipt_batches(id),
    attempt_id uuid NOT NULL UNIQUE,
    content bytea,
    sha256 char(64) NOT NULL,
    size_bytes integer NOT NULL CHECK (size_bytes > 0),
    document_count integer NOT NULL CHECK (document_count BETWEEN 1 AND 10),
    published_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (attempt_id, batch_id) REFERENCES finance.receipt_attempts(id, batch_id),
    CHECK (content IS NULL OR octet_length(content) = size_bytes),
    CHECK (expires_at = published_at + interval '168 hours')
);
