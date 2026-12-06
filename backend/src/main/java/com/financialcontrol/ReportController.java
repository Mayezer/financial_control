package com.financialcontrol;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.TransactionException;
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
        var categories = jdbc.query("""
                SELECT c.id AS category_id, c.name AS category_name,
                    COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'INCOME'), 0) AS income,
                    COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'EXPENSE'), 0) AS expenses,
                    COUNT(*) AS transaction_count
                FROM finance.transactions t JOIN finance.categories c ON c.id = t.category_id
                WHERE EXTRACT(MONTH FROM t.movement_date) = ? AND EXTRACT(YEAR FROM t.movement_date) = ?
                GROUP BY c.id, c.name
                ORDER BY lower(c.name), c.name, c.id
                """, (row, index) -> new CategoryReport(row.getLong("category_id"), row.getString("category_name"),
                        row.getBigDecimal("income").setScale(2).toPlainString(),
                        row.getBigDecimal("expenses").setScale(2).toPlainString(), row.getLong("transaction_count")),
                selectedMonth, selectedYear);
        var income = BigDecimal.ZERO.setScale(2);
        var expenses = BigDecimal.ZERO.setScale(2);
        long count = 0;
        for (var category : categories) {
            income = income.add(new BigDecimal(category.income()));
            expenses = expenses.add(new BigDecimal(category.expenses()));
            count += category.transactionCount();
        }
        return ResponseEntity.ok(new MonthlyReport(selectedMonth, selectedYear, income.toPlainString(), expenses.toPlainString(),
                income.subtract(expenses).toPlainString(), count, categories));
    }

    @GetMapping("/monthly/pdf")
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ResponseEntity<?> pdf(@RequestParam(required = false) String month,
            @RequestParam(required = false) String year) throws IOException {
        var response = monthly(month, year);
        if (!(response.getBody() instanceof MonthlyReport report)) return response;
        var entries = jdbc.query("""
                SELECT t.movement_date, t.type, t.amount, c.name AS category_name, t.description
                FROM finance.transactions t JOIN finance.categories c ON c.id = t.category_id
                WHERE EXTRACT(MONTH FROM t.movement_date) = ? AND EXTRACT(YEAR FROM t.movement_date) = ?
                ORDER BY t.movement_date, t.id
                """, (row, index) -> new ReportEntry(row.getDate("movement_date").toLocalDate(), row.getString("type"),
                        row.getBigDecimal("amount").setScale(2).toPlainString(), row.getString("category_name"),
                        row.getString("description")), report.month(), report.year());
        byte[] content = MonthlyReportPdf.generate(report, entries);
        return ResponseEntity.ok().header("Cache-Control", "no-store").header("X-Content-Type-Options", "nosniff")
                .header("Content-Disposition", "attachment; filename=\"relatorio-mensal-%04d-%02d.pdf\"".formatted(report.year(), report.month()))
                .contentType(org.springframework.http.MediaType.APPLICATION_PDF).contentLength(content.length).body(content);
    }

    @ExceptionHandler(IOException.class)
    public ResponseEntity<TransactionController.ApiError> pdfUnavailable() {
        return ResponseEntity.status(503).body(new TransactionController.ApiError(
                "Não foi possível gerar o PDF. Tente novamente.", Map.of()));
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    public ResponseEntity<TransactionController.ApiError> unavailable() {
        return ResponseEntity.status(503).body(new TransactionController.ApiError(
                "Não foi possível consultar o relatório. Confira os serviços locais e tente novamente.", Map.of()));
    }

    public record MonthlyReport(int month, int year, String income, String expenses, String balance,
            long transactionCount, List<CategoryReport> categories) {}

    public record CategoryReport(long categoryId, String categoryName, String income, String expenses, long transactionCount) {}
    public record ReportEntry(LocalDate date, String type, String amount, String category, String description) {}
}
