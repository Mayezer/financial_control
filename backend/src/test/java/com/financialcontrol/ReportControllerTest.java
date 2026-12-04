package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.jdbc.core.JdbcTemplate;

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
}
