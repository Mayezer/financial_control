package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.zip.CRC32;

import javax.imageio.ImageIO;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.PDPageContentStream;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.pdmodel.font.PDType1Font;
import org.apache.pdfbox.pdmodel.font.Standard14Fonts;
import org.apache.pdfbox.pdmodel.graphics.image.LosslessFactory;
import org.apache.pdfbox.rendering.ImageType;
import org.apache.pdfbox.rendering.PDFRenderer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.mock.web.MockMultipartFile;

class ReceiptOcrReaderTest {
    @TempDir Path temporary;
    private static final String TEXT = "Emissor: Loja Acácia\nEmissão: 10/11/2025\nTotal pago: R$ 80,00\n";

    @ParameterizedTest
    @ValueSource(strings = {"png", "jpg", "jpeg"})
    void readsActualPortugueseOcrInEveryImageFormatAndPreservesIdentity(String extension) throws Exception {
        var file = validated("recibo ; $(segredo)." + extension, image(extension, TEXT));
        var id = UUID.randomUUID();
        var result = new ReceiptOcrReader().read(id, file);
        assertEquals(id, result.originalId());
        assertEquals(file.filename(), result.filename());
        assertEquals(file.sha256(), result.sha256());
        assertFields(result.fields());
    }

    @Test
    void readsAllScannedPagesAsOneDocumentIncludingBlankPage() throws Exception {
        var file = validated("scanned.pdf", scannedPdf("", "Emissor: Loja Acácia", "Emissão: 10/11/2025\nTotal pago: R$ 80,00"));
        assertTrue(ReceiptPdfReader.read(UUID.randomUUID(), file).requiresOcr());
        assertFields(new ReceiptOcrReader().read(UUID.randomUUID(), file).fields());
    }

    @Test
    void reducesOversizedPdfBeforeRenderingAndDeletesPrivateTemporaryDirectory() throws Exception {
        try (var pdf = new PDDocument(); var output = new ByteArrayOutputStream()) {
            pdf.addPage(new PDPage(new PDRectangle(3000, 3000)));
            pdf.save(output);
            var reader = fake("cp \"$1\" '" + temporary.resolve("rendered.png") + "'\n"
                    + "printf '%s\\n' \"$1\" > '" + temporary.resolve("input.txt") + "'\n"
                    + "stat -c %a \"$(dirname \"$1\")\" > '" + temporary.resolve("mode.txt") + "'\n"
                    + "printf '%s\\n' \"$@\" > '" + temporary.resolve("args.txt") + "'\n"
                    + "printf '%s' '" + TEXT + "'", 1000);
            assertFields(reader.read(UUID.randomUUID(), validated("large.pdf", output.toByteArray())).fields());
            try (var input = ImageIO.createImageInputStream(temporary.resolve("rendered.png").toFile())) {
                var decoder = ImageIO.getImageReaders(input).next();
                try {
                    decoder.setInput(input);
                    int width = decoder.getWidth(0), height = decoder.getHeight(0);
                    assertTrue((long) width * height <= ReceiptFileValidator.MAX_PIXELS);
                    assertTrue(width < 6250 && width > 4000);
                } finally {
                    decoder.dispose();
                }
            }
            assertEquals("700", Files.readString(temporary.resolve("mode.txt")).strip());
            assertTemporaryDeleted();
            var args = Files.readAllLines(temporary.resolve("args.txt"));
            assertEquals(List.of("stdout", "-l", "por", "--oem", "1", "--psm", "6"), args.subList(1, args.size()));
        }
    }

    @Test
    void reportsUnreadableContentWithDocumentIdentity() throws Exception {
        assertFailure(new ReceiptOcrReader(), validated("blank.png", image("png", "")), ReceiptOcrReader.Reason.UNREADABLE);
    }

    @ParameterizedTest
    @ValueSource(strings = {"application/pdf", "image/png", "image/jpeg", "image/gif"})
    void reportsCorruptOrIncompatibleContentWithoutLeakingParserDetails(String type) {
        var file = new ReceiptFileValidator.ValidatedFile("private.file", type,
                "private-content-invalid".getBytes(java.nio.charset.StandardCharsets.UTF_8), "hash", 1);
        assertFailure(new ReceiptOcrReader(), file, ReceiptOcrReader.Reason.INVALID_DOCUMENT);
    }

    @Test
    void rejectsImageAbovePixelLimitBeforeDecodingOrLaunchingOcr() throws Exception {
        var png = image("png", "");
        ByteBuffer.wrap(png, 16, 8).putInt(20_000_001).putInt(1);
        var crc = new CRC32();
        crc.update(png, 12, 17);
        ByteBuffer.wrap(png, 29, 4).putInt((int) crc.getValue());
        var file = new ReceiptFileValidator.ValidatedFile("large.png", "image/png", png, "hash", 1);
        assertFailure(new ReceiptOcrReader("/missing-ocr", 100), file, ReceiptOcrReader.Reason.INVALID_DOCUMENT);
    }

    @Test
    void rejectsPdfAbovePageLimitBeforeLaunchingOcr() throws Exception {
        try (var pdf = new PDDocument(); var output = new ByteArrayOutputStream()) {
            for (int index = 0; index < 11; index++) pdf.addPage(new PDPage());
            pdf.save(output);
            var file = new ReceiptFileValidator.ValidatedFile("eleven.pdf", "application/pdf", output.toByteArray(), "hash", 11);
            assertFailure(new ReceiptOcrReader("/missing-ocr", 100), file, ReceiptOcrReader.Reason.INVALID_DOCUMENT);
        }
    }

    @Test
    void usesSharedSelectionAndKeepsInvalidConflictingAndMissingCandidates() throws Exception {
        String text = "Emissor: Loja A\nEmissor: Loja B\nEmissão: 31/02/2026\n"
                + "Subtotal: R$ 100,00\nTroco: R$ 20,00\nTotal pago: R$ 80,001\nTotal pago: R$ 90,00\n";
        var result = fake("printf '%s' '" + text + "'", 1000).read(UUID.randomUUID(), validated("a.png", image("png", "")));
        assertEquals(ReceiptFieldCandidates.locate(text), result.fields());
        assertEquals(List.of("R$ 80,001", "R$ 90,00"), result.fields().amounts());
        assertEquals(List.of("Loja A", "Loja B"), result.fields().issuerNames());
        var missing = fake("printf '%s' 'Cliente: Pessoa Fictícia'", 1000)
                .read(UUID.randomUUID(), validated("a.png", image("png", "")));
        assertTrue(missing.fields().issuerNames().isEmpty());
    }

    @Test
    void reportsUnavailableExecutable() throws Exception {
        assertFailure(new ReceiptOcrReader(temporary.resolve("missing").toString(), 100),
                validated("a.png", image("png", "")), ReceiptOcrReader.Reason.OCR_UNAVAILABLE);
    }

    @Test
    void reportsNonzeroExitWithoutExposingStderrAndDeletesTemporaryFiles() throws Exception {
        var reader = fake(recordInput() + "printf '%s' 'private-parser-message' >&2\nexit 17", 1000);
        assertFailure(reader, validated("a.png", image("png", "")), ReceiptOcrReader.Reason.OCR_FAILED);
        assertTemporaryDeleted();
    }

    @Test
    void killsTimedOutProcessAndDeletesTemporaryFiles() throws Exception {
        var reader = fake(recordInput() + "echo $$ > '" + temporary.resolve("pid.txt") + "'\nexec sleep 60", 500);
        assertTimeoutPreemptively(Duration.ofSeconds(5), () -> assertFailure(reader,
                validated("a.png", image("png", "")), ReceiptOcrReader.Reason.OCR_TIMEOUT));
        assertProcessStopped();
        assertTemporaryDeleted();
    }

    @Test
    void preservesInterruptionKillsProcessAndDeletesTemporaryFiles() throws Exception {
        var reader = fake(recordInput() + "echo $$ > '" + temporary.resolve("pid.txt") + "'\nexec sleep 60", 30_000);
        var file = validated("a.png", image("png", ""));
        var failure = new AtomicReference<ReceiptOcrReader.OcrFailure>();
        var interrupted = new AtomicBoolean();
        var thread = Thread.startVirtualThread(() -> {
            try {
                reader.read(UUID.randomUUID(), file);
            } catch (ReceiptOcrReader.OcrFailure error) {
                failure.set(error);
                interrupted.set(Thread.currentThread().isInterrupted());
            }
        });
        try {
            long deadline = System.nanoTime() + Duration.ofSeconds(3).toNanos();
            while (!Files.exists(temporary.resolve("pid.txt")) && System.nanoTime() < deadline) Thread.sleep(10);
            assertTrue(Files.exists(temporary.resolve("pid.txt")));
            thread.interrupt();
            thread.join(3000);
            assertFalse(thread.isAlive());
            assertNotNull(failure.get());
            assertEquals(ReceiptOcrReader.Reason.INTERRUPTED, failure.get().reason);
            assertTrue(interrupted.get());
            assertProcessStopped();
            assertTemporaryDeleted();
        } finally {
            thread.interrupt();
            thread.join(3000);
        }
    }

    @Test
    void neverReturnsPartialFieldsWhenLaterPdfPageFails() throws Exception {
        var reader = fake("if [ -f '" + temporary.resolve("called") + "' ]; then exit 1; fi\n"
                + "touch '" + temporary.resolve("called") + "'\nprintf '%s' '" + TEXT + "'", 1000);
        assertFailure(reader, validated("two.pdf", scannedPdf(TEXT, TEXT)), ReceiptOcrReader.Reason.OCR_FAILED);
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "RECEIPT_OCR_REFERENCES", matches = ".+")
    void matchesApprovedSyntheticReferencesWithActualOcr() throws Exception {
        ReceiptOcrReferenceCheck.main(new String[0]);
    }

    private ReceiptOcrReader fake(String body, long timeoutMillis) throws Exception {
        var script = temporary.resolve("ocr-test");
        Files.writeString(script, "#!/bin/sh\n" + body + "\n");
        assertTrue(script.toFile().setExecutable(true, true));
        return new ReceiptOcrReader(script.toString(), timeoutMillis);
    }

    private String recordInput() {
        return "printf '%s' \"$1\" > '" + temporary.resolve("input.txt") + "'\n";
    }

    private void assertTemporaryDeleted() throws Exception {
        var input = Path.of(Files.readString(temporary.resolve("input.txt")).strip());
        assertFalse(Files.exists(input.getParent()));
    }

    private void assertProcessStopped() throws Exception {
        long pid = Long.parseLong(Files.readString(temporary.resolve("pid.txt")).strip());
        assertFalse(ProcessHandle.of(pid).map(ProcessHandle::isAlive).orElse(false));
    }

    private static void assertFailure(ReceiptOcrReader reader, ReceiptFileValidator.ValidatedFile file,
            ReceiptOcrReader.Reason reason) {
        var id = UUID.randomUUID();
        var error = assertThrows(ReceiptOcrReader.OcrFailure.class, () -> reader.read(id, file));
        assertEquals(id, error.originalId);
        assertEquals(file.filename(), error.filename);
        assertEquals(file.sha256(), error.sha256);
        assertEquals(reason, error.reason);
        assertEquals(reason.message, error.getMessage());
        assertNull(error.getCause());
        assertEquals(0, error.getSuppressed().length);
    }

    private static void assertFields(ReceiptFieldCandidates fields) {
        assertEquals(List.of("Loja Acácia"), fields.issuerNames());
        assertEquals(List.of("10/11/2025"), fields.emissionDates());
        assertEquals(List.of("R$ 80,00"), fields.amounts());
    }

    private static ReceiptFileValidator.ValidatedFile validated(String name, byte[] content) throws Exception {
        return ReceiptFileValidator.validate(new MockMultipartFile("files", name, "application/octet-stream", content), 1);
    }

    private static byte[] image(String extension, String text) throws Exception {
        try (var pdf = new PDDocument(); var output = new ByteArrayOutputStream()) {
            var page = new PDPage(new PDRectangle(500, 250));
            pdf.addPage(page);
            try (var stream = new PDPageContentStream(pdf, page)) {
                stream.beginText();
                stream.setFont(new PDType1Font(Standard14Fonts.FontName.HELVETICA), 18);
                stream.newLineAtOffset(24, 210);
                for (var line : text.lines().toList()) {
                    stream.showText(line);
                    stream.newLineAtOffset(0, -32);
                }
                stream.endText();
            }
            var image = new PDFRenderer(pdf).renderImageWithDPI(0, 150, ImageType.RGB);
            try {
                assertTrue(ImageIO.write(image, extension.equals("jpeg") ? "jpg" : extension, output));
            } finally {
                image.flush();
            }
            return output.toByteArray();
        }
    }

    private static byte[] scannedPdf(String... pages) throws Exception {
        try (var pdf = new PDDocument(); var output = new ByteArrayOutputStream()) {
            for (var text : pages) {
                var page = new PDPage(new PDRectangle(500, 250));
                pdf.addPage(page);
                var image = ImageIO.read(new java.io.ByteArrayInputStream(image("png", text)));
                try (var stream = new PDPageContentStream(pdf, page)) {
                    stream.drawImage(LosslessFactory.createFromImage(pdf, image), 0, 0, 500, 250);
                } finally {
                    image.flush();
                }
            }
            pdf.save(output);
            return output.toByteArray();
        }
    }
}
