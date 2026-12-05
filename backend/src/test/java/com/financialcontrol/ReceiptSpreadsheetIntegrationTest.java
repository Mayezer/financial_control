package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

/** Runs only against the disposable PostgreSQL created by the spreadsheet/recovery verifiers. */
@EnabledIfEnvironmentVariable(named = "RECEIPT_XLSX_INTEGRATION", matches = "1")
class ReceiptSpreadsheetIntegrationTest {
    @Test
    void generationFailurePersistsControlledCauseAndBlocksDownloadWithRealPostgres() {
        verifyFailure(false);
    }

    @Test
    void lateGenerationCannotReplacePersistedInterruption() {
        verifyFailure(true);
    }

    @ParameterizedTest
    @ValueSource(strings = {"READING_VALIDATING", "GENERATING", "PUBLISHING"})
    void startupRecoversEachAbandonedStageAndRejectsLatePublication(String stage) {
        withRecoveryFixture((jdbc, processor, attempt) -> {
            jdbc.update("UPDATE finance.receipt_attempts SET stage = ? WHERE id = ?", stage, attempt.id());
            processor.start();
            var controller = new ReceiptBatchController(jdbc, Clock.systemUTC());
            var recovered = controller.list().batches().stream().filter(b -> b.id().equals(attempt.batchId())).findFirst().orElseThrow();
            assertEquals("INTERRUPTED", recovered.status());
            assertTrue(recovered.originalsAvailable());
            assertEquals(1, recovered.attempts().size());
            var history = recovered.attempts().getFirst();
            assertEquals(attempt.id(), history.id());
            assertEquals("INTERRUPTED", history.status());
            assertEquals(stage, history.stage());
            assertEquals("PROCESS_STOPPED", history.cause());
            assertEquals("REPROCESS", history.action());
            assertNotNull(history.finishedAt());
            assertEquals(1, history.processed());
            assertNotNull(history.originalId());
            assertNull(recovered.spreadsheet());
            assertEquals(409, controller.download(attempt.batchId()).getStatusCode().value());

            processor.start();
            processor.publish(attempt, new byte[] {1, 2, 3});
            assertEquals(recovered, controller.list().batches().stream().filter(b -> b.id().equals(attempt.batchId())).findFirst().orElseThrow());
            assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id=?", Integer.class, attempt.batchId()));
        });
    }

    @Test
    void startupPreservesConfirmedBytesAttemptAndRetention() {
        withRecoveryFixture((jdbc, processor, attempt) -> {
            var content = new byte[] {1, 2, 3};
            processor.publish(attempt, content);
            var controller = new ReceiptBatchController(jdbc, Clock.systemUTC());
            var before = controller.list().batches().stream().filter(b -> b.id().equals(attempt.batchId())).findFirst().orElseThrow();
            assertEquals("COMPLETED", before.status());
            processor.start();
            processor.start();
            processor.finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
            processor.publish(attempt, new byte[] {9});
            assertEquals(before, controller.list().batches().stream().filter(b -> b.id().equals(attempt.batchId())).findFirst().orElseThrow());
            assertArrayEquals(content, (byte[]) controller.download(attempt.batchId()).getBody());
            assertEquals(attempt.id(), jdbc.queryForObject("SELECT attempt_id FROM finance.receipt_spreadsheets WHERE batch_id=?", UUID.class, attempt.batchId()));
        });
    }

    @Test
    void failedRecoveryRollsBackAttemptAndBatchTogetherAndCanBeRetried() {
        withRecoveryFixture((jdbc, processor, attempt) -> {
            jdbc.execute("""
                    CREATE FUNCTION finance.f210_fail_recovery() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'private-recovery-sentinel'; END $$;
                    CREATE TRIGGER f210_fail_recovery BEFORE UPDATE ON finance.receipt_batches
                    FOR EACH ROW WHEN (NEW.status='INTERRUPTED') EXECUTE FUNCTION finance.f210_fail_recovery();
                    """);
            try {
                assertThrows(DataAccessException.class, processor::start);
                assertEquals("PROCESSING", jdbc.queryForObject("SELECT status FROM finance.receipt_attempts WHERE id=?", String.class, attempt.id()));
                assertEquals("PROCESSING", jdbc.queryForObject("SELECT status FROM finance.receipt_batches WHERE id=?", String.class, attempt.batchId()));
                assertNull(jdbc.queryForObject("SELECT finished_at FROM finance.receipt_attempts WHERE id=?", java.sql.Timestamp.class, attempt.id()));
            } finally {
                jdbc.execute("DROP TRIGGER f210_fail_recovery ON finance.receipt_batches; DROP FUNCTION finance.f210_fail_recovery()");
            }
            processor.start();
            assertEquals("INTERRUPTED", jdbc.queryForObject("SELECT status FROM finance.receipt_batches WHERE id=?", String.class, attempt.batchId()));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM finance.receipt_originals WHERE batch_id=? AND content IS NOT NULL", Integer.class, attempt.batchId()));
        });
    }

    private void withRecoveryFixture(RecoveryCheck check) {
        var source = new DriverManagerDataSource("jdbc:postgresql://database:5432/" + System.getenv("POSTGRES_DB"),
                System.getenv("POSTGRES_USER"), System.getenv("POSTGRES_PASSWORD"));
        var jdbc = new JdbcTemplate(source);
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(source));
        var attempt = new ReceiptProcessor.Attempt(UUID.randomUUID(), UUID.randomUUID());
        var originalId = UUID.randomUUID();
        var processor = new ReceiptProcessor(jdbc, transactions, Clock.systemUTC(), new ReceiptSpreadsheet());
        try {
            transactions.executeWithoutResult(tx -> {
                jdbc.update("""
                        INSERT INTO finance.receipt_batches(id,status,file_count,total_bytes,upload_confirmed_at,originals_expire_at)
                        VALUES (?,'PROCESSING',1,1,now(),now()+interval '168 hours')
                        """, attempt.batchId());
                jdbc.update("""
                        INSERT INTO finance.receipt_originals(id,batch_id,position,filename,media_type,size_bytes,sha256,page_count,content)
                        VALUES (?,?,1,'synthetic.pdf','application/pdf',1,repeat('a',64),1,decode('00','hex'))
                        """, originalId, attempt.batchId());
                jdbc.update("""
                        INSERT INTO finance.receipt_attempts(id,batch_id,status,stage,started_at,original_id)
                        VALUES (?,?,'PROCESSING','READING_VALIDATING',now(),?)
                        """, attempt.id(), attempt.batchId(), originalId);
                jdbc.update("""
                        INSERT INTO finance.receipt_attempt_documents(attempt_id,original_id,emission_date,amount,issuer_name)
                        VALUES (?,?,'2025-11-01',80.00,'Emissor fictício')
                        """, attempt.id(), originalId);
            });
            check.run(jdbc, processor, attempt);
        } finally {
            processor.stop();
            transactions.executeWithoutResult(tx -> {
                jdbc.update("DELETE FROM finance.receipt_spreadsheets WHERE batch_id=?", attempt.batchId());
                jdbc.update("DELETE FROM finance.receipt_attempt_documents WHERE attempt_id=?", attempt.id());
                jdbc.update("DELETE FROM finance.receipt_attempts WHERE id=?", attempt.id());
                jdbc.update("DELETE FROM finance.receipt_batches WHERE id=?", attempt.batchId());
            });
        }
    }

    private interface RecoveryCheck {
        void run(JdbcTemplate jdbc, ReceiptProcessor processor, ReceiptProcessor.Attempt attempt);
    }

    private void verifyFailure(boolean interrupted) {
        var source = new DriverManagerDataSource("jdbc:postgresql://database:5432/" + System.getenv("POSTGRES_DB"),
                System.getenv("POSTGRES_USER"), System.getenv("POSTGRES_PASSWORD"));
        var jdbc = new JdbcTemplate(source);
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(source));
        var batchId = UUID.randomUUID();
        var originalId = UUID.randomUUID();
        var attempt = new ReceiptProcessor.Attempt(UUID.randomUUID(), batchId);
        var generator = new ReceiptSpreadsheet() {
            @Override byte[] generate(List<ReceiptValidator.Result> documents) throws IOException {
                if (interrupted) fail("An interrupted attempt must never start generation.");
                throw new IOException("private-generation-sentinel");
            }
        };
        var processor = new ReceiptProcessor(jdbc, transactions, Clock.systemUTC(), generator);
        try {
            transactions.executeWithoutResult(tx -> {
                jdbc.update("""
                        INSERT INTO finance.receipt_batches (id,status,file_count,total_bytes,upload_confirmed_at,originals_expire_at)
                        VALUES (?,'PROCESSING',1,1,now(),now()+interval '168 hours')
                        """, batchId);
                jdbc.update("""
                        INSERT INTO finance.receipt_originals (id,batch_id,position,filename,media_type,size_bytes,sha256,page_count,content)
                        VALUES (?,?,1,'synthetic.pdf','application/pdf',1,repeat('a',64),1,decode('00','hex'))
                        """, originalId, batchId);
                jdbc.update("""
                        INSERT INTO finance.receipt_attempts (id,batch_id,status,stage,started_at)
                        VALUES (?,?,'PROCESSING','READING_VALIDATING',now())
                        """, attempt.id(), batchId);
                jdbc.update("""
                        INSERT INTO finance.receipt_attempt_documents (attempt_id,original_id,emission_date,amount,issuer_name)
                        VALUES (?,?,'2025-11-01',80.00,'Emissor fictício')
                        """, attempt.id(), originalId);
            });
            if (interrupted) processor.finish(attempt, "INTERRUPTED", "PROCESS_STOPPED", "REPROCESS");
            processor.export(attempt, List.of(new ReceiptValidator.Result(originalId, "synthetic.pdf", "a".repeat(64),
                    new ReceiptValidator.Fields(LocalDate.of(2025, 11, 1), new BigDecimal("80.00"), "Emissor fictício"), List.of())));
            assertEquals(interrupted ? "INTERRUPTED" : "FAILED", jdbc.queryForObject(
                    "SELECT status FROM finance.receipt_batches WHERE id=?", String.class, batchId));
            assertEquals(interrupted ? "PROCESS_STOPPED" : "XLSX_GENERATION_FAILED", jdbc.queryForObject(
                    "SELECT cause FROM finance.receipt_attempts WHERE id=?", String.class, attempt.id()));
            assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id=?", Integer.class, batchId));
            assertEquals(409, new ReceiptBatchController(jdbc, Clock.systemUTC()).download(batchId).getStatusCode().value());
        } finally {
            processor.stop();
            transactions.executeWithoutResult(tx -> {
                jdbc.update("DELETE FROM finance.receipt_attempt_issues WHERE attempt_id=?", attempt.id());
                jdbc.update("DELETE FROM finance.receipt_attempt_documents WHERE attempt_id=?", attempt.id());
                jdbc.update("DELETE FROM finance.receipt_attempts WHERE id=?", attempt.id());
                jdbc.update("DELETE FROM finance.receipt_batches WHERE id=?", batchId);
            });
        }
    }
}
