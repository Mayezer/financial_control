"""Verifica F1-09 com PostgreSQL real e dados fictícios em Compose isolado."""

from datetime import datetime
from decimal import Decimal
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
    project = f"financial-control-f109-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(method="GET", path="/reports/monthly", payload=None, filters=None, base=proxy, key=None):
        if filters is not None:
            path += "?" + urllib.parse.urlencode(filters)
        query = urllib.request.Request(base + path, method=method,
                                       data=json.dumps(payload).encode() if payload is not None else None,
                                       headers={"Content-Type": "application/json", "Idempotency-Key": key or str(uuid4())})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None

    def report(month, year, expected, base=proxy):
        status, result = request(filters={"month": str(month), "year": str(year)}, base=base)
        check(status == 200 and (result["month"], result["year"]) == (month, year),
              f"Consulta do período {month:02d}/{year:04d} por {'API' if base == direct else 'proxy'}")
        groups = result["categories"]
        check(len(groups) == len(expected) and {group["categoryId"] for group in groups} == set(expected),
              "Uma linha por identidade de categoria com movimento; categorias vazias omitidas")
        for group in groups:
            check((group["categoryName"], group["income"], group["expenses"], group["transactionCount"]) == expected[group["categoryId"]],
                  f"Categoria {group['categoryId']}: nome atual, entradas/saídas exatas e contagem conferidos")
        income = sum((Decimal(group["income"]) for group in groups), Decimal("0.00"))
        expenses = sum((Decimal(group["expenses"]) for group in groups), Decimal("0.00"))
        check((result["income"], result["expenses"], result["balance"], result["transactionCount"]) ==
              (f"{income:.2f}", f"{expenses:.2f}", f"{income - expenses:.2f}", sum(group["transactionCount"] for group in groups)),
              "Somas dos grupos reconciliam exatamente com entradas, saídas, saldo e contagem mensais")
        return result

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f109-", suffix=".env") as config:
        config.write("POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n"
                     f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\nAPP_TIME_ZONE=America/Sao_Paulo\n"
                     f"FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n")
        config.flush()
        compose = ["docker", "compose", "--project-directory", str(ROOT), "--env-file", config.name, "-p", project]

        def run(*args):
            result = subprocess.run([*compose, *args], text=True, capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr[-6000:])
            return result.stdout.strip()

        def sql(statement):
            return run("exec", "-T", "database", "psql", "-U", "financial_control_test", "-d", "financial_control_test",
                       "-v", "ON_ERROR_STOP=1", "-Atc", statement)

        try:
            print("Compilando e subindo F1-09 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            report(11, 2025, {})
            report(11, 2025, {}, direct)
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "F1-09 reutiliza esquema existente, sem migração ou categorias iniciais")

            def category(name):
                status, saved = request("POST", "/categories", {"name": name})
                check(status == 201, "Categoria fictícia criada pela API")
                return saved["id"]

            salary, food, unused = category("Renda"), category("Alimentação"), category("Sem movimento")

            def create(category_id, kind, amount, day, key=None):
                payload = {"categoryId": category_id, "type": kind, "amount": amount,
                           "movementDate": day, "description": "Teste F1-09"}
                status, saved = request("POST", "/transactions", payload, key=key)
                check(status == 201 and saved["amount"] == amount, f"Criado {kind} de {amount} em {day}")
                return saved, payload

            create(salary, "INCOME", "1000.00", "2025-11-01")
            key = str(uuid4())
            expense, original = create(food, "EXPENSE", "80.00", "2025-11-30", key)
            path = f"/transactions/{expense['id']}"
            november = {salary: ("Renda", "1000.00", "0.00", 1), food: ("Alimentação", "0.00", "80.00", 1)}
            result = report(11, 2025, november)
            check([group["categoryId"] for group in result["categories"]] == [food, salary], "Grupos ordenados por nome")
            report(11, 2025, november, direct)
            create(food, "INCOME", "0.10", "2025-11-01")
            create(food, "INCOME", "0.20", "2025-11-30")
            create(salary, "EXPENSE", "5.25", "2025-11-15")
            november = {salary: ("Renda", "1000.00", "5.25", 2), food: ("Alimentação", "0.30", "80.00", 3)}
            report(11, 2025, november)
            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            check(request("PUT", f"/categories/{food}", {"name": "Mercado"}) == (200, {"id": food, "name": "Mercado"}),
                  "Renomeação preserva a identidade da categoria")
            november[food] = ("Mercado", "0.30", "80.00", 3)
            report(11, 2025, november)
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Renomeação não altera valores, datas ou vínculos dos lançamentos")

            moved = {**original, "categoryId": salary, "movementDate": "2025-12-01", "amount": "123.45", "type": "INCOME"}
            sql("CREATE FUNCTION finance.f109_fail() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'f109 injected failure'; END $$; "
                "CREATE TRIGGER f109_fail AFTER UPDATE OR DELETE ON finance.transactions "
                "FOR EACH ROW EXECUTE FUNCTION finance.f109_fail()")
            for method in ("PUT", "DELETE"):
                status, error = request(method, path, moved if method == "PUT" else None)
                check(status == 503 and "message" in error and "f109" not in json.dumps(error),
                      f"Falha depois de {method} e antes do commit retorna erro sanitizado")
                report(11, 2025, november)
                report(12, 2025, {})
            sql("DROP TRIGGER f109_fail ON finance.transactions; DROP FUNCTION finance.f109_fail()")
            check(request("PUT", path, moved)[0] == 200, "Edição confirmada de data, categoria, tipo e valor")
            november[food] = ("Mercado", "0.30", "0.00", 2)
            december = {salary: ("Renda", "123.45", "0.00", 1)}
            report(11, 2025, november)
            report(12, 2025, december)
            check(request("POST", "/transactions", original, key=key) == (201, expense), "Reenvio antigo retorna recibo sem desfazer edição")
            report(12, 2025, december)
            check(request("DELETE", path) == (204, None), "Exclusão confirmada")
            report(12, 2025, {})
            check(request("POST", "/transactions", original, key=key) == (201, expense), "Reenvio antigo não recria lançamento excluído")
            report(11, 2025, november)
            report(12, 2025, {})

            twin_a, twin_b = category("Mesmo nome"), category("Mesmo nome")
            create(twin_a, "INCOME", "9007199254740993.01", "2024-02-29")
            create(twin_a, "EXPENSE", "0.10", "2024-02-01")
            create(twin_b, "INCOME", "0.20", "2024-02-29")
            twins = {twin_a: ("Mesmo nome", "9007199254740993.01", "0.10", 2), twin_b: ("Mesmo nome", "0.20", "0.00", 1)}
            result = report(2, 2024, twins)
            check([group["categoryId"] for group in result["categories"]] == [twin_a, twin_b],
                  "Categorias homônimas permanecem separadas por identidade e ordenadas de forma estável")
            create(food, "EXPENSE", "4.00", "2024-11-30")
            create(food, "EXPENSE", "2.00", "2025-10-31")
            create(food, "EXPENSE", "3.00", "2024-12-31")
            create(food, "INCOME", "7.00", "2025-01-01")
            report(11, 2024, {food: ("Mercado", "0.00", "4.00", 1)})
            report(10, 2025, {food: ("Mercado", "0.00", "2.00", 1)})
            report(12, 2024, {food: ("Mercado", "0.00", "3.00", 1)})
            report(1, 2025, {food: ("Mercado", "7.00", "0.00", 1)})
            report(11, 2025, november)
            report(1, 1, {})
            report(12, 9999, {})
            for filters in ({}, {"month": "11"}, {"year": "2025"}, {"month": "13", "year": "2025"},
                            {"month": "11", "year": "2025 OR 1=1"}):
                status, error = request(filters=filters, base=direct)
                check(status == 400 and error.get("fields"), "Período inválido não consulta grupos nem totais")

            print("Verificando indisponibilidade e persistência dos grupos…", flush=True)
            run("stop", "database")
            status, error = request(filters={"month": "11", "year": "2025"})
            check(status == 503 and "message" in error and "categories" not in error and "jdbc" not in json.dumps(error).lower(),
                  "Consulta indisponível não apresenta tabela vazia ou totais falsos")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            report(11, 2025, november)
            run("restart", "backend", "frontend")
            wait_ready(direct + "/actuator/health/readiness")
            report(2, 2024, twins, direct)
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            report(11, 2025, november)
            report(2, 2024, twins)
            check(unused not in {group["categoryId"] for group in report(11, 2025, november)["categories"]},
                  "Categoria sem movimento continua ausente após reinício e recriação")
        finally:
            print("Removendo somente contêineres e volume descartáveis de F1-09…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-09/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "PostgreSQL real em Compose isolado; dados fictícios; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
