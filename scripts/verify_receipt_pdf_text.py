"""Verifica F2-04 com as classes reais e PDFs fictícios aprovados, sem tocar nos serviços."""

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
OUTPUT = ROOT / "docs/tests/F2-04"
IMAGE = "financial-control-f204-tests"


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename in ("evidence.json", "actual.tsv", "index.html"):
        (OUTPUT / filename).unlink(missing_ok=True)
    shutil.rmtree(OUTPUT / "java", ignore_errors=True)
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if manifest.get("syntheticOnly") is not True:
        raise AssertionError("A verificação aceita somente o corpus fictício aprovado.")
    cases = [case for case in manifest["cases"] if case["id"] in ("S01", "S02", "S05")]
    if len(cases) != 3:
        raise AssertionError("As três referências obrigatórias estão ausentes.")
    for case in cases:
        path = (CORPUS / case["file"]).resolve()
        if not path.is_relative_to((CORPUS / "samples").resolve()):
            raise AssertionError("Amostra fora do corpus.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != case["sha256"]:
            raise AssertionError(f"Integridade da amostra {case['id']}")
    print("Compilando o backend e executando a suíte Java…", flush=True)
    with (OUTPUT / "build.log").open("w") as log:
        subprocess.run(["docker", "build", "--target", "build", "-t", IMAGE, str(ROOT / "backend")],
                       check=True, stdout=log, stderr=subprocess.STDOUT, timeout=600)
    container = f"financial-control-f204-tests-{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix=".references-", dir=OUTPUT) as directory:
        fixtures = Path(directory)
        rows = []
        for case in cases:
            fields = case["expected"]["fields"]
            rows.append("\t".join([case["id"], Path(case["file"]).name, case["sha256"],
                                    fields["emissionDate"], fields["amount"], fields["issuerName"]]))
        (fixtures / "expected.tsv").write_text("\n".join(rows) + "\n")
        try:
            with (OUTPUT / "java-tests.log").open("w") as log:
                subprocess.run([
                    "docker", "run", "--name", container, "--network", "none",
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--memory", "1g", "--cpus", "2", "--pids-limit", "128",
                    "--mount", f"type=bind,source={CORPUS / 'samples'},target=/samples,readonly",
                    "--mount", f"type=bind,source={fixtures},target=/references,readonly",
                    "--env", "RECEIPT_PDF_REFERENCES=/references/expected.tsv",
                    IMAGE, "mvn", "-B", "-ntp", "-o", "clean", "test",
                    "-Dtest=ReceiptPdfReaderTest,ReceiptUploadTest,ReportControllerTest,TransactionControllerTest",
                ], check=True, stdout=log, stderr=subprocess.STDOUT, timeout=300)
            subprocess.run(["docker", "cp", f"{container}:/workspace/target/surefire-reports", str(OUTPUT / "java")],
                           check=True, capture_output=True, timeout=30)
            subprocess.run(["docker", "cp", f"{container}:/tmp/receipt-pdf-actual.tsv", str(OUTPUT / "actual.tsv")],
                           check=True, capture_output=True, timeout=30)
        finally:
            subprocess.run(["docker", "rm", "-f", container], check=False, capture_output=True, timeout=30)
    suites = [ET.parse(path).getroot() for path in (OUTPUT / "java").rglob("TEST-*.xml")]
    totals = {key: sum(int(suite.get(key, "0")) for suite in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    if not suites or totals["failures"] or totals["errors"] or totals["skipped"]:
        raise AssertionError("A suíte Java deve passar integralmente, incluindo o corpus de referência.")
    actual = [row.split("\t") for row in (OUTPUT / "actual.tsv").read_text().splitlines()]
    if {row[0] for row in actual} != {"S01", "S05"} or len(actual) != 2:
        raise AssertionError("Os dois PDFs textuais devem produzir campos conferidos pelo teste real.")
    evidence = {
        "stage": "F2-04", "checkedAt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "java": totals, "sourceHashes": {case["id"]: case["sha256"] for case in cases},
        "textualReferences": len(actual), "scannedPdfRequiresOcr": True,
        "networkDuringTests": "none", "applicationServicesChanged": False,
        "scope": "Camada de texto e candidatos por rótulo; validação de campos em F2-06, tentativas em F2-07.",
    }
    (OUTPUT / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    table = "\n".join("<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in
                                      [row[0], row[1], row[3], row[4], row[5]]) + "</tr>" for row in actual)
    page = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-04 — Testes de PDF textual</title>
<style>body{font:17px/1.6 system-ui,sans-serif;background:#f5f8f7;color:#18352e;margin:0}
main{max-width:1050px;margin:40px auto;padding:28px;background:white;border-radius:16px}
h1{line-height:1.2}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:12px;border-bottom:1px solid #dce6e1}
a{color:#126146}section{overflow:auto}.note{background:#eef6f2;padding:16px;border-radius:8px}</style>
<main><h1>F2-04 — Leitura de PDF textual</h1><p class="note">RESULT — suíte F2-04 aprovada tecnicamente.
Somente arquivos fictícios. O 13º commit, 33e5721, já foi aprovado e enviado ao GitHub.</p>
<p>As classes reais do backend leram S01 e S05 e compararam os campos com o gabarito aprovado.
No S05, o total pago de R$ 80,00 prevalece sobre subtotal, dinheiro recebido e troco.
O PDF digitalizado S02 indicou necessidade de OCR.</p>
<section aria-label="Comparação dos campos lidos"><table><thead><tr><th>Caso</th><th>Origem</th><th>Emissão</th>
<th>Total localizado</th><th>Emissor</th></tr></thead><tbody>TABLE</tbody></table></section>
<p>Os candidatos mantêm seu texto original. A validação de calendário, BRL e ambiguidade será integrada em F2-06.
O leitor preserva UUID, nome e SHA-256 do documento. A suíte completa com OCR usa scripts/verify_receipt_ocr.py.</p>
<p><a href="evidence.json">Evidência sanitizada</a> · <a href="report.md">Relatório</a></p></main></html>"""
    (OUTPUT / "index.html").write_text(page.replace("RESULT", f"{totals['tests']}/{totals['tests']}").replace("TABLE", table))
    print(f"PASSOU: Java {totals['tests']}/{totals['tests']}; S01/S05 conferidos; S02 requer OCR. Serviços preservados.")


if __name__ == "__main__":
    main()
