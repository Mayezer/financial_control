package com.financialcontrol;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.math.BigDecimal;
import java.text.DecimalFormat;
import java.text.DecimalFormatSymbols;
import java.time.YearMonth;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.PDPageContentStream;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.pdmodel.font.PDType0Font;

final class MonthlyReportPdf implements AutoCloseable {
    private static final Locale PORTUGUESE = Locale.forLanguageTag("pt-BR");
    private static final float MARGIN = 44;
    private static final float WIDTH = PDRectangle.A4.getWidth() - 2 * MARGIN;
    private final PDDocument document = new PDDocument();
    private final PDType0Font font;
    private final String period;
    private PDPageContentStream canvas;
    private float y;

    private MonthlyReportPdf(ReportController.MonthlyReport report) throws IOException {
        try (var resource = MonthlyReportPdf.class.getResourceAsStream("/fonts/LiberationSans-Regular.ttf")) {
            if (resource == null) throw new IOException("Report font unavailable");
            font = PDType0Font.load(document, resource);
        } catch (IOException | RuntimeException error) {
            document.close();
            throw error;
        }
        var month = YearMonth.of(report.year(), report.month());
        period = month.format(DateTimeFormatter.ofPattern("MMMM 'de' uuuu", PORTUGUESE));
        document.getDocumentInformation().setTitle("Relatório mensal - " + period);
        document.getDocumentInformation().setAuthor("Financial Control");
    }

    static byte[] generate(ReportController.MonthlyReport report, List<ReportController.ReportEntry> entries) throws IOException {
        try (var pdf = new MonthlyReportPdf(report)) {
            pdf.newPage();
            pdf.text("Relatório mensal", MARGIN, pdf.y, 25);
            pdf.y -= 27;
            pdf.text(pdf.period, MARGIN, pdf.y, 13);
            pdf.y -= 30;
            pdf.section("Resumo financeiro");
            pdf.table(new String[]{"Entradas", "Saídas", "Saldo"}, List.<String[]>of(new String[]{
                    money(report.income()), money(report.expenses()), money(report.balance())}), new float[]{169, 169, WIDTH - 338});
            pdf.y -= 18;
            pdf.section("Totais por categoria");
            if (report.categories().isEmpty()) pdf.paragraph("Nenhuma movimentação neste período.");
            else pdf.table(new String[]{"Categoria", "Entradas", "Saídas"}, report.categories().stream()
                    .map(category -> new String[]{category.categoryName(), money(category.income()), money(category.expenses())}).toList(),
                    new float[]{WIDTH - 250, 125, 125});
            pdf.y -= 18;
            pdf.section("Lançamentos do mês (" + report.transactionCount() + ")");
            if (entries.isEmpty()) pdf.paragraph("Nenhum lançamento neste período.");
            else pdf.table(new String[]{"Data", "Tipo", "Categoria", "Descrição", "Valor"}, entries.stream()
                    .map(entry -> new String[]{entry.date().format(DateTimeFormatter.ofPattern("dd/MM/uuuu")),
                            entry.type().equals("INCOME") ? "Entrada" : "Saída", entry.category(),
                            entry.description() == null || entry.description().isBlank() ? "-" : entry.description(), money(entry.amount())}).toList(),
                    new float[]{65, 48, 100, WIDTH - 323, 110});
            pdf.canvas.close();
            pdf.canvas = null;
            for (int index = 0; index < pdf.document.getNumberOfPages(); index++) {
                try (var footer = new PDPageContentStream(pdf.document, pdf.document.getPage(index), PDPageContentStream.AppendMode.APPEND, true)) {
                    footer.setNonStrokingColor(.34f, .40f, .37f);
                    footer.beginText(); footer.setFont(pdf.font, 8); footer.newLineAtOffset(MARGIN, 28);
                    footer.showText("Gerado localmente | " + (index + 1) + " / " + pdf.document.getNumberOfPages()); footer.endText();
                }
            }
            var output = new ByteArrayOutputStream();
            pdf.document.save(output);
            return output.toByteArray();
        }
    }

    private static String money(String amount) {
        return "R$ " + new DecimalFormat("#,##0.00", DecimalFormatSymbols.getInstance(PORTUGUESE)).format(new BigDecimal(amount));
    }

    private void newPage() throws IOException {
        if (canvas != null) canvas.close();
        var page = new PDPage(PDRectangle.A4);
        document.addPage(page);
        canvas = new PDPageContentStream(document, page);
        canvas.setNonStrokingColor(.02f, .30f, .22f);
        canvas.addRect(0, page.getMediaBox().getHeight() - 7, page.getMediaBox().getWidth(), 7); canvas.fill();
        y = page.getMediaBox().getHeight() - 44;
        text("Financial Control", MARGIN, y, 11);
        text(period, MARGIN + 280, y, 9);
        y -= 43;
    }

    private void section(String title) throws IOException {
        if (y < 130) newPage();
        text(title, MARGIN, y, 13);
        y -= 22;
    }

    private void paragraph(String value) throws IOException {
        for (String line : wrap(value, WIDTH - 16, 10)) {
            if (y < 60) newPage();
            text(line, MARGIN + 8, y, 10); y -= 15;
        }
    }

    private void table(String[] headers, List<String[]> rows, float[] widths) throws IOException {
        header(headers, widths);
        for (String[] row : rows) {
            var cells = new ArrayList<List<String>>();
            for (int column = 0; column < row.length; column++) cells.add(wrap(row[column], widths[column] - 16, 9));
            int height = cells.stream().mapToInt(List::size).max().orElse(1);
            if (y - height * 13 - 10 < 60 && height * 13 + 10 <= 650) { newPage(); header(headers, widths); }
            for (int line = 0; line < height; line++) {
                if (y < 60) { newPage(); header(headers, widths); }
                float x = MARGIN;
                for (int column = 0; column < cells.size(); column++) {
                    if (line < cells.get(column).size()) text(cells.get(column).get(line), x + 8, y, 9);
                    x += widths[column];
                }
                y -= 13;
            }
            canvas.setStrokingColor(.85f, .89f, .87f); canvas.setLineWidth(.4f);
            canvas.moveTo(MARGIN, y + 3); canvas.lineTo(MARGIN + WIDTH, y + 3); canvas.stroke();
            y -= 10;
        }
    }

    private void header(String[] headers, float[] widths) throws IOException {
        if (y < 95) newPage();
        canvas.setNonStrokingColor(.92f, .96f, .94f);
        canvas.addRect(MARGIN, y - 5, WIDTH, 24); canvas.fill();
        float x = MARGIN;
        for (int column = 0; column < headers.length; column++) {
            text(headers[column], x + 8, y + 3, 9); x += widths[column];
        }
        y -= 24;
    }

    private List<String> wrap(String value, float width, int size) throws IOException {
        var safe = new StringBuilder();
        for (int code : value.replaceAll("\\s+", " ").codePoints().toArray()) {
            if (Character.isISOControl(code)) continue;
            // Preserve unsupported characters visibly rather than dropping user text.
            String character = new String(Character.toChars(code));
            try { font.encode(character); safe.append(character); }
            catch (IllegalArgumentException error) { safe.append("[U+%04X]".formatted(code)); }
        }
        var lines = new ArrayList<String>();
        var line = new StringBuilder();
        for (String word : safe.toString().split(" ")) {
            if (!line.isEmpty() && font.getStringWidth(line + " " + word) / 1000 * size > width) {
                lines.add(line.toString()); line.setLength(0);
            }
            if (!line.isEmpty()) line.append(' ');
            for (char letter : word.toCharArray()) {
                if (!line.isEmpty() && font.getStringWidth(line.toString() + letter) / 1000 * size > width) {
                    lines.add(line.toString()); line.setLength(0);
                }
                line.append(letter);
            }
        }
        lines.add(line.toString());
        return lines;
    }

    private void text(String value, float x, float baseline, int size) throws IOException {
        canvas.setNonStrokingColor(.08f, .17f, .14f);
        canvas.beginText(); canvas.setFont(font, size); canvas.newLineAtOffset(x, baseline); canvas.showText(value); canvas.endText();
    }

    @Override
    public void close() throws IOException {
        try { if (canvas != null) canvas.close(); }
        finally { document.close(); }
    }
}
