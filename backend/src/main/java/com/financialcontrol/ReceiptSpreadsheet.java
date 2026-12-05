package com.financialcontrol;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;

import org.apache.poi.ss.util.CellRangeAddress;
import org.apache.poi.xssf.usermodel.XSSFWorkbook;
import org.springframework.stereotype.Component;

@Component
public class ReceiptSpreadsheet {
    byte[] generate(List<ReceiptValidator.Result> documents) throws IOException {
        if (documents.isEmpty() || documents.size() > 10 || documents.stream().anyMatch(doc -> !doc.accepted())) {
            throw new IllegalArgumentException("Lote incompleto para exportação.");
        }
        for (var document : documents) {
            var fields = document.fields();
            // Excel supports 15 decimal digits; reserve two for cents before converting to double.
            if (fields.amount().scale() != 2 || fields.amount().precision() > 15
                    || fields.amount().signum() <= 0
                    || BigDecimal.valueOf(fields.amount().doubleValue()).compareTo(fields.amount()) != 0) {
                throw new ExportFailure(document.originalId(), ReceiptValidator.Field.AMOUNT, "XLSX_PRECISION",
                        "Valor total fora do limite de precisão da planilha (até 13 dígitos inteiros e dois decimais).");
            }
            if (fields.emissionDate().isBefore(LocalDate.of(1900, 1, 1)) || fields.emissionDate().getYear() > 9999) {
                throw new ExportFailure(document.originalId(), ReceiptValidator.Field.EMISSION_DATE, "XLSX_DATE_RANGE",
                        "Data de emissão fora do intervalo de datas da planilha (1900 a 9999).");
            }
            if (fields.issuerName().length() > 32767 || document.filename().length() > 32767) {
                throw new ExportFailure(document.originalId(), ReceiptValidator.Field.DOCUMENT, "XLSX_TEXT_LIMIT",
                        "Texto do comprovante excede o limite de uma célula da planilha.");
            }
        }
        try (var workbook = new XSSFWorkbook(); var output = new ByteArrayOutputStream()) {
            var sheet = workbook.createSheet("Comprovantes");
            String[] columns = {"Data", "Valor", "Nome", "Arquivo de origem"};
            var header = sheet.createRow(0);
            for (int i = 0; i < columns.length; i++) header.createCell(i).setCellValue(columns[i]);
            var dateStyle = workbook.createCellStyle();
            dateStyle.setDataFormat(workbook.createDataFormat().getFormat("dd/mm/yyyy"));
            var amountStyle = workbook.createCellStyle();
            amountStyle.setDataFormat(workbook.createDataFormat().getFormat("\"R$\" #,##0.00"));
            for (int i = 0; i < documents.size(); i++) {
                var document = documents.get(i);
                var row = sheet.createRow(i + 1);
                row.createCell(0).setCellValue(document.fields().emissionDate().atStartOfDay());
                row.getCell(0).setCellStyle(dateStyle);
                row.createCell(1).setCellValue(document.fields().amount().doubleValue());
                row.getCell(1).setCellStyle(amountStyle);
                row.createCell(2).setCellValue(document.fields().issuerName());
                row.createCell(3).setCellValue(document.filename());
            }
            sheet.createFreezePane(0, 1);
            sheet.setAutoFilter(new CellRangeAddress(0, documents.size(), 0, 3));
            int[] widths = {16, 24, 42, 48};
            for (int i = 0; i < widths.length; i++) sheet.setColumnWidth(i, widths[i] * 256);
            workbook.write(output);
            return output.toByteArray();
        }
    }

    static final class ExportFailure extends RuntimeException {
        final UUID originalId;
        final ReceiptValidator.Issue issue;

        ExportFailure(UUID originalId, ReceiptValidator.Field field, String code, String message) {
            super(message);
            this.originalId = originalId;
            this.issue = new ReceiptValidator.Issue(field, code, ReceiptValidator.FailureType.CONTENT, message);
        }
    }
}
