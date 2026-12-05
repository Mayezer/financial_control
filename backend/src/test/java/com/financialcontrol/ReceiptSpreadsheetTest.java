package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;

import java.io.ByteArrayInputStream;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;

import org.apache.poi.ss.usermodel.CellType;
import org.apache.poi.ss.usermodel.DateUtil;
import org.apache.poi.xssf.usermodel.XSSFWorkbook;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class ReceiptSpreadsheetTest {
    private final ReceiptSpreadsheet spreadsheets = new ReceiptSpreadsheet();

    @Test
    void reopensCompleteWorkbookWithTypedDatesExactCentsAndLiteralNamesInUploadOrder() throws Exception {
        var documents = List.of(document("0.10", "2025-11-01", "=SUM(A1:A2)", "=recibo.pdf"),
                document("0.20", "1900-01-01", "+Mercado São José", "+nota.png"),
                document("9999999999999.99", "2024-02-29", "@Emissor", "-recibo.jpg"));
        try (var workbook = new XSSFWorkbook(new ByteArrayInputStream(spreadsheets.generate(documents)))) {
            assertEquals(1, workbook.getNumberOfSheets());
            var sheet = workbook.getSheetAt(0);
            assertEquals("Comprovantes", sheet.getSheetName());
            assertEquals(4, sheet.getPhysicalNumberOfRows());
            var columns = List.of("Data", "Valor", "Nome", "Arquivo de origem");
            for (int i = 0; i < columns.size(); i++) assertEquals(columns.get(i), sheet.getRow(0).getCell(i).getStringCellValue());
            for (int i = 0; i < documents.size(); i++) {
                var expected = documents.get(i);
                var row = sheet.getRow(i + 1);
                assertEquals(4, row.getPhysicalNumberOfCells());
                assertEquals(CellType.NUMERIC, row.getCell(0).getCellType());
                assertTrue(DateUtil.isCellDateFormatted(row.getCell(0)));
                assertEquals(expected.fields().emissionDate(), row.getCell(0).getLocalDateTimeCellValue().toLocalDate());
                assertEquals(CellType.NUMERIC, row.getCell(1).getCellType());
                assertEquals(0, expected.fields().amount().compareTo(BigDecimal.valueOf(row.getCell(1).getNumericCellValue())));
                assertEquals(CellType.STRING, row.getCell(2).getCellType());
                assertEquals(expected.fields().issuerName(), row.getCell(2).getStringCellValue());
                assertEquals(CellType.STRING, row.getCell(3).getCellType());
                assertEquals(expected.filename(), row.getCell(3).getStringCellValue());
            }
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"10000000000000.00", "90071992547409.92", "999999999999999999999999999.99", "0.001", "0.00", "-1.00"})
    void rejectsAmountsBeforeAnyWorkbookCanLosePrecision(String amount) {
        var document = document(amount, "2025-11-01", "Emissor", "recibo.pdf");
        var error = assertThrows(ReceiptSpreadsheet.ExportFailure.class, () -> spreadsheets.generate(List.of(document)));
        assertEquals(document.originalId(), error.originalId);
        assertEquals(ReceiptValidator.Field.AMOUNT, error.issue.field());
        assertEquals("XLSX_PRECISION", error.issue.code());
    }

    @Test
    void rejectsDatesOutsideExcelRangeAndExcessiveTextWithoutTruncation() {
        for (String date : List.of("1899-12-31", "+10000-01-01")) {
            var error = assertThrows(ReceiptSpreadsheet.ExportFailure.class,
                    () -> spreadsheets.generate(List.of(document("1.00", date, "Emissor", "recibo.pdf"))));
            assertEquals("XLSX_DATE_RANGE", error.issue.code());
        }
        var error = assertThrows(ReceiptSpreadsheet.ExportFailure.class,
                () -> spreadsheets.generate(List.of(document("1.00", "2025-11-01", "A".repeat(32768), "recibo.pdf"))));
        assertEquals("XLSX_TEXT_LIMIT", error.issue.code());
    }

    @Test
    void rejectsEmptyOrPartiallyValidBatchInsteadOfExportingSubset() {
        assertThrows(IllegalArgumentException.class, () -> spreadsheets.generate(List.of()));
        var rejected = new ReceiptValidator.Result(UUID.randomUUID(), "erro.pdf", "a".repeat(64), null,
                List.of(new ReceiptValidator.Issue(ReceiptValidator.Field.AMOUNT, "MISSING", ReceiptValidator.FailureType.CONTENT, "Valor total ausente.")));
        assertThrows(IllegalArgumentException.class,
                () -> spreadsheets.generate(List.of(document("1.00", "2025-11-01", "Emissor", "recibo.pdf"), rejected)));
    }

    private ReceiptValidator.Result document(String amount, String date, String issuer, String filename) {
        return new ReceiptValidator.Result(UUID.randomUUID(), filename, "a".repeat(64),
                new ReceiptValidator.Fields(LocalDate.parse(date), new BigDecimal(amount), issuer), List.of());
    }
}
