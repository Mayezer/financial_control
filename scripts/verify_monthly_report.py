"""Verifica F1-08 com API e PostgreSQL reais, isolados e com dados fictícios."""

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
    project = f"financial-control-f108-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base=proxy, method="GET", path="/reports/monthly", payload=None, filters=None, key=None):
        if filters is not None:
            path += "?" + urllib.parse.urlencode(filters)
        data = json.dumps(payload).encode() if payload is not None else None
        query = urllib.request.Request(base + path, data=data, method=method,
                                       headers={"Content-Type": "application/json", "Idempotency-Key": key or str(uuid4())})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None

    def report(month, year, income, expenses, balance, count, base=proxy):
        status, result = request(base, filters={"month": str(month), "year": str(year)})
        groups = result.pop("categories") if status == 200 else []
        check((status, result) == (200, {
            "month": month, "year": year, "income": income, "expenses": expenses,
            "balance": balance, "transactionCount": count,
        }), f"Relatório {month:02d}/{year:04d}: entradas {income}, saídas {expenses}, saldo {balance}, {count} registros")
        check(sum((Decimal(group["income"]) for group in groups), Decimal(0)) == Decimal(income)
              and sum((Decimal(group["expenses"]) for group in groups), Decimal(0)) == Decimal(expenses)
              and sum(group["transactionCount"] for group in groups) == count,
              f"Grupos reconciliam com totais e contagem de {month:02d}/{year:04d}")

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f108-", suffix=".env") as config:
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
            print("Compilando e subindo F1-08 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            report(11, 2025, "0.00", "0.00", "0.00", 0)
            report(11, 2025, "0.00", "0.00", "0.00", 0, direct)
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Relatório reutiliza migrações existentes, sem alterar esquema ou criar categorias iniciais")
            status, category = request(method="POST", path="/categories", payload={"name": "Teste mensal"})
            check(status == 201, "Categoria fictícia criada pela API")

            def create(kind, amount, day, key=None):
                payload = {"type": kind, "amount": amount, "categoryId": category["id"],
                           "movementDate": day, "description": "Teste F1-08"}
                status, saved = request(method="POST", path="/transactions", payload=payload, key=key)
                check(status == 201 and saved["amount"] == amount, f"Criado {kind} de {amount} em {day}")
                return saved, payload

            create("INCOME", "1000.00", "2025-11-01")
            key = str(uuid4())
            expense, original = create("EXPENSE", "80.00", "2025-11-30", key)
            path = f"/transactions/{expense['id']}"
            report(11, 2025, "1000.00", "80.00", "920.00", 2)
            report(11, 2025, "1000.00", "80.00", "920.00", 2, direct)

            moved = {**original, "movementDate": "2025-12-01", "amount": "123.45"}
            sql("CREATE FUNCTION finance.f108_fail() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'f108 injected failure'; END $$; "
                "CREATE TRIGGER f108_fail AFTER UPDATE OR DELETE ON finance.transactions "
                "FOR EACH ROW EXECUTE FUNCTION finance.f108_fail()")
            for method in ("PUT", "DELETE"):
                status, error = request(method=method, path=path, payload=moved if method == "PUT" else None)
                check(status == 503 and "message" in error and "f108" not in json.dumps(error),
                      f"Falha após {method} e antes do commit não confirma alteração nem expõe detalhes")
                report(11, 2025, "1000.00", "80.00", "920.00", 2)
                report(12, 2025, "0.00", "0.00", "0.00", 0)
            sql("DROP TRIGGER f108_fail ON finance.transactions; DROP FUNCTION finance.f108_fail()")

            moved = {**original, "movementDate": "2025-12-01"}
            check(request(method="PUT", path=path, payload=moved)[0] == 200, "Saída movida para dezembro")
            report(11, 2025, "1000.00", "0.00", "1000.00", 1)
            report(12, 2025, "0.00", "80.00", "-80.00", 1)
            check(request(method="POST", path="/transactions", payload=original, key=key) == (201, expense),
                  "Reenvio antigo após edição devolve recibo original")
            report(11, 2025, "1000.00", "0.00", "1000.00", 1)
            report(12, 2025, "0.00", "80.00", "-80.00", 1)
            check(request(method="DELETE", path=path) == (204, None), "Exclusão confirmada da saída")
            report(12, 2025, "0.00", "0.00", "0.00", 0)
            check(request(method="POST", path="/transactions", payload=original, key=key) == (201, expense),
                  "Reenvio após exclusão mantém recibo sem recriar lançamento")
            report(11, 2025, "1000.00", "0.00", "1000.00", 1)
            report(12, 2025, "0.00", "0.00", "0.00", 0)

            first, small = create("INCOME", "0.10", "2024-01-01")
            create("INCOME", "0.20", "2024-01-31")
            report(1, 2024, "0.30", "0.00", "0.30", 2)
            create("EXPENSE", "0.05", "2024-01-31")
            report(1, 2024, "0.30", "0.05", "0.25", 3)
            check(request(method="PUT", path=f"/transactions/{first['id']}", payload={**small, "type": "EXPENSE", "amount": "0.15"})[0] == 200,
                  "Edição de tipo e valor confirmada")
            report(1, 2024, "0.20", "0.20", "0.00", 3)
            create("INCOME", "9007199254740993.01", "2024-02-29")
            create("EXPENSE", "0.02", "2024-02-01")
            report(2, 2024, "9007199254740993.01", "0.02", "9007199254740992.99", 2)

            for kind, amount, day in [
                ("EXPENSE", "10.00", "2025-10-31"), ("INCOME", "2.00", "2025-11-01"),
                ("EXPENSE", "3.00", "2025-11-30"), ("EXPENSE", "4.00", "2025-12-01"),
                ("INCOME", "7.00", "2024-11-30"), ("EXPENSE", "8.00", "2024-12-31"),
                ("INCOME", "9.00", "2025-01-01"),
            ]:
                create(kind, amount, day)
            report(11, 2025, "1002.00", "3.00", "999.00", 3)
            report(12, 2025, "0.00", "4.00", "-4.00", 1)
            report(11, 2024, "7.00", "0.00", "7.00", 1)
            report(12, 2024, "0.00", "8.00", "-8.00", 1)
            report(1, 2025, "9.00", "0.00", "9.00", 1)
            report(1, 1, "0.00", "0.00", "0.00", 0)
            report(12, 9999, "0.00", "0.00", "0.00", 0)

            status, error = request(direct)
            check(status == 400 and set(error["fields"]) == {"month", "year"}, "Mês e ano são obrigatórios na API")
            invalid = {"month": ["", "0", "13", "-1", "1.5", "abc", "999999999999", "11 OR 1=1"],
                       "year": ["", "0", "-2025", "10000", "2e3", "2025.0", "2025'", " 2025 "]}
            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            for field, values in invalid.items():
                for value in [None, *values]:
                    filters = {"month": "11", "year": "2025"}
                    if value is None:
                        del filters[field]
                    else:
                        filters[field] = value
                    status, error = request(direct, filters=filters)
                    check(status == 400 and field in error.get("fields", {}), f"Período inválido rejeitado: {field}={value!r}")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Consultas e rejeições não alteram lançamentos")

            for service in ("frontend", "backend", "database"):
                details = json.loads(subprocess.check_output(["docker", "inspect", run("ps", "-q", service)], text=True))[0]
                bindings = [binding for values in details["NetworkSettings"]["Ports"].values() if values for binding in values]
                check(not bindings if service == "database" else bool(bindings) and all(binding["HostIp"] == "127.0.0.1" for binding in bindings),
                      f"Acesso de {service}: banco sem publicação e HTTP somente em loopback")

            print("Verificando falha de consulta e persistência…", flush=True)
            run("stop", "database")
            status, error = request(filters={"month": "11", "year": "2025"})
            check(status == 503 and "message" in error and "jdbc" not in json.dumps(error).lower(),
                  "Banco indisponível retorna HTTP 503 sanitizado, sem totais zerados falsos")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            report(11, 2025, "1002.00", "3.00", "999.00", 3)
            run("restart", "backend", "frontend")
            wait_ready(direct + "/actuator/health/readiness")
            report(2, 2024, "9007199254740993.01", "0.02", "9007199254740992.99", 2)
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            report(11, 2025, "1002.00", "3.00", "999.00", 3)
            report(1, 2024, "0.20", "0.20", "0.00", 3)
        finally:
            print("Removendo somente contêineres e volume descartáveis de F1-08…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-08/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "PostgreSQL real em Compose isolado; somente dados fictícios; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
