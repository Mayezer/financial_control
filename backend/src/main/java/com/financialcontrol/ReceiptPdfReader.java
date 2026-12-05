package com.financialcontrol;

import java.io.IOException;
import java.util.UUID;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.io.IOUtils;
import org.apache.pdfbox.text.PDFTextStripper;

final class ReceiptPdfReader {
    static Result read(UUID originalId, ReceiptFileValidator.ValidatedFile original) throws IOException {
        if (!original.mediaType().equals("application/pdf")) {
            throw new IllegalArgumentException("A leitura de texto exige um PDF validado.");
        }
        org.apache.pdfbox.pdmodel.PDDocument document;
        try {
            document = Loader.loadPDF(original.content(), "", null, null, IOUtils.createTempFileOnlyStreamCache());
        } catch (IOException | IllegalArgumentException error) {
            throw new PdfFailure(Reason.INVALID_DOCUMENT);
        }
        try (document) {
            if (document.isEncrypted() || document.getNumberOfPages() < 1 || document.getNumberOfPages() > 10) {
                throw new PdfFailure(Reason.INVALID_DOCUMENT);
            }
            var stripper = new PDFTextStripper();
            stripper.setSortByPosition(true);
            stripper.setLineSeparator("\n");
            String text;
            try {
                text = stripper.getText(document);
            } catch (IOException | IllegalArgumentException error) {
                throw new PdfFailure(Reason.INVALID_DOCUMENT);
            }
            return new Result(originalId, original.filename(), original.sha256(), text.isBlank(),
                    ReceiptFieldCandidates.locate(text));
        } catch (PdfFailure error) {
            throw error;
        } catch (IllegalArgumentException error) {
            throw new PdfFailure(Reason.INVALID_DOCUMENT);
        } catch (IOException error) {
            // Mensagens do parser podem conter dados do comprovante.
            throw new PdfFailure(Reason.READ_FAILED);
        }
    }

    record Result(UUID originalId, String filename, String sha256, boolean requiresOcr, ReceiptFieldCandidates fields) {}

    enum Reason { INVALID_DOCUMENT, READ_FAILED }

    static final class PdfFailure extends IOException {
        final Reason reason;

        PdfFailure(Reason reason) {
            super("Não foi possível ler o texto do PDF.");
            this.reason = reason;
        }
    }
}
