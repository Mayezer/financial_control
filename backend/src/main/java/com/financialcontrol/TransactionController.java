package com.financialcontrol;

import java.math.BigDecimal;
import java.sql.Date;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Clock;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestHeader;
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

    @PostMapping
    public ResponseEntity<?> create(@RequestBody TransactionInput input,
            @RequestHeader(value = "Idempotency-Key", required = false) String requestKey) {
        if (requestKey == null || !requestKey.matches("[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")) {
            return ResponseEntity.badRequest().body(new ApiError(
                    "Envie uma identidade UUID no cabeçalho Idempotency-Key.", Map.of()));
        }
        var requestId = UUID.fromString(requestKey);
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
        if (!fields.isEmpty()) return invalid(fields);

        var description = input.description() == null ? "" : ((String) input.description()).strip();
        var saved = jdbc.query("""
                INSERT INTO finance.transactions (type, amount, category_id, movement_date, description, request_id)
                SELECT ?, ?, id, ?, ?, ? FROM finance.categories WHERE id = ?
                ON CONFLICT (request_id) DO NOTHING
                RETURNING id, type, amount, category_id, movement_date, description
                """, TransactionController::transaction, input.type(), amount, Date.valueOf(movementDate),
                description, requestId, categoryId);
        if (!saved.isEmpty()) return ResponseEntity.status(201).body(saved.getFirst());

        // Uma segunda consulta vê também o envio concorrente que acabou de confirmar a gravação.
        var previous = jdbc.query("""
                SELECT id, type, amount, category_id, movement_date, description
                FROM finance.transactions WHERE request_id = ?
                """, TransactionController::transaction, requestId);
        if (previous.isEmpty()) return invalid(Map.of("categoryId", "Selecione uma categoria existente."));
        var transaction = previous.getFirst();
        if (!transaction.type().equals(input.type()) || new BigDecimal(transaction.amount()).compareTo(amount) != 0
                || transaction.categoryId() != categoryId || !transaction.movementDate().equals(movementDate)
                || !transaction.description().equals(description)) {
            return ResponseEntity.status(409).body(new ApiError(
                    "Esta solicitação já foi usada com outros dados. Nenhum novo lançamento foi criado.", Map.of()));
        }
        return ResponseEntity.status(201).body(transaction);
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

    @ExceptionHandler(DataAccessException.class)
    public ResponseEntity<ApiError> unavailable() {
        return ResponseEntity.status(503).body(new ApiError(
                "Não foi possível confirmar o lançamento. Confira os serviços locais antes de tentar novamente.", Map.of()));
    }

    public record CalendarContext(LocalDate today, String timeZone) {}
    public record TransactionInput(Object type, Object amount, Object categoryId, Object movementDate, Object description) {}
    public record Transaction(long id, String type, String amount, long categoryId, LocalDate movementDate, String description) {}
    public record ApiError(String message, Map<String, String> fields) {}
}
