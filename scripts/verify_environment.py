"""Verifica F1-02 em um projeto Compose isolado, com banco descartável."""

import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parent.parent
PROJECT = f"financial-control-f102-test-{os.getpid()}"
RESULTS = []
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(condition, description):
    if not condition:
        raise AssertionError(description)
    RESULTS.append(description)
    print(f"PASSOU: {description}", flush=True)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(url):
    try:
        with OPENER.open(url, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def wait_ready(url):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            status, body = request(url)
            if status == 200 and json.loads(body)["status"] == "UP":
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise AssertionError("API não recuperou a conexão em 90 segundos")


def main():
    frontend_port = free_port()
    backend_port = free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    with tempfile.NamedTemporaryFile(mode="w", prefix="financial-control-test-", suffix=".env") as config:
        config.write(
            "POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n"
            f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n"
            f"FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n"
        )
        config.flush()
        compose = ["docker", "compose", "--project-directory", str(ROOT),
                   "--env-file", config.name, "-p", PROJECT]

        def run(*args):
            try:
                return subprocess.run([*compose, *args], check=True, text=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()
            except subprocess.CalledProcessError as error:
                raise RuntimeError(error.stderr[-6000:]) from None

        def sql(statement):
            return run("exec", "-T", "database", "psql", "-U", "financial_control_test",
                       "-d", "financial_control_test", "-v", "ON_ERROR_STOP=1", "-Atc", statement)

        api_url = f"http://127.0.0.1:{backend_port}/api/actuator/health/readiness"
        proxy_url = f"http://127.0.0.1:{frontend_port}/api/actuator/health/readiness"
        try:
            print("Subindo ambiente isolado do zero…", flush=True)
            run("up", "--build", "-d", "--wait", "--wait-timeout", "180")
            check(request(api_url)[0] == 200 and json.loads(request(api_url)[1])["status"] == "UP",
                  "API local responde sem login e confirma conexão real com PostgreSQL")
            check(json.loads(request(proxy_url)[1])["status"] == "UP",
                  "Interface encaminha a verificação à API no mesmo endereço de origem")
            status, html = request(f"http://127.0.0.1:{frontend_port}/")
            check(status == 200 and "<app-root>" in html and "main-" in html,
                  "Interface Angular compilada é servida localmente")
            stylesheet = re.search(r'<link rel="stylesheet" href="([^"]+)"[^>]*>', html)
            check(stylesheet is not None and 'media="print"' not in stylesheet.group(0)
                  and request(f"http://127.0.0.1:{frontend_port}/{stylesheet.group(1)}")[0] == 200,
                  "Estilos carregam diretamente sem script inline bloqueado pela política de segurança")
            check(sql("SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank") == "1\n2\n3\n4\n5\n6\n7\n8"
                  and sql("SELECT count(*) FROM information_schema.schemata WHERE schema_name='finance'") == "1",
                  "Migrações V1/V2/V3/V4/V5/V6/V7/V8 aplicadas uma vez e schema financeiro criado")

            for service in ("frontend", "backend", "database"):
                container_id = run("ps", "-q", service)
                details = json.loads(subprocess.check_output(["docker", "inspect", container_id], text=True))[0]
                bindings = {port: values for port, values in details["NetworkSettings"]["Ports"].items()
                            if values}
                check(details["Config"]["User"].split(":")[0] not in ("", "0", "root"),
                      f"{service}: processo principal executa sem usuário root")
                if service == "database":
                    check(not bindings, "PostgreSQL não publica portas no host")
                    network_id, = details["NetworkSettings"]["Networks"]
                    network = json.loads(subprocess.check_output(
                        ["docker", "network", "inspect", network_id], text=True))[0]
                    check(network["Internal"], "PostgreSQL conectado somente a uma rede interna")
                    check(any(mount["Type"] == "volume" and mount["Destination"] == "/var/lib/postgresql"
                              for mount in details["Mounts"]), "PostgreSQL utiliza volume persistente no caminho da versão 18")
                else:
                    check(bool(bindings) and all(binding["HostIp"] == "127.0.0.1"
                          for ports in bindings.values() for binding in ports),
                          f"{service}: todas as portas publicadas usam somente 127.0.0.1")

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 80))
                host_address = probe.getsockname()[0]
            check(not host_address.startswith("127."), "Interface de rede não loopback identificada para a tentativa de acesso")
            for port in (frontend_port, backend_port):
                with socket.socket() as probe:
                    probe.settimeout(3)
                    check(probe.connect_ex((host_address, port)) != 0,
                          f"Acesso pela interface de rede não loopback à porta {port} é recusado")

            marker = secrets.token_hex(16)
            sql("CREATE TABLE finance.f102_persistence_probe (marker text PRIMARY KEY)")
            sql(f"INSERT INTO finance.f102_persistence_probe VALUES ('{marker}')")
            print("Reiniciando os três serviços…", flush=True)
            run("restart")
            wait_ready(api_url)
            wait_ready(proxy_url)
            check(sql("SELECT marker FROM finance.f102_persistence_probe") == marker,
                  "Dados fictícios preservados após reiniciar os três serviços")
            print("Recriando contêineres e preservando o volume…", flush=True)
            run("up", "-d", "--force-recreate", "--wait", "--wait-timeout", "180")
            check(sql("SELECT marker FROM finance.f102_persistence_probe") == marker
                  and sql("SELECT count(*) FROM flyway_schema_history WHERE version='1' AND success") == "1",
                  "Dados e histórico de migração preservados após recriar todos os contêineres")

            print("Simulando indisponibilidade do banco…", flush=True)
            run("stop", "database")
            check(request(api_url)[0] == 503 and json.loads(request(proxy_url)[1])["status"] == "DOWN",
                  "API e proxy informam indisponibilidade real do banco")
            run("start", "database")
            wait_ready(api_url)
            wait_ready(proxy_url)
            check(sql("SELECT marker FROM finance.f102_persistence_probe") == marker,
                  "Conexão recuperada sem perda dos dados após a falha do banco")
        finally:
            print("Removendo somente os contêineres e volume descartáveis desta verificação…", flush=True)
            run("down", "--volumes", "--remove-orphans")
    print(f"\n{len(RESULTS)} verificações passaram. Ambiente principal preservado.", flush=True)


if __name__ == "__main__":
    main()

