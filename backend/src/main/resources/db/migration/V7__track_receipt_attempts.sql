ALTER TABLE finance.receipt_batches DROP CONSTRAINT receipt_batches_status_check;
ALTER TABLE finance.receipt_batches ADD CONSTRAINT receipt_batches_status_check
    CHECK (status IN ('WAITING', 'PROCESSING', 'FAILED', 'INTERRUPTED', 'COMPLETED'));

CREATE TABLE finance.receipt_attempts (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES finance.receipt_batches(id),
    status text NOT NULL CHECK (status IN ('PROCESSING', 'VALIDATED', 'FAILED', 'INTERRUPTED')),
    stage text NOT NULL CHECK (stage IN ('READING_VALIDATING', 'AWAITING_PUBLICATION')),
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    original_id uuid REFERENCES finance.receipt_originals(id),
    cause text,
    action text NOT NULL DEFAULT 'NONE' CHECK (action IN ('NONE', 'NEW_UPLOAD', 'REPROCESS')),
    CHECK ((status = 'PROCESSING') = (finished_at IS NULL))
);
CREATE UNIQUE INDEX receipt_one_active_attempt ON finance.receipt_attempts(batch_id) WHERE status = 'PROCESSING';
CREATE INDEX receipt_attempt_history ON finance.receipt_attempts(batch_id, started_at);

CREATE TABLE finance.receipt_attempt_documents (
    attempt_id uuid NOT NULL REFERENCES finance.receipt_attempts(id),
    original_id uuid NOT NULL REFERENCES finance.receipt_originals(id),
    emission_date date,
    amount numeric,
    issuer_name text,
    PRIMARY KEY (attempt_id, original_id),
    CHECK ((emission_date IS NULL AND amount IS NULL AND issuer_name IS NULL)
        OR (emission_date IS NOT NULL AND amount > 0 AND scale(amount) = 2 AND issuer_name IS NOT NULL))
);

CREATE TABLE finance.receipt_attempt_issues (
    attempt_id uuid NOT NULL,
    original_id uuid NOT NULL,
    field text NOT NULL CHECK (field IN ('DOCUMENT', 'EMISSION_DATE', 'AMOUNT', 'ISSUER_NAME')),
    code text NOT NULL,
    failure_type text NOT NULL CHECK (failure_type IN ('CONTENT', 'TECHNICAL', 'INTERRUPTED')),
    message text NOT NULL,
    FOREIGN KEY (attempt_id, original_id) REFERENCES finance.receipt_attempt_documents(attempt_id, original_id)
);
