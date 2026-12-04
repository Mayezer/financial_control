"""Verifica a aceitação de F1-10 com PostgreSQL real em Compose descartável."""

from datetime import datetime, timedelta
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
    project = f"financial-control-f110-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(method="GET", path="/transactions", payload=None, filters=None, base=proxy, key=None):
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

    def report(month, income, expenses, balance, groups):
        status, result = request(path="/reports/monthly", filters={"month": month, "year": 2025})
        check(status == 200 and (result["month"], result["year"], result["income"], result["expenses"], result["balance"]) ==
              (month, 2025, income, expenses, balance), f"{month:02d}/2025: entradas {income}, saídas {expenses}, saldo {balance}")
        check([(group["categoryId"], group["categoryName"], group["income"], group["expenses"], group["transactionCount"])
               for group in result["categories"]] == groups and result["transactionCount"] == sum(group[4] for group in groups),
              f"{month:02d}/2025: categorias, valores exatos e contagens reconciliados")
        return result

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f110-", suffix=".env") as config:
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

        def snapshot():
            return [request(path=path) for path in ("/categories", "/transactions",
                    "/reports/monthly?month=11&year=2025", "/reports/monthly?month=12&year=2025")]

        try:
            print("Compilando e iniciando a aceitação final da fase 1…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(request(path="/categories") == (200, []) and request() == (200, []), "Base isolada inicia sem categorias ou lançamentos")
            check(request(path="/actuator/health/readiness", base=direct) == (200, {"status": "UP"}), "API direta acessível localmente sem login")
            for service in ("frontend", "backend", "database"):
                details = json.loads(subprocess.check_output(["docker", "inspect", run("ps", "-q", service)], text=True))[0]
                bindings = [binding for values in details["NetworkSettings"]["Ports"].values() for binding in values or []]
                check(not bindings if service == "database" else bool(bindings) and all(binding["HostIp"] == "127.0.0.1" for binding in bindings),
                      f"{service}: banco sem publicação ou serviço restrito ao loopback")
            status, error = request("POST", "/categories", {"name": "   "})
            check(status == 400 and error.get("field") == "name", "Categoria vazia rejeitada pelo backend")
            categories = []
            for name in ("Alimentação", "Salário"):
                status, category = request("POST", "/categories", {"name": name})
                check(status == 201 and category["name"] == name, f"Categoria {name} criada")
                categories.append(category["id"])
            food, salary = categories
            income = {"type": "INCOME", "amount": "1000.00", "categoryId": salary,
                      "movementDate": "2025-11-01", "description": "Aceitação F1-10: renda fictícia"}
            expense = {"type": "EXPENSE", "amount": "80.00", "categoryId": food,
                       "movementDate": "2025-11-30", "description": "Aceitação F1-10: compra fictícia"}
            key = str(uuid4())
            status, saved_income = request("POST", payload=income)
            check(status == 201 and saved_income["amount"] == "1000.00", "CA-01: entrada de R$ 1.000,00 confirmada")
            status, saved_expense = request("POST", payload=expense, key=key)
            check(status == 201 and saved_expense["amount"] == "80.00", "CA-01: saída de R$ 80,00 confirmada")
            check(request("POST", payload=expense, key=key) == (201, saved_expense) and len(request()[1]) == 2,
                  "Reenvio da criação preserva uma única saída")
            groups = [(food, "Alimentação", "0.00", "80.00", 1), (salary, "Salário", "1000.00", "0.00", 1)]
            report(11, "1000.00", "80.00", "920.00", groups)
            status, filtered = request(filters={"month": 11, "year": 2025, "type": "EXPENSE", "categoryId": food})
            check(status == 200 and len(filtered) == 1 and filtered[0]["id"] == saved_expense["id"],
                  "Filtros combinados retornam somente a saída escolhida")
            check(request(filters={"month": 12, "year": 2025}) == (200, []), "Filtro sem registros retorna vazio")
            before = snapshot()
            for amount in ("0", "-1", "letras", "1.001"):
                status, error = request("POST", payload={**expense, "amount": amount}, base=direct)
                check(status == 400 and "amount" in error["fields"], f"CA-03: valor {amount} rejeitado pela API direta")
            status, context = request(path="/transactions/context")
            check(status == 200 and context["timeZone"] == "America/Sao_Paulo", "Calendário do backend usa o fuso configurado")
            tomorrow = (datetime.fromisoformat(context["today"]) + timedelta(days=1)).date().isoformat()
            for day in ("2026-02-31", tomorrow):
                status, error = request("POST", payload={**expense, "movementDate": day})
                check(status == 400 and "movementDate" in error["fields"], f"Data inexistente ou futura {day} rejeitada")
            check(snapshot() == before, "Rejeições não gravam registros nem alteram relatórios")
            check(request("PUT", f"/categories/{food}", {"name": "Mercado"}) == (200, {"id": food, "name": "Mercado"}),
                  "Renomeação preserva a identidade da categoria")
            groups[0] = (food, "Mercado", "0.00", "80.00", 1)
            report(11, "1000.00", "80.00", "920.00", groups)
            path = f"/transactions/{saved_expense['id']}"
            moved = {**expense, "movementDate": "2025-12-01"}
            before = snapshot()
            sql("CREATE FUNCTION finance.f110_fail() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'f110 injected failure'; END $$; "
                "CREATE TRIGGER f110_fail AFTER UPDATE OR DELETE ON finance.transactions "
                "FOR EACH ROW EXECUTE FUNCTION finance.f110_fail()")
            for method in ("PUT", "DELETE"):
                status, error = request(method, path, moved if method == "PUT" else None)
                check(status == 503 and "message" in error and "f110" not in json.dumps(error), f"CA-08: falha real após {method} não confirma operação")
                check(snapshot() == before, "CA-08: rollback mantém categoria, lançamento e relatórios anteriores")
            sql("DROP TRIGGER f110_fail ON finance.transactions; DROP FUNCTION finance.f110_fail()")
            status, edited = request("PUT", path, moved)
            check(status == 200 and edited["id"] == saved_expense["id"] and edited["movementDate"] == "2025-12-01", "CA-02: edição move a saída para dezembro")
            report(11, "1000.00", "0.00", "1000.00", [groups[1]])
            report(12, "0.00", "80.00", "-80.00", [groups[0]])
            check(request("DELETE", path) == (204, None), "CA-02: exclusão confirmada")
            report(12, "0.00", "0.00", "0.00", [])
            check(request("POST", payload=expense, key=key) == (201, saved_expense) and len(request()[1]) == 1,
                  "Recibo original não recria a saída excluída")
            before = snapshot()
            print("Reiniciando e recriando todos os serviços com o volume preservado…", flush=True)
            run("restart")
            wait_ready(direct + "/actuator/health/readiness")
            wait_ready(proxy + "/actuator/health/readiness")
            check(snapshot() == before, "Categorias, lançamentos e relatórios preservados após reiniciar os três serviços")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(snapshot() == before, "Dados e resultados preservados após recriar os três contêineres")
            check(request("POST", payload=expense, key=key) == (201, saved_expense) and snapshot() == before,
                  "Recibo de criação persiste sem duplicar dados após reinício e recriação")
            run("stop", "database")
            for endpoint in ("/categories", "/transactions", "/reports/monthly?month=11&year=2025"):
                status, error = request(path=endpoint)
                check(status == 503 and "message" in error, f"Indisponibilidade em {endpoint.split('?')[0]} não se apresenta como lista vazia")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(snapshot() == before, "Recuperação do banco mantém todos os dados e relatórios")
        finally:
            print("Removendo somente o projeto e volume descartáveis de F1-10…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-10/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(), "passed": len(RESULTS), "checks": RESULTS,
        "scope": "CA-01, CA-02, CA-03 e CA-08; PostgreSQL real e dados fictícios em Compose isolado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
