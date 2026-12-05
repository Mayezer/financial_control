package com.financialcontrol;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.Locale;

import javax.imageio.ImageIO;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.io.IOUtils;
import org.springframework.web.multipart.MultipartFile;

final class ReceiptFileValidator {
    static final long MAX_FILE_BYTES = 10 * 1024 * 1024;
    static final long MAX_BATCH_BYTES = 50 * 1024 * 1024;
    private static final long MAX_PIXELS = 20_000_000;

    static ValidatedFile validate(MultipartFile file, int position) throws IOException {
        var name = file.getOriginalFilename();
        if (name == null || name.isBlank() || name.length() > 255 || name.contains("/") || name.contains("\\")
                || name.codePoints().anyMatch(Character::isISOControl)) {
            throw new InvalidUpload(position, "Use um nome de arquivo sem caminhos e com até 255 caracteres.");
        }
        var extension = name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
        if (!Arrays.asList("pdf", "jpg", "jpeg", "png").contains(extension)) {
            throw new InvalidUpload(position, "Formato não aceito. Envie PDF, JPG/JPEG ou PNG.");
        }
        var bytes = file.getBytes();
        String mediaType;
        int pages = 1;
        if (extension.equals("pdf")) {
            if (!startsWith(bytes, new byte[] {'%', 'P', 'D', 'F', '-'})) throw corrupt(position);
            var tail = new String(bytes, Math.max(0, bytes.length - 1024), Math.min(bytes.length, 1024), java.nio.charset.StandardCharsets.ISO_8859_1);
            if (!tail.contains("%%EOF")) throw corrupt(position);
            try (var document = Loader.loadPDF(bytes, "", null, null, IOUtils.createTempFileOnlyStreamCache())) {
                if (document.isEncrypted()) throw new InvalidUpload(position, "PDF protegido por senha não é aceito.");
                pages = document.getNumberOfPages();
                if (pages < 1 || pages > 10) throw new InvalidUpload(position, "O PDF deve ter de 1 a 10 páginas.");
                // Percorre as páginas sem extrair texto nem renderizar o comprovante nesta etapa.
                for (var page : document.getPages()) {
                    if (page.getMediaBox().getWidth() <= 0 || page.getMediaBox().getHeight() <= 0) throw corrupt(position);
                    try (var contents = page.getContents()) {
                        var buffer = new byte[8192];
                        long decoded = 0;
                        int count;
                        while ((count = contents.read(buffer)) != -1) {
                            decoded += count;
                            if (decoded > 50 * 1024 * 1024) throw corrupt(position);
                        }
                    }
                }
            } catch (org.apache.pdfbox.pdmodel.encryption.InvalidPasswordException error) {
                throw new InvalidUpload(position, "PDF protegido por senha não é aceito.");
            } catch (IOException | IllegalArgumentException error) {
                throw corrupt(position);
            }
            mediaType = "application/pdf";
        } else {
            boolean png = extension.equals("png");
            if (!startsWith(bytes, png ? new byte[] {(byte) 137, 80, 78, 71, 13, 10, 26, 10}
                    : new byte[] {(byte) 255, (byte) 216, (byte) 255})) throw corrupt(position);
            // ImageIO pode recuperar pixels de arquivos truncados; o encerramento também é obrigatório.
            if (png ? bytes.length < 20 || !Arrays.equals(bytes, bytes.length - 12, bytes.length,
                    new byte[] {0, 0, 0, 0, 73, 69, 78, 68, (byte) 174, 66, 96, (byte) 130}, 0, 12)
                    : bytes.length < 4 || bytes[bytes.length - 2] != (byte) 255 || bytes[bytes.length - 1] != (byte) 217) {
                throw corrupt(position);
            }
            try (var input = ImageIO.createImageInputStream(new ByteArrayInputStream(bytes))) {
                var readers = ImageIO.getImageReaders(input);
                if (!readers.hasNext()) throw corrupt(position);
                var reader = readers.next();
                try {
                    boolean[] warning = {false};
                    reader.addIIOReadWarningListener((source, message) -> warning[0] = true);
                    reader.setInput(input, true, true);
                    int width = reader.getWidth(0), height = reader.getHeight(0);
                    if (width < 1 || height < 1 || (long) width * height > MAX_PIXELS) {
                        throw new InvalidUpload(position, "A imagem deve ter no máximo 20 milhões de pixels.");
                    }
                    if (reader.read(0) == null || warning[0]) throw corrupt(position);
                } finally {
                    reader.dispose();
                }
            } catch (IOException | IllegalArgumentException error) {
                throw corrupt(position);
            }
            mediaType = png ? "image/png" : "image/jpeg";
        }
        try {
            var hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
            return new ValidatedFile(name, mediaType, bytes, hash, pages);
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 indisponível.");
        }
    }

    private static boolean startsWith(byte[] bytes, byte[] signature) {
        return bytes.length >= signature.length && Arrays.equals(bytes, 0, signature.length, signature, 0, signature.length);
    }

    private static InvalidUpload corrupt(int position) {
        return new InvalidUpload(position, "Arquivo corrompido ou conteúdo incompatível com a extensão.");
    }

    record ValidatedFile(String filename, String mediaType, byte[] content, String sha256, int pageCount) {}

    static final class InvalidUpload extends RuntimeException {
        final int position;
        InvalidUpload(int position, String reason) {
            super(reason);
            this.position = position;
        }
    }
}
