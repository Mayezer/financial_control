"""Verifica F2-03 em Compose isolado com originais exclusivamente fictícios."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import hashlib
import http.client
import io
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready


OUTPUT = ROOT / "docs/tests/F2-03"
CORPUS = ROOT / "docs/tests/F2-01"


def multipart(files):
    boundary = "receipt-" + secrets.token_hex(12)
    parts = []
    for name, data, media in files:
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                      f'Content-Type: {media}\r\n\r\n'.encode(), data, b"\r\n"])
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), boundary


def main():
    keep = argparse.ArgumentParser()
    keep.add_argument("--keep", action="store_true", help="Preserva a instância descartável para revisão local.")
    args = keep.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    evidence_path = OUTPUT / "evidence.json"
    evidence_path.unlink(missing_ok=True)
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if manifest.get("syntheticOnly") is not True:
        raise AssertionError("Somente o corpus fictício aprovado pode entrar neste teste.")
    samples = {}
    for case in manifest["cases"]:
        source = (CORPUS / case["file"]).resolve()
        if not source.is_relative_to((CORPUS / "samples").resolve()):
            raise AssertionError("Amostra fora do corpus.")
        content = source.read_bytes()
        if hashlib.sha256(content).hexdigest() != case["sha256"]:
            raise AssertionError("Integridade do corpus fictício.")
        samples[source.name] = content
    check(len(samples) == 15, "15 originais fictícios conferidos por SHA-256 antes do envio")

    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    project = f"financial-control-f203-test-{os.getpid()}"
    proxy = f"http://127.0.0.1:{frontend_port}/api"
    direct = f"http://127.0.0.1:{backend_port}/api"

    def request(method="GET", path="/receipt-batches", files=None, payload=None, port=frontend_port, headers=None):
        body, boundary = multipart(files) if files is not None else (None, None)
        request_headers = {"X-Receipt-Upload": "1"}
        if boundary:
            request_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        if payload is not None:
            body = json.dumps(payload).encode()
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update(headers)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            connection.request(method, "/api" + path, body, request_headers)
            response = connection.getresponse()
            data = response.read()
            try:
                result = json.loads(data) if data else None
            except ValueError:
                result = None
            if method == "OPTIONS":
                result = {"allowOrigin": response.getheader("Access-Control-Allow-Origin")}
            return response.status, result
        finally:
            connection.close()

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f203-", suffix=".env") as config:
        config.write("POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n"
                     f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\nAPP_TIME_ZONE=America/Sao_Paulo\n"
                     f"FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n")
        config.flush()
        compose = ["docker", "compose", "--project-directory", str(ROOT), "--env-file", config.name, "-p", project]

        def run(*arguments):
            result = subprocess.run([*compose, *arguments], text=True, capture_output=True, timeout=600)
            if arguments[:1] == ("up",) and "--build" in arguments:
                (OUTPUT / "compose-build.log").write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError(result.stderr[-4000:])
            return result.stdout.strip()

        def sql(statement):
            return run("exec", "-T", "database", "psql", "-U", "financial_control_test", "-d", "financial_control_test",
                       "-v", "ON_ERROR_STOP=1", "-Atc", statement)

        def counts():
            return sql("SELECT (SELECT count(*) FROM finance.receipt_batches), (SELECT count(*) FROM finance.receipt_originals)")

        def accepted(files, label, port=frontend_port):
            status, batch = request("POST", files=files, port=port)
            check(status == 201 and batch["status"] == "WAITING" and len(batch["files"]) == len(files), label)
            check(batch["originalsAvailable"] and batch["totalBytes"] == sum(len(file[1]) for file in files)
                  and datetime.fromisoformat(batch["originalsExpireAt"].replace("Z", "+00:00"))
                  - datetime.fromisoformat(batch["uploadConfirmedAt"].replace("Z", "+00:00")) == timedelta(days=7),
                  "Confirmação completa, contagem, tamanho e retenção de exatamente 168 horas")
            for original, (name, data, _) in zip(batch["files"], files):
                check(original["filename"] == name and original["sha256"] == hashlib.sha256(data).hexdigest()
                      and original["stored"] and "content" not in original,
                      "Metadados preservam nome, hash e disponibilidade sem expor bytes")
                check(sql(f"SELECT encode(sha256(content), 'hex') FROM finance.receipt_originals WHERE id='{original['id']}'")
                      == original["sha256"], "SHA-256 dos bytes reais persistidos confere com o original enviado")
            return batch

        def rejected(files, label, port=frontend_port):
            before = counts()
            status, error = request("POST", files=files, port=port)
            check(status in (400, 413) and counts() == before, label)
            if status == 400:
                check(isinstance(error, dict) and isinstance(error.get("message"), str), "Rejeição da API tem mensagem sanitizada")
            return error

        success = False
        try:
            print("Compilando e subindo F2-03 em ambiente descartável…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "V1–V8 aplicadas uma vez em PostgreSQL real")
            check(request()[1] == {"batches": [], "timeZone": "America/Sao_Paulo"}, "Banco novo não tem lotes e fornece o fuso configurado")
            bindings = json.loads(subprocess.check_output(["docker", "inspect", f"{project}-frontend-1"], text=True))[0]["NetworkSettings"]["Ports"]
            check(all(binding["HostIp"] == "127.0.0.1" for entries in bindings.values() if entries for binding in entries),
                  "Interface descartável permanece restrita ao loopback")

            status, category = request("POST", "/categories", payload={"name": "F2-03 fictícia"})
            status, transaction = request("POST", "/transactions", payload={"type": "INCOME", "amount": "1000.00",
                "categoryId": category["id"], "movementDate": "2025-11-01", "description": "Teste fictício F2-03"},
                headers={"Idempotency-Key": "00000000-0000-4000-8000-000000000003"})
            check(status == 201, "Lançamento fictício financeiro anterior ao upload confirmado")
            financial_snapshot = request(path="/reports/monthly?month=11&year=2025")[1]

            valid = [(name, samples[name], "application/octet-stream") for name in (
                "text_receipt.pdf", "scanned_receipt.pdf", "photo_receipt.jpg", "image_receipt.png", "unreadable_receipt.jpeg")]
            first = accepted(valid, "PDF textual, PDF digitalizado, JPG, PNG e JPEG aceitos no mesmo lote")
            check([file["mediaType"] for file in first["files"]] == ["application/pdf", "application/pdf", "image/jpeg", "image/png", "image/jpeg"],
                  "Tipo real validado independentemente do MIME declarado; legibilidade pertence à extração")
            rejected([], "Lote vazio rejeitado sem gravação")
            rejected([valid[0]] * 11, "Onze arquivos rejeitados sem gravar lote parcial")
            before = counts()
            check(request("POST", files=[valid[0]], headers={"X-Receipt-Upload": ""})[0] == 403 and counts() == before,
                  "Formulário sem cabeçalho de origem permitida é recusado")
            status, preflight = request("OPTIONS", headers={"Origin": "https://example.invalid", "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Receipt-Upload"})
            check(status in (200, 204, 403) and preflight["allowOrigin"] is None,
                  "Preflight de outro site não recebe autorização CORS para enviar o cabeçalho exigido")

            for name, data in [("bad.txt", b"bad"), ("fake.pdf", b"%PDF-1.7 fake"), ("fake.png", b"\x89PNG\r\n\x1a\nBAD"),
                               ("fake.jpg", b"\xff\xd8\xffBAD"), ("wrong.jpg", samples["image_receipt.png"]), ("empty.png", b""),
                               ("truncated.png", samples["image_receipt.png"][:-12]),
                               ("truncated.jpg", samples["photo_receipt.jpg"][:-2]),
                               ("truncated.pdf", samples["text_receipt.pdf"][:-20])]:
                error = rejected([valid[0], (name, data, "application/pdf")], "Arquivo incompatível/corrompido/vazio rejeita todo o lote")
                check(error.get("filePosition") == 2, "Erro identifica o segundo arquivo sem registrar seu conteúdo")
            ten_pages = (ROOT / "docs/tests/F2-02/ten-pages.pdf").read_bytes()
            eleven_pages = (ROOT / "docs/tests/F2-02/eleven-pages.pdf").read_bytes()
            accepted([("ten.pdf", ten_pages, "application/pdf")] * 10, "Dez arquivos e dez páginas por PDF aceitos inclusive")
            rejected([("eleven.pdf", eleven_pages, "application/pdf")], "Onze páginas rejeitadas sem truncar o documento")
            prefix, suffix = samples["text_receipt.pdf"].rsplit(b"startxref", 1)

            def padded(size):
                return prefix + b" " * (size - len(prefix) - len(suffix) - 9) + b"startxref" + suffix

            limit = padded(10 * 1024 * 1024)
            accepted([("limit.pdf", limit, "application/pdf")] * 5, "Exatos 10 MiB por arquivo e 50 MiB por lote aceitos")
            rejected([("over.pdf", padded(len(limit) + 1), "application/pdf")], "10 MiB mais um byte rejeitado na API direta", backend_port)
            rejected([("limit.pdf", limit, "application/pdf")] * 5 + [("one.pdf", b"1", "application/pdf")],
                     "50 MiB mais um byte rejeitado apesar de tamanhos individuais válidos")
            del limit
            from PIL import Image
            with Image.new("RGB", (5000, 4000)) as image:
                output = io.BytesIO()
                image.save(output, format="PNG")
            accepted([("20mp.png", output.getvalue(), "image/png")], "Imagem com exatos 20 milhões de pixels aceita")
            with Image.new("RGB", (5001, 4000)) as image:
                output = io.BytesIO()
                image.save(output, format="PNG")
            rejected([("over20mp.png", output.getvalue(), "image/png")], "Mais de 20 milhões de pixels rejeitados antes da decodificação")

            before = counts()
            body, boundary = multipart([valid[0], valid[1]])
            with socket.create_connection(("127.0.0.1", backend_port), timeout=10) as connection:
                head = (f"POST /api/receipt-batches HTTP/1.1\r\nHost: 127.0.0.1:{backend_port}\r\n"
                        f"X-Receipt-Upload: 1\r\nContent-Type: multipart/form-data; boundary={boundary}\r\n"
                        f"Content-Length: {len(body)}\r\n\r\n").encode()
                connection.sendall(head + body[:len(body) // 2])
            time.sleep(1)
            check(counts() == before, "Conexão interrompida no corpo multipart não confirma nem persiste lote parcial")

            sql("""CREATE FUNCTION finance.f203_fail_confirm() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'f203_injected_before_confirmation'; END $$;
                CREATE TRIGGER f203_fail_confirm BEFORE UPDATE OF upload_confirmed_at ON finance.receipt_batches
                FOR EACH ROW EXECUTE FUNCTION finance.f203_fail_confirm();""")
            status, error = request("POST", files=valid[:2])
            check(status == 503 and counts() == before, "Falha após inserir os originais e antes da confirmação reverte o lote inteiro")
            check("f203_injected" not in json.dumps(error), "Diagnóstico SQL não vaza na resposta")
            sql("DROP TRIGGER f203_fail_confirm ON finance.receipt_batches; DROP FUNCTION finance.f203_fail_confirm()")

            sql("""CREATE FUNCTION finance.f203_pause_original() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM pg_sleep(30); RETURN NEW; END $$;
                CREATE TRIGGER f203_pause_original BEFORE INSERT ON finance.receipt_originals
                FOR EACH ROW EXECUTE FUNCTION finance.f203_pause_original();""")
            def interrupted_request():
                try:
                    return request("POST", files=valid[:2], port=backend_port)[0]
                except (OSError, http.client.HTTPException):
                    return 0

            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(interrupted_request)
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if sql("SELECT count(*) FROM pg_stat_activity WHERE wait_event='PgSleep' AND query LIKE '%INSERT INTO finance.receipt_originals%'") != "0":
                        break
                    time.sleep(.2)
                else:
                    raise AssertionError("Ponto de interrupção real não alcançado")
                run("kill", "-s", "SIGKILL", "backend")
                pending.result(timeout=10)
            run("start", "backend")
            wait_ready(direct + "/actuator/health/readiness")
            check(counts() == before, "Queda real do backend durante a gravação reverte o lote ainda não confirmado")
            sql("DROP TRIGGER f203_pause_original ON finance.receipt_originals; DROP FUNCTION finance.f203_pause_original()")
            snapshot = sql("SELECT id, encode(sha256(content), 'hex') FROM finance.receipt_originals ORDER BY id")
            def upload_metadata(result):
                return {**result, "batches": [{key: value for key, value in batch.items() if key not in ("status", "attempts", "spreadsheet")}
                                              for batch in result["batches"]]}
            batch_snapshot = upload_metadata(request(port=backend_port)[1])
            run("restart")
            wait_ready(proxy + "/actuator/health/readiness")
            check(sql("SELECT id, encode(sha256(content), 'hex') FROM finance.receipt_originals ORDER BY id") == snapshot
                  and upload_metadata(request()[1]) == batch_snapshot, "Reinício preserva todos os bytes, hashes e metadados confirmados do upload")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(sql("SELECT id, encode(sha256(content), 'hex') FROM finance.receipt_originals ORDER BY id") == snapshot
                  and upload_metadata(request()[1]) == batch_snapshot, "Recriar os três contêineres preserva os originais no volume PostgreSQL")

            expired = first["id"]
            sql(f"UPDATE finance.receipt_batches SET upload_confirmed_at=now()-interval '8 days', originals_expire_at=now()-interval '1 day' WHERE id='{expired}'")
            batches = request()[1]["batches"]
            check(not next(batch for batch in batches if batch["id"] == expired)["originalsAvailable"]
                  and sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{expired}' AND content IS NOT NULL") == str(len(valid)),
                  "Expiração lógica bloqueia disponibilidade antes de remover fisicamente os bytes")
            expired_times = sql(f"SELECT upload_confirmed_at, originals_expire_at FROM finance.receipt_batches WHERE id='{expired}'")
            run("restart", "backend")
            wait_ready(direct + "/actuator/health/readiness")
            check(sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{expired}' AND content IS NOT NULL") == "0"
                  and sql(f"SELECT upload_confirmed_at, originals_expire_at FROM finance.receipt_batches WHERE id='{expired}'") == expired_times,
                  "Limpeza na inicialização remove bytes expirados e preserva metadados e prazos")
            check(request(path="/reports/monthly?month=11&year=2025")[1] == financial_snapshot
                  and request(path="/transactions")[1][0]["id"] == transaction["id"], "Uploads, rejeições, quedas e limpeza preservam lançamentos e relatório financeiro")
            run("stop", "database")
            check(request(port=backend_port)[0] == 503, "Banco indisponível não produz lista de sucesso")
            check(request("POST", files=[valid[0]], port=backend_port)[0] == 503, "Banco indisponível não confirma o envio")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(counts() == before, "Recuperação do banco mantém somente os lotes confirmados anteriormente")
            if args.keep:
                accepted(valid[:3], "Lote fictício de três documentos guardado para a revisão pela interface")

            evidence = {"stage": "F2-03", "checkedAt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
                        "passed": len(RESULTS), "checks": RESULTS, "project": project, "frontendUrl": proxy.removesuffix('/api') + '/#receipts',
                        "backendUrl": direct, "keptForReview": args.keep, "syntheticOnly": True,
                        "originalBytesReturnedByApi": False, "financialDataUnchanged": True}
            evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}. Revisão: {evidence['frontendUrl']}", flush=True)
            if args.keep:
                print(f"Limpeza posterior: docker compose -p {project} down --volumes --remove-orphans", flush=True)
        finally:
            if not (args.keep and success):
                run("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
