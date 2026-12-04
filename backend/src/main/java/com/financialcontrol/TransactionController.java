package com.financialcontrol;

import java.math.BigDecimal;
import java.sql.Date;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.TransactionException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/transactions")
public class TransactionController {
    private final JdbcTemplate jdbc;
    private final Clock clock;

    public TransactionController(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    @GetMapping("/context")
    public CalendarContext context() {
        return new CalendarContext(LocalDate.now(clock), clock.getZone().getId());
    }

    @GetMapping
    public ResponseEntity<?> list(@RequestParam(required = false) String month,
            @RequestParam(required = false) String year, @RequestParam(required = false) String type,
            @RequestParam(required = false) String categoryId) {
        var fields = new LinkedHashMap<String, String>();
        if (month != null && (!month.matches("[0-9]{1,2}") || Integer.parseInt(month) < 1 || Integer.parseInt(month) > 12)) {
            fields.put("month", "Selecione um mês de 1 a 12.");
        }
        if (year != null && (!year.matches("[0-9]{1,4}") || Integer.parseInt(year) < 1)) {
            fields.put("year", "Informe um ano de 1 a 9999.");
        }
        if (type != null && !"INCOME".equals(type) && !"EXPENSE".equals(type)) {
            fields.put("type", "Selecione Entrada ou Saída.");
        }
        Long category = null;
        if (categoryId != null) {
            try {
                if (categoryId.matches("[0-9]+")) category = Long.valueOf(categoryId);
            } catch (NumberFormatException ignored) {
                // Identificadores fora do intervalo também são filtros inválidos.
            }
            if (category == null || category <= 0) fields.put("categoryId", "Informe uma categoria válida.");
        }
        if (!fields.isEmpty()) return invalid(fields);

        var query = new StringBuilder("""
                SELECT t.id, t.type, t.amount, t.category_id, t.movement_date, t.description, c.name AS category_name
                FROM finance.transactions t JOIN finance.categories c ON c.id = t.category_id WHERE 1 = 1
                """);
        var parameters = new ArrayList<Object>();
        if (month != null) {
            query.append(" AND EXTRACT(MONTH FROM t.movement_date) = ?");
            parameters.add(Integer.parseInt(month));
        }
        if (year != null) {
            query.append(" AND EXTRACT(YEAR FROM t.movement_date) = ?");
            parameters.add(Integer.parseInt(year));
        }
        if (type != null) {
            query.append(" AND t.type = ?");
            parameters.add(type);
        }
        if (category != null) {
            query.append(" AND t.category_id = ?");
            parameters.add(category);
        }
        query.append(" ORDER BY t.movement_date DESC, t.id DESC");
        return ResponseEntity.ok(jdbc.query(query.toString(), (row, index) -> new ListedTransaction(
                row.getLong("id"), row.getString("type"), row.getBigDecimal("amount").toPlainString(),
                row.getLong("category_id"), row.getDate("movement_date").toLocalDate(), row.getString("description"),
                row.getString("category_name")), parameters.toArray()));
    }

    @PostMapping
    @Transactional
    public ResponseEntity<?> create(@RequestBody TransactionInput input,
            @RequestHeader(value = "Idempotency-Key", required = false) String requestKey) {
        if (requestKey == null || !requestKey.matches("[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")) {
            return ResponseEntity.badRequest().body(new ApiError(
                    "Envie uma identidade UUID no cabeçalho Idempotency-Key.", Map.of()));
        }
        var requestId = UUID.fromString(requestKey);
        var value = validate(input);
        if (!value.fields().isEmpty()) return invalid(value.fields());
        // A identidade e o resultado original sobrevivem à edição e à exclusão do lançamento.
        int claimed = jdbc.update("""
                INSERT INTO finance.transaction_requests (request_id, type, amount, category_id, movement_date, description)
                SELECT ?, ?, ?, id, ?, ? FROM finance.categories WHERE id = ?
                ON CONFLICT (request_id) DO NOTHING
                """, requestId, input.type(), value.amount(), Date.valueOf(value.movementDate()),
                value.description(), value.categoryId());
        if (claimed == 1) {
            var saved = jdbc.query("""
                    INSERT INTO finance.transactions (type, amount, category_id, movement_date, description, request_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    RETURNING id, type, amount, category_id, movement_date, description
                    """, TransactionController::transaction, input.type(), value.amount(), value.categoryId(),
                    Date.valueOf(value.movementDate()), value.description(), requestId).getFirst();
            jdbc.update("UPDATE finance.transaction_requests SET id = ? WHERE request_id = ?", saved.id(), requestId);
            return ResponseEntity.status(201).body(saved);
        }

        var previous = jdbc.query("""
                SELECT id, type, amount, category_id, movement_date, description
                FROM finance.transaction_requests WHERE request_id = ?
                """, TransactionController::transaction, requestId);
        if (previous.isEmpty()) return invalid(Map.of("categoryId", "Selecione uma categoria existente."));
        var transaction = previous.getFirst();
        if (!transaction.type().equals(input.type()) || new BigDecimal(transaction.amount()).compareTo(value.amount()) != 0
                || transaction.categoryId() != value.categoryId() || !transaction.movementDate().equals(value.movementDate())
                || !transaction.description().equals(value.description())) {
            return ResponseEntity.status(409).body(new ApiError(
                    "Esta solicitação já foi usada com outros dados. Nenhum novo lançamento foi criado.", Map.of()));
        }
        return ResponseEntity.status(201).body(transaction);
    }

    @PutMapping("/{id}")
    public ResponseEntity<?> update(@PathVariable long id, @RequestBody TransactionInput input) {
        var value = validate(input);
        if (!value.fields().isEmpty()) return invalid(value.fields());
        var saved = jdbc.query("""
                UPDATE finance.transactions t SET type = ?, amount = ?, category_id = c.id,
                    movement_date = ?, description = ?
                FROM finance.categories c WHERE t.id = ? AND c.id = ?
                RETURNING t.id, t.type, t.amount, t.category_id, t.movement_date, t.description
                """, TransactionController::transaction, input.type(), value.amount(), Date.valueOf(value.movementDate()),
                value.description(), id, value.categoryId());
        if (!saved.isEmpty()) return ResponseEntity.ok(saved.getFirst());
        if (jdbc.queryForObject("SELECT count(*) FROM finance.transactions WHERE id = ?", Long.class, id) == 0) {
            return notFound();
        }
        return invalid(Map.of("categoryId", "Selecione uma categoria existente."));
    }

    @DeleteMapping("/{id}")
    public ResponseEntity<?> delete(@PathVariable long id) {
        if (jdbc.update("DELETE FROM finance.transactions WHERE id = ?", id) == 0) return notFound();
        return ResponseEntity.noContent().build();
    }

    private static ResponseEntity<ApiError> notFound() {
        return ResponseEntity.status(404).body(new ApiError("Este lançamento não existe mais. Atualize o extrato.", Map.of()));
    }

    private ValidatedInput validate(TransactionInput input) {
        var fields = new LinkedHashMap<String, String>();
        if (!"INCOME".equals(input.type()) && !"EXPENSE".equals(input.type())) {
            fields.put("type", "Selecione Entrada ou Saída.");
        }
        BigDecimal amount = null;
        if (input.amount() instanceof String value && value.matches("[0-9]+(?:\\.[0-9]{1,2})?")) {
            amount = new BigDecimal(value).setScale(2);
        }
        if (amount == null || amount.signum() <= 0) {
            fields.put("amount", "Informe um valor maior que zero, com até duas casas decimais.");
        }
        long categoryId = 0;
        if (input.categoryId() instanceof Integer value) categoryId = value.longValue();
        else if (input.categoryId() instanceof Long value) categoryId = value;
        if (categoryId <= 0) fields.put("categoryId", "Selecione uma categoria existente.");

        LocalDate movementDate = null;
        if (input.movementDate() instanceof String value && value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}")) {
            try {
                movementDate = LocalDate.parse(value);
                if (movementDate.getYear() == 0) movementDate = null;
            } catch (DateTimeParseException ignored) {
                // Datas inexistentes devem aparecer no próprio campo.
            }
        }
        if (movementDate == null) fields.put("movementDate", "Informe uma data válida.");
        else if (movementDate.isAfter(LocalDate.now(clock))) {
            fields.put("movementDate", "A data não pode estar no futuro.");
        }
        if (input.description() != null && !(input.description() instanceof String)) {
            fields.put("description", "Informe uma descrição em texto ou deixe em branco.");
        }
        var description = input.description() instanceof String value ? value.strip() : "";
        return new ValidatedInput(amount, categoryId, movementDate, description, fields);
    }

    private static ResponseEntity<ApiError> invalid(Map<String, String> fields) {
        return ResponseEntity.badRequest().body(new ApiError("Confira os campos indicados.", fields));
    }

    private static Transaction transaction(ResultSet row, int index) throws SQLException {
        return new Transaction(row.getLong("id"), row.getString("type"), row.getBigDecimal("amount").toPlainString(),
                row.getLong("category_id"), row.getDate("movement_date").toLocalDate(), row.getString("description"));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<ApiError> invalidBody() {
        return ResponseEntity.badRequest().body(new ApiError("Envie os campos do lançamento em um objeto JSON.", Map.of()));
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    public ResponseEntity<ApiError> unavailable() {
        return ResponseEntity.status(503).body(new ApiError(
                "Não foi possível acessar os lançamentos. Confira os serviços locais antes de tentar novamente.", Map.of()));
    }

    private record ValidatedInput(BigDecimal amount, long categoryId, LocalDate movementDate, String description,
            Map<String, String> fields) {}

    public record CalendarContext(LocalDate today, String timeZone) {}
    public record TransactionInput(Object type, Object amount, Object categoryId, Object movementDate, Object description) {}
    public record Transaction(long id, String type, String amount, long categoryId, LocalDate movementDate, String description) {}
    public record ListedTransaction(long id, String type, String amount, long categoryId, LocalDate movementDate,
            String description, String categoryName) {}
    public record ApiError(String message, Map<String, String> fields) {}
}
