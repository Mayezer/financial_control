package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class ReportControllerTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final ReportController controller = new ReportController(jdbc);

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "0", "13", "-1", "1.5", "abc", "999999999999", "11 OR 1=1"})
    void rejectsMissingOrInvalidMonthBeforeQuerying(String month) {
        var response = controller.monthly(month, "2025");
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((TransactionController.ApiError) response.getBody()).fields().containsKey("month"));
        verifyNoInteractions(jdbc);
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "0", "-2025", "10000", "2e3", "2025.0", "2025'", " 2025 "})
    void rejectsMissingOrInvalidYearBeforeQuerying(String year) {
        var response = controller.monthly("11", year);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((TransactionController.ApiError) response.getBody()).fields().containsKey("year"));
        verifyNoInteractions(jdbc);
    }

    @Test
    void reportsBothMissingFieldsTogether() {
        var response = controller.monthly(null, null);
        assertEquals(2, ((TransactionController.ApiError) response.getBody()).fields().size());
        verifyNoInteractions(jdbc);
    }

    @Test
    void returnsZeroTotalsAndNoGroupsForAnEmptyMonth() {
        when(jdbc.query(anyString(), org.mockito.ArgumentMatchers.<RowMapper<ReportController.CategoryReport>>any(), eq(11), eq(2025)))
                .thenReturn(List.of());
        var report = (ReportController.MonthlyReport) controller.monthly("11", "2025").getBody();
        assertEquals(new ReportController.MonthlyReport(11, 2025, "0.00", "0.00", "0.00", 0, List.of()), report);
    }

    @Test
    void derivesExactMonthlyTotalsFromTheSameCategoryGroups() {
        var categories = List.of(
                new ReportController.CategoryReport(1, "Shared name", "9007199254740993.01", "0.10", 2),
                new ReportController.CategoryReport(2, "Shared name", "0.20", "0.20", 2));
        when(jdbc.query(anyString(), org.mockito.ArgumentMatchers.<RowMapper<ReportController.CategoryReport>>any(), eq(11), eq(2025)))
                .thenReturn(categories);
        var report = (ReportController.MonthlyReport) controller.monthly("11", "2025").getBody();
        assertEquals("9007199254740993.21", report.income());
        assertEquals("0.30", report.expenses());
        assertEquals("9007199254740992.91", report.balance());
        assertEquals(4, report.transactionCount());
        assertEquals(categories, report.categories());
    }

    @Test
    void pdfUsesTheSameValidationBeforeReadingAnyFinancialData() throws Exception {
        var response = controller.pdf("13", "2025");
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((TransactionController.ApiError) response.getBody()).fields().containsKey("month"));
        verifyNoInteractions(jdbc);
    }

    @Test
    void pdfReturnsAnAttachmentForAnEmptyValidPeriod() throws Exception {
        when(jdbc.query(anyString(), org.mockito.ArgumentMatchers.<RowMapper<ReportController.CategoryReport>>any(), eq(11), eq(2025)))
                .thenReturn(List.of());
        var response = controller.pdf("11", "2025");
        assertEquals(200, response.getStatusCode().value());
        assertEquals("application/pdf", response.getHeaders().getContentType().toString());
        assertEquals("no-store", response.getHeaders().getCacheControl());
        assertEquals(true, response.getHeaders().getFirst("Content-Disposition").contains("relatorio-mensal-2025-11.pdf"));
        assertEquals(true, new String((byte[]) response.getBody(), 0, 5, java.nio.charset.StandardCharsets.US_ASCII).equals("%PDF-"));
    }
}
