"""Verifica F1-06 com dados fictícios em PostgreSQL e projeto Compose descartáveis."""

from datetime import datetime
from itertools import product
import json
import os
import secrets
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4
from zoneinfo import ZoneInfo

from verify_environment import OPENER, RESULTS, ROOT, check, free_port, wait_ready


def main():
    project = f"financial-control-f106-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base=proxy, method="GET", path="/transactions", payload=None, filters=None):
        if filters:
            path += "?" + urllib.parse.urlencode(filters)
        data = json.dumps(payload).encode() if payload is not None else None
        query = urllib.request.Request(base + path, data=data, method=method,
                                       headers={"Content-Type": "application/json", "Idempotency-Key": str(uuid4())})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f106-", suffix=".env") as config:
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
            print("Compilando e subindo F1-06 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(request() == (200, []) and request(direct) == (200, []),
                  "Banco vazio retorna lista vazia pela API direta e pelo proxy local, sem login")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Migrações existentes e recibos V5 aplicados em banco vazio")
            categories = []
            for name in ("Alimentação", "Salário"):
                status, category = request(method="POST", path="/categories", payload={"name": name})
                check(status == 201, f"Categoria fictícia criada: {name}")
                categories.append(category)
            first, second = [category["id"] for category in categories]
            fixtures = [
                ("2025-11-30", "EXPENSE", first, "80.00"),
                ("2025-12-01", "INCOME", second, "1000.00"),
                ("2026-11-01", "INCOME", second, "1000.00"),
                ("2026-11-30", "EXPENSE", first, "80.00"),
                ("2026-12-01", "EXPENSE", second, "20.00"),
                ("2026-11-30", "INCOME", first, "0.10"),
                ("2026-11-30", "EXPENSE", first, "0.20"),
                ("2024-02-29", "EXPENSE", first, "9007199254740993.01"),
                ("2025-12-31", "EXPENSE", first, "15.00"),
                ("2026-01-01", "INCOME", second, "30.00"),
            ]
            rows = []
            for index, (day, kind, category, amount) in enumerate(fixtures):
                payload = {"movementDate": day, "type": kind, "categoryId": category, "amount": amount,
                           "description": "Café d'água <script>teste</script>" if index == 3 else ""}
                status, saved = request(method="POST", payload=payload)
                check(status == 201, f"Lançamento fictício {index + 1} criado pela API")
                rows.append({**saved, "categoryName": next(item["name"] for item in categories if item["id"] == category)})
            rows.sort(key=lambda row: (row["movementDate"], row["id"]), reverse=True)
            check(request() == (200, rows) and request(direct) == (200, rows),
                  "Sem filtros, retorna todos os campos e ordena por data e identidade decrescentes")

            for month, year, kind, category in product(("", "11", "12"), ("", "2025", "2026"),
                                                       ("", "INCOME", "EXPENSE"), ("", str(first), str(second))):
                filters = {key: value for key, value in {"month": month, "year": year, "type": kind,
                                                       "categoryId": category}.items() if value}
                expected = [row for row in rows if
                            (not month or int(row["movementDate"][5:7]) == int(month)) and
                            (not year or row["movementDate"][:4] == year) and
                            (not kind or row["type"] == kind) and
                            (not category or row["categoryId"] == int(category))]
                check(request(filters=filters) == (200, expected),
                      "Filtros combinados retornam somente o recorte: " + (str(filters) if filters else "todos"))

            check(request(filters={"month": "2", "year": "2024"}) == (200, [rows[-1]]),
                  "Dia bissexto usa a data de calendário e preserva decimal superior ao inteiro seguro de JavaScript")
            for filters in ({"year": "2000"}, {"year": "9999"}, {"categoryId": "9223372036854775807"}):
                check(request(direct, filters=filters) == (200, []),
                      "API direta retorna lista vazia para filtro válido sem resultados: " + str(filters))
            selected = [row for row in rows if row["movementDate"] == "2026-11-30" and row["amount"] == "0.10"]
            check(request(direct, filters={"month": "11", "year": "2026", "type": "INCOME", "categoryId": str(first)}) == (200, selected),
                  "API direta também combina os quatro filtros com AND")

            invalid = {"month": ["", "0", "13", "-1", "1.5", "abc", "999999999999", "11 OR 1=1"],
                       "year": ["", "0", "-2026", "10000", "2e3", "2026.0", "2026'"],
                       "type": ["", "income", "TRANSFER", "INCOME' OR '1'='1"],
                       "categoryId": ["", "0", "-1", "1.5", "abc", "9223372036854775808", "1 OR 1=1"]}
            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            for field, values in invalid.items():
                for value in values:
                    status, error = request(direct, filters={field: value})
                    check(status == 400 and field in error.get("fields", {}),
                          f"Filtro inválido rejeitado no campo {field}: {value!r}")
            status, error = request(filters={field: "invalid" for field in invalid})
            check(status == 400 and set(error["fields"]) == set(invalid),
                  "API informa todos os campos inválidos juntos sem executar a consulta")

            status, category = request(method="PUT", path=f"/categories/{first}", payload={"name": "Mercado"})
            for row in rows:
                if row["categoryId"] == first:
                    row["categoryName"] = "Mercado"
            check(status == 200 and category["id"] == first and request() == (200, rows),
                  "Renomeação aparece no histórico sem alterar identificadores, datas ou valores")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Consultas, rejeições e renomeação preservam todos os campos dos lançamentos")

            for service in ("frontend", "backend", "database"):
                details = json.loads(subprocess.check_output(["docker", "inspect", run("ps", "-q", service)], text=True))[0]
                bindings = [binding for values in details["NetworkSettings"]["Ports"].values() if values for binding in values]
                check(not bindings if service == "database" else bool(bindings) and all(binding["HostIp"] == "127.0.0.1" for binding in bindings),
                      f"Acesso de {service} mantém banco sem porta publicada e HTTP restrito ao loopback")

            print("Verificando reinício e falha de consulta…", flush=True)
            run("restart", "backend", "frontend")
            wait_ready(proxy + "/actuator/health/readiness")
            check(request() == (200, rows), "Consulta preserva todos os resultados após reiniciar os serviços")
            run("stop", "database")
            status, error = request(filters={"year": "2026"})
            check(status == 503 and "message" in error and "jdbc" not in json.dumps(error).lower(),
                  "Falha do banco retorna HTTP 503 sem simular lista vazia ou expor detalhes internos")
            run("start", "database")
            wait_ready(proxy + "/actuator/health/readiness")
            check(request() == (200, rows), "Consulta se recupera após a falha sem perda dos registros")
        finally:
            print("Removendo somente contêineres e volume descartáveis do F1-06…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-06/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "PostgreSQL real em Compose isolado; somente dados fictícios; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
