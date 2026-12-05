"""Verifica F1-07 com API real e PostgreSQL isolado, usando apenas dados fictícios."""

from datetime import date, datetime, timedelta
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
    project = f"financial-control-f107-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base=proxy, method="GET", path="/transactions", payload=None, raw=None, key=None):
        data = raw if raw is not None else json.dumps(payload).encode() if payload is not None else None
        query = urllib.request.Request(base + path, data=data, method=method,
                                       headers={"Content-Type": "application/json", "Idempotency-Key": key or str(uuid4())})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f107-", suffix=".env") as config:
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
            print("Compilando e subindo F1-07 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Migrações V1 a V5 aplicadas em banco vazio")
            first = request(method="POST", path="/categories", payload={"name": "Alimentação"})[1]["id"]
            second = request(method="POST", path="/categories", payload={"name": "Transporte"})[1]["id"]
            today = request(path="/transactions/context")[1]["today"]
            tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
            original = {"type": "EXPENSE", "amount": "80.00", "categoryId": first,
                        "movementDate": "2025-11-30", "description": "Compras"}
            key = str(uuid4())
            status, saved = request(method="POST", payload=original, key=key)
            check(status == 201, "Cadastro fictício de referência confirmado")
            identity = saved["id"]
            path = f"/transactions/{identity}"
            sql("INSERT INTO finance.transactions (type, amount, category_id, movement_date) "
                f"VALUES ('INCOME', 1000.00, {first}, DATE '2025-11-01')")
            # Reaplica a V5 sobre registros anteriores, inclusive um sem chave da V4.
            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            sql("DROP TABLE finance.transaction_requests")
            sql((ROOT / "backend/src/main/resources/db/migration/V5__preserve_transaction_requests.sql").read_text())
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot
                  and request(method="POST", payload=original, key=key) == (201, saved)
                  and sql("SELECT count(*) FROM finance.transaction_requests") == "1",
                  "V5 preserva lançamentos legados e recupera a identidade e o resultado dos cadastros existentes")

            invalid = {
                "type": [None, "", "TRANSFER", "income", 1, [], {}],
                "amount": [None, "", "0", "0.00", "-1.00", "letras", "1.001", "1e3", "NaN", "Infinity", "80,00", 80, 80.01, [], {}],
                "categoryId": [None, 0, -1, 999999999, "1", 1.5, True, [], {}],
                "movementDate": [None, "", "2026-02-31", "2026-02-29", "31/02/2026", "0000-01-01", tomorrow, 20261204, [], {}],
                "description": [123, [], {}],
            }
            for field, values in invalid.items():
                for index, value in enumerate(values, 1):
                    status, error = request(direct, "PUT", path, {**original, field: value})
                    check(status == 400 and field in error.get("fields", {}), f"Edição rejeita {field} inválido, caso {index}")
            for field in ("type", "amount", "categoryId", "movementDate"):
                status, error = request(method="PUT", path=path, payload={k: v for k, v in original.items() if k != field})
                check(status == 400 and field in error["fields"], f"Edição rejeita campo obrigatório ausente: {field}")
            for raw in (b'{"type":', b"null", b"[]"):
                check(request(direct, "PUT", path, raw=raw)[0] == 400, "Edição rejeita corpo incompatível")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Todas as rejeições mantêm integralmente os registros anteriores")
            for method in ("PUT", "DELETE"):
                for invalid_id in ("0", "-1", "999999999"):
                    check(request(method=method, path=f"/transactions/{invalid_id}", payload=original if method == "PUT" else None)[0] == 404,
                          f"{method} de identidade inexistente {invalid_id} retorna 404 sem criar registro")
                for malformed_id in ("abc", "9223372036854775808"):
                    check(request(direct, method, f"/transactions/{malformed_id}", original if method == "PUT" else None)[0] == 400,
                          f"{method} rejeita identidade malformada ou fora do intervalo")

            updated = {"type": "INCOME", "amount": "9007199254740993.01", "categoryId": second,
                       "movementDate": "2025-12-01", "description": "  Café d'água <script>teste</script>  "}
            status, result = request(method="PUT", path=path, payload=updated)
            expected = {**updated, "description": updated["description"].strip(), "id": identity}
            check(status == 200 and result == expected, "Edição corrige todos os campos, preserva identidade e decimal exato, normaliza descrição")
            check(request(path="/transactions?month=11&year=2025")[1][0]["amount"] == "1000.00"
                  and len(request(path="/transactions?month=11&year=2025")[1]) == 1
                  and request(path=f"/transactions?month=12&year=2025&type=INCOME&categoryId={second}")[1] == [{**expected, "categoryName": "Transporte"}],
                  "Data, categoria e tipo corrigidos atualizam imediatamente os filtros do extrato")
            check(request(direct, "POST", payload=original, key=key) == (201, saved)
                  and request(path="/transactions?month=12&year=2025")[1] == [{**expected, "categoryName": "Transporte"}],
                  "Reenvio do cadastro após edição devolve recibo original sem reverter a correção")
            check(request(method="POST", payload={**original, "amount": "81.00"}, key=key)[0] == 409,
                  "Identidade antiga com dados diferentes segue em conflito após a edição")
            check(request(direct, "PUT", path, updated) == (200, expected), "Repetir a mesma edição mantém um único registro com os mesmos dados")

            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            # O erro ocorre depois da mutação SQL e antes do commit, comprovando rollback real.
            sql("CREATE FUNCTION finance.f107_fail() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'f107 injected failure'; END $$; "
                "CREATE TRIGGER f107_fail AFTER UPDATE OR DELETE ON finance.transactions "
                "FOR EACH ROW EXECUTE FUNCTION finance.f107_fail()")
            for method in ("PUT", "DELETE"):
                status, error = request(method=method, path=path, payload=original if method == "PUT" else None)
                check(status == 503 and "message" in error and "f107" not in json.dumps(error),
                      f"Falha injetada após {method} e antes do commit não confirma operação nem expõe detalhes")
                check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot
                      and request(direct)[1] == request()[1],
                      f"Rollback de {method} preserva todos os campos e o registro continua disponível no extrato")
            sql("DROP TRIGGER f107_fail ON finance.transactions")
            # O cadastro também precisa reverter a reserva da identidade caso a confirmação falhe.
            sql("CREATE TRIGGER f107_fail AFTER UPDATE ON finance.transaction_requests "
                "FOR EACH ROW EXECUTE FUNCTION finance.f107_fail()")
            failed_key = str(uuid4())
            check(request(method="POST", payload=original, key=failed_key)[0] == 503
                  and sql(f"SELECT count(*) FROM finance.transaction_requests WHERE request_id = '{failed_key}'") == "0"
                  and sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Falha na confirmação do cadastro reverte tanto o lançamento quanto a reserva da identidade")
            sql("DROP TRIGGER f107_fail ON finance.transaction_requests; DROP FUNCTION finance.f107_fail()")

            run("stop", "database")
            for method in ("PUT", "DELETE"):
                check(request(method=method, path=path, payload=original if method == "PUT" else None)[0] == 503,
                      f"Banco indisponível rejeita {method} sem confirmação falsa")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot,
                  "Após recuperar o banco, edições e exclusões que falharam não alteraram os dados")

            check(request(method="DELETE", path=path) == (204, None), "Exclusão confirmada retorna 204 sem corpo")
            check(request(path="/transactions?month=12&year=2025") == (200, [])
                  and sql(f"SELECT count(*) FROM finance.transactions WHERE id = {identity}") == "0",
                  "Exclusão remove somente o lançamento selecionado e esvazia o recorte correspondente")
            check(request(direct, "DELETE", path)[0] == 404, "Nova exclusão informa registro inexistente sem confirmar outra operação")
            check(request(method="POST", payload=original, key=key) == (201, saved)
                  and sql(f"SELECT count(*) FROM finance.transactions WHERE id = {identity}") == "0",
                  "Reenvio do cadastro após excluir mantém o recibo e não ressuscita a movimentação")
            check(request(direct, "POST", payload={**original, "amount": "81.00"}, key=key)[0] == 409,
                  "Conflito continua protegido após excluir")
            check(request(method="PUT", path=path, payload=original)[0] == 404,
                  "Editar registro excluído não o recria")
            fresh_status, fresh = request(method="POST", payload=original)
            check(fresh_status == 201 and fresh["id"] != identity, "Nova identidade permite cadastrar uma nova movimentação após excluir a anterior")
            check(request(method="PUT", path=f"/transactions/{fresh['id']}", payload={**original, "description": ""})[0] == 200,
                  "Descrição pode ser removida na edição")
            legacy_id = request(path="/transactions?month=11&year=2025&type=INCOME")[1][0]["id"]
            check(request(method="PUT", path=f"/transactions/{legacy_id}", payload={**original, "amount": "0.10", "movementDate": today})[0] == 200,
                  "Registro legado sem chave de cadastro também pode ser editado")
            check(request(method="DELETE", path=f"/transactions/{legacy_id}")[0] == 204,
                  "Registro legado sem chave de cadastro também pode ser excluído")
            snapshot = sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t")
            run("restart", "backend", "frontend", "database")
            wait_ready(direct + "/actuator/health/readiness")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot
                  and request(method="POST", payload=original, key=key) == (201, saved),
                  "Reinício preserva alterações confirmadas, exclusões e recibos de criação")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(sql("SELECT json_agg(t ORDER BY id)::text FROM finance.transactions t") == snapshot
                  and request(method="POST", payload=original, key=key) == (201, saved),
                  "Recriação dos contêineres preserva os resultados sem recriar registros excluídos")
        finally:
            print("Removendo somente contêineres e volume descartáveis de F1-07…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-07/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "PostgreSQL real em Compose isolado, dados fictícios e rollback por triggers; banco principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
