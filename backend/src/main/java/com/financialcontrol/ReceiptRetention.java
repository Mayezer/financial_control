package com.financialcontrol;

import java.sql.Timestamp;
import java.time.Clock;

import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.annotation.Order;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@EnableScheduling
public class ReceiptRetention {
    private final JdbcTemplate jdbc;
    private final Clock clock;

    public ReceiptRetention(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    @EventListener(ApplicationReadyEvent.class)
    @Order(1)
    @Scheduled(fixedDelay = 3_600_000, initialDelay = 3_600_000)
    public void cleanExpiredOriginals() {
        try {
            jdbc.update("""
                    WITH expired AS (
                        SELECT b.id FROM finance.receipt_batches b
                        WHERE b.originals_expire_at <= ? AND b.status <> 'PROCESSING'
                          AND NOT EXISTS (SELECT 1 FROM finance.receipt_attempts a WHERE a.batch_id = b.id AND a.status = 'PROCESSING')
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE finance.receipt_originals o SET content = NULL FROM expired b
                    WHERE o.batch_id = b.id AND o.content IS NOT NULL
                    """, Timestamp.from(clock.instant()));
        } catch (DataAccessException error) {
            LoggerFactory.getLogger(ReceiptRetention.class).warn("receipt_original_cleanup_failed; retry_in_one_hour");
        }
        try {
            jdbc.update("UPDATE finance.receipt_spreadsheets SET content = NULL WHERE expires_at <= ? AND content IS NOT NULL",
                    Timestamp.from(clock.instant()));
        } catch (DataAccessException error) {
            LoggerFactory.getLogger(ReceiptRetention.class).warn("receipt_spreadsheet_cleanup_failed; retry_in_one_hour");
        }
    }
}
