package com.financialcontrol;

import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/reports")
public class ReportController {
    private final JdbcTemplate jdbc;

    public ReportController(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @GetMapping("/monthly")
    public ResponseEntity<?> monthly(@RequestParam(required = false) String month,
            @RequestParam(required = false) String year) {
        var fields = new LinkedHashMap<String, String>();
        if (month == null || !month.matches("[0-9]{1,2}") || Integer.parseInt(month) < 1 || Integer.parseInt(month) > 12) {
            fields.put("month", "Selecione um mês de 1 a 12.");
        }
        if (year == null || !year.matches("[0-9]{1,4}") || Integer.parseInt(year) < 1) {
            fields.put("year", "Informe um ano de 1 a 9999.");
        }
        if (!fields.isEmpty()) return ResponseEntity.badRequest().body(
                new TransactionController.ApiError("Confira os campos indicados.", fields));

        int selectedMonth = Integer.parseInt(month);
        int selectedYear = Integer.parseInt(year);
        return ResponseEntity.ok(jdbc.queryForObject("""
                SELECT COALESCE(SUM(amount) FILTER (WHERE type = 'INCOME'), 0) AS income,
                    COALESCE(SUM(amount) FILTER (WHERE type = 'EXPENSE'), 0) AS expenses,
                    COUNT(*) AS transaction_count
                FROM finance.transactions
                WHERE EXTRACT(MONTH FROM movement_date) = ? AND EXTRACT(YEAR FROM movement_date) = ?
                """, (row, index) -> {
                    var income = row.getBigDecimal("income").setScale(2);
                    var expenses = row.getBigDecimal("expenses").setScale(2);
                    return new MonthlyReport(selectedMonth, selectedYear, income.toPlainString(), expenses.toPlainString(),
                            income.subtract(expenses).toPlainString(), row.getLong("transaction_count"));
                }, selectedMonth, selectedYear));
    }

    @ExceptionHandler(DataAccessException.class)
    public ResponseEntity<TransactionController.ApiError> unavailable() {
        return ResponseEntity.status(503).body(new TransactionController.ApiError(
                "Não foi possível consultar o relatório. Confira os serviços locais e tente novamente.", Map.of()));
    }

    public record MonthlyReport(int month, int year, String income, String expenses, String balance, long transactionCount) {}
}
