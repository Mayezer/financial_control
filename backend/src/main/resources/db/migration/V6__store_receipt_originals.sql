CREATE TABLE finance.receipt_batches (
    id uuid PRIMARY KEY,
    status text NOT NULL DEFAULT 'WAITING' CHECK (status IN ('WAITING')),
    file_count integer NOT NULL CHECK (file_count BETWEEN 1 AND 10),
    total_bytes bigint NOT NULL CHECK (total_bytes BETWEEN 1 AND 52428800),
    upload_confirmed_at timestamptz,
    originals_expire_at timestamptz,
    CHECK ((upload_confirmed_at IS NULL AND originals_expire_at IS NULL)
        OR (upload_confirmed_at IS NOT NULL AND originals_expire_at IS NOT NULL
            AND originals_expire_at = upload_confirmed_at + interval '168 hours'))
);

CREATE TABLE finance.receipt_originals (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES finance.receipt_batches(id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position BETWEEN 1 AND 10),
    filename text NOT NULL,
    media_type text NOT NULL CHECK (media_type IN ('application/pdf', 'image/jpeg', 'image/png')),
    size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 1 AND 10485760),
    sha256 char(64) NOT NULL,
    page_count integer NOT NULL CHECK (page_count BETWEEN 1 AND 10),
    content bytea,
    UNIQUE (batch_id, position),
    CHECK (content IS NULL OR octet_length(content) = size_bytes)
);
