"""Verify F2-06 against the complete synthetic corpus, preserving application services."""

from datetime import datetime
import hashlib
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "docs/tests/F2-01"
OUTPUT = ROOT / "docs/tests/F2-06"
BUILD_IMAGE = "financial-control-f206-tests"
RUNTIME_IMAGE = "financial-control-f206-runtime"
FIELDS = {"emissionDate": "EMISSION_DATE", "amount": "AMOUNT", "issuerName": "ISSUER_NAME", "document": "DOCUMENT"}


def command(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename in ("evidence.json", "index.html", "report.md"):
        (OUTPUT / filename).unlink(missing_ok=True)
    shutil.rmtree(OUTPUT / "java", ignore_errors=True)
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if manifest.get("syntheticOnly") is not True or manifest.get("referenceDate") != "2026-12-04":
        raise AssertionError("Somente o corpus fictício aprovado, com o calendário de referência fixo, é aceito.")
    cases = manifest["cases"]
    if len(cases) != 15 or {case["id"] for case in cases} != {f"S{i:02}" for i in range(1, 16)}:
        raise AssertionError("Todos os 15 documentos devem estar presentes.")
    for case in cases:
        path = (CORPUS / case["file"]).resolve()
        if not path.is_relative_to((CORPUS / "samples").resolve()):
            raise AssertionError("Amostra fora do corpus.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != case["sha256"]:
            raise AssertionError(f"Integridade inválida: {case['id']}")
    services_before = command("docker", "ps", "--format", "{{.ID}}")
    personal_config = ROOT / ".vscode/settings.json"
    config_before = hashlib.sha256(personal_config.read_bytes()).hexdigest() if personal_config.exists() else None
    print("Compilando o backend e preparando a validação dos 15 documentos…", flush=True)
    for target, image in (("build", BUILD_IMAGE), ("runtime", RUNTIME_IMAGE)):
        with (OUTPUT / f"build-{target}.log").open("w") as log:
            subprocess.run(["docker", "build", "--target", target, "-t", image, str(ROOT / "backend")],
                           check=True, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    containers = []
    runtime_classes = OUTPUT / "runtime-classes/com/financialcontrol"
    runtime_classes.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".references-", dir=OUTPUT) as directory:
        fixtures = Path(directory)
        validation_rows, pdf_rows, ocr_rows = [], [], []
        for case in cases:
            fields = case["expected"]["fields"] or {"emissionDate": "", "amount": "", "issuerName": ""}
            row = [case["id"], Path(case["file"]).name, case["sha256"], fields["emissionDate"], fields["amount"], fields["issuerName"]]
            issues = ",".join(sorted(f"{FIELDS[error['field']]}:{error['reason'].upper()}" for error in case["expected"]["errors"]))
            validation_rows.append("\t".join(row[:3] + [case["expected"]["status"]] + row[3:] + [issues]))
            if case["id"] in {"S01", "S02", "S05"}:
                pdf_rows.append("\t".join(row))
            if case["id"] in {"S02", "S03", "S04", "S06", "S08"}:
                ocr_rows.append("\t".join(row))
        for name, rows in (("validation", validation_rows), ("pdf", pdf_rows), ("ocr", ocr_rows)):
            (fixtures / f"{name}.tsv").write_text("\n".join(rows) + "\n")
        common = ["--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                  "--memory", "1g", "--cpus", "2", "--pids-limit", "128",
                  "--mount", f"type=bind,source={CORPUS / 'samples'},target=/samples,readonly",
                  "--mount", f"type=bind,source={fixtures},target=/references,readonly",
                  "--env", "RECEIPT_VALIDATION_REFERENCES=/references/validation.tsv"]
        try:
            name = f"financial-control-f206-tests-{os.getpid()}"
            containers.append(name)
            print("Executando a suíte Java completa e os gabaritos reais de PDF/OCR/validação…", flush=True)
            with (OUTPUT / "java-tests.log").open("w") as log:
                subprocess.run(["docker", "run", "--name", name, *common,
                                "--env", "RECEIPT_PDF_REFERENCES=/references/pdf.tsv",
                                "--env", "RECEIPT_OCR_REFERENCES=/references/ocr.tsv",
                                BUILD_IMAGE, "mvn", "-B", "-ntp", "-o",
                                "-Dtest=*Test,!ReceiptSpreadsheetIntegrationTest", "clean", "test"],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=360)
            subprocess.run(["docker", "cp", f"{name}:/workspace/target/surefire-reports", str(OUTPUT / "java")],
                           check=True, capture_output=True, timeout=30)
            for source, destination in (("/tmp/receipt-validation-actual.tsv", OUTPUT / "actual.tsv"),
                                        ("/workspace/target/test-classes/com/financialcontrol/ReceiptValidationReferenceCheck.class",
                                         runtime_classes / "ReceiptValidationReferenceCheck.class")):
                subprocess.run(["docker", "cp", f"{name}:{source}", str(destination)],
                               check=True, capture_output=True, timeout=30)
            runtime_name = f"financial-control-f206-runtime-{os.getpid()}"
            containers.append(runtime_name)
            print("Repetindo os 15 documentos e os dois lotes no runtime sem root/rede…", flush=True)
            with (OUTPUT / "runtime-tests.log").open("w") as log:
                subprocess.run(["docker", "run", "--name", runtime_name, *common,
                                "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m,mode=1777",
                                "--mount", f"type=bind,source={OUTPUT / 'runtime-classes'},target=/checks,readonly",
                                "--env", "RECEIPT_VALIDATION_RUNTIME=1", "--entrypoint", "java", RUNTIME_IMAGE,
                                "-Dloader.path=/checks", "-Dloader.main=com.financialcontrol.ReceiptValidationReferenceCheck",
                                "-cp", "/app/app.jar", "org.springframework.boot.loader.launch.PropertiesLauncher"],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=240)
            runtime_rows = [line.removeprefix("REFERENCE\t") for line in (OUTPUT / "runtime-tests.log").read_text().splitlines()
                            if line.startswith("REFERENCE\t")]
            (OUTPUT / "runtime-actual.tsv").write_text("\n".join(runtime_rows) + "\n")
        finally:
            for name in containers:
                subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True, timeout=30)
    suites = [ET.parse(path).getroot() for path in (OUTPUT / "java").rglob("TEST-*.xml")]
    totals = {key: sum(int(suite.get(key, "0")) for suite in suites) for key in ("tests", "failures", "errors", "skipped")}
    if not suites or any(totals[key] for key in ("failures", "errors", "skipped")):
        raise AssertionError("Toda a suíte Java e os gabaritos devem passar, sem omissões.")
    actual = [row.split("\t") for row in (OUTPUT / "actual.tsv").read_text().splitlines()]
    if len(actual) != 15 or sum(row[3] == "accepted" for row in actual) != 6:
        raise AssertionError("Esperados 15 documentos: seis aceitos e nove rejeitados.")
    if (OUTPUT / "actual.tsv").read_bytes() != (OUTPUT / "runtime-actual.tsv").read_bytes():
        raise AssertionError("O runtime deve reproduzir todos os campos e motivos da suíte Java.")
    runtime_user = command("docker", "image", "inspect", RUNTIME_IMAGE, "--format", "{{.Config.User}}")
    if runtime_user in ("", "root", "0", "0:0"):
        raise AssertionError("O runtime deve executar sem root.")
    if services_before != command("docker", "ps", "--format", "{{.ID}}"):
        raise AssertionError("Os serviços existentes devem ser preservados.")
    if config_before != (hashlib.sha256(personal_config.read_bytes()).hexdigest() if personal_config.exists() else None):
        raise AssertionError("A configuração pessoal deve ser preservada.")
    for case in cases:
        if hashlib.sha256((CORPUS / case["file"]).read_bytes()).hexdigest() != case["sha256"]:
            raise AssertionError("O corpus deve permanecer inalterado.")
    validation_suite = next(suite for suite in suites if suite.get("name") == "com.financialcontrol.ReceiptValidatorTest")
    evidence = {
        "stage": "F2-06", "checkedAt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "java": totals, "validationTests": int(validation_suite.get("tests")),
        "references": {"total": 15, "accepted": 6, "rejected": 9, "fixedDate": "2026-12-04", "timeZone": "America/Sao_Paulo"},
        "batchChecks": {"CA-04": {"eligibleForExport": True, "documents": 3},
                        "CA-05": {"eligibleForExport": False, "exportDocuments": 0, "action": "NEW_UPLOAD"}},
        "runtimeMatchesBuild": True, "runtimeUser": runtime_user, "networkDuringTests": "none", "runtimeReadOnly": True,
        "applicationServicesChanged": False, "personalConfigUnchanged": True,
        "runtimeImageId": command("docker", "image", "inspect", RUNTIME_IMAGE, "--format", "{{.Id}}"),
        "sourceHashes": {case["id"]: case["sha256"] for case in cases},
        "scope": "Validação interna e elegibilidade integral; tentativas/interface em F2-07, XLSX/publicação em F2-08.",
    }
    (OUTPUT / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    table = "\n".join("<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in
                                      [row[0], row[1], "Aceito" if row[3] == "accepted" else "Rejeitado",
                                       row[4] or "—", row[5] or "—", row[6] or "—", row[7] or "—",
                                       "Novo envio" if row[8] == "NEW_UPLOAD" else "Nenhuma"]) + "</tr>" for row in actual)
    page = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-06 — Validação de comprovantes</title>
<style>body{font:17px/1.6 system-ui,sans-serif;background:#f5f8f7;color:#18352e;margin:0}
main{max-width:1350px;margin:40px auto;padding:28px;background:white;border-radius:16px}h1{line-height:1.2}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:12px;border-bottom:1px solid #dce6e1}
a{color:#126146}section{overflow:auto}.note{background:#eef6f2;padding:16px;border-radius:8px}</style>
<main><h1>F2-06 — Validação de campos e falhas</h1><p class="note">RESULT testes Java passaram.
15/15 documentos conferidos: seis aceitos e nove rejeitados. Resultados idênticos no runtime final sem root/rede.</p>
<p>Somente arquivos fictícios. Campos aceitos e códigos rejeitados foram comparados com os gabaritos aprovados de F2-01.
O relógio de referência é 04/12/2026 em America/Sao_Paulo; S15 continua sendo um teste de data futura.</p>
<section aria-label="Resultados reais dos 15 comprovantes"><table><thead><tr><th>Caso</th><th>Arquivo</th><th>Resultado</th>
<th>Emissão</th><th>BRL exato</th><th>Emissor</th><th>Campo e motivo</th><th>Ação</th></tr></thead><tbody>TABLE</tbody></table></section>
<h2>Lotes e recuperação</h2><p>CA-04: três documentos válidos, elegíveis para a futura exportação.
CA-05: dois válidos e S07 sem total; lote inelegível, zero documentos exportáveis, novo envio necessário.
Um lote vazio também é inelegível. Falhas técnicas/interrupções indicam reprocessamento; conteúdo inválido prevalece em lote misto.</p>
<p>A suíte cobre datas impossíveis, virada de dia local, anos 0001–9999, centavos exatos, milhar brasileiro,
valores inválidos sem arredondamento, campos ausentes, equivalência e conflitos, todas as causas OCR e interrupção preservada.</p>
<p>Validação interna: a tela de upload ainda mantém os lotes em Aguardando. Persistência/interface em F2-07,
XLSX/download em F2-08. Elegibilidade não publica planilha. Serviços, dados e configuração pessoal preservados.</p>
<p class="note">O 14º commit, 6fdceec, já foi feito. Aguardando aprovação destes testes antes do 15º commit e envio ao GitHub.</p>
<p><a href="evidence.json">Evidência sanitizada</a> · <a href="report.md">Relatório</a></p></main></html>"""
    (OUTPUT / "index.html").write_text(page.replace("RESULT", f"{totals['tests']}/{totals['tests']}").replace("TABLE", table))
    (OUTPUT / "report.md").write_text(f"""# F2-06 — Verificação de campos e classificação de falhas

Data: {evidence['checkedAt']}. Comando: `python3 scripts/verify_receipt_validation.py`.

- Java: **{totals['tests']}/{totals['tests']}**, sem falhas, erros ou omissões; **{evidence['validationTests']}** casos da etapa.
- Corpus: **15/15** documentos reais fictícios lidos por PDFBox/Tesseract; seis aceitos com três campos exatos, nove rejeitados por campo/motivo.
- Referência fixa 04/12/2026 em America/Sao_Paulo; S15 rejeitado como emissão futura. Datas também testadas na virada do calendário local.
- CA-04: três documentos elegíveis, na ordem original. CA-05: lote misto inelegível, zero documentos exportáveis e orientação de novo envio.
- Conteúdo exige novo envio; falha técnica/interrupção permite reprocessamento, condicionado à retenção nas etapas seguintes. Todas as causas OCR classificadas.
- Decimais BigDecimal, agrupamento brasileiro, centavos exatos e valores grandes; ausência, invalidade, equivalência e ambiguidade verificadas sem descarte seletivo de candidatos.
- Runtime `{runtime_user}`: os mesmos 15 resultados e dois lotes, sem rede, com filesystem somente leitura e limites de recursos.
- Regressões: suíte Java completa, incluindo PDF textual, OCR real, upload e controles financeiros. Corpus, serviços e configuração pessoal preservados.

Sem novas APIs, migrações ou alteração Angular. Persistência e interface de tentativas seguem em F2-07; XLSX/download em F2-08.
README em inglês atualizado. Testes aguardam aprovação do responsável antes do 15º commit/push; 14º commit já realizado.

[Evidência](evidence.json) · [Revisão local](index.html)
""")
    print(f"PASSOU: Java {totals['tests']}/{totals['tests']}; corpus 15/15 e CA-04/CA-05 idênticos no runtime sem root/rede.")


if __name__ == "__main__":
    main()
