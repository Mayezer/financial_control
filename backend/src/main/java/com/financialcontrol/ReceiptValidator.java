package com.financialcontrol;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;
import java.util.regex.Pattern;

final class ReceiptValidator {
    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("dd/MM/uuuu")
            .withResolverStyle(ResolverStyle.STRICT);
    private static final Pattern AMOUNT = Pattern.compile(
            "(?:R\\$ ?)?(?:[0-9]++|[1-9][0-9]{0,2}(?:\\.[0-9]{3})++)(?:,[0-9]{1,2})?");
    private final Clock clock;
    private final ReceiptOcrReader ocr;

    ReceiptValidator(Clock clock) {
        this(clock, new ReceiptOcrReader());
    }

    ReceiptValidator(Clock clock, ReceiptOcrReader ocr) {
        this.clock = clock;
        this.ocr = ocr;
    }

    Result read(UUID originalId, ReceiptFileValidator.ValidatedFile original) {
        try {
            if (original.mediaType().equals("application/pdf")) {
                var pdf = ReceiptPdfReader.read(originalId, original);
                if (!pdf.requiresOcr()) return validate(originalId, original, pdf.fields());
            }
            return validate(originalId, original, ocr.read(originalId, original).fields());
        } catch (ReceiptOcrReader.OcrFailure error) {
            FailureType type = switch (error.reason) {
                case INVALID_DOCUMENT, UNREADABLE -> FailureType.CONTENT;
                case INTERRUPTED -> FailureType.INTERRUPTED;
                default -> FailureType.TECHNICAL;
            };
            return rejected(originalId, original, new Issue(Field.DOCUMENT, error.reason.name(), type, error.getMessage()));
        } catch (ReceiptPdfReader.PdfFailure error) {
            return rejected(originalId, original, new Issue(Field.DOCUMENT, error.reason.name(),
                    error.reason == ReceiptPdfReader.Reason.INVALID_DOCUMENT ? FailureType.CONTENT : FailureType.TECHNICAL,
                    error.getMessage()));
        } catch (IOException error) {
            return rejected(originalId, original, new Issue(Field.DOCUMENT, "READ_FAILED", FailureType.TECHNICAL,
                    "Não foi possível concluir a leitura do comprovante."));
        }
    }

    Result validate(UUID originalId, ReceiptFileValidator.ValidatedFile original, ReceiptFieldCandidates candidates) {
        var issues = new ArrayList<Issue>();
        LocalDate today = LocalDate.now(clock);
        LocalDate date = select(candidates.emissionDates(), Field.EMISSION_DATE, value -> {
            if (!value.matches("[0-9]{2}/[0-9]{2}/[0-9]{4}")) throw new IllegalArgumentException();
            LocalDate parsed = LocalDate.parse(value, DATE);
            if (parsed.getYear() < 1 || parsed.isAfter(today)) throw new IllegalArgumentException();
            return parsed;
        }, issues);
        BigDecimal amount = select(candidates.amounts(), Field.AMOUNT, value -> {
            if (!AMOUNT.matcher(value).matches()) throw new IllegalArgumentException();
            var parsed = new BigDecimal(value.replace("R$", "").strip().replace(".", "").replace(',', '.'));
            if (parsed.signum() <= 0) throw new IllegalArgumentException();
            return parsed.setScale(2);
        }, issues);
        String issuer = select(candidates.issuerNames(), Field.ISSUER_NAME, Function.identity(), issues);
        return new Result(originalId, original.filename(), original.sha256(),
                issues.isEmpty() ? new Fields(date, amount, issuer) : null, issues);
    }

    private static <T> T select(List<String> candidates, Field field, Function<String, T> parse, List<Issue> issues) {
        var values = new ArrayList<T>();
        boolean missing = candidates.isEmpty(), invalid = false;
        for (String candidate : candidates) {
            String value = candidate.replaceAll("[\\s\\p{Z}]+", " ").strip();
            if (value.isEmpty()) {
                missing = true;
                continue;
            }
            try {
                T parsed = parse.apply(value);
                if (!values.contains(parsed)) values.add(parsed);
            } catch (IllegalArgumentException | java.time.DateTimeException error) {
                invalid = true;
            }
        }
        if (missing) issues.add(new Issue(field, "MISSING", FailureType.CONTENT, field.label + " ausente."));
        if (invalid) issues.add(new Issue(field, "INVALID", FailureType.CONTENT,
                field == Field.EMISSION_DATE ? "Data de emissão inválida." : field.label + " inválido."));
        if (values.size() > 1) issues.add(new Issue(field, "AMBIGUOUS", FailureType.CONTENT,
                field.label + " com candidatos conflitantes; confira o original."));
        return issues.stream().anyMatch(issue -> issue.field() == field) ? null : values.getFirst();
    }

    private static Result rejected(UUID id, ReceiptFileValidator.ValidatedFile original, Issue issue) {
        return new Result(id, original.filename(), original.sha256(), null, List.of(issue));
    }

    enum Field {
        EMISSION_DATE("Data de emissão"), AMOUNT("Valor total"), ISSUER_NAME("Nome do emissor"), DOCUMENT("Documento");

        final String label;
        Field(String label) { this.label = label; }
    }

    enum FailureType { CONTENT, TECHNICAL, INTERRUPTED }
    enum Action { NONE, NEW_UPLOAD, REPROCESS }

    record Fields(LocalDate emissionDate, BigDecimal amount, String issuerName) {}
    record Issue(Field field, String code, FailureType type, String message) {}

    record Result(UUID originalId, String filename, String sha256, Fields fields, List<Issue> issues) {
        Result {
            issues = List.copyOf(issues);
            if ((fields == null) == issues.isEmpty()) throw new IllegalArgumentException("Resultado inconsistente.");
        }

        boolean accepted() { return fields != null; }

        Action action() {
            if (accepted()) return Action.NONE;
            return issues.stream().anyMatch(issue -> issue.type() == FailureType.CONTENT) ? Action.NEW_UPLOAD : Action.REPROCESS;
        }
    }

    record BatchResult(List<Result> documents) {
        BatchResult { documents = List.copyOf(documents); }

        boolean eligibleForExport() { return !documents.isEmpty() && documents.stream().allMatch(Result::accepted); }

        List<Result> exportDocuments() { return eligibleForExport() ? documents : List.of(); }

        Action action() {
            if (documents.isEmpty()) return Action.NEW_UPLOAD;
            if (documents.stream().anyMatch(result -> result.action() == Action.NEW_UPLOAD)) return Action.NEW_UPLOAD;
            return eligibleForExport() ? Action.NONE : Action.REPROCESS;
        }
    }
}
