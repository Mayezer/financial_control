package com.financialcontrol;

import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

import javax.imageio.ImageIO;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.io.IOUtils;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.rendering.ImageType;
import org.apache.pdfbox.rendering.PDFRenderer;

final class ReceiptOcrReader {
    private final String executable;
    private final long timeoutMillis;

    ReceiptOcrReader() {
        this("tesseract", 30_000);
    }

    ReceiptOcrReader(String executable, long timeoutMillis) {
        this.executable = executable;
        this.timeoutMillis = timeoutMillis;
    }

    Result read(UUID originalId, ReceiptFileValidator.ValidatedFile original) throws OcrFailure {
        Path directory = null;
        try {
            directory = Files.createTempDirectory("receipt-ocr-");
            String text;
            if (original.mediaType().equals("application/pdf")) {
                text = readPdf(original, directory);
            } else if (original.mediaType().equals("image/jpeg") || original.mediaType().equals("image/png")) {
                text = recognize(readImage(original), directory);
            } else {
                throw new ReadFailure(Reason.INVALID_DOCUMENT);
            }
            if (text.isBlank()) throw new ReadFailure(Reason.UNREADABLE);
            return new Result(originalId, original.filename(), original.sha256(), ReceiptFieldCandidates.locate(text));
        } catch (ReadFailure error) {
            throw new OcrFailure(originalId, original, error.reason);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new OcrFailure(originalId, original, Reason.INTERRUPTED);
        } catch (IOException error) {
            throw new OcrFailure(originalId, original, Reason.READ_FAILED);
        } finally {
            if (directory != null) {
                try {
                    Files.deleteIfExists(directory.resolve("page.png"));
                    Files.deleteIfExists(directory.resolve("text.txt"));
                    Files.deleteIfExists(directory);
                } catch (IOException error) {
                    // A falha de limpeza também invalida a leitura, sem expor caminhos ou conteúdo.
                    throw new OcrFailure(originalId, original, Reason.READ_FAILED);
                }
            }
        }
    }

    private String readPdf(ReceiptFileValidator.ValidatedFile original, Path directory)
            throws IOException, InterruptedException, ReadFailure {
        PDDocument document;
        try {
            document = Loader.loadPDF(original.content(), "", null, null, IOUtils.createTempFileOnlyStreamCache());
        } catch (IOException | IllegalArgumentException error) {
            throw new ReadFailure(Reason.INVALID_DOCUMENT);
        }
        try (document) {
            if (document.isEncrypted() || document.getNumberOfPages() < 1 || document.getNumberOfPages() > 10) {
                throw new ReadFailure(Reason.INVALID_DOCUMENT);
            }
            var renderer = new PDFRenderer(document);
            renderer.setSubsamplingAllowed(true);
            var text = new StringBuilder();
            for (int index = 0; index < document.getNumberOfPages(); index++) {
                var box = document.getPage(index).getCropBox();
                double width = box.getWidth(), height = box.getHeight();
                if (!Double.isFinite(width) || !Double.isFinite(height) || width <= 0 || height <= 0) {
                    throw new ReadFailure(Reason.INVALID_DOCUMENT);
                }
                float scale = 150f / 72;
                double pixels = Math.ceil(width * scale) * Math.ceil(height * scale);
                if (pixels > ReceiptFileValidator.MAX_PIXELS) {
                    scale *= (float) (Math.sqrt(ReceiptFileValidator.MAX_PIXELS / pixels) * 0.999);
                }
                if (scale <= 0 || Math.max(1, Math.ceil(width * scale)) * Math.max(1, Math.ceil(height * scale))
                        > ReceiptFileValidator.MAX_PIXELS) throw new ReadFailure(Reason.INVALID_DOCUMENT);
                BufferedImage image;
                try {
                    image = renderer.renderImage(index, scale, ImageType.GRAY);
                } catch (IOException | IllegalArgumentException error) {
                    throw new ReadFailure(Reason.INVALID_DOCUMENT);
                }
                text.append(recognize(image, directory)).append('\n');
            }
            return text.toString();
        }
    }

    private BufferedImage readImage(ReceiptFileValidator.ValidatedFile original) throws ReadFailure {
        try (var input = ImageIO.createImageInputStream(new ByteArrayInputStream(original.content()))) {
            var readers = ImageIO.getImageReaders(input);
            if (!readers.hasNext()) throw new ReadFailure(Reason.INVALID_DOCUMENT);
            var reader = readers.next();
            try {
                boolean[] warning = {false};
                reader.addIIOReadWarningListener((source, message) -> warning[0] = true);
                reader.setInput(input, true, true);
                int width = reader.getWidth(0), height = reader.getHeight(0);
                if (width < 1 || height < 1 || (long) width * height > ReceiptFileValidator.MAX_PIXELS) {
                    throw new ReadFailure(Reason.INVALID_DOCUMENT);
                }
                var image = reader.read(0);
                if (image == null || warning[0]) {
                    if (image != null) image.flush();
                    throw new ReadFailure(Reason.INVALID_DOCUMENT);
                }
                return image;
            } finally {
                reader.dispose();
            }
        } catch (IOException | IllegalArgumentException error) {
            throw new ReadFailure(Reason.INVALID_DOCUMENT);
        }
    }

    private String recognize(BufferedImage image, Path directory)
            throws IOException, InterruptedException, ReadFailure {
        Path input = directory.resolve("page.png"), output = directory.resolve("text.txt");
        try {
            if (!ImageIO.write(image, "png", input.toFile())) throw new IOException();
        } finally {
            image.flush();
        }
        Process process;
        try {
            var builder = new ProcessBuilder(executable, input.toString(), "stdout", "-l", "por", "--oem", "1", "--psm", "6")
                    .redirectOutput(output.toFile()).redirectError(ProcessBuilder.Redirect.DISCARD);
            builder.environment().put("OMP_THREAD_LIMIT", "1");
            process = builder.start();
        } catch (IOException error) {
            throw new ReadFailure(Reason.OCR_UNAVAILABLE);
        }
        try {
            if (!process.waitFor(timeoutMillis, TimeUnit.MILLISECONDS)) throw new ReadFailure(Reason.OCR_TIMEOUT);
            if (process.exitValue() != 0) throw new ReadFailure(Reason.OCR_FAILED);
            return Files.readString(output);
        } finally {
            if (process.isAlive()) {
                process.destroyForcibly();
                process.waitFor();
            }
        }
    }

    record Result(UUID originalId, String filename, String sha256, ReceiptFieldCandidates fields) {}

    enum Reason {
        INVALID_DOCUMENT("Arquivo corrompido ou incompatível com a leitura OCR."),
        UNREADABLE("Conteúdo ilegível; envie uma cópia legível."),
        OCR_UNAVAILABLE("Não foi possível iniciar o OCR local."),
        OCR_FAILED("O OCR local não conseguiu concluir a leitura."),
        OCR_TIMEOUT("O OCR excedeu o limite de tempo por página."),
        INTERRUPTED("A leitura OCR foi interrompida."),
        READ_FAILED("Não foi possível concluir a leitura OCR ou remover seus temporários.");

        final String message;
        Reason(String message) { this.message = message; }
    }

    static final class OcrFailure extends IOException {
        final UUID originalId;
        final String filename;
        final String sha256;
        final Reason reason;

        OcrFailure(UUID originalId, ReceiptFileValidator.ValidatedFile original, Reason reason) {
            super(reason.message);
            this.originalId = originalId;
            this.filename = original.filename();
            this.sha256 = original.sha256();
            this.reason = reason;
        }
    }

    private static final class ReadFailure extends Exception {
        final Reason reason;
        ReadFailure(Reason reason) { this.reason = reason; }
    }
}
