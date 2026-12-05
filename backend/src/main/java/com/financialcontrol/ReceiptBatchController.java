package com.financialcontrol;

import java.io.IOException;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

import org.springframework.dao.DataAccessException;
import org.springframework.http.ResponseEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

@RestController
@RequestMapping("/receipt-batches")
public class ReceiptBatchController {
    private final JdbcTemplate jdbc;
    private final Clock clock;

    public ReceiptBatchController(JdbcTemplate jdbc, Clock clock) {
        this.jdbc = jdbc;
        this.clock = clock;
    }

    @GetMapping
    @Transactional(readOnly = true, isolation = org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public BatchList list() {
        var batches = jdbc.query("""
                SELECT id, status, total_bytes, upload_confirmed_at, originals_expire_at
                FROM finance.receipt_batches WHERE upload_confirmed_at IS NOT NULL
                ORDER BY upload_confirmed_at DESC, id DESC LIMIT 50
                """, (row, index) -> batch((UUID) row.getObject("id"), row.getString("status"), row.getLong("total_bytes"),
                        row.getTimestamp("upload_confirmed_at").toInstant(), row.getTimestamp("originals_expire_at").toInstant()));
        return new BatchList(batches, clock.getZone().getId());
    }

    @GetMapping("/{id}/spreadsheet")
    public ResponseEntity<?> download(@PathVariable UUID id) {
        // Local-only access follows F1-01; no alternate filesystem or draft-result route is exposed.
        var results = jdbc.query("""
                SELECT b.status, s.content, s.expires_at, a.status AS attempt_status
                FROM finance.receipt_batches b LEFT JOIN finance.receipt_spreadsheets s ON s.batch_id = b.id
                LEFT JOIN finance.receipt_attempts a ON a.id = s.attempt_id
                WHERE b.id = ? AND b.upload_confirmed_at IS NOT NULL
                """, (row, index) -> new Download(row.getString("status"), row.getString("attempt_status"), row.getBytes("content"),
                        row.getTimestamp("expires_at") == null ? null : row.getTimestamp("expires_at").toInstant()), id);
        if (results.isEmpty()) return downloadError(404, "Lote não encontrado.");
        var result = results.getFirst();
        if (!result.status().equals("COMPLETED") || !"COMPLETED".equals(result.attemptStatus()) || result.expiresAt() == null) {
            return downloadError(409, "A planilha só fica disponível após a conclusão de todo o lote.");
        }
        if (!clock.instant().isBefore(result.expiresAt())) {
            return downloadError(410, "Planilha expirada. Envie um novo lote para gerar outra.");
        }
        if (result.content() == null) return downloadError(503, "Não foi possível acessar a planilha. Atualize a lista e tente novamente.");
        return ResponseEntity.ok().header(HttpHeaders.CACHE_CONTROL, "no-store")
                .header("X-Content-Type-Options", "nosniff")
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"comprovantes-" + id + ".xlsx\"")
                .contentType(MediaType.parseMediaType("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
                .contentLength(result.content().length).body(result.content());
    }

    private ResponseEntity<UploadError> downloadError(int status, String message) {
        return ResponseEntity.status(status).header(HttpHeaders.CACHE_CONTROL, "no-store").body(new UploadError(message, null));
    }

    @PostMapping("/{id}/reprocess")
    @Transactional
    public ResponseEntity<?> reprocess(@PathVariable UUID id, @RequestBody ReprocessRequest request,
            @RequestHeader(value = "X-Receipt-Reprocess", required = false) String header) {
        if (!"1".equals(header)) return downloadError(403, "Solicite o reprocessamento pela tela de Comprovantes.");
        if (request.attemptId() == null) return downloadError(400, "Informe a tentativa que deseja reprocessar.");
        var batches = jdbc.query("""
                SELECT status, total_bytes, upload_confirmed_at, originals_expire_at
                FROM finance.receipt_batches WHERE id = ? AND upload_confirmed_at IS NOT NULL FOR UPDATE
                """, (row, index) -> batch(id, row.getString("status"), row.getLong("total_bytes"),
                        row.getTimestamp("upload_confirmed_at").toInstant(), row.getTimestamp("originals_expire_at").toInstant()), id);
        if (batches.isEmpty()) return downloadError(404, "Lote não encontrado.");
        var batch = batches.getFirst();
        if (batch.attempts().stream().noneMatch(attempt -> attempt.id().equals(request.attemptId()))) {
            return downloadError(409, "A tentativa não pertence a este lote. Atualize a lista.");
        }
        if (batch.status().equals("COMPLETED")) {
            return batch.spreadsheet() != null && batch.spreadsheet().available()
                    ? ResponseEntity.ok().header(HttpHeaders.CACHE_CONTROL, "no-store").body(batch)
                    : downloadError(410, "Planilha expirada ou indisponível. Envie um novo lote para gerar outra.");
        }
        var latest = batch.attempts().getLast();
        if (batch.status().equals("WAITING") && !batch.originalsAvailable()) {
            return downloadError(410, "Originais expirados ou indisponíveis. Envie os arquivos novamente.");
        }
        // A retry is bound to the observed failure, even if its response arrives after another failure.
        if (!latest.id().equals(request.attemptId()) || batch.status().equals("WAITING") || batch.status().equals("PROCESSING")) {
            return ResponseEntity.ok().header(HttpHeaders.CACHE_CONTROL, "no-store").body(batch);
        }
        if (!batch.originalsAvailable()) return downloadError(410, "Originais expirados ou indisponíveis. Envie os arquivos novamente.");
        if ((!latest.status().equals("FAILED") && !latest.status().equals("INTERRUPTED")) || !latest.action().equals("REPROCESS")) {
            return downloadError(409, "Há um problema de conteúdo. Envie um novo lote com os comprovantes corrigidos e legíveis.");
        }
        jdbc.update("UPDATE finance.receipt_batches SET status = 'WAITING' WHERE id = ?", id);
        return ResponseEntity.accepted().header(HttpHeaders.CACHE_CONTROL, "no-store")
                .body(batch(id, "WAITING", batch.totalBytes(), batch.uploadConfirmedAt(), batch.originalsExpireAt()));
    }

    @PostMapping(consumes = "multipart/form-data")
    @Transactional(rollbackFor = IOException.class)
    public ResponseEntity<?> upload(@RequestParam(value = "files", required = false) List<MultipartFile> files,
            @RequestHeader(value = "X-Receipt-Upload", required = false) String uploadHeader) throws IOException {
        // Um formulário de outro site não pode enviar este cabeçalho; CORS permanece desabilitado.
        if (!"1".equals(uploadHeader)) {
            return ResponseEntity.status(403).body(new UploadError("Envie os arquivos pela tela de Comprovantes.", null));
        }
        if (files == null || files.isEmpty() || files.size() > 10) {
            throw new ReceiptFileValidator.InvalidUpload(0, "Envie de 1 a 10 arquivos por lote.");
        }
        long total = 0;
        for (int i = 0; i < files.size(); i++) {
            long size = files.get(i).getSize();
            if (size < 1 || size > ReceiptFileValidator.MAX_FILE_BYTES) {
                throw new ReceiptFileValidator.InvalidUpload(i + 1, "Cada arquivo deve ter de 1 byte a 10 MiB.");
            }
            total += size;
        }
        if (total > ReceiptFileValidator.MAX_BATCH_BYTES) {
            throw new ReceiptFileValidator.InvalidUpload(0, "O lote deve ter no máximo 50 MiB.");
        }
        var id = UUID.randomUUID();
        jdbc.update("INSERT INTO finance.receipt_batches (id, file_count, total_bytes) VALUES (?, ?, ?)", id, files.size(), total);
        for (int i = 0; i < files.size(); i++) {
            var file = ReceiptFileValidator.validate(files.get(i), i + 1);
            jdbc.update("""
                    INSERT INTO finance.receipt_originals
                        (id, batch_id, position, filename, media_type, size_bytes, sha256, page_count, content)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, UUID.randomUUID(), id, i + 1, file.filename(), file.mediaType(), (long) file.content().length,
                    file.sha256(), file.pageCount(), file.content());
        }
        var confirmedAt = clock.instant();
        var expiresAt = confirmedAt.plus(Duration.ofDays(7));
        jdbc.update("UPDATE finance.receipt_batches SET upload_confirmed_at = ?, originals_expire_at = ? WHERE id = ?",
                Timestamp.from(confirmedAt), Timestamp.from(expiresAt), id);
        return ResponseEntity.status(201).body(batch(id, "WAITING", total, confirmedAt, expiresAt));
    }

    private Batch batch(UUID id, String status, long totalBytes, Instant confirmedAt, Instant expiresAt) {
        var files = jdbc.query("""
                SELECT id, position, filename, media_type, size_bytes, sha256, page_count, content IS NOT NULL AS stored
                FROM finance.receipt_originals WHERE batch_id = ? ORDER BY position
                """, (row, index) -> new Original((UUID) row.getObject("id"), row.getInt("position"), row.getString("filename"),
                        row.getString("media_type"), row.getLong("size_bytes"), row.getString("sha256"),
                        row.getInt("page_count"), row.getBoolean("stored")), id);
        boolean available = clock.instant().isBefore(expiresAt) && !files.isEmpty() && files.stream().allMatch(Original::stored);
        var attempts = jdbc.query("""
                SELECT a.*, (SELECT count(*) FROM finance.receipt_attempt_documents d WHERE d.attempt_id = a.id) AS processed
                FROM finance.receipt_attempts a WHERE a.batch_id = ? ORDER BY a.started_at, a.id
                """, (row, index) -> {
                    var attemptId = (UUID) row.getObject("id");
                    var issues = jdbc.query("""
                            SELECT i.original_id, i.field, i.code, i.failure_type, i.message
                            FROM finance.receipt_attempt_issues i JOIN finance.receipt_originals o ON o.id = i.original_id
                            WHERE i.attempt_id = ? ORDER BY o.position, i.field, i.code
                            """, (issue, number) -> new AttemptIssue((UUID) issue.getObject("original_id"), issue.getString("field"),
                                    issue.getString("code"), issue.getString("failure_type"), issue.getString("message")), attemptId);
                    var finished = row.getTimestamp("finished_at");
                    return new Attempt(attemptId, row.getString("status"), row.getString("stage"),
                            row.getTimestamp("started_at").toInstant(), finished == null ? null : finished.toInstant(),
                            (UUID) row.getObject("original_id"), row.getString("cause"), row.getString("action"),
                            row.getInt("processed"), issues);
                }, id);
        var spreadsheets = jdbc.query("""
                SELECT s.published_at, s.expires_at, s.size_bytes, s.sha256, s.content IS NOT NULL AS stored
                FROM finance.receipt_spreadsheets s JOIN finance.receipt_attempts a ON a.id = s.attempt_id
                WHERE s.batch_id = ? AND a.status = 'COMPLETED'
                """, (row, index) -> new Spreadsheet(row.getTimestamp("published_at").toInstant(),
                        row.getTimestamp("expires_at").toInstant(), row.getInt("size_bytes"), row.getString("sha256"),
                        status.equals("COMPLETED") && row.getBoolean("stored") && clock.instant().isBefore(row.getTimestamp("expires_at").toInstant())), id);
        return new Batch(id, status, totalBytes, confirmedAt, expiresAt, available, files, attempts,
                spreadsheets.isEmpty() ? null : spreadsheets.getFirst());
    }

    @ExceptionHandler(ReceiptFileValidator.InvalidUpload.class)
    public ResponseEntity<UploadError> invalid(ReceiptFileValidator.InvalidUpload error) {
        return ResponseEntity.badRequest().body(new UploadError(error.getMessage(), error.position == 0 ? null : error.position));
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class, IOException.class})
    public ResponseEntity<UploadError> unavailable(jakarta.servlet.http.HttpServletRequest request) {
        return ResponseEntity.status(503).header(HttpHeaders.CACHE_CONTROL, "no-store").body(new UploadError(
                request.getRequestURI().endsWith("/reprocess")
                    ? "Não foi possível confirmar o reprocessamento. Atualize a lista antes de tentar novamente."
                    : request.getMethod().equals("POST")
                    ? "Não foi possível confirmar o envio. Atualize a lista antes de enviar novamente."
                    : "Não foi possível consultar os comprovantes. Confira os serviços locais e tente novamente.", null));
    }

    public record BatchList(List<Batch> batches, String timeZone) {}
    public record ReprocessRequest(UUID attemptId) {}
    public record Batch(UUID id, String status, long totalBytes, Instant uploadConfirmedAt, Instant originalsExpireAt,
            boolean originalsAvailable, List<Original> files, List<Attempt> attempts, Spreadsheet spreadsheet) {}
    public record Spreadsheet(Instant publishedAt, Instant expiresAt, int sizeBytes, String sha256, boolean available) {}
    private record Download(String status, String attemptStatus, byte[] content, Instant expiresAt) {}
    public record Attempt(UUID id, String status, String stage, Instant startedAt, Instant finishedAt,
            UUID originalId, String cause, String action, int processed, List<AttemptIssue> issues) {}
    public record AttemptIssue(UUID originalId, String field, String code, String failureType, String message) {}
    public record Original(UUID id, int position, String filename, String mediaType, long sizeBytes, String sha256, int pageCount,
            boolean stored) {}
    public record UploadError(String message, Integer filePosition) {}
}
