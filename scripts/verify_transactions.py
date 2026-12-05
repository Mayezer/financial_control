"""Verifica F1-04 com API real e PostgreSQL isolado, usando apenas dados fictícios."""

from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
import secrets
import subprocess
import tempfile
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo
from uuid import uuid4

from verify_environment import OPENER, RESULTS, ROOT, check, free_port, wait_ready


def main():
    project = f"financial-control-f104-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base, method="GET", path="/transactions/context", payload=None, raw=None):
        data = raw if raw is not None else json.dumps(payload).encode() if method == "POST" else None
        query = urllib.request.Request(base + path, data=data, method=method,
                                       headers={"Content-Type": "application/json", "Idempotency-Key": str(uuid4())})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f104-", suffix=".env") as config:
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

        try:
            print("Compilando e subindo F1-04 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Flyway aplica V1, V2, V3, V4 e V5 em banco vazio")
            check(sql("SELECT count(*) FROM finance.transactions") == "0" and request(proxy, path="/categories") == (200, []),
                  "Banco começa sem lançamentos ou categorias pré-cadastradas")
            status, context = request(direct)
            today = context["today"]
            check(status == 200 and context["timeZone"] == "America/Sao_Paulo" and
                  today == datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat(),
                  "API fornece dia de calendário no fuso configurado da aplicação")
            check(request(proxy) == (200, context), "Interface recebe o mesmo calendário pela API em sua origem")

            payload = {"type": "INCOME", "amount": "1000.00", "categoryId": 1, "movementDate": today}
            status, error = request(proxy, "POST", "/transactions", payload)
            check(status == 400 and "categoryId" in error["fields"] and sql("SELECT count(*) FROM finance.transactions") == "0",
                  "Sem categoria existente, API impede o primeiro lançamento")
            status, category = request(proxy, "POST", "/categories", {"name": "Alimentação"})
            check(status == 201 and category in request(proxy, path="/categories")[1],
                  "Primeira categoria criada fica disponível na lista do formulário")
            payload["categoryId"] = category["id"]

            status, income = request(proxy, "POST", "/transactions", payload)
            check(status == 201 and income["type"] == "INCOME" and income["amount"] == "1000.00"
                  and income["movementDate"] == today and income["description"] == "",
                  "Entrada de R$ 1.000,00 salva no dia atual com descrição opcional vazia")
            expense_payload = {**payload, "type": "EXPENSE", "amount": "80.00",
                               "movementDate": "2026-11-10", "description": "Compras da semana"}
            status, expense = request(direct, "POST", "/transactions", expense_payload)
            check(status == 201 and expense["amount"] == "80.00" and expense["type"] == "EXPENSE"
                  and expense["description"] == "Compras da semana" and expense["id"] != income["id"],
                  "Saída de R$ 80,00 salva com valor positivo, data da movimentação e descrição")
            check(sql("SELECT type || ':' || amount::text FROM finance.transactions ORDER BY id") == "INCOME:1000.00\nEXPENSE:80.00",
                  "PostgreSQL real preserva os valores decimais e os tipos sem arredondamento")
            baseline = sql("SELECT count(*) FROM finance.transactions")

            tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
            invalid = {
                "type": [None, "", "TRANSFER", "income", 1, [], {}],
                "amount": [None, "", "0", "0.00", "-1.00", "letras", "1.001", "1.000", "1e3",
                           "NaN", "Infinity", "80,00", 80, 80.01, [], {}],
                "categoryId": [None, 0, -1, 999999999, "1", 1.5, True, [], {}],
                "movementDate": [None, "", "2026-02-31", "2026-02-29", "31/02/2026", "0000-01-01", tomorrow, 20261204, [], {}],
                "description": [123, [], {}],
            }
            for field, values in invalid.items():
                for index, value in enumerate(values, 1):
                    status, error = request(direct, "POST", "/transactions", {**payload, field: value})
                    check(status == 400 and field in error.get("fields", {}),
                          f"API rejeita {field} inválido, caso {index}, com HTTP 400 e mensagem no campo")
            for field in ("type", "amount", "categoryId", "movementDate"):
                missing = {key: value for key, value in payload.items() if key != field}
                status, error = request(proxy, "POST", "/transactions", missing)
                check(status == 400 and field in error["fields"], f"API rejeita campo obrigatório ausente: {field}")
            for raw in (b'{"type":', b"null", b"[]"):
                check(request(direct, "POST", "/transactions", raw=raw)[0] == 400,
                      "API rejeita JSON inválido e corpo incompatível")
            check(sql("SELECT count(*) FROM finance.transactions") == baseline,
                  "Todas as rejeições preservam os lançamentos já salvos e não gravam registros parciais")

            try:
                sql(f"INSERT INTO finance.transactions (type, amount, category_id, movement_date) "
                    f"VALUES ('EXPENSE', 1.001, {category['id']}, DATE '{today}')")
            except RuntimeError as error:
                check("check constraint" in str(error) and sql("SELECT count(*) FROM finance.transactions") == baseline,
                      "Banco rejeita escala superior a duas casas sem arredondar silenciosamente")
            else:
                raise AssertionError("Banco aceitou mais de duas casas decimais")

            for amount in ("0.10", "0.20", "9007199254740993.01"):
                status, saved = request(proxy, "POST", "/transactions", {**payload, "amount": amount})
                check(status == 201 and saved["amount"] == amount,
                      f"Decimal {amount} preservado como texto na resposta, sem ponto flutuante")
            check(Decimal(sql("SELECT sum(amount) FROM finance.transactions WHERE amount IN (0.10, 0.20)")) == Decimal("0.30"),
                  "Soma decimal exata de R$ 0,10 e R$ 0,20 resulta em R$ 0,30")
            special = "Café d'água <script>alert('teste')</script>"
            status, saved = request(proxy, "POST", "/transactions", {**expense_payload, "description": special})
            check(status == 201 and saved["description"] == special,
                  "Descrição com apóstrofos e marcação é tratada como texto por parâmetros SQL")
            snapshot_query = "SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t"
            expected = sql(snapshot_query)

            print("Verificando persistência após reinício e recriação…", flush=True)
            run("restart", "database", "backend", "frontend")
            wait_ready(direct + "/actuator/health/readiness")
            wait_ready(proxy + "/actuator/health/readiness")
            check(sql(snapshot_query) == expected, "Todos os campos dos lançamentos persistem após reinício")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(sql(snapshot_query) == expected and sql("SELECT count(*) FROM flyway_schema_history WHERE version='3' AND success") == "1",
                  "Recriação preserva lançamentos e aplica a migração V3 uma única vez")

            print("Verificando falha e recuperação do banco…", flush=True)
            run("stop", "database")
            status, error = request(proxy, "POST", "/transactions", payload)
            check(status == 503 and "message" in error and "jdbc" not in json.dumps(error).lower(),
                  "Cadastro sem banco retorna HTTP 503 sem confirmar lançamento nem expor detalhes internos")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(sql(snapshot_query) == expected, "Recuperação mantém somente os dados confirmados antes da falha")
        finally:
            print("Removendo somente contêineres e volume de F1-04…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-04/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "Projeto Compose isolado com PostgreSQL real e dados fictícios; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
