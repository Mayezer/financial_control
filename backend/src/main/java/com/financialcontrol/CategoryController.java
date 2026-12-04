package com.financialcontrol;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/categories")
public class CategoryController {
    private final JdbcTemplate jdbc;

    public CategoryController(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @GetMapping
    public List<Category> list() {
        return jdbc.query("SELECT id, name FROM finance.categories ORDER BY lower(name), id",
                CategoryController::category);
    }

    @PostMapping
    public ResponseEntity<Category> create(@RequestBody CategoryInput input) {
        var name = validName(input.name());
        var saved = jdbc.queryForObject("INSERT INTO finance.categories (name) VALUES (?) RETURNING id, name",
                CategoryController::category, name);
        return ResponseEntity.status(201).body(saved);
    }

    @PutMapping("/{id}")
    public ResponseEntity<?> rename(@PathVariable long id, @RequestBody CategoryInput input) {
        var name = validName(input.name());
        var updated = jdbc.query("UPDATE finance.categories SET name = ? WHERE id = ? RETURNING id, name",
                CategoryController::category, name, id);
        return updated.isEmpty()
                ? ResponseEntity.status(404).body(new ApiError("Categoria não encontrada. Atualize a lista.", null))
                : ResponseEntity.ok(updated.getFirst());
    }

    private static String validName(Object value) {
        if (!(value instanceof String name)) {
            throw new IllegalArgumentException("Informe o nome da categoria.");
        }
        var trimmed = name.replaceAll("^[\\p{Z}\\s\\x{FEFF}]+|[\\p{Z}\\s\\x{FEFF}]+$", "");
        if (trimmed.isEmpty()) {
            throw new IllegalArgumentException("Informe o nome da categoria.");
        }
        return trimmed;
    }

    private static Category category(ResultSet row, int index) throws SQLException {
        return new Category(row.getLong("id"), row.getString("name"));
    }

    @ExceptionHandler({IllegalArgumentException.class, HttpMessageNotReadableException.class})
    public ResponseEntity<ApiError> invalidName(Exception error) {
        return ResponseEntity.badRequest().body(new ApiError("Informe o nome da categoria.", "name"));
    }

    @ExceptionHandler(DataAccessException.class)
    public ResponseEntity<ApiError> unavailable() {
        return ResponseEntity.status(503).body(new ApiError(
                "Não foi possível acessar as categorias. Confira os serviços locais e tente novamente.", null));
    }

    public record Category(long id, String name) {}
    public record CategoryInput(Object name) {}
    public record ApiError(String message, String field) {}
}
