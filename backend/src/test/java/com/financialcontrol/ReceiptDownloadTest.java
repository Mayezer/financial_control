package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import java.sql.ResultSet;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class ReceiptDownloadTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final UUID id = UUID.randomUUID();
    private final Instant expiry = Instant.parse("2026-12-12T12:00:00Z");

    @Test
    void authorizesOnlyPublishedCompletedResultAndExpiresAtExactDeadline() throws Exception {
        var row = mock(ResultSet.class);
        when(row.getString("status")).thenReturn("COMPLETED");
        when(row.getString("attempt_status")).thenReturn("COMPLETED");
        when(row.getTimestamp("expires_at")).thenReturn(Timestamp.from(expiry));
        byte[] content = {80, 75, 3, 4};
        when(row.getBytes("content")).thenReturn(content);
        when(jdbc.query(anyString(), org.mockito.ArgumentMatchers.<RowMapper<Object>>any(), eq(id)))
                .thenAnswer(call -> List.of(call.<RowMapper<?>>getArgument(1).mapRow(row, 0)));
        var result = controller(expiry.minusNanos(1)).download(id);
        assertEquals(200, result.getStatusCode().value());
        assertArrayEquals(content, (byte[]) result.getBody());
        assertEquals("no-store", result.getHeaders().getCacheControl());
        assertEquals("nosniff", result.getHeaders().getFirst("X-Content-Type-Options"));
        assertEquals("comprovantes-" + id + ".xlsx", result.getHeaders().getContentDisposition().getFilename());
        assertEquals(410, controller(expiry).download(id).getStatusCode().value());
        assertEquals(410, controller(expiry.plusSeconds(1)).download(id).getStatusCode().value());
        when(row.getString("status")).thenReturn("FAILED");
        assertEquals(409, controller(expiry.minusSeconds(1)).download(id).getStatusCode().value());
        when(row.getString("status")).thenReturn("COMPLETED");
        when(row.getString("attempt_status")).thenReturn("PROCESSING");
        assertEquals(409, controller(expiry.minusSeconds(1)).download(id).getStatusCode().value());
    }

    @Test
    void missingBatchCannotDownload() {
        assertEquals(404, controller(expiry.minusSeconds(1)).download(id).getStatusCode().value());
    }

    private ReceiptBatchController controller(Instant now) {
        return new ReceiptBatchController(jdbc, Clock.fixed(now, ZoneOffset.UTC));
    }
}
