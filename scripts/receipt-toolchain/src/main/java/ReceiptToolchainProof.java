import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.concurrent.TimeUnit;
import javax.imageio.ImageIO;
import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.rendering.ImageType;
import org.apache.pdfbox.rendering.PDFRenderer;
import org.apache.pdfbox.text.PDFTextStripper;
import org.apache.poi.ss.usermodel.CellType;
import org.apache.poi.ss.usermodel.DateUtil;
import org.apache.poi.xssf.usermodel.XSSFWorkbook;

/** Library smoke proof using synthetic fixtures, not the application's receipt parser. */
public class ReceiptToolchainProof {
    private static final Path OUTPUT = Path.of("/output");

    public static void main(String[] args) throws Exception {
        check(Runtime.version().feature() == 25, "JAVA_25");
        check(!System.getProperty("user.name").equals("root"), "NON_ROOT");
        System.out.println("VERSION\tPDFBox\t" + org.apache.pdfbox.util.Version.getVersion());
        System.out.println("VERSION\tPOI\t" + org.apache.poi.Version.getVersion());
        System.out.println("VERSION\tJava\t" + Runtime.version());
        System.out.println("VERSION\tAlpine\t" + Files.readString(Path.of("/etc/alpine-release")).strip());
        System.out.println("VERSION\tTesseract\t" + command("tesseract", "--version").lines().findFirst().orElseThrow());
        System.out.println("VERSION\tTesseractPackage\t" + command("apk", "list", "--installed", "tesseract-ocr")
                .lines().findFirst().orElseThrow().split(" ")[0]);
        System.out.println("VERSION\tPortugueseModelSHA256\t" + java.util.HexFormat.of().formatHex(
                java.security.MessageDigest.getInstance("SHA-256")
                        .digest(Files.readAllBytes(Path.of("/usr/share/tessdata/por.traineddata")))));
        check(command("tesseract", "--list-langs").lines().anyMatch("por"::equals), "PORTUGUESE_MODEL");

        var fixtures = Files.readAllLines(Path.of("/fixtures/expected.tsv"), StandardCharsets.UTF_8)
                .stream().map(line -> line.split("\t", -1)).toList();
        for (String[] fixture : fixtures) {
            String id = fixture[0];
            Path input = Path.of("/samples", fixture[1]);
            String text;
            if (fixture[1].endsWith(".pdf")) {
                try (PDDocument pdf = Loader.loadPDF(input.toFile())) {
                    check(pdf.getNumberOfPages() == 1, id + "_PDF_PAGE");
                    text = new PDFTextStripper().getText(pdf);
                    if (id.equals("S02")) {
                        check(text.isBlank(), "S02_NO_EMBEDDED_TEXT");
                        Path rendered = Path.of("/tmp/scanned.png");
                        ImageIO.write(new PDFRenderer(pdf).renderImageWithDPI(0, 150, ImageType.RGB),
                                "png", rendered.toFile());
                        text = ocr(rendered);
                    } else {
                        check(!text.isBlank(), id + "_EMBEDDED_TEXT");
                    }
                }
            } else {
                text = ocr(input);
            }
            text = text.replaceAll("\\s+", " ");
            // Check raw recognized tokens; field selection and rejection rules belong to F2-04–F2-06.
            check(text.contains(fixture[2]), id + "_ISSUER_TOKEN");
            check(text.contains(LocalDate.parse(fixture[3]).format(DateTimeFormatter.ofPattern("dd/MM/uuuu"))),
                    id + "_DATE_TOKEN");
            check(text.contains(fixture[5]), id + "_AMOUNT_TOKEN");
        }
        check(ocr(Path.of("/samples/unreadable_receipt.jpeg")).isBlank(), "S08_NO_READABLE_TEXT");

        Path workbookPath = OUTPUT.resolve("toolchain-proof.xlsx");
        writeWorkbook(workbookPath, fixtures.subList(0, 3));
        try (var stream = Files.newInputStream(workbookPath); var workbook = new XSSFWorkbook(stream)) {
            var sheet = workbook.getSheetAt(0);
            check(sheet.getLastRowNum() == 3, "XLSX_THREE_ROWS");
            String[] headers = {"Data", "Valor", "Nome", "Arquivo de origem"};
            for (int column = 0; column < headers.length; column++) {
                check(sheet.getRow(0).getCell(column).getStringCellValue().equals(headers[column]),
                        "XLSX_HEADER_" + column);
            }
            for (int index = 0; index < 3; index++) {
                var row = sheet.getRow(index + 1);
                String[] fixture = fixtures.get(index);
                check(row.getCell(0).getCellType() == CellType.NUMERIC
                        && DateUtil.isCellDateFormatted(row.getCell(0))
                        && row.getCell(0).getLocalDateTimeCellValue().toLocalDate().equals(LocalDate.parse(fixture[3])),
                        fixture[0] + "_XLSX_DATE");
                check(row.getCell(1).getCellType() == CellType.NUMERIC
                        && BigDecimal.valueOf(row.getCell(1).getNumericCellValue()).compareTo(new BigDecimal(fixture[4])) == 0,
                        fixture[0] + "_XLSX_AMOUNT");
                check(row.getCell(2).getCellType() == CellType.STRING
                        && row.getCell(2).getStringCellValue().equals(fixture[2]), fixture[0] + "_XLSX_ISSUER");
                check(row.getCell(3).getCellType() == CellType.STRING
                        && row.getCell(3).getStringCellValue().equals(fixture[1]), fixture[0] + "_XLSX_SOURCE");
            }
        }
        try (PDDocument pdf = new PDDocument()) {
            for (int index = 0; index < 10; index++) pdf.addPage(new org.apache.pdfbox.pdmodel.PDPage());
            pdf.save(OUTPUT.resolve("ten-pages.pdf").toFile());
            pdf.addPage(new org.apache.pdfbox.pdmodel.PDPage());
            pdf.save(OUTPUT.resolve("eleven-pages.pdf").toFile());
        }
        for (int pages : new int[]{10, 11}) {
            Path pdf = OUTPUT.resolve(pages == 10 ? "ten-pages.pdf" : "eleven-pages.pdf");
            try (PDDocument document = Loader.loadPDF(pdf.toFile())) {
                check(document.getNumberOfPages() == pages, "PDF_COUNT_" + pages);
            }
        }
    }

    private static void writeWorkbook(Path path, List<String[]> fixtures) throws Exception {
        try (var workbook = new XSSFWorkbook()) {
            var sheet = workbook.createSheet("Comprovantes");
            var header = sheet.createRow(0);
            String[] titles = {"Data", "Valor", "Nome", "Arquivo de origem"};
            for (int index = 0; index < titles.length; index++) header.createCell(index).setCellValue(titles[index]);
            var dateStyle = workbook.createCellStyle();
            dateStyle.setDataFormat(workbook.createDataFormat().getFormat("dd/mm/yyyy"));
            var amountStyle = workbook.createCellStyle();
            amountStyle.setDataFormat(workbook.createDataFormat().getFormat("0.00"));
            for (int index = 0; index < fixtures.size(); index++) {
                String[] fixture = fixtures.get(index);
                var row = sheet.createRow(index + 1);
                row.createCell(0).setCellValue(LocalDate.parse(fixture[3]).atStartOfDay());
                row.getCell(0).setCellStyle(dateStyle);
                row.createCell(1).setCellValue(new BigDecimal(fixture[4]).doubleValue());
                row.getCell(1).setCellStyle(amountStyle);
                row.createCell(2).setCellValue(fixture[2]);
                row.createCell(3).setCellValue(fixture[1]);
            }
            for (int column = 0; column < titles.length; column++) sheet.setColumnWidth(column, 24 * 256);
            try (var stream = Files.newOutputStream(path)) { workbook.write(stream); }
        }
    }

    private static String ocr(Path path) throws Exception {
        return command("tesseract", path.toString(), "stdout", "-l", "por", "--oem", "1", "--psm", "6");
    }

    private static String command(String... args) throws Exception {
        Path output = Files.createTempFile("receipt-proof-", ".txt");
        Path errors = Files.createTempFile("receipt-proof-errors-", ".txt");
        Process process = new ProcessBuilder(args).redirectOutput(output.toFile()).redirectError(errors.toFile()).start();
        try {
            if (!process.waitFor(30, TimeUnit.SECONDS)) {
                process.destroyForcibly();
                process.waitFor();
                throw new IllegalStateException("Tool execution exceeded 30 seconds");
            }
            if (process.exitValue() != 0) throw new IllegalStateException("Tool execution failed");
            return Files.readString(output, StandardCharsets.UTF_8);
        } finally {
            Files.deleteIfExists(output);
            Files.deleteIfExists(errors);
        }
    }

    private static void check(boolean condition, String name) {
        if (!condition) throw new AssertionError(name);
        System.out.println("PASS\t" + name);
    }
}
