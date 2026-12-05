package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import java.time.Clock;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class ReceiptProcessorTest {
    @Test
    void deadlineInterruptsReaderAndRecordsInterruptionWithoutExposingException() throws Exception {
        var stopped = new CountDownLatch(1);
        var outcome = new AtomicReference<String>();
        var processor = processor(Duration.ofMillis(100), stopped, outcome, false);
        try {
            processor.start();
            processor.processNext();
            assertTrue(stopped.await(2, TimeUnit.SECONDS));
            assertEquals("INTERRUPTED:ATTEMPT_TIMEOUT:REPROCESS", outcome.get());
        } finally { processor.stop(); }
    }

    @Test
    void shutdownInterruptsReaderAndPreservesCoordinatorInterruptionFlag() throws Exception {
        var stopped = new CountDownLatch(1);
        var outcome = new AtomicReference<String>();
        var interrupted = new AtomicBoolean();
        var processor = processor(Duration.ofSeconds(20), stopped, outcome, false);
        processor.start();
        var thread = new Thread(() -> {
            processor.processNext();
            interrupted.set(Thread.currentThread().isInterrupted());
        });
        try {
            thread.start();
            thread.interrupt();
            thread.join(2000);
            assertFalse(thread.isAlive());
            assertTrue(interrupted.get());
            assertEquals("INTERRUPTED:PROCESS_STOPPED:REPROCESS", outcome.get());
        } finally { processor.stop(); }
    }

    @Test
    void unexpectedReaderFailureRecordsControlledCause() {
        var outcome = new AtomicReference<String>();
        var processor = processor(Duration.ofSeconds(2), new CountDownLatch(1), outcome, true);
        try {
            processor.start();
            processor.processNext();
            assertEquals("FAILED:PROCESSING_FAILED:REPROCESS", outcome.get());
            assertFalse(outcome.get().contains("private-sentinel"));
        } finally { processor.stop(); }
    }

    private ReceiptProcessor processor(Duration deadline, CountDownLatch stopped, AtomicReference<String> outcome, boolean fail) {
        return new ReceiptProcessor(mock(JdbcTemplate.class), new TransactionTemplate(mock(PlatformTransactionManager.class)),
                Clock.systemUTC(), deadline) {
            @Override Attempt claim() { return new Attempt(UUID.randomUUID(), UUID.randomUUID()); }
            @Override void read(Attempt attempt) {
                if (fail) throw new IllegalStateException("private-sentinel");
                try { new CountDownLatch(1).await(); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); stopped.countDown(); }
            }
            @Override void finish(Attempt attempt, String status, String cause, String action) {
                outcome.set(status + ":" + cause + ":" + action);
            }
        };
    }
}
