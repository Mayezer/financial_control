"""Prova isolada F2-02; não implementa o processamento de lotes da aplicação."""

from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "docs/tests/F2-01"
OUTPUT = ROOT / "docs/tests/F2-02"
IMAGE = "financial-control-f202-proof"


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    evidence_path = OUTPUT / "evidence.json"
    evidence_path.unlink(missing_ok=True)
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if manifest.get("syntheticOnly") is not True:
        raise AssertionError("A prova aceita somente o corpus fictício de F2-01.")
    checks = []
    hashes = {}
    for case in manifest["cases"]:
        path = (CORPUS / case["file"]).resolve()
        if not path.is_relative_to((CORPUS / "samples").resolve()):
            raise AssertionError("Amostra fora do corpus de referência.")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != case["sha256"]:
            raise AssertionError(f"Integridade da amostra {case['id']}")
        hashes[case["id"]] = digest
        checks.append(f"{case['id']}_SHA256")

    with (OUTPUT / "build.log").open("w") as log:
        subprocess.run(["docker", "build", "-t", IMAGE, str(ROOT / "scripts/receipt-toolchain")],
                       check=True, stdout=log, stderr=subprocess.STDOUT, timeout=600)
    with tempfile.TemporaryDirectory(prefix=".fixtures-", dir=OUTPUT) as directory:
        fixtures = Path(directory)
        lines = []
        for case in manifest["cases"]:
            if case["expected"]["status"] != "accepted":
                continue
            fields = case["expected"]["fields"]
            raw_amount = format(Decimal(fields["amount"]), ",.2f").translate(str.maketrans(",.", ".,"))
            date.fromisoformat(fields["emissionDate"])
            lines.append("\t".join([case["id"], Path(case["file"]).name, fields["issuerName"],
                                    fields["emissionDate"], fields["amount"], raw_amount]))
        (fixtures / "expected.tsv").write_text("\n".join(lines) + "\n")
        run = subprocess.run([
            "docker", "run", "--rm", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "1g", "--cpus", "2", "--pids-limit", "128",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=128m,mode=1777",
            "--mount", f"type=bind,source={CORPUS / 'samples'},target=/samples,readonly",
            "--mount", f"type=bind,source={fixtures},target=/fixtures,readonly",
            "--mount", f"type=bind,source={OUTPUT},target=/output",
            IMAGE,
        ], capture_output=True, text=True, timeout=300)
    (OUTPUT / "run.log").write_text(run.stdout + run.stderr)
    run.check_returncode()
    versions = {}
    for line in run.stdout.splitlines():
        if line.startswith("PASS\t"):
            checks.append(line.split("\t", 1)[1])
        elif line.startswith("VERSION\t"):
            _, name, version = line.split("\t", 2)
            versions[name] = version
    artifacts = {}
    for filename in ("toolchain-proof.xlsx", "ten-pages.pdf", "eleven-pages.pdf"):
        path = OUTPUT / filename
        artifacts[filename] = {"bytes": path.stat().st_size,
                               "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    image_id = subprocess.check_output(["docker", "image", "inspect", IMAGE,
                                        "--format", "{{.Id}}"], text=True).strip()
    evidence = {
        "stage": "F2-02", "checkedAt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(checks), "checks": checks, "versions": versions,
        "imageId": image_id, "sourceHashes": hashes, "artifacts": artifacts,
        "scope": "Prova de bibliotecas; XLSX usa gabaritos, não um extrator de campos de produção.",
        "networkDuringProof": "none", "applicationChanged": False,
    }
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    print(f"PASSOU: {len(checks)}/{len(checks)}; PDF textual, OCR em PDF/JPG/PNG e XLSX reaberto.")


if __name__ == "__main__":
    main()
