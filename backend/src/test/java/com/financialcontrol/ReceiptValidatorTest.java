package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import java.math.BigDecimal;
import java.io.ByteArrayOutputStream;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;
import java.util.UUID;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.text.PDFTextStripper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.EnumSource;
import org.junit.jupiter.params.provider.ValueSource;

class ReceiptValidatorTest {
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-05T01:30:00Z"), ZoneId.of("America/Sao_Paulo"));
    private static final UUID ID = UUID.randomUUID();
    private static final ReceiptFileValidator.ValidatedFile ORIGINAL = new ReceiptFileValidator.ValidatedFile(
            "original.png", "image/png", new byte[]{1}, "original-hash", 1);
    private final ReceiptValidator validator = new ReceiptValidator(CLOCK);

    @ParameterizedTest
    @CsvSource({"80,80.00", "'80,0',80.00", "'80,00',80.00", "'R$80,00',80.00", "'R$ 80,00',80.00",
            "'1234,56',1234.56", "'1.234,56',1234.56", "'R$\u00a01.234,56',1234.56", "'1.234.567',1234567.00",
            "'0,01',0.01", "'0,30',0.30", "'9007199254740993,01',9007199254740993.01"})
    void acceptsBrazilianAmountsWithoutLosingCents(String input, String expected) {
        var result = validate("04/12/2026", input, "Café Ipê");
        assertTrue(result.accepted(), result.issues().toString());
        assertEquals(new BigDecimal(expected), result.fields().amount());
        assertEquals(ReceiptValidator.Action.NONE, result.action());
        assertEquals(ID, result.originalId());
        assertEquals(ORIGINAL.filename(), result.filename());
        assertEquals(ORIGINAL.sha256(), result.sha256());
    }

    @ParameterizedTest
    @ValueSource(strings = {"0", "0,00", "-1", "R$ -1,00", "+1", "80.00", "1,234.56", "12.34,56", "1.23.456,78",
            "1.234,567", "80,001", "80,", ",30", "1e3", "NaN", "BRL 80,00", "80 reais", "1 234,56", "R$ R$ 80"})
    void rejectsInvalidAmountsWithoutRoundingOrGuessing(String amount) {
        assertIssue(validate("04/12/2026", amount, "Loja"), ReceiptValidator.Field.AMOUNT, "INVALID");
    }

    @Test
    void handlesLongGroupingWithoutExhaustingTheParserStack() {
        String amount = "1" + ".234".repeat(3000) + ",56";
        var result = validate("04/12/2026", amount, "Loja");
        assertTrue(result.accepted());
        assertEquals(new BigDecimal(amount.replace(".", "").replace(',', '.')), result.fields().amount());
        assertIssue(validate("04/12/2026", amount + "7", "Loja"), ReceiptValidator.Field.AMOUNT, "INVALID");
    }

    @ParameterizedTest
    @ValueSource(strings = {"31/02/2026", "29/02/2025", "00/12/2026", "01/13/2026", "01/01/0000", "1/12/2026",
            "2026-12-04", "05/12/2026", "01/01/10000", "04/12/2026 12:00", "04/12/2026abc"})
    void rejectsInvalidOrFutureDatesUsingLocalCalendar(String date) {
        assertIssue(validate(date, "80", "Loja"), ReceiptValidator.Field.EMISSION_DATE, "INVALID");
    }

    @ParameterizedTest
    @ValueSource(strings = {"01/01/0001", "29/02/2024", "04/12/2026"})
    void acceptsExistingDaysUpToToday(String date) {
        assertTrue(validate(date, "80", "Loja").accepted());
    }

    @Test
    void followsTheInjectedCalendarAcrossMidnightAndUpperYearBoundary() {
        assertFalse(validate("05/12/2026", "80", "Loja").accepted());
        var nextDay = new ReceiptValidator(Clock.fixed(Instant.parse("2026-12-05T03:00:00Z"), CLOCK.getZone()));
        assertTrue(nextDay.validate(ID, ORIGINAL, candidates("05/12/2026", "80", "Loja")).accepted());
        var lastDay = new ReceiptValidator(Clock.fixed(Instant.parse("9999-12-31T12:00:00Z"), CLOCK.getZone()));
        assertEquals(LocalDate.of(9999, 12, 31), lastDay.validate(ID, ORIGINAL,
                candidates("31/12/9999", "80", "Loja")).fields().emissionDate());
    }

    @Test
    void acceptsEquivalentCandidatesAndPreservesIssuerSpelling() {
        var result = validator.validate(ID, ORIGINAL, new ReceiptFieldCandidates(
                List.of("04/12/2026", " 04/12/2026 "), List.of("80", "R$ 80,0", "80,00"),
                List.of("  Café\u00a0 Ipê\t&\n Filhos!  ", "Café Ipê & Filhos!")));
        assertTrue(result.accepted());
        assertEquals("Café Ipê & Filhos!", result.fields().issuerName());
        assertEquals(new BigDecimal("80.00"), result.fields().amount());
    }

    @Test
    void selectsExplicitFieldsOverSubtotalCashChangeCustomerAndDueDate() {
        var result = validator.validate(ID, ORIGINAL, ReceiptFieldCandidates.locate("""
                Cliente: Pessoa Fictícia
                Vencimento: 31/12/2026
                Subtotal: R$ 100,00
                Dinheiro recebido: R$ 100,00
                Troco: R$ 20,00
                Emissor: Loja Acácia
                Emissão: 04/12/2026
                Total pago: R$ 80,00
                """));
        assertTrue(result.accepted());
        assertEquals(LocalDate.of(2026, 12, 4), result.fields().emissionDate());
        assertEquals(new BigDecimal("80.00"), result.fields().amount());
        assertEquals("Loja Acácia", result.fields().issuerName());
    }

    @ParameterizedTest
    @EnumSource(value = ReceiptValidator.Field.class, names = {"EMISSION_DATE", "AMOUNT", "ISSUER_NAME"})
    void identifiesMissingFieldsWithoutInferringFromAuxiliaryLabels(ReceiptValidator.Field field) {
        String text = "Cliente: Ana\nVencimento: 04/12/2026\nSubtotal: 80\n"
                + (field == ReceiptValidator.Field.EMISSION_DATE ? "" : "Emissão: 04/12/2026\n")
                + (field == ReceiptValidator.Field.AMOUNT ? "" : "Total pago: 80\n")
                + (field == ReceiptValidator.Field.ISSUER_NAME ? "" : "Emissor: Loja\n");
        assertIssue(validator.validate(ID, ORIGINAL, ReceiptFieldCandidates.locate(text)), field, "MISSING");
    }

    @Test
    void reportsAllEmptyFieldsAndDoesNotExposePartialData() {
        var result = validate(" \t", "\u00a0", "\n");
        assertNull(result.fields());
        assertEquals(3, result.issues().size());
        assertTrue(result.issues().stream().allMatch(issue -> issue.code().equals("MISSING")));
        assertThrows(UnsupportedOperationException.class, () -> result.issues().clear());
    }

    @ParameterizedTest
    @EnumSource(value = ReceiptValidator.Field.class, names = {"EMISSION_DATE", "AMOUNT", "ISSUER_NAME"})
    void rejectsConflictsInsteadOfSelectingLargestOrLast(ReceiptValidator.Field field) {
        var result = validator.validate(ID, ORIGINAL, new ReceiptFieldCandidates(
                field == ReceiptValidator.Field.EMISSION_DATE ? List.of("03/12/2026", "04/12/2026") : List.of("04/12/2026"),
                field == ReceiptValidator.Field.AMOUNT ? List.of("80", "90") : List.of("80"),
                field == ReceiptValidator.Field.ISSUER_NAME ? List.of("Loja A", "Loja B") : List.of("Loja")));
        assertIssue(result, field, "AMBIGUOUS");
    }

    @Test
    void neverDiscardsAnInvalidOrEmptyCandidateToAcceptAnother() {
        var result = validator.validate(ID, ORIGINAL, new ReceiptFieldCandidates(
                List.of("04/12/2026", "31/02/2026"), List.of("80", "80,001"), List.of("Loja", "")));
        assertEquals(3, result.issues().size());
        assertTrue(result.issues().stream().anyMatch(issue -> issue.field() == ReceiptValidator.Field.AMOUNT
                && issue.code().equals("INVALID")));
        assertNull(result.fields());
    }

    @ParameterizedTest
    @EnumSource(ReceiptOcrReader.Reason.class)
    void classifiesEveryOcrFailureWithSanitizedDocumentIdentity(ReceiptOcrReader.Reason reason) throws Exception {
        var ocr = mock(ReceiptOcrReader.class);
        when(ocr.read(ID, ORIGINAL)).thenThrow(new ReceiptOcrReader.OcrFailure(ID, ORIGINAL, reason));
        var result = new ReceiptValidator(CLOCK, ocr).read(ID, ORIGINAL);
        boolean content = reason == ReceiptOcrReader.Reason.INVALID_DOCUMENT || reason == ReceiptOcrReader.Reason.UNREADABLE;
        var type = content ? ReceiptValidator.FailureType.CONTENT : reason == ReceiptOcrReader.Reason.INTERRUPTED
                ? ReceiptValidator.FailureType.INTERRUPTED : ReceiptValidator.FailureType.TECHNICAL;
        assertEquals(type, result.issues().getFirst().type());
        assertEquals(reason.name(), result.issues().getFirst().code());
        assertEquals(reason.message, result.issues().getFirst().message());
        assertEquals(ReceiptValidator.Field.DOCUMENT, result.issues().getFirst().field());
        assertEquals(content ? ReceiptValidator.Action.NEW_UPLOAD : ReceiptValidator.Action.REPROCESS, result.action());
        assertEquals(ID, result.originalId());
        assertEquals(ORIGINAL.filename(), result.filename());
        assertEquals(ORIGINAL.sha256(), result.sha256());
        assertNull(result.fields());
    }

    @Test
    void preservesInterruptionThroughTheReadingFacade() {
        var ocr = mock(ReceiptOcrReader.class);
        try {
            when(ocr.read(ID, ORIGINAL)).thenAnswer(invocation -> {
                Thread.currentThread().interrupt();
                throw new ReceiptOcrReader.OcrFailure(ID, ORIGINAL, ReceiptOcrReader.Reason.INTERRUPTED);
            });
            assertEquals(ReceiptValidator.FailureType.INTERRUPTED,
                    new ReceiptValidator(CLOCK, ocr).read(ID, ORIGINAL).issues().getFirst().type());
            assertTrue(Thread.currentThread().isInterrupted());
        } catch (java.io.IOException error) {
            fail(error);
        } finally {
            Thread.interrupted();
        }
    }

    @Test
    void classifiesCorruptPdfAsContentWithoutExposingParserDetails() {
        var file = new ReceiptFileValidator.ValidatedFile("private.pdf", "application/pdf",
                "%PDF-private-content".getBytes(java.nio.charset.StandardCharsets.UTF_8), "hash", 1);
        var result = validator.read(ID, file);
        assertEquals("INVALID_DOCUMENT", result.issues().getFirst().code());
        assertEquals(ReceiptValidator.Action.NEW_UPLOAD, result.action());
        assertFalse(result.issues().getFirst().message().contains("private"));
        assertEquals(ID, result.originalId());
        assertNull(result.fields());
    }

    @Test
    void classifiesPdfDecodingFailureAsContentAfterTheDocumentOpens() throws Exception {
        try (var document = new PDDocument(); var output = new ByteArrayOutputStream()) {
            document.addPage(new PDPage());
            document.save(output);
            var file = new ReceiptFileValidator.ValidatedFile("document.pdf", "application/pdf", output.toByteArray(), "hash", 1);
            try (var decoders = mockConstruction(PDFTextStripper.class, (decoder, context) ->
                    when(decoder.getText(any(PDDocument.class))).thenThrow(new java.io.IOException("private-parser-detail")))) {
                var error = assertThrows(ReceiptPdfReader.PdfFailure.class, () -> ReceiptPdfReader.read(ID, file));
                assertEquals(ReceiptPdfReader.Reason.INVALID_DOCUMENT, error.reason);
                assertNull(error.getCause());
                var result = validator.read(ID, file);
                assertEquals(ReceiptValidator.Action.NEW_UPLOAD, result.action());
                assertEquals("INVALID_DOCUMENT", result.issues().getFirst().code());
                assertFalse(result.issues().getFirst().message().contains("private-parser-detail"));
            }
        }
    }

    @Test
    void blocksEmptyAndMixedBatchesAndPrioritizesContentOverTechnicalRecovery() throws Exception {
        var good = validate("04/12/2026", "80", "Loja");
        var bad = validate("04/12/2026", "80,001", "Loja");
        var ocr = mock(ReceiptOcrReader.class);
        when(ocr.read(ID, ORIGINAL)).thenThrow(new ReceiptOcrReader.OcrFailure(ID, ORIGINAL, ReceiptOcrReader.Reason.OCR_TIMEOUT));
        var technical = new ReceiptValidator(CLOCK, ocr).read(ID, ORIGINAL);
        for (var documents : List.of(List.<ReceiptValidator.Result>of(), List.of(good, bad), List.of(good, technical, bad))) {
            var batch = new ReceiptValidator.BatchResult(documents);
            assertFalse(batch.eligibleForExport());
            assertTrue(batch.exportDocuments().isEmpty());
            assertEquals(ReceiptValidator.Action.NEW_UPLOAD, batch.action());
        }
        var retry = new ReceiptValidator.BatchResult(List.of(good, technical));
        assertFalse(retry.eligibleForExport());
        assertTrue(retry.exportDocuments().isEmpty());
        assertEquals(ReceiptValidator.Action.REPROCESS, retry.action());
        var accepted = new ReceiptValidator.BatchResult(List.of(good));
        assertTrue(accepted.eligibleForExport());
        assertEquals(List.of(good), accepted.exportDocuments());
        assertThrows(UnsupportedOperationException.class, () -> accepted.documents().clear());
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "RECEIPT_VALIDATION_REFERENCES", matches = ".+")
    void matchesAllApprovedReferenceDocumentsAndBatches() throws Exception {
        ReceiptValidationReferenceCheck.main(new String[0]);
    }

    private ReceiptValidator.Result validate(String date, String amount, String issuer) {
        return validator.validate(ID, ORIGINAL, candidates(date, amount, issuer));
    }

    private static ReceiptFieldCandidates candidates(String date, String amount, String issuer) {
        return new ReceiptFieldCandidates(List.of(date), List.of(amount), List.of(issuer));
    }

    private static void assertIssue(ReceiptValidator.Result result, ReceiptValidator.Field field, String code) {
        assertFalse(result.accepted());
        assertNull(result.fields());
        assertEquals(ReceiptValidator.Action.NEW_UPLOAD, result.action());
        assertEquals(1, result.issues().size());
        assertEquals(field, result.issues().getFirst().field());
        assertEquals(code, result.issues().getFirst().code());
        assertEquals(ReceiptValidator.FailureType.CONTENT, result.issues().getFirst().type());
    }
}
