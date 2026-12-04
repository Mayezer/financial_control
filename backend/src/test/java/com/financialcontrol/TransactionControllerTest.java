package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.math.BigDecimal;
import java.sql.Date;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

import com.financialcontrol.TransactionController.ApiError;
import com.financialcontrol.TransactionController.Transaction;
import com.financialcontrol.TransactionController.TransactionInput;

class TransactionControllerTest {
    private static final String KEY = "b4dc49a1-be64-4f6f-9b8c-cb68054d0c95";
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final Clock clock = Clock.fixed(Instant.parse("2026-12-05T01:30:00Z"), ZoneId.of("America/Sao_Paulo"));
    private final TransactionController controller = new TransactionController(jdbc, clock);

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "0", "0.00", "-1.00", "letras", "1.001", "1.000", "NaN", "Infinity", "1e3", "80,00", " 80.00 "})
    void rejectsInvalidAmountsBeforeAccessingTheDatabase(String amount) {
        var response = controller.create(new TransactionInput("EXPENSE", amount, 7, "2026-12-04", null), KEY);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((ApiError) response.getBody()).fields().containsKey("amount"));
        assertEquals(400, controller.update(1, new TransactionInput("EXPENSE", amount, 7, "2026-12-04", null)).getStatusCode().value());
        verifyNoInteractions(jdbc);
    }

    @ParameterizedTest
    @ValueSource(strings = {"2026-02-31", "2026-02-29", "2026-13-01", "04/12/2026", "0000-01-01", "2026-12-05"})
    void rejectsInvalidAndFutureCalendarDates(String date) {
        var response = controller.create(new TransactionInput("INCOME", "1000.00", 7, date, ""), KEY);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((ApiError) response.getBody()).fields().containsKey("movementDate"));
        assertEquals(400, controller.update(1, new TransactionInput("INCOME", "1000.00", 7, date, "")).getStatusCode().value());
        verifyNoInteractions(jdbc);
    }

    @Test
    void usesTheConfiguredZoneBeforeAndAfterLocalMidnight() {
        assertEquals(LocalDate.of(2026, 12, 4), controller.context().today());
        assertEquals("America/Sao_Paulo", controller.context().timeZone());
        var afterMidnight = new TransactionController(jdbc,
                Clock.fixed(Instant.parse("2026-12-05T03:00:00Z"), clock.getZone()));
        assertEquals(LocalDate.of(2026, 12, 5), afterMidnight.context().today());
    }

    @Test
    void reportsAllRequiredFieldsAndRejectsNumericMoneyWithoutCoercion() {
        var response = controller.create(new TransactionInput(null, 80.01, null, null, 123), KEY);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(5, ((ApiError) response.getBody()).fields().size());
        verifyNoInteractions(jdbc);
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "TRANSFER", "income"})
    void rejectsMissingAndInvalidTypes(String type) {
        var response = controller.create(new TransactionInput(type, "80.00", 7, "2026-12-04", null), KEY);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((ApiError) response.getBody()).fields().containsKey("type"));
        verifyNoInteractions(jdbc);
    }

    @Test
    void bindsExactMoneyAndCalendarDateAndAcceptsToday() {
        var saved = new Transaction(1, "INCOME", "9007199254740993.01", 7, LocalDate.of(2026, 12, 4), "");
        doReturn(1).when(jdbc).update(anyString(), any(Object[].class));
        doReturn(List.of(saved)).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var response = controller.create(new TransactionInput("INCOME", "9007199254740993.01", 7, "2026-12-04", null), KEY);
        assertEquals(201, response.getStatusCode().value());
        assertEquals(saved, response.getBody());
        verify(jdbc).query(anyString(), any(RowMapper.class), eq("INCOME"), eq(new BigDecimal("9007199254740993.01")),
                eq(7L), eq(Date.valueOf("2026-12-04")), eq(""), eq(UUID.fromString(KEY)));
    }

    @ParameterizedTest
    @NullSource
    @ValueSource(strings = {"", "invalid", "1-1-1-1-1", " b4dc49a1-be64-4f6f-9b8c-cb68054d0c95"})
    void rejectsMissingOrMalformedRequestIdentity(String key) {
        var response = controller.create(new TransactionInput("EXPENSE", "80.00", 7, "2026-12-04", ""), key);
        assertEquals(400, response.getStatusCode().value());
        verifyNoInteractions(jdbc);
    }

    @Test
    void replaysTheConfirmedTransactionWithNormalizedData() {
        var saved = new Transaction(1, "EXPENSE", "80.00", 7, LocalDate.of(2026, 12, 4), "Compras");
        doReturn(List.of(saved)).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var response = controller.create(new TransactionInput("EXPENSE", "80", 7, "2026-12-04", "  Compras  "), KEY);
        assertEquals(201, response.getStatusCode().value());
        assertEquals(saved, response.getBody());
    }

    @Test
    void conflictsWhenARequestIdentityWasUsedForOtherData() {
        var saved = new Transaction(1, "EXPENSE", "80.00", 7, LocalDate.of(2026, 12, 4), "");
        doReturn(List.of(saved)).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var response = controller.create(new TransactionInput("EXPENSE", "81.00", 7, "2026-12-04", ""), KEY);
        assertEquals(409, response.getStatusCode().value());
    }

    @Test
    void reportsANonexistentCategoryWithoutConfirmingACreation() {
        doReturn(List.of()).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var response = controller.create(new TransactionInput("EXPENSE", "80.00", 999, "2026-12-04", ""), KEY);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((ApiError) response.getBody()).fields().containsKey("categoryId"));
    }

    @Test
    void updatesAllFieldsWithExactValuesInOneStatement() {
        var saved = new Transaction(1, "INCOME", "0.10", 8, LocalDate.of(2026, 12, 1), "Correção");
        doReturn(List.of(saved)).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var response = controller.update(1, new TransactionInput("INCOME", "0.10", 8, "2026-12-01", "  Correção  "));
        assertEquals(200, response.getStatusCode().value());
        assertEquals(saved, response.getBody());
        verify(jdbc).query(anyString(), any(RowMapper.class), eq("INCOME"), eq(new BigDecimal("0.10")),
                eq(Date.valueOf("2026-12-01")), eq("Correção"), eq(1L), eq(8L));
    }

    @Test
    void distinguishesMissingTransactionsAndCategories() {
        doReturn(List.of()).when(jdbc).query(anyString(), any(RowMapper.class), any(Object[].class));
        var input = new TransactionInput("EXPENSE", "80.00", 999, "2026-12-04", "");
        doReturn(0L).when(jdbc).queryForObject(anyString(), eq(Long.class), eq(1L));
        assertEquals(404, controller.update(1, input).getStatusCode().value());
        doReturn(1L).when(jdbc).queryForObject(anyString(), eq(Long.class), eq(1L));
        var response = controller.update(1, input);
        assertEquals(400, response.getStatusCode().value());
        assertEquals(true, ((ApiError) response.getBody()).fields().containsKey("categoryId"));
    }

    @Test
    void confirmsDeletionOnlyWhenAnExistingRowWasRemoved() {
        doReturn(1, 0).when(jdbc).update(anyString(), any(Object[].class));
        assertEquals(204, controller.delete(1).getStatusCode().value());
        assertEquals(404, controller.delete(1).getStatusCode().value());
    }

}
