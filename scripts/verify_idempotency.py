"""Verifica F1-05 com concorrência, resposta perdida e PostgreSQL descartável."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import subprocess
import tempfile
from threading import Barrier, Thread
import urllib.error
import urllib.request
from uuid import uuid4
from zoneinfo import ZoneInfo

from verify_environment import OPENER, RESULTS, ROOT, check, free_port, wait_ready


def main():
    project = f"financial-control-f105-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base, path="/transactions", payload=None, key=None):
        headers = {"Content-Type": "application/json"}
        if key is not None:
            headers["Idempotency-Key"] = key
        query = urllib.request.Request(base + path, headers=headers,
                                       data=json.dumps(payload).encode() if payload is not None else None)
        try:
            response = OPENER.open(query, timeout=20)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            return response.status, json.loads(body) if body else None

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f105-", suffix=".env") as config:
        config.write("POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n"
                     f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\nAPP_TIME_ZONE=America/Sao_Paulo\n"
                     f"FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n")
        config.flush()
        compose = ["docker", "compose", "--project-directory", str(ROOT),
                   "--env-file", config.name, "-p", project]

        def run(*args):
            result = subprocess.run([*compose, *args], text=True, capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr[-6000:])
            return result.stdout.strip()

        def sql(statement):
            return run("exec", "-T", "database", "psql", "-U", "financial_control_test",
                       "-d", "financial_control_test", "-v", "ON_ERROR_STOP=1", "-Atc", statement)

        def count(key):
            return sql(f"SELECT count(*) FROM finance.transactions WHERE request_id = '{key}'::uuid")

        def parallel(payloads, key):
            barrier = Barrier(2)

            def send(item):
                base, payload = item
                barrier.wait(timeout=10)
                return request(base, payload=payload, key=key)

            with ThreadPoolExecutor(max_workers=2) as pool:
                return list(pool.map(send, zip((direct, proxy), payloads)))

        try:
            print("Compilando e subindo F1-05 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Migrações V1/V2/V3/V4/V5/V6/V7/V8 aplicadas uma vez em banco novo")

            # Executa a mesma V4 sobre uma tabela V3 com dados fictícios anteriores.
            sql("ALTER TABLE finance.transactions DROP COLUMN request_id; "
                "INSERT INTO finance.categories (name) VALUES ('Legado'); "
                "INSERT INTO finance.transactions (type, amount, category_id, movement_date) "
                "SELECT 'EXPENSE', 12.34, id, DATE '2026-11-10' FROM finance.categories")
            legacy = sql("SELECT row_to_json(t)::text FROM finance.transactions t")
            sql((ROOT / "backend/src/main/resources/db/migration/V4__identify_transaction_requests.sql").read_text())
            check(sql("SELECT row_to_json(t)::text FROM (SELECT id, type, amount, category_id, movement_date, description "
                      "FROM finance.transactions) t") == legacy
                  and sql("SELECT count(*) FROM finance.transactions WHERE request_id IS NULL") == "1",
                  "V4 preserva campos e identidade de lançamentos anteriores sem chave de solicitação")

            _, category = request(proxy, "/categories", {"name": "Alimentação"})
            today = request(direct, "/transactions/context")[1]["today"]
            payload = {"type": "EXPENSE", "amount": "80.00", "categoryId": category["id"],
                       "movementDate": "2026-11-10", "description": "Compras da semana"}
            baseline = sql("SELECT count(*) FROM finance.transactions")
            for key in (None, "", "invalid", "1-1-1-1-1", "' OR 1=1 --"):
                status, error = request(direct, payload=payload, key=key)
                check(status == 400 and "Idempotency-Key" in error["message"],
                      "Identidade ausente ou inválida rejeitada pela API sem coerção")
            check(sql("SELECT count(*) FROM finance.transactions") == baseline,
                  "Identidades rejeitadas não criam lançamentos")

            key = str(uuid4())
            results = parallel((payload, payload), key)
            check(all(status == 201 for status, _ in results) and results[0][1] == results[1][1] and count(key) == "1",
                  "Dois envios simultâneos pela API e pelo proxy devolvem exatamente um lançamento")
            original = results[0][1]
            check(request(proxy, payload=payload, key=key) == (201, original) and count(key) == "1",
                  "Repetição sequencial retorna a mesma identidade e os mesmos dados sem duplicar")
            normalized = {**payload, "amount": "80", "description": "  Compras da semana  "}
            check(request(direct, payload=normalized, key=key.upper()) == (201, original) and count(key) == "1",
                  "Identidade UUID e dados equivalentes usam as mesmas normalizações do cadastro")

            _, other_category = request(direct, "/categories", {"name": "Transporte"})
            for field, value in {"type": "INCOME", "amount": "81.00", "categoryId": other_category["id"],
                                 "movementDate": today, "description": "Outro cadastro"}.items():
                status, error = request(proxy, payload={**payload, field: value}, key=key)
                check(status == 409 and "message" in error and count(key) == "1",
                      f"Mesma identidade com {field} diferente retorna conflito sem alterar o original")
            check(request(direct, payload=payload, key=key) == (201, original),
                  "Conflitos preservam integralmente o lançamento original")
            new_key = str(uuid4())
            status, second = request(proxy, payload=payload, key=new_key)
            check(status == 201 and second["id"] != original["id"] and count(new_key) == "1",
                  "Nova identidade permite uma segunda despesa com dados idênticos")

            race_key = str(uuid4())
            results = parallel((payload, {**payload, "amount": "99.00"}), race_key)
            check(sorted(status for status, _ in results) == [201, 409] and count(race_key) == "1",
                  "Corrida com dados diferentes confirma um envio e rejeita o outro com HTTP 409")

            lost_key = str(uuid4())
            committed = []

            class DropResponse(BaseHTTPRequestHandler):
                def do_POST(self):
                    data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    committed.append(request(direct, payload=data, key=self.headers["Idempotency-Key"]))
                    self.close_connection = True

                def log_message(self, *args):
                    pass

            with ThreadingHTTPServer(("127.0.0.1", 0), DropResponse) as dropper:
                thread = Thread(target=dropper.serve_forever, daemon=True)
                thread.start()
                try:
                    try:
                        request(f"http://127.0.0.1:{dropper.server_port}", payload=payload, key=lost_key)
                    except OSError:
                        pass
                    else:
                        raise AssertionError("A resposta não foi descartada pelo intermediário de teste")
                    check(len(committed) == 1 and committed[0][0] == 201 and count(lost_key) == "1",
                          "Resposta descartada após confirmação real no banco deixa exatamente um lançamento")
                finally:
                    dropper.shutdown()
                    thread.join(timeout=5)
            check(request(proxy, payload=payload, key=lost_key) == committed[0] and count(lost_key) == "1",
                  "Reenvio após resposta perdida recupera o mesmo lançamento confirmado")

            snapshot_query = "SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t"
            snapshot = sql(snapshot_query)
            run("restart", "backend", "database", "frontend")
            wait_ready(direct + "/actuator/health/readiness")
            wait_ready(proxy + "/actuator/health/readiness")
            check(request(proxy, payload=payload, key=lost_key) == committed[0] and sql(snapshot_query) == snapshot,
                  "Identidade e resultado da tentativa sobrevivem ao reinício de todos os serviços")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(request(direct, payload=payload, key=key) == (201, original) and sql(snapshot_query) == snapshot,
                  "Recriação dos contêineres mantém identidades e lançamentos sem duplicação")

            failure_key = str(uuid4())
            run("stop", "database")
            check(request(proxy, payload=payload, key=failure_key)[0] == 503,
                  "Banco indisponível não gera confirmação falsa")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(count(failure_key) == "0" and sql(snapshot_query) == snapshot,
                  "Falha anterior à gravação não consome a identidade nem altera registros existentes")
            first = request(proxy, payload=payload, key=failure_key)
            check(first[0] == 201 and request(direct, payload=payload, key=failure_key) == first and count(failure_key) == "1",
                  "Mesma identidade pode concluir após recuperação e continua protegida contra repetição")
        finally:
            print("Removendo somente contêineres e volume descartáveis de F1-05…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-05/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "Compose isolado e PostgreSQL real, apenas dados fictícios; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
