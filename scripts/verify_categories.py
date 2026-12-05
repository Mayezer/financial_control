"""Verifica F1-03 com API real e PostgreSQL descartável, sem alterar dados pessoais."""

from datetime import datetime
import json
import os
import secrets
import subprocess
import tempfile
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from verify_environment import OPENER, RESULTS, ROOT, check, free_port, wait_ready


def main():
    project = f"financial-control-f103-test-{os.getpid()}"
    frontend_port, backend_port = free_port(), free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    direct = f"http://127.0.0.1:{backend_port}/api"
    proxy = f"http://127.0.0.1:{frontend_port}/api"

    def request(base, method="GET", path="/categories", payload=None, raw=None):
        data = raw if raw is not None else json.dumps(payload).encode() if method in ("POST", "PUT") else None
        query = urllib.request.Request(base + path, data=data, method=method,
                                       headers={"Content-Type": "application/json"})
        try:
            response = OPENER.open(query, timeout=15)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None

    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-f103-", suffix=".env") as config:
        config.write("POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n"
                     f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n"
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
            print("Compilando e subindo F1-03 em ambiente isolado…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(request(direct) == (200, []), "Banco novo inicia sem categorias pela API direta")
            check(request(proxy) == (200, []), "Lista para seleção de lançamentos disponível pelo proxy da interface")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8",
                  "Flyway aplica V1, V2, V3, V4 e V5 uma vez em banco vazio")

            status, created = request(proxy, "POST", payload={"name": "  Alimentação  "})
            check(status == 201 and isinstance(created["id"], int) and created["name"] == "Alimentação",
                  "Primeira categoria criada com identidade e nome sem espaços nas extremidades")
            category_id = created["id"]
            check(sql(f"SELECT id || ':' || name FROM finance.categories WHERE id = {category_id}") ==
                  f"{category_id}:Alimentação", "Criação confirmada no PostgreSQL real")
            check(request(direct) == (200, [created]), "Primeira categoria aparece na lista compartilhada")

            status, renamed = request(direct, "PUT", f"/categories/{category_id}", {"name": "Mercado"})
            check(status == 200 and renamed == {"id": category_id, "name": "Mercado"},
                  "Renomeação preserva a identidade da categoria")
            check(request(proxy) == (200, [renamed]) and sql("SELECT count(*) FROM finance.categories") == "1",
                  "Lista reflete o novo nome sem criar outra categoria")

            invalid = [{}, {"name": None}, {"name": ""}, {"name": "   "}, {"name": "\t\n"},
                       {"name": "\u00a0\u2003\ufeff"}, {"name": 123}, {"name": []}, {"name": {}}]
            for index, payload in enumerate(invalid, start=1):
                for method, path in (("POST", "/categories"), ("PUT", f"/categories/{category_id}")):
                    status, error = request(direct, method, path, payload)
                    check(status == 400 and error.get("field") == "name",
                          f"Validação de nome pela API: caso {index}, {method}, HTTP 400 com campo name")
            for raw in (b'{"name":', b"null", b"[]"):
                status, error = request(direct, "POST", raw=raw)
                check(status == 400 and error.get("field") == "name", "JSON inválido ou corpo incompatível rejeitado")
            check(request(proxy) == (200, [renamed]) and sql("SELECT count(*) FROM finance.categories") == "1",
                  "Criações e renomeações rejeitadas preservam os dados anteriores")

            status, _ = request(direct, "PUT", "/categories/9223372036854775807", {"name": "Inexistente"})
            check(status == 404 and sql("SELECT count(*) FROM finance.categories") == "1",
                  "Categoria inexistente retorna HTTP 404 sem criar registro")
            check(request(direct, "DELETE", f"/categories/{category_id}")[0] == 405,
                  "Exclusão de categorias não é exposta nesta etapa")

            special_name = "Café d'água <script>alert('teste')</script>"
            status, special = request(proxy, "POST", payload={"name": special_name})
            check(status == 201 and special["name"] == special_name,
                  "Apóstrofos e marcação armazenados como texto por consulta parametrizada")
            expected = request(direct)[1]
            check(len(expected) == 2 and renamed in expected and special in expected,
                  "Lista mantém múltiplas categorias com suas identidades")

            print("Verificando persistência após reinício e recriação…", flush=True)
            run("restart", "database", "backend", "frontend")
            wait_ready(direct + "/actuator/health/readiness")
            wait_ready(proxy + "/actuator/health/readiness")
            check(request(proxy) == (200, expected), "Nomes e identificadores persistem após reiniciar os serviços")
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(request(direct) == (200, expected) and
                  sql("SELECT count(*) FROM flyway_schema_history WHERE version='2' AND success") == "1",
                  "Recriação preserva categorias e não reaplica a migração V2")

            print("Verificando falha e recuperação do banco…", flush=True)
            run("stop", "database")
            status, error = request(direct)
            check(status == 503 and "message" in error and "jdbc" not in json.dumps(error).lower(),
                  "Falha do banco retorna HTTP 503 com mensagem sem detalhes internos")
            check(request(proxy, "PUT", f"/categories/{category_id}", {"name": "Não confirmado"})[0] == 503,
                  "Renomeação durante indisponibilidade não é confirmada")
            check(request(direct, "POST", payload={"name": "Não criada"})[0] == 503,
                  "Criação durante indisponibilidade não é confirmada")
            run("start", "database")
            wait_ready(direct + "/actuator/health/readiness")
            wait_ready(proxy + "/actuator/health/readiness")
            check(request(proxy) == (200, expected), "Recuperação mantém os dados anteriores às operações que falharam")
        finally:
            print("Removendo somente contêineres e volume de F1-03…", flush=True)
            run("down", "--volumes", "--remove-orphans")

    evidence = ROOT / "docs/tests/F1-03/evidence.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps({
        "checked_at": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "passed": len(RESULTS), "checks": RESULTS,
        "scope": "Projeto Compose isolado com PostgreSQL real e dados fictícios; ambiente principal preservado.",
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"\n{len(RESULTS)} verificações passaram. Evidência: {evidence.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
