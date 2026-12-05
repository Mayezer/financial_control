package com.financialcontrol;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;
import java.util.stream.Collectors;

/** Checks the approved synthetic corpus with the actual readers and validator in both images. */
public class ReceiptValidationReferenceCheck {
    public static void main(String[] args) throws Exception {
        if (System.getenv("RECEIPT_VALIDATION_RUNTIME") != null) {
            check(!System.getProperty("user.name").equals("root"), "non-root runtime");
            check(Runtime.version().feature() == 25, "Java 25 runtime");
        }
        var clock = Clock.fixed(Instant.parse("2026-12-04T15:00:00Z"), ZoneId.of("America/Sao_Paulo"));
        var validator = new ReceiptValidator(clock);
        var results = new LinkedHashMap<String, ReceiptValidator.Result>();
        var rows = new ArrayList<String>();
        for (var line : Files.readAllLines(Path.of(System.getenv("RECEIPT_VALIDATION_REFERENCES")))) {
            var expected = line.split("\t", -1);
            byte[] bytes = Files.readAllBytes(Path.of("/samples", expected[1]));
            check(expected[2].equals(HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes))), "hash");
            var original = new ReceiptFileValidator.ValidatedFile(expected[1], expected[1].endsWith(".pdf") ? "application/pdf"
                    : expected[1].endsWith(".png") ? "image/png" : "image/jpeg", bytes, expected[2], 1);
            var id = UUID.nameUUIDFromBytes(expected[0].getBytes(StandardCharsets.UTF_8));
            var result = validator.read(id, original);
            check(id.equals(result.originalId()) && expected[1].equals(result.filename())
                    && expected[2].equals(result.sha256()), expected[0] + " identity");
            String status = result.accepted() ? "accepted" : "rejected";
            check(expected[3].equals(status), expected[0] + " status");
            String date = "", amount = "", issuer = "";
            if (result.accepted()) {
                date = result.fields().emissionDate().toString();
                amount = result.fields().amount().toPlainString();
                issuer = result.fields().issuerName();
                check(expected[4].equals(date) && expected[5].equals(amount) && expected[6].equals(issuer),
                        expected[0] + " exact fields");
            } else {
                check(result.fields() == null, expected[0] + " no partial fields");
                check(result.action() == ReceiptValidator.Action.NEW_UPLOAD, expected[0] + " new upload");
            }
            String issues = result.issues().stream().map(issue -> issue.field().name() + ":" + issue.code())
                    .sorted().collect(Collectors.joining(","));
            check(expected[7].equals(issues), expected[0] + " field and reason");
            check(result.issues().stream().allMatch(issue -> issue.type() == ReceiptValidator.FailureType.CONTENT),
                    expected[0] + " content classification");
            results.put(expected[0], result);
            rows.add(String.join("\t", expected[0], result.filename(), result.sha256(), status, date, amount, issuer,
                    issues, result.action().name()));
        }
        check(results.size() == 15 && results.values().stream().filter(ReceiptValidator.Result::accepted).count() == 6,
                "all 15 references, six accepted");
        var accepted = new ReceiptValidator.BatchResult(List.of(results.get("S01"), results.get("S02"), results.get("S03")));
        check(accepted.eligibleForExport() && accepted.exportDocuments().size() == 3, "CA-04 eligibility");
        check(accepted.exportDocuments().get(0) == results.get("S01") && accepted.exportDocuments().get(2) == results.get("S03"),
                "CA-04 document order");
        var mixed = new ReceiptValidator.BatchResult(List.of(results.get("S01"), results.get("S03"), results.get("S07")));
        check(!mixed.eligibleForExport() && mixed.exportDocuments().isEmpty()
                && mixed.action() == ReceiptValidator.Action.NEW_UPLOAD, "CA-05 no partial export");
        Files.write(Path.of("/tmp/receipt-validation-actual.tsv"), rows);
        if (System.getenv("RECEIPT_VALIDATION_RUNTIME") != null) {
            for (var row : rows) System.out.println("REFERENCE\t" + row);
        }
        System.out.println("Validation references passed: 15 documents, six accepted, nine rejected; CA-04/CA-05 eligibility.");
    }

    private static void check(boolean condition, String name) {
        if (!condition) throw new AssertionError("Synthetic validation reference mismatch: " + name);
    }
}
