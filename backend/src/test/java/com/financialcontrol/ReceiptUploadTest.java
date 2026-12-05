package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.sql.ResultSet;
import java.sql.Timestamp;
import java.util.Collections;
import java.util.List;
import java.util.UUID;

import javax.imageio.ImageIO;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.encryption.AccessPermission;
import org.apache.pdfbox.pdmodel.encryption.StandardProtectionPolicy;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.multipart.MultipartFile;

class ReceiptUploadTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final ReceiptBatchController controller = new ReceiptBatchController(jdbc, Clock.systemUTC());

    @Test
    void rejectsCrossSiteFormBeforeReadingFiles() throws Exception {
        assertEquals(403, controller.upload(null, null).getStatusCode().value());
        verifyNoInteractions(jdbc);
    }

    @Test
    void rejectsEmptyOrExcessiveBatchesBeforeReading() {
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> controller.upload(null, "1"));
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> controller.upload(List.of(), "1"));
        var file = mock(MultipartFile.class);
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> controller.upload(Collections.nCopies(11, file), "1"));
        verifyNoInteractions(file, jdbc);
    }

    @ParameterizedTest
    @ValueSource(longs = {0, 10485761})
    void rejectsFileSizeBeforeReading(long size) {
        var file = mock(MultipartFile.class);
        when(file.getSize()).thenReturn(size);
        var error = assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> controller.upload(List.of(file), "1"));
        assertEquals(1, error.position);
        verify(file).getSize();
        verifyNoMoreInteractions(file);
        verifyNoInteractions(jdbc);
    }

    @Test
    void rejectsBatchSizeBeforeReading() {
        var file = mock(MultipartFile.class);
        when(file.getSize()).thenReturn(10485760L);
        var error = assertThrows(ReceiptFileValidator.InvalidUpload.class,
                () -> controller.upload(Collections.nCopies(6, file), "1"));
        assertEquals(0, error.position);
        verify(file, times(6)).getSize();
        verifyNoMoreInteractions(file);
        verifyNoInteractions(jdbc);
    }

    @ParameterizedTest
    @ValueSource(strings = {"jpg", "jpeg", "png"})
    void decodesAllowedImagesIndependentlyOfClaimedMime(String extension) throws Exception {
        var output = new ByteArrayOutputStream();
        ImageIO.write(new BufferedImage(8, 5, BufferedImage.TYPE_INT_RGB), extension.equals("png") ? "png" : "jpeg", output);
        var bytes = output.toByteArray();
        var file = ReceiptFileValidator.validate(new MockMultipartFile("files", "Recibo." + extension.toUpperCase(), "text/plain", bytes), 1);
        assertArrayEquals(bytes, file.content());
        assertEquals(extension.equals("png") ? "image/png" : "image/jpeg", file.mediaType());
        assertEquals(64, file.sha256().length());
        assertEquals(1, file.pageCount());
    }

    @Test
    void acceptsTenPdfPagesAndRejectsElevenOrEncrypted() throws Exception {
        assertEquals(10, ReceiptFileValidator.validate(pdf(10, false), 1).pageCount());
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> ReceiptFileValidator.validate(pdf(11, false), 2));
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> ReceiptFileValidator.validate(pdf(1, true), 1));
    }

    @ParameterizedTest
    @ValueSource(strings = {"png", "jpg", "pdf"})
    void rejectsTruncatedRealDocuments(String extension) throws Exception {
        byte[] bytes;
        if (extension.equals("pdf")) bytes = pdf(1, false).getBytes();
        else {
            var output = new ByteArrayOutputStream();
            ImageIO.write(new BufferedImage(8, 5, BufferedImage.TYPE_INT_RGB), extension, output);
            bytes = output.toByteArray();
        }
        var truncated = java.util.Arrays.copyOf(bytes, bytes.length - (extension.equals("png") ? 12 : 8));
        assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> ReceiptFileValidator.validate(
                new MockMultipartFile("files", "truncated." + extension, "application/octet-stream", truncated), 1));
    }

    @ParameterizedTest
    @ValueSource(strings = {"a.txt", "a.pdf", "a.png", "a.jpg", "../a.pdf", "C:\\a.png", "a\n.pdf"})
    void rejectsFakeSignaturesAndUnsafeNames(String name) {
        var file = new MockMultipartFile("files", name, "application/pdf", "%PDF-fake".getBytes());
        var error = assertThrows(ReceiptFileValidator.InvalidUpload.class, () -> ReceiptFileValidator.validate(file, 3));
        assertEquals(3, error.position);
    }

    @Test
    void rejectsPixelBombBeforeDecoding() throws Exception {
        var output = new ByteArrayOutputStream();
        ImageIO.write(new BufferedImage(1, 1, BufferedImage.TYPE_INT_RGB), "png", output);
        byte[] bytes = output.toByteArray();
        // Cabeçalho PNG sintético com 100.000 × 100.000; a proteção antecede a alocação.
        java.nio.ByteBuffer.wrap(bytes, 16, 8).putInt(100_000).putInt(100_000);
        var error = assertThrows(ReceiptFileValidator.InvalidUpload.class,
                () -> ReceiptFileValidator.validate(new MockMultipartFile("files", "large.png", "image/png", bytes), 1));
        assertTrue(error.getMessage().contains("pixels"));
    }

    @ParameterizedTest
    @CsvSource({"2026-12-12T11:59:59.999999999Z,true", "2026-12-12T12:00:00Z,false", "2026-12-12T12:00:00.000000001Z,false"})
    void availabilityEndsAtTheExactExpiryInstant(String now, boolean available) throws Exception {
        var id = UUID.randomUUID();
        var row = mock(ResultSet.class);
        when(row.getObject("id")).thenReturn(id);
        when(row.getString("status")).thenReturn("WAITING");
        when(row.getLong("total_bytes")).thenReturn(5L);
        when(row.getTimestamp("upload_confirmed_at")).thenReturn(Timestamp.from(Instant.parse("2026-12-05T12:00:00Z")));
        when(row.getTimestamp("originals_expire_at")).thenReturn(Timestamp.from(Instant.parse("2026-12-12T12:00:00Z")));
        when(jdbc.query(contains("FROM finance.receipt_originals WHERE"), org.mockito.ArgumentMatchers.<RowMapper<ReceiptBatchController.Original>>any(), eq(id)))
                .thenReturn(List.of(new ReceiptBatchController.Original(UUID.randomUUID(), 1, "synthetic.pdf", "application/pdf", 5, "a".repeat(64), 1, true)));
        when(jdbc.query(anyString(), org.mockito.ArgumentMatchers.<RowMapper<ReceiptBatchController.Batch>>any()))
                .thenAnswer(call -> List.of(call.<RowMapper<ReceiptBatchController.Batch>>getArgument(1).mapRow(row, 0)));
        var fixed = new ReceiptBatchController(jdbc, Clock.fixed(Instant.parse(now), ZoneOffset.UTC));
        assertEquals(available, fixed.list().batches().getFirst().originalsAvailable());
    }

    private static MockMultipartFile pdf(int pages, boolean encrypted) throws Exception {
        try (var document = new PDDocument(); var output = new ByteArrayOutputStream()) {
            for (int i = 0; i < pages; i++) document.addPage(new PDPage());
            if (encrypted) {
                document.protect(new StandardProtectionPolicy("owner", "secret", new AccessPermission()));
            }
            document.save(output);
            return new MockMultipartFile("files", "receipt.pdf", "application/pdf", output.toByteArray());
        }
    }
}
