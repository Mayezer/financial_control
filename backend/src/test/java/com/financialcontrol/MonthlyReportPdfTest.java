package com.financialcontrol;

import static org.junit.jupiter.api.Assertions.*;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.text.PDFTextStripper;
import org.junit.jupiter.api.Test;

class MonthlyReportPdfTest {
    @Test
    void exportsPortugueseTextExactMoneyAndEntries() throws Exception {
        var report = new ReportController.MonthlyReport(11, 2025, "1000.00", "80.00", "920.00", 2,
                List.of(new ReportController.CategoryReport(1, "Alimentação", "1000.00", "80.00", 2)));
        var entries = List.of(new ReportController.ReportEntry(LocalDate.of(2025, 11, 10), "EXPENSE", "80.00", "Alimentação", "Café da manhã"));
        try (var pdf = Loader.loadPDF(MonthlyReportPdf.generate(report, entries))) {
            String text = new PDFTextStripper().getText(pdf);
            assertEquals(1, pdf.getNumberOfPages());
            for (String expected : List.of("novembro de 2025", "R$ 1.000,00", "R$ 80,00", "R$ 920,00", "Alimentação", "Café da manhã", "10/11/2025", "Saída", "1 / 1")) {
                assertTrue(text.contains(expected), expected);
            }
        }
    }

    @Test
    void emptyMonthHasZeroTotalsAndNoInventedEntries() throws Exception {
        var report = new ReportController.MonthlyReport(2, 2024, "0.00", "0.00", "0.00", 0, List.of());
        try (var pdf = Loader.loadPDF(MonthlyReportPdf.generate(report, List.of()))) {
            String text = new PDFTextStripper().getText(pdf);
            assertTrue(text.contains("fevereiro de 2024"));
            assertTrue(text.contains("Nenhum lançamento neste período."));
            assertTrue(text.contains("R$ 0,00"));
        }
    }

    @Test
    void paginatesLongTextAndKeepsUnsupportedCharactersVisible() throws Exception {
        var entries = new ArrayList<ReportController.ReportEntry>();
        for (int index = 0; index < 80; index++) entries.add(new ReportController.ReportEntry(
                LocalDate.of(2025, 11, 10), "EXPENSE", "0.30", "Alimentação 🧾", "Descrição longa ".repeat(10) + "fim-" + index));
        var report = new ReportController.MonthlyReport(11, 2025, "0.00", "24.00", "-24.00", 80, List.of());
        try (var pdf = Loader.loadPDF(MonthlyReportPdf.generate(report, entries))) {
            String text = new PDFTextStripper().getText(pdf);
            assertTrue(pdf.getNumberOfPages() > 2);
            assertTrue(text.contains("[U+1F9FE]"));
            assertTrue(text.contains("fim-79"));
            assertTrue(text.contains("R$ -24,00"));
            assertTrue(text.contains(pdf.getNumberOfPages() + " / " + pdf.getNumberOfPages()));
            assertFalse(pdf.getPage(0).getResources().getFontNames().iterator().next().getName().isEmpty());
        }
    }

    @Test
    void preservesAmountsAboveJavascriptSafeIntegerRange() throws Exception {
        var report = new ReportController.MonthlyReport(1, 1, "9007199254740993.01", "0.30", "9007199254740992.71", 0, List.of());
        try (var pdf = Loader.loadPDF(MonthlyReportPdf.generate(report, List.of()))) {
            String text = new PDFTextStripper().getText(pdf).replaceAll("\\s", "");
            assertTrue(text.contains("9.007.199.254.740.993,01"));
            assertTrue(text.contains("9.007.199.254.740.992,71"));
        }
    }
}
