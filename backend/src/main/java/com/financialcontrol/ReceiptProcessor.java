package com.financialcontrol;

import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.ArrayList;
import java.util.UUID;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import jakarta.annotation.PreDestroy;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

@Component
public class ReceiptProcessor {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final Clock clock;
    private final ReceiptValidator validator;
    private final ReceiptSpreadsheet spreadsheets;
    private final Duration deadline;
    private final java.util.concurrent.ExecutorService reader = Executors.newVirtualThreadPerTaskExecutor();
    private volatile boolean ready;

    @Autowired
    public ReceiptProcessor(JdbcTemplate jdbc, TransactionTemplate transactions, Clock clock, ReceiptSpreadsheet spreadsheets) {
        this(jdbc, transactions, clock, spreadsheets, Duration.ofMinutes(10));
    }

    ReceiptProcessor(JdbcTemplate jdbc, TransactionTemplate transactions, Clock clock, Duration deadline) {
        this(jdbc, transactions, clock, new ReceiptSpreadsheet(), deadline);
    }

    ReceiptProcessor(JdbcTemplate jdbc, TransactionTemplate transactions, Clock clock, ReceiptSpreadsheet spreadsheets, Duration deadline) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.clock = clock;
        this.validator = new ReceiptValidator(clock);
        this.spreadsheets = spreadsheets;
        this.deadline = deadline;
    }

    @EventListener(ApplicationReadyEvent.class)
    @Order(0)
    public void start() {
        recoverAbandoned();
        ready = true;
    }

    private void recoverAbandoned() {
        transactions.executeWithoutResult(tx -> {
            var abandoned = jdbc.query("SELECT id, batch_id FROM finance.receipt_attempts WHERE status = 'PROCESSING' FOR UPDATE",
                    (row, index) -> new Attempt((UUID) row.getObject("id"), (UUID) row.getObject("batch_id")));
            for (var attempt : abandoned) finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
        });
    }

    @Scheduled(fixedDelay = 1000, initialDelay = 1000)
    public void processNext() {
        if (!ready) return;
        Attempt attempt = null;
        try {
            // This single local worker has no running reader when the previous invocation returns.
            recoverAbandoned();
            attempt = claim();
            if (attempt == null) return;
            var current = attempt;
            var task = reader.submit(() -> read(current));
            try {
                task.get(deadline.toMillis(), TimeUnit.MILLISECONDS);
            } catch (TimeoutException error) {
                task.cancel(true);
                finish(attempt, "INTERRUPTED", "ATTEMPT_TIMEOUT", "REPROCESS");
            } catch (InterruptedException error) {
                task.cancel(true);
                finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
                Thread.currentThread().interrupt();
            } catch (ExecutionException error) {
                finish(attempt, "FAILED", "PROCESSING_FAILED", "REPROCESS");
            }
        } catch (RuntimeException error) {
            diagnostic(attempt, "PERSISTENCE_UNAVAILABLE");
        }
    }

    Attempt claim() {
        return transactions.execute(tx -> {
            var ids = jdbc.query("""
                    SELECT b.id FROM finance.receipt_batches b
                    WHERE b.status = 'WAITING' AND b.upload_confirmed_at IS NOT NULL AND (
                      (b.originals_expire_at > ?
                       AND (NOT EXISTS (SELECT 1 FROM finance.receipt_attempts a WHERE a.batch_id = b.id)
                         OR (SELECT a.action = 'REPROCESS' AND a.status IN ('FAILED', 'INTERRUPTED')
                             FROM finance.receipt_attempts a WHERE a.batch_id = b.id
                             ORDER BY a.started_at DESC, a.id DESC LIMIT 1))
                       AND (SELECT count(*) FROM finance.receipt_originals o
                            WHERE o.batch_id = b.id AND o.content IS NOT NULL) = b.file_count)
                      OR EXISTS (SELECT 1 FROM finance.receipt_attempts a WHERE a.batch_id = b.id
                                 AND a.status = 'VALIDATED' AND a.stage = 'AWAITING_PUBLICATION'))
                    ORDER BY b.upload_confirmed_at, b.id LIMIT 1 FOR UPDATE SKIP LOCKED
                    """, (row, index) -> (UUID) row.getObject("id"), Timestamp.from(clock.instant()));
            if (ids.isEmpty()) return null;
            var validated = jdbc.query("""
                    SELECT id FROM finance.receipt_attempts WHERE batch_id = ?
                      AND status = 'VALIDATED' AND stage = 'AWAITING_PUBLICATION' FOR UPDATE
                    """, (row, index) -> (UUID) row.getObject("id"), ids.getFirst());
            var attempt = new Attempt(validated.isEmpty() ? UUID.randomUUID() : validated.getFirst(), ids.getFirst());
            if (validated.isEmpty()) {
                jdbc.update("""
                        INSERT INTO finance.receipt_attempts (id, batch_id, status, stage, started_at)
                        VALUES (?, ?, 'PROCESSING', 'READING_VALIDATING', ?)
                        """, attempt.id(), attempt.batchId(), Timestamp.from(clock.instant()));
            } else {
                jdbc.update("""
                        UPDATE finance.receipt_attempts SET status = 'PROCESSING', stage = 'GENERATING',
                            finished_at = NULL, original_id = NULL, cause = NULL, action = 'NONE' WHERE id = ?
                        """, attempt.id());
            }
            jdbc.update("UPDATE finance.receipt_batches SET status = 'PROCESSING' WHERE id = ?", attempt.batchId());
            return attempt;
        });
    }

    void read(Attempt attempt) {
        if ("GENERATING".equals(jdbc.queryForObject("SELECT stage FROM finance.receipt_attempts WHERE id = ?", String.class, attempt.id()))) {
            var documents = jdbc.query("""
                    SELECT o.id, o.filename, o.sha256, d.emission_date, d.amount, d.issuer_name
                    FROM finance.receipt_attempt_documents d JOIN finance.receipt_originals o ON o.id = d.original_id
                    WHERE d.attempt_id = ? AND o.batch_id = ? ORDER BY o.position
                    """, (row, index) -> new ReceiptValidator.Result((UUID) row.getObject("id"), row.getString("filename"),
                            row.getString("sha256"), new ReceiptValidator.Fields(row.getDate("emission_date").toLocalDate(),
                            row.getBigDecimal("amount"), row.getString("issuer_name")), List.of()), attempt.id(), attempt.batchId());
            export(attempt, documents);
            return;
        }
        var originals = jdbc.query("SELECT id FROM finance.receipt_originals WHERE batch_id = ? ORDER BY position",
                (row, index) -> (UUID) row.getObject("id"), attempt.batchId());
        var results = new ArrayList<ReceiptValidator.Result>();
        for (UUID originalId : originals) {
            if (Thread.currentThread().isInterrupted()) {
                finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
                return;
            }
            boolean active = Boolean.TRUE.equals(transactions.execute(tx -> {
                if (!lockActive(attempt)) return false;
                jdbc.update("UPDATE finance.receipt_attempts SET original_id = ? WHERE id = ?", originalId, attempt.id());
                return true;
            }));
            if (!active) return;
            var file = jdbc.queryForObject("""
                    SELECT filename, media_type, content, sha256, page_count
                    FROM finance.receipt_originals WHERE id = ? AND batch_id = ?
                    """, (row, index) -> new ReceiptFileValidator.ValidatedFile(row.getString("filename"), row.getString("media_type"),
                            row.getBytes("content"), row.getString("sha256"), row.getInt("page_count")), originalId, attempt.batchId());
            var result = validator.read(originalId, file);
            results.add(result);
            transactions.executeWithoutResult(tx -> {
                if (!lockActive(attempt)) return;
                var fields = result.fields();
                jdbc.update("""
                        INSERT INTO finance.receipt_attempt_documents (attempt_id, original_id, emission_date, amount, issuer_name)
                        VALUES (?, ?, ?, ?, ?)
                        """, attempt.id(), originalId, fields == null ? null : fields.emissionDate(),
                        fields == null ? null : fields.amount(), fields == null ? null : fields.issuerName());
                for (var issue : result.issues()) {
                    jdbc.update("""
                            INSERT INTO finance.receipt_attempt_issues (attempt_id, original_id, field, code, failure_type, message)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """, attempt.id(), originalId, issue.field().name(), issue.code(), issue.type().name(), issue.message());
                    if (issue.type() != ReceiptValidator.FailureType.CONTENT) {
                        LoggerFactory.getLogger(ReceiptProcessor.class).warn(
                                "receipt_attempt={} stage=READING_VALIDATING original={} cause={}", attempt.id(), originalId, issue.code());
                    }
                }
            });
            if (Thread.currentThread().isInterrupted()) {
                finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
                return;
            }
        }
        var batch = new ReceiptValidator.BatchResult(results);
        if (batch.eligibleForExport()) export(attempt, batch.exportDocuments());
        else finish(attempt, "FAILED", "DOCUMENT_REJECTED", batch.action().name());
    }

    private boolean stage(Attempt attempt, String stage) {
        return Boolean.TRUE.equals(transactions.execute(tx -> {
            if (Thread.currentThread().isInterrupted() || !lockActive(attempt)) return false;
            jdbc.update("UPDATE finance.receipt_attempts SET stage = ?, original_id = NULL WHERE id = ?", stage, attempt.id());
            return true;
        }));
    }

    void export(Attempt attempt, List<ReceiptValidator.Result> documents) {
        if (!stage(attempt, "GENERATING")) return;
        byte[] content;
        try {
            content = spreadsheets.generate(documents);
        } catch (ReceiptSpreadsheet.ExportFailure error) {
            transactions.executeWithoutResult(tx -> {
                if (!lockActive(attempt)) return;
                jdbc.update("UPDATE finance.receipt_attempts SET original_id = ? WHERE id = ?", error.originalId, attempt.id());
                jdbc.update("""
                        INSERT INTO finance.receipt_attempt_issues (attempt_id, original_id, field, code, failure_type, message)
                        VALUES (?, ?, ?, ?, 'CONTENT', ?)
                        """, attempt.id(), error.originalId, error.issue.field().name(), error.issue.code(), error.issue.message());
                finish(attempt, "FAILED", "DOCUMENT_REJECTED", "NEW_UPLOAD");
            });
            return;
        } catch (java.io.IOException | RuntimeException error) {
            finish(attempt, "FAILED", "XLSX_GENERATION_FAILED", "REPROCESS");
            return;
        }
        if (!stage(attempt, "PUBLISHING")) return;
        try {
            publish(attempt, content);
        } catch (RuntimeException error) {
            finish(attempt, "FAILED", "XLSX_PUBLICATION_FAILED", "REPROCESS");
        }
    }

    void publish(Attempt attempt, byte[] content) {
        transactions.executeWithoutResult(tx -> {
            if (Thread.currentThread().isInterrupted() || !lockActive(attempt)) return;
            int count = jdbc.queryForObject("""
                    SELECT count(*) FROM finance.receipt_attempt_documents d
                    JOIN finance.receipt_originals o ON o.id = d.original_id
                    WHERE d.attempt_id = ? AND o.batch_id = ? AND d.emission_date IS NOT NULL
                      AND d.amount IS NOT NULL AND d.issuer_name IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM finance.receipt_attempt_issues i WHERE i.attempt_id = d.attempt_id)
                    """, Integer.class, attempt.id(), attempt.batchId());
            if (count != jdbc.queryForObject("SELECT file_count FROM finance.receipt_batches WHERE id = ?", Integer.class, attempt.batchId())) {
                throw new IllegalStateException("Lote incompleto para publicação.");
            }
            var publishedAt = clock.instant();
            jdbc.update("""
                    INSERT INTO finance.receipt_spreadsheets
                        (batch_id, attempt_id, content, sha256, size_bytes, document_count, published_at, expires_at)
                    VALUES (?, ?, ?, encode(sha256(?), 'hex'), ?, ?, ?, ?)
                    """, attempt.batchId(), attempt.id(), content, content, content.length, count,
                    Timestamp.from(publishedAt), Timestamp.from(publishedAt.plus(Duration.ofDays(7))));
            jdbc.update("""
                    UPDATE finance.receipt_attempts SET status = 'COMPLETED', stage = 'PUBLISHING',
                        finished_at = ?, original_id = NULL, cause = NULL, action = 'NONE' WHERE id = ?
                    """, Timestamp.from(publishedAt), attempt.id());
            jdbc.update("UPDATE finance.receipt_batches SET status = 'COMPLETED' WHERE id = ?", attempt.batchId());
        });
    }

    private boolean lockActive(Attempt attempt) {
        return !jdbc.query("SELECT id FROM finance.receipt_attempts WHERE id = ? AND status = 'PROCESSING' FOR UPDATE",
                (row, index) -> row.getObject("id"), attempt.id()).isEmpty();
    }

    void finish(Attempt attempt, String status, String cause, String action) {
        transactions.executeWithoutResult(tx -> {
            if (!lockActive(attempt)) return;
            jdbc.update("""
                    UPDATE finance.receipt_attempts SET status = ?, finished_at = ?, cause = ?, action = ?,
                        stage = CASE WHEN ? = 'VALIDATED' THEN 'AWAITING_PUBLICATION' ELSE stage END,
                        original_id = CASE WHEN ? = 'VALIDATED' THEN NULL ELSE original_id END
                    WHERE id = ?
                    """, status, Timestamp.from(clock.instant()), cause, action, status, status, attempt.id());
            jdbc.update("UPDATE finance.receipt_batches SET status = ? WHERE id = ?",
                    status.equals("VALIDATED") ? "WAITING" : status, attempt.batchId());
        });
        if (cause != null && !cause.equals("DOCUMENT_REJECTED")) diagnostic(attempt, cause);
    }

    private void diagnostic(Attempt attempt, String cause) {
        LoggerFactory.getLogger(ReceiptProcessor.class).warn(
                "receipt_attempt={} stage={} cause={}", attempt == null ? "none" : attempt.id(),
                switch (cause) {
                    case "XLSX_GENERATION_FAILED" -> "GENERATING";
                    case "XLSX_PUBLICATION_FAILED" -> "PUBLISHING";
                    default -> "COORDINATING";
                }, cause);
    }

    @PreDestroy
    public void stop() { ready = false; reader.shutdownNow(); }

    record Attempt(UUID id, UUID batchId) {}
}
