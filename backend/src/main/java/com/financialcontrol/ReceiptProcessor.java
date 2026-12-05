package com.financialcontrol;

import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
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
    private final Duration deadline;
    private final java.util.concurrent.ExecutorService reader = Executors.newVirtualThreadPerTaskExecutor();
    private volatile boolean ready;

    @Autowired
    public ReceiptProcessor(JdbcTemplate jdbc, TransactionTemplate transactions, Clock clock) {
        this(jdbc, transactions, clock, Duration.ofMinutes(10));
    }

    ReceiptProcessor(JdbcTemplate jdbc, TransactionTemplate transactions, Clock clock, Duration deadline) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.clock = clock;
        this.validator = new ReceiptValidator(clock);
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
                    WHERE b.status = 'WAITING' AND b.upload_confirmed_at IS NOT NULL AND b.originals_expire_at > ?
                      AND NOT EXISTS (SELECT 1 FROM finance.receipt_attempts a WHERE a.batch_id = b.id)
                      AND (SELECT count(*) FROM finance.receipt_originals o
                           WHERE o.batch_id = b.id AND o.content IS NOT NULL) = b.file_count
                    ORDER BY b.upload_confirmed_at, b.id LIMIT 1 FOR UPDATE SKIP LOCKED
                    """, (row, index) -> (UUID) row.getObject("id"), Timestamp.from(clock.instant()));
            if (ids.isEmpty()) return null;
            var attempt = new Attempt(UUID.randomUUID(), ids.getFirst());
            jdbc.update("""
                    INSERT INTO finance.receipt_attempts (id, batch_id, status, stage, started_at)
                    VALUES (?, ?, 'PROCESSING', 'READING_VALIDATING', ?)
                    """, attempt.id(), attempt.batchId(), Timestamp.from(clock.instant()));
            jdbc.update("UPDATE finance.receipt_batches SET status = 'PROCESSING' WHERE id = ?", attempt.batchId());
            return attempt;
        });
    }

    void read(Attempt attempt) {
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
        finish(attempt, batch.eligibleForExport() ? "VALIDATED" : "FAILED",
                batch.eligibleForExport() ? null : "DOCUMENT_REJECTED", batch.action().name());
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
                "receipt_attempt={} stage=READING_VALIDATING cause={}", attempt == null ? "none" : attempt.id(), cause);
    }

    @PreDestroy
    public void stop() { ready = false; reader.shutdownNow(); }

    record Attempt(UUID id, UUID batchId) {}
}
