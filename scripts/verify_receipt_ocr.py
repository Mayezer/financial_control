"""Verify F2-05 with actual OCR and Java regressions, preserving application services."""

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
OUTPUT = ROOT / "docs/tests/F2-05"
BUILD_IMAGE = "financial-control-f205-tests"
RUNTIME_IMAGE = "financial-control-f205-runtime"


def command(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename in ("evidence.json", "index.html", "report.md"):
        (OUTPUT / filename).unlink(missing_ok=True)
    shutil.rmtree(OUTPUT / "java", ignore_errors=True)
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if manifest.get("syntheticOnly") is not True:
        raise AssertionError("Somente o corpus fictício aprovado é aceito.")
    identifiers = {"S01", "S02", "S03", "S04", "S05", "S06", "S08"}
    cases = [case for case in manifest["cases"] if case["id"] in identifiers]
    if {case["id"] for case in cases} != identifiers:
        raise AssertionError("Referências obrigatórias ausentes.")
    for case in cases:
        path = (CORPUS / case["file"]).resolve()
        if not path.is_relative_to((CORPUS / "samples").resolve()):
            raise AssertionError("Amostra fora do corpus.")
        if hashlib.sha256(path.read_bytes()).hexdigest() != case["sha256"]:
            raise AssertionError(f"Hash inválido: {case['id']}")
    services_before = command("docker", "ps", "--format", "{{.ID}}")
    print("Compilando o backend com OCR e executando os testes Java…", flush=True)
    for target, image in (("build", BUILD_IMAGE), ("runtime", RUNTIME_IMAGE)):
        with (OUTPUT / f"build-{target}.log").open("w") as log:
            subprocess.run(["docker", "build", "--target", target, "-t", image, str(ROOT / "backend")],
                           check=True, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    containers = []
    runtime_classes = OUTPUT / "runtime-classes/com/financialcontrol"
    runtime_classes.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".references-", dir=OUTPUT) as directory:
        fixtures = Path(directory)
        pdf_rows, ocr_rows = [], []
        for case in cases:
            fields = case["expected"]["fields"] or {"emissionDate": "", "amount": "", "issuerName": ""}
            row = "\t".join([case["id"], Path(case["file"]).name, case["sha256"],
                             fields["emissionDate"], fields["amount"], fields["issuerName"]])
            if case["id"] in {"S01", "S02", "S05"}:
                pdf_rows.append(row)
            if case["id"] in {"S02", "S03", "S04", "S06", "S08"}:
                ocr_rows.append(row)
        (fixtures / "pdf.tsv").write_text("\n".join(pdf_rows) + "\n")
        (fixtures / "ocr.tsv").write_text("\n".join(ocr_rows) + "\n")
        common = ["--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                  "--memory", "1g", "--cpus", "2", "--pids-limit", "128",
                  "--mount", f"type=bind,source={CORPUS / 'samples'},target=/samples,readonly",
                  "--mount", f"type=bind,source={fixtures},target=/references,readonly",
                  "--env", "RECEIPT_OCR_REFERENCES=/references/ocr.tsv"]
        try:
            name = f"financial-control-f205-tests-{os.getpid()}"
            containers.append(name)
            with (OUTPUT / "java-tests.log").open("w") as log:
                subprocess.run(["docker", "run", "--name", name, *common,
                                "--env", "RECEIPT_PDF_REFERENCES=/references/pdf.tsv",
                                BUILD_IMAGE, "mvn", "-B", "-ntp", "-o", "test"],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=300)
            subprocess.run(["docker", "cp", f"{name}:/workspace/target/surefire-reports", str(OUTPUT / "java")],
                           check=True, capture_output=True, timeout=30)
            for source, destination in (("/tmp/receipt-ocr-actual.tsv", OUTPUT / "actual.tsv"),
                                        ("/workspace/target/test-classes/com/financialcontrol/ReceiptOcrReferenceCheck.class",
                                         runtime_classes / "ReceiptOcrReferenceCheck.class")):
                subprocess.run(["docker", "cp", f"{name}:{source}", str(destination)],
                               check=True, capture_output=True, timeout=30)
            runtime_name = f"financial-control-f205-runtime-{os.getpid()}"
            containers.append(runtime_name)
            print("Repetindo os gabaritos na imagem final, sem root e sem rede…", flush=True)
            with (OUTPUT / "runtime-tests.log").open("w") as log:
                subprocess.run(["docker", "run", "--name", runtime_name, *common,
                                "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m,mode=1777",
                                "--mount", f"type=bind,source={OUTPUT / 'runtime-classes'},target=/checks,readonly",
                                "--env", "RECEIPT_OCR_RUNTIME=1", "--entrypoint", "java", RUNTIME_IMAGE,
                                "-Dloader.path=/checks", "-Dloader.main=com.financialcontrol.ReceiptOcrReferenceCheck",
                                "-cp", "/app/app.jar", "org.springframework.boot.loader.launch.PropertiesLauncher"],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=180)
            # O tmpfs desaparece ao parar; recolher somente as linhas fictícias conferidas pelo runner.
            runtime_rows = [line.removeprefix("REFERENCE\t") for line in (OUTPUT / "runtime-tests.log").read_text().splitlines()
                            if line.startswith("REFERENCE\t")]
            (OUTPUT / "runtime-actual.tsv").write_text("\n".join(runtime_rows) + "\n")
        finally:
            for name in containers:
                subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True, timeout=30)
    suites = [ET.parse(path).getroot() for path in (OUTPUT / "java").rglob("TEST-*.xml")]
    totals = {key: sum(int(suite.get(key, "0")) for suite in suites) for key in ("tests", "failures", "errors", "skipped")}
    if not suites or any(totals[key] for key in ("failures", "errors", "skipped")):
        raise AssertionError("Toda a suíte Java e os gabaritos devem passar, sem casos omitidos.")
    actual = [row.split("\t") for row in (OUTPUT / "actual.tsv").read_text().splitlines()]
    if len(actual) != 6 or {row[0] for row in actual} != {"S02", "S03", "S03-JPEG", "S04", "S06", "S08"}:
        raise AssertionError("Todos os formatos e o caso ilegível devem ser conferidos.")
    if (OUTPUT / "actual.tsv").read_bytes() != (OUTPUT / "runtime-actual.tsv").read_bytes():
        raise AssertionError("O runtime deve reproduzir os campos e motivos da suíte Java.")
    runtime_user = command("docker", "image", "inspect", RUNTIME_IMAGE, "--format", "{{.Config.User}}")
    if runtime_user in ("", "root", "0", "0:0"):
        raise AssertionError("Runtime deve executar sem root.")
    if services_before != command("docker", "ps", "--format", "{{.ID}}"):
        raise AssertionError("A verificação não deve alterar os serviços existentes.")
    for case in cases:
        if hashlib.sha256((CORPUS / case["file"]).read_bytes()).hexdigest() != case["sha256"]:
            raise AssertionError("O corpus deve permanecer inalterado.")
    ocr_suite = next(suite for suite in suites if suite.get("name") == "com.financialcontrol.ReceiptOcrReaderTest")
    evidence = {
        "stage": "F2-05", "checkedAt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "java": totals, "ocrTests": int(ocr_suite.get("tests")),
        "acceptedOcrReferencesIncludingJpegAlias": 5, "unreadableReason": "UNREADABLE",
        "runtimeMatchesBuild": True, "runtimeUser": runtime_user, "networkDuringTests": "none",
        "runtimeReadOnly": True, "applicationServicesChanged": False,
        "runtimeImageId": command("docker", "image", "inspect", RUNTIME_IMAGE, "--format", "{{.Id}}"),
        "sourceHashes": {case["id"]: case["sha256"] for case in cases},
        "scope": "Leitor interno OCR e seleção compartilhada; validação em F2-06 e tentativas em F2-07.",
    }
    (OUTPUT / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    table = "\n".join("<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in
                                      [row[0], row[1], row[3] or "—", row[4] or "—", row[5] or "—", row[6]])
                      + "</tr>" for row in actual)
    page = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-05 — Testes de OCR local</title>
<style>body{font:17px/1.6 system-ui,sans-serif;background:#f5f8f7;color:#18352e;margin:0}
main{max-width:1150px;margin:40px auto;padding:28px;background:white;border-radius:16px}h1{line-height:1.2}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:12px;border-bottom:1px solid #dce6e1}
a{color:#126146}section{overflow:auto}.note{background:#eef6f2;padding:16px;border-radius:8px}</style>
<main><h1>F2-05 — OCR local de comprovantes</h1><p class="note">RESULT testes Java passaram.
As seis referências OCR foram repetidas na imagem final, sem root, sem rede e com sistema de arquivos somente leitura.</p>
<p>Somente documentos fictícios. Data, total e emissor foram comparados com o gabarito aprovado.
S06 distingue emissão de vencimento e preserva o milhar/centavos. S08 tem falha identificável associada ao original.</p>
<section aria-label="Resultados reais dos testes OCR"><table><thead><tr><th>Caso</th><th>Origem</th><th>Emissão</th>
<th>Total localizado</th><th>Emissor</th><th>Resultado</th></tr></thead><tbody>TABLE</tbody></table></section>
<p>A suíte cobre PDF com várias páginas, limites de pixels, corrupção, falha do executável, timeout,
interrupção, encerramento do processo e limpeza dos temporários. As regressões F2-04 também passaram.</p>
<p>Validação de campos segue em F2-06; integração com tentativas em F2-07 e XLSX em F2-08.
A interface de envio ainda mantém os lotes em Aguardando. Serviços e dados existentes preservados.</p>
<p class="note">Aguardando aprovação dos testes antes do 14º commit e envio ao GitHub. O 13º commit já foi feito.</p>
<p><a href="evidence.json">Evidência sanitizada</a> · <a href="report.md">Relatório</a></p></main></html>"""
    (OUTPUT / "index.html").write_text(page.replace("RESULT", f"{totals['tests']}/{totals['tests']}").replace("TABLE", table))
    (OUTPUT / "report.md").write_text(f"""# F2-05 — Verificação do leitor OCR

Data: {evidence['checkedAt']}. Comando: `python3 scripts/verify_receipt_ocr.py`.

- Java: **{totals['tests']}/{totals['tests']}**, sem falhas, erros ou omissões; **{evidence['ocrTests']}** casos do leitor OCR.
- Gabaritos: S02 (PDF digitalizado), S03 (JPG e alias JPEG), S04/S06 (PNG); três campos e identidade conferidos.
- S08: `UNREADABLE`, com UUID, nome e SHA-256 do documento. Corrupção e incompatibilidade têm motivo próprio.
- Runtime Alpine: mesmas seis referências, usuário `{runtime_user}`, sem rede, filesystem somente leitura e recursos limitados.
- Subprocessos: timeout e interrupção encerram o processo e removem temporários; erro técnico não expõe stderr.
- Limites: 20 milhões de pixels antes da decodificação/renderização; até dez páginas; leitura sequencial; sem resultado parcial após falha.
- Regressões: suíte Java completa, incluindo corpus textual S01/S05 e fronteira digitalizada S02 de F2-04.
- Corpus e serviços existentes preservados. README em inglês atualizado; configuração pessoal fora desta alteração.

Leitor interno: as validações dos campos, persistência de tentativas, integração da interface e XLSX seguem F2-06–F2-08.
Testes aprovados tecnicamente; aguardando aprovação do responsável antes do 14º commit/push.

[Evidência](evidence.json) · [Revisão local](index.html)
""")
    print(f"PASSOU: Java {totals['tests']}/{totals['tests']}; seis referências OCR reproduzidas no runtime sem root/rede.")


if __name__ == "__main__":
    main()
