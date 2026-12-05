package com.financialcontrol;

import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;

/** Runs the same synthetic reference checks in Maven and in the final runtime image. */
public class ReceiptOcrReferenceCheck {
    public static void main(String[] args) throws Exception {
        if (System.getenv("RECEIPT_OCR_RUNTIME") != null) {
            check(!System.getProperty("user.name").equals("root"), "non-root runtime");
            check(Runtime.version().feature() == 25, "Java 25 runtime");
            var version = new ProcessBuilder("tesseract", "--version").redirectError(ProcessBuilder.Redirect.DISCARD).start();
            System.out.println(new String(version.getInputStream().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8));
            check(version.waitFor() == 0, "Tesseract runtime version");
        }
        var rows = new ArrayList<String>();
        for (var line : Files.readAllLines(Path.of(System.getenv("RECEIPT_OCR_REFERENCES")))) {
            var expected = line.split("\t", -1);
            byte[] content = Files.readAllBytes(Path.of("/samples", expected[1]));
            check(expected[2].equals(HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content))), "hash");
            var file = new ReceiptFileValidator.ValidatedFile(expected[1], expected[1].endsWith(".pdf") ? "application/pdf"
                    : expected[1].endsWith(".png") ? "image/png" : "image/jpeg", content, expected[2], 1);
            var id = UUID.randomUUID();
            if (expected[0].equals("S08")) {
                try {
                    new ReceiptOcrReader().read(id, file);
                    throw new AssertionError("S08 must be unreadable");
                } catch (ReceiptOcrReader.OcrFailure error) {
                    check(error.reason == ReceiptOcrReader.Reason.UNREADABLE, "unreadable reason");
                    check(id.equals(error.originalId) && file.filename().equals(error.filename)
                            && file.sha256().equals(error.sha256), "failure identity");
                    rows.add(String.join("\t", expected[0], file.filename(), file.sha256(), "", "", "", error.reason.name()));
                }
                continue;
            }
            var result = new ReceiptOcrReader().read(id, file);
            verify(result, id, expected);
            rows.add(row(expected[0], result));
            if (expected[0].equals("S03")) {
                var jpeg = new ReceiptFileValidator.ValidatedFile("photo_receipt.jpeg", file.mediaType(), content, file.sha256(), 1);
                var alias = expected.clone();
                alias[1] = jpeg.filename();
                var jpegResult = new ReceiptOcrReader().read(id, jpeg);
                verify(jpegResult, id, alias);
                rows.add(row("S03-JPEG", jpegResult));
            }
        }
        check(rows.size() == 6, "all reference cases");
        Files.write(Path.of("/tmp/receipt-ocr-actual.tsv"), rows);
        if (System.getenv("RECEIPT_OCR_RUNTIME") != null) {
            for (var row : rows) System.out.println("REFERENCE\t" + row);
        }
        System.out.println("OCR references passed: PDF, JPG, JPEG, PNG, exact fields and unreadable identity.");
    }

    private static void verify(ReceiptOcrReader.Result result, UUID id, String[] expected) {
        check(id.equals(result.originalId()) && expected[1].equals(result.filename())
                && expected[2].equals(result.sha256()), "result identity");
        var fields = result.fields();
        check(fields.emissionDates().size() == 1 && fields.amounts().size() == 1 && fields.issuerNames().size() == 1, "single candidates");
        check(expected[3].equals(LocalDate.parse(fields.emissionDates().getFirst(),
                DateTimeFormatter.ofPattern("dd/MM/uuuu")).toString()), "emission date");
        var amount = new BigDecimal(fields.amounts().getFirst().replace("R$", "").strip().replace(".", "").replace(',', '.'));
        check(new BigDecimal(expected[4]).compareTo(amount) == 0, "exact amount");
        check(List.of(expected[5]).equals(fields.issuerNames()), "issuer");
    }

    private static String row(String caseId, ReceiptOcrReader.Result result) {
        return String.join("\t", caseId, result.filename(), result.sha256(), result.fields().emissionDates().getFirst(),
                result.fields().amounts().getFirst(), result.fields().issuerNames().getFirst(), "READ");
    }

    private static void check(boolean condition, String name) {
        if (!condition) throw new AssertionError("Synthetic OCR reference mismatch: " + name);
    }
}
