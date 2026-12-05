package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;

import java.io.ByteArrayOutputStream;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.security.MessageDigest;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.PDPageContentStream;
import org.apache.pdfbox.pdmodel.font.PDType1Font;
import org.apache.pdfbox.pdmodel.font.Standard14Fonts;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.mock.web.MockMultipartFile;

class ReceiptPdfReaderTest {
    @Test
    void readsTextAcrossPagesAndPreservesOriginalIdentity() throws Exception {
        var original = validated("renamed.pdf", pdf(
                List.of("Emissor: Armazém Primavera", "Data de emissão: 10/11/2025"),
                List.of("Subtotal: R$ 100,00", "Total pago: R$ 80,00", "Troco: R$ 20,00")));
        var id = UUID.randomUUID();
        var result = ReceiptPdfReader.read(id, original);
        assertEquals(id, result.originalId());
        assertEquals("renamed.pdf", result.filename());
        assertEquals(original.sha256(), result.sha256());
        assertFalse(result.requiresOcr());
        assertEquals(List.of("10/11/2025"), result.fields().emissionDates());
        assertEquals(List.of("R$ 80,00"), result.fields().amounts());
        assertEquals(List.of("Armazém Primavera"), result.fields().issuerNames());
    }

    @Test
    void readsVisualOrderInsteadOfPdfDrawingOrder() throws Exception {
        try (var document = new PDDocument(); var output = new ByteArrayOutputStream()) {
            var page = new PDPage();
            document.addPage(page);
            try (var stream = new PDPageContentStream(document, page)) {
                for (var item : List.of(new Object[]{"Loja Acácia", 650}, new Object[]{"Emissor:", 680})) {
                    stream.beginText();
                    stream.setFont(new PDType1Font(Standard14Fonts.FontName.HELVETICA), 12);
                    stream.newLineAtOffset(50, (int) item[1]);
                    stream.showText((String) item[0]);
                    stream.endText();
                }
            }
            document.save(output);
            assertEquals(List.of("Loja Acácia"), ReceiptPdfReader.read(UUID.randomUUID(),
                    validated("order.pdf", output.toByteArray())).fields().issuerNames());
        }
    }

    @Test
    void selectsLabelsWithoutInferringFromAuxiliaryFields() {
        var fields = ReceiptFieldCandidates.locate("""
                Cliente: Pessoa Fictícia
                Vencimento: 20/11/2025
                Subtotal: R$ 2.000,00
                Desconto: R$ 765,44
                Dinheiro recebido: R$ 2.000,00
                Troco: R$ 765,44
                TOTAL PAGO: R$ 1.234,56
                EMISSOR: Café Ipê & Filhos
                Data de emissão: 15/11/2025
                """);
        assertEquals(List.of("15/11/2025"), fields.emissionDates());
        assertEquals(List.of("R$ 1.234,56"), fields.amounts());
        assertEquals(List.of("Café Ipê & Filhos"), fields.issuerNames());
    }

    @ParameterizedTest
    @ValueSource(strings = {"Total", "Total pago", "Total final", "Valor total", "Valor total pago"})
    void recognizesExplicitTotalLabels(String label) {
        assertEquals(List.of("R$ 0,30"), ReceiptFieldCandidates.locate(label + ": R$ 0,30").amounts());
    }

    @Test
    void normalizesHorizontalWhitespaceAndReadsValueOnNextLine() {
        var fields = ReceiptFieldCandidates.locate(
                "  Estabelecimento:\n  Café\t  Ipê  \nEmissão: 15/11/2025\r\nValor\u00a0total:\tR$\u00a01.234,56");
        assertEquals(List.of("Café Ipê"), fields.issuerNames());
        assertEquals(List.of("15/11/2025"), fields.emissionDates());
        assertEquals(List.of("R$ 1.234,56"), fields.amounts());
        assertThrows(UnsupportedOperationException.class, () -> fields.amounts().add("100"));
    }

    @Test
    void keepsMissingAndConflictingCandidatesForValidation() {
        var fields = ReceiptFieldCandidates.locate("""
                Emissor: Loja A
                Emissor: Loja B
                Emissão: 01/11/2025
                Emissão: 02/11/2025
                Total pago: R$ 80,00
                Total pago: R$ 90,00
                """);
        assertEquals(List.of("Loja A", "Loja B"), fields.issuerNames());
        assertEquals(List.of("01/11/2025", "02/11/2025"), fields.emissionDates());
        assertEquals(List.of("R$ 80,00", "R$ 90,00"), fields.amounts());
        assertTrue(ReceiptFieldCandidates.locate("Subtotal: R$ 80,00\nCliente: Ana").amounts().isEmpty());
        assertTrue(ReceiptFieldCandidates.locate("Cliente: Ana").issuerNames().isEmpty());
        assertTrue(ReceiptFieldCandidates.locate("Vencimento: 01/11/2025").emissionDates().isEmpty());
    }

    @Test
    void doesNotConsumeAnotherLabelAsAnEmptyFieldValueOrRoundInvalidAmounts() {
        var fields = ReceiptFieldCandidates.locate("Emissor:\nTotal pago: R$ 80,001\nEmissão: 31/02/2026");
        assertEquals(List.of(""), fields.issuerNames());
        assertEquals(List.of("R$ 80,001"), fields.amounts());
        assertEquals(List.of("31/02/2026"), fields.emissionDates());
        assertEquals(List.of(""), ReceiptFieldCandidates.locate("Emissor:\nCliente: Ana").issuerNames());
    }

    @Test
    void retainsEquivalentCandidatesWithoutChoosingOrCollapsingThem() {
        var fields = ReceiptFieldCandidates.locate("Total: 80\nTotal pago: R$ 80,00");
        assertEquals(List.of("80", "R$ 80,00"), fields.amounts());
    }

    @Test
    void requestsOcrForPdfWithoutEmbeddedText() throws Exception {
        var result = ReceiptPdfReader.read(UUID.randomUUID(), validated("blank.pdf", pdf(List.of())));
        assertTrue(result.requiresOcr());
        assertEquals(new ReceiptFieldCandidates(List.of(), List.of(), List.of()), result.fields());
    }

    @Test
    void rejectsNonPdfInputAndSanitizesParserFailures() throws Exception {
        var fake = new ReceiptFileValidator.ValidatedFile("private.pdf", "application/pdf",
                "%PDF-private-content".getBytes(java.nio.charset.StandardCharsets.UTF_8), "hash", 1);
        var error = assertThrows(java.io.IOException.class, () -> ReceiptPdfReader.read(UUID.randomUUID(), fake));
        assertEquals("Não foi possível ler o texto do PDF.", error.getMessage());
        assertNull(error.getCause());
        var image = new ReceiptFileValidator.ValidatedFile("private.png", "image/png", new byte[]{1}, "hash", 1);
        assertThrows(IllegalArgumentException.class, () -> ReceiptPdfReader.read(UUID.randomUUID(), image));
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "RECEIPT_PDF_REFERENCES", matches = ".+")
    void matchesApprovedReferencePdfsAndScannedPdfBoundary() throws Exception {
        var rows = new ArrayList<String>();
        for (var line : Files.readAllLines(Path.of(System.getenv("RECEIPT_PDF_REFERENCES")))) {
            var expected = line.split("\t", -1);
            byte[] content = Files.readAllBytes(Path.of("/samples", expected[1]));
            assertEquals(expected[2], HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content)));
            var original = validated(expected[1], content);
            var id = UUID.randomUUID();
            var result = ReceiptPdfReader.read(id, original);
            assertEquals(id, result.originalId());
            assertEquals(expected[1], result.filename());
            assertEquals(expected[2], result.sha256());
            if (expected[0].equals("S02")) {
                assertTrue(result.requiresOcr());
                assertEquals(new ReceiptFieldCandidates(List.of(), List.of(), List.of()), result.fields());
                continue;
            }
            assertFalse(result.requiresOcr());
            var fields = result.fields();
            assertEquals(1, fields.emissionDates().size());
            assertEquals(1, fields.amounts().size());
            assertEquals(1, fields.issuerNames().size());
            assertEquals(expected[3], LocalDate.parse(fields.emissionDates().getFirst(),
                    DateTimeFormatter.ofPattern("dd/MM/uuuu")).toString());
            var amount = new BigDecimal(fields.amounts().getFirst().replace("R$", "").strip()
                    .replace(".", "").replace(',', '.'));
            assertEquals(0, new BigDecimal(expected[4]).compareTo(amount));
            assertEquals(expected[5], fields.issuerNames().getFirst());
            rows.add(String.join("\t", expected[0], result.filename(), result.sha256(),
                    fields.emissionDates().getFirst(), fields.amounts().getFirst(), fields.issuerNames().getFirst()));
        }
        assertEquals(2, rows.size());
        Files.write(Path.of("/tmp/receipt-pdf-actual.tsv"), rows);
    }

    private static ReceiptFileValidator.ValidatedFile validated(String filename, byte[] content) throws Exception {
        return ReceiptFileValidator.validate(new MockMultipartFile("files", filename, "application/pdf", content), 1);
    }

    @SafeVarargs
    private static byte[] pdf(List<String>... pages) throws Exception {
        try (var document = new PDDocument(); var output = new ByteArrayOutputStream()) {
            for (var lines : pages) {
                var page = new PDPage();
                document.addPage(page);
                try (var stream = new PDPageContentStream(document, page)) {
                    stream.beginText();
                    stream.setFont(new PDType1Font(Standard14Fonts.FontName.HELVETICA), 12);
                    stream.newLineAtOffset(50, 700);
                    for (var line : lines) {
                        stream.showText(line);
                        stream.newLineAtOffset(0, -20);
                    }
                    stream.endText();
                }
            }
            document.save(output);
            return output.toByteArray();
        }
    }
}
