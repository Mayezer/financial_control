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
        try (var document = Loader.loadPDF(original.content(), "", null, null, IOUtils.createTempFileOnlyStreamCache())) {
            if (document.isEncrypted() || document.getNumberOfPages() < 1 || document.getNumberOfPages() > 10) {
                throw new IOException("PDF fora dos limites de leitura.");
            }
            var stripper = new PDFTextStripper();
            stripper.setSortByPosition(true);
            stripper.setLineSeparator("\n");
            String text = stripper.getText(document);
            return new Result(originalId, original.filename(), original.sha256(), text.isBlank(),
                    ReceiptFieldCandidates.locate(text));
        } catch (IOException | IllegalArgumentException error) {
            // Mensagens do parser podem conter dados do comprovante.
            throw new IOException("Não foi possível ler o texto do PDF.");
        }
    }

    record Result(UUID originalId, String filename, String sha256, boolean requiresOcr, ReceiptFieldCandidates fields) {}
}
