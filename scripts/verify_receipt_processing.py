"""Verify F2-07 with PostgreSQL, real readers and controlled failures in disposable containers."""

import argparse
from datetime import datetime
import hashlib
import html
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready
from verify_receipt_uploads import multipart

OUTPUT = ROOT / 'docs/tests/F2-07'
CORPUS = ROOT / 'docs/tests/F2-01'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep', action='store_true', help='Preserva a instância fictícia para revisão no navegador.')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / 'evidence.json').unlink(missing_ok=True)
    manifest = json.loads((CORPUS / 'manifest.json').read_text())
    check(manifest['syntheticOnly'] is True, 'Somente corpus fictício aprovado')
    samples = {}
    for case in manifest['cases']:
        path = (CORPUS / case['file']).resolve()
        check(path.is_relative_to((CORPUS / 'samples').resolve())
              and hashlib.sha256(path.read_bytes()).hexdigest() == case['sha256'], f"Integridade {case['id']}")
        samples[case['id']] = (path.name, path.read_bytes(), 'application/octet-stream')
    personal_hash = hashlib.sha256((ROOT / '.vscode/settings.json').read_bytes()).hexdigest()
    services_before = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
    frontend_port, backend_port = free_port(), free_port()
    while backend_port == frontend_port:
        backend_port = free_port()
    project = f'financial-control-f207-test-{os.getpid()}'
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-f207-', suffix='.env') as config:
        config.write('POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n'
                     f'POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\nAPP_TIME_ZONE=America/Sao_Paulo\n'
                     f'FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n')
        config.flush()
        compose = ['docker', 'compose', '--project-directory', str(ROOT), '--env-file', config.name, '-p', project]

        def run(*arguments):
            result = subprocess.run([*compose, *arguments], capture_output=True, text=True, timeout=900)
            if arguments[:1] == ('up',) and '--build' in arguments:
                (OUTPUT / 'compose-build.log').write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError(result.stderr[-3000:])
            return result.stdout.strip()

        def sql(statement):
            return run('exec', '-T', 'database', 'psql', '-U', 'financial_control_test', '-d', 'financial_control_test',
                       '-v', 'ON_ERROR_STOP=1', '-Atc', statement)

        def request(method='GET', path='/receipt-batches', files=None, payload=None, headers=None):
            body, boundary = multipart(files) if files is not None else (None, None)
            request_headers = {'X-Receipt-Upload': '1'}
            if boundary:
                request_headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
            if payload is not None:
                body = json.dumps(payload).encode()
                request_headers['Content-Type'] = 'application/json'
            request_headers.update(headers or {})
            connection = http.client.HTTPConnection('127.0.0.1', frontend_port, timeout=20)
            try:
                connection.request(method, '/api' + path, body, request_headers)
                response = connection.getresponse()
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
            finally:
                connection.close()

        def batch(batch_id):
            status, result = request()
            check(status == 200, 'Consulta de lotes confirma acesso local')
            return next(item for item in result['batches'] if item['id'] == batch_id)

        def wait_batch(batch_id, predicate, label):
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                status, result = request()
                if status == 200:
                    found = next(item for item in result['batches'] if item['id'] == batch_id)
                    if predicate(found):
                        check(True, label)
                        return found
                time.sleep(.2)
            raise AssertionError(label)

        def upload(ids):
            status, result = request('POST', files=[samples[case] for case in ids])
            check(status == 201 and result['status'] == 'WAITING' and result['attempts'] == [],
                  'Envio completo começa Aguardando sem inventar tentativa antes do commit')
            return result['id']

        def terminal(item):
            return bool(item['attempts']) and item['attempts'][-1]['status'] != 'PROCESSING'

        def wrapper(script):
            run('exec', '-T', '-u', 'root', 'backend', 'sh', '-c',
                "test -f /usr/bin/tesseract.real || mv /usr/bin/tesseract /usr/bin/tesseract.real; "
                + "printf '%s' " + "'" + script.replace("'", "'\"'\"'") + "' > /usr/bin/tesseract; chmod 755 /usr/bin/tesseract")

        def restore():
            run('exec', '-T', '-u', 'root', 'backend', 'sh', '-c', 'mv /usr/bin/tesseract.real /usr/bin/tesseract')

        success = False
        try:
            print('Compilando e subindo F2-07 em Compose isolado…', flush=True)
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            check(sql('SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank') == '1\n2\n3\n4\n5\n6\n7',
                  'Migrações V1–V7 aplicadas uma vez com PostgreSQL real')
            bindings = json.loads(subprocess.check_output(['docker', 'inspect', f'{project}-frontend-1'], text=True))[0]['NetworkSettings']['Ports']
            check(all(binding['HostIp'] == '127.0.0.1' for entries in bindings.values() if entries for binding in entries),
                  'Instância fictícia restrita ao loopback')
            status, category = request('POST', '/categories', payload={'name': 'F2-07 fictícia'})
            status, transaction = request('POST', '/transactions', payload={'type': 'INCOME', 'amount': '1000.00',
                'categoryId': category['id'], 'movementDate': '2025-11-01', 'description': 'F2-07 fictício'},
                headers={'Idempotency-Key': '00000000-0000-4000-8000-000000000007'})
            check(status == 201, 'Movimentação fictícia anterior ao processamento confirmada')
            ledger = request(path='/transactions')[1]
            financial = request(path='/reports/monthly?month=11&year=2025')[1]

            wrapper('#!/bin/sh\nsleep 6\nexec /usr/bin/tesseract.real "$@"\n')
            valid_id = upload(['S01', 'S02', 'S04'])
            processing = wait_batch(valid_id, lambda b: b['status'] == 'PROCESSING' and b['attempts'][0]['processed'] == 1,
                                    'Andamento real visível durante OCR: um documento conferido, próximo em leitura')
            attempt = processing['attempts'][0]
            check(attempt['stage'] == 'READING_VALIDATING' and attempt['originalId'] == processing['files'][1]['id'],
                  'Tentativa tem UUID, etapa e referência exata ao documento em leitura')
            try:
                sql(f"INSERT INTO finance.receipt_attempts(id,batch_id,status,stage,started_at) VALUES (gen_random_uuid(),'{valid_id}','PROCESSING','READING_VALIDATING',now())")
                raise AssertionError('Segunda tentativa ativa aceita')
            except RuntimeError:
                check(True, 'Índice PostgreSQL recusa segunda tentativa ativa do mesmo lote')
            valid = wait_batch(valid_id, terminal, 'Leitura dos três formatos termina com resultados persistidos')
            restore()
            check(valid['status'] == 'WAITING' and valid['attempts'][0]['status'] == 'VALIDATED'
                  and valid['attempts'][0]['stage'] == 'AWAITING_PUBLICATION' and valid['attempts'][0]['processed'] == 3,
                  'Leitura válida aguarda publicação sem marcar Concluído')
            check(sql(f"SELECT count(*) FROM finance.receipt_attempt_documents WHERE attempt_id='{attempt['id']}' AND emission_date IS NOT NULL AND amount > 0 AND issuer_name IS NOT NULL") == '3',
                  'Três conjuntos de campos tipados e exatos persistidos internamente')
            check('issuerName' not in json.dumps(valid) and 'emissionDate' not in json.dumps(valid) and 'content' not in json.dumps(valid),
                  'Listagem não expõe campos extraídos nem bytes dos originais')
            time.sleep(2)
            check(batch(valid_id) == valid, 'Nova consulta não cria tentativa duplicada nem altera resultado validado')

            failed_id = upload(['S01', 'S07'])
            failed = wait_batch(failed_id, terminal, 'Lote com total ausente termina Falhou')
            issue = failed['attempts'][0]['issues'][0]
            check(failed['status'] == 'FAILED' and failed['attempts'][0]['action'] == 'NEW_UPLOAD'
                  and issue['originalId'] == failed['files'][1]['id'] and issue['field'] == 'AMOUNT' and issue['code'] == 'MISSING',
                  'Falha identifica segundo arquivo, campo Valor total ausente e novo envio')

            wrapper('#!/bin/sh\necho diagnostic-private-sentinel >&2\nexit 42\n')
            technical_id = upload(['S04'])
            technical = wait_batch(technical_id, terminal, 'Erro real de subprocesso encerra tentativa como Falhou')
            restore()
            check(technical['status'] == 'FAILED' and technical['attempts'][0]['action'] == 'REPROCESS'
                  and technical['attempts'][0]['issues'][0]['code'] == 'OCR_FAILED',
                  'Falha técnica preserva código controlado e orientação de reprocessamento')
            logs = run('logs', '--no-color', 'backend')
            marker = technical['attempts'][0]['id']
            check(f'receipt_attempt={marker} stage=READING_VALIDATING original={technical["files"][0]["id"]} cause=OCR_FAILED' in logs,
                  'Log técnico associa UUID da tentativa/documento, etapa e causa')
            check('diagnostic-private-sentinel' not in logs and all(sample[0] not in logs for sample in samples.values())
                  and all(case['expected']['fields']['issuerName'] not in logs for case in manifest['cases'] if case['expected']['fields']),
                  'Logs não contêm diagnósticos do processo, nomes de arquivos ou emissores extraídos')

            sql("""CREATE FUNCTION finance.f207_fail_result() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'private-persistence-sentinel'; END $$;
                CREATE TRIGGER f207_fail_result BEFORE INSERT ON finance.receipt_attempt_documents
                FOR EACH ROW EXECUTE FUNCTION finance.f207_fail_result();""")
            rollback_id = upload(['S01'])
            rollback = wait_batch(rollback_id, terminal, 'Falha antes do commit do resultado termina Falhou')
            sql('DROP TRIGGER f207_fail_result ON finance.receipt_attempt_documents; DROP FUNCTION finance.f207_fail_result()')
            check(rollback['status'] == 'FAILED' and rollback['attempts'][0]['cause'] == 'PROCESSING_FAILED'
                  and rollback['attempts'][0]['action'] == 'REPROCESS' and rollback['attempts'][0]['processed'] == 0,
                  'Resultado não confirmado é revertido; causa técnica e orientação ficam persistidas')
            check('private-persistence-sentinel' not in run('logs', '--no-color', 'backend'),
                  'Exceção de persistência não expõe mensagem interna nos logs')

            wrapper('#!/bin/sh\nexec sleep 25\n')
            interrupted_id = upload(['S02'])
            interrupted_active = wait_batch(interrupted_id, lambda b: b['status'] == 'PROCESSING' and b['attempts'][0]['originalId'] is not None,
                                            'Ponto de interrupção alcançado durante leitura real')
            sql(f"UPDATE finance.receipt_batches SET upload_confirmed_at=now()-interval '8 days', originals_expire_at=now()-interval '1 day' WHERE id='{interrupted_id}'")
            check(not batch(interrupted_id)['originalsAvailable']
                  and sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{interrupted_id}' AND content IS NOT NULL") == '1',
                  'Expiração lógica não remove original reservado pela tentativa em leitura')
            run('kill', '-s', 'SIGKILL', 'backend')
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            interrupted = wait_batch(interrupted_id, lambda b: b['status'] == 'INTERRUPTED', 'Reinício identifica tentativa abandonada como Interrompido')
            restore()
            check(interrupted['attempts'][0]['id'] == interrupted_active['attempts'][0]['id']
                  and interrupted['attempts'][0]['cause'] == 'PROCESS_STOPPED' and interrupted['attempts'][0]['finishedAt'] is not None,
                  'Interrupção encerra a mesma identidade com causa e horário persistidos')
            check(sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{interrupted_id}' AND content IS NOT NULL") == '0',
                  'Recuperação libera a reserva antes da limpeza de inicialização')
            run('restart', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            check(sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{interrupted_id}' AND content IS NOT NULL") == '0',
                  'Originais expirados sem reserva são removidos, preservando histórico e metadados')
            check(batch(valid_id) == valid and batch(failed_id) == failed and batch(technical_id) == technical,
                  'Reinícios preservam tentativas anteriores, resultados, problemas e prazos')
            check(request(path='/transactions')[1] == ledger and request(path='/reports/monthly?month=11&year=2025')[1] == financial,
                  'Processamento, falhas e reinícios preservam extrato e relatório financeiro')
            check(sql("SELECT count(*) FROM finance.receipt_batches WHERE status='COMPLETED'") == '0',
                  'Nenhum lote é Concluído antes da publicação XLSX em F2-08')
            check(hashlib.sha256((ROOT / '.vscode/settings.json').read_bytes()).hexdigest() == personal_hash,
                  'Configuração pessoal preservada')
            services_after = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
            check(set(services_before).issubset(services_after), 'Serviços existentes preservados')
            snapshots = [batch(key) for key in (valid_id, failed_id, technical_id, interrupted_id)]
            evidence = {'stage': 'F2-07', 'checkedAt': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks': len(RESULTS), 'results': RESULTS, 'project': project,
                        'frontendUrl': f'http://127.0.0.1:{frontend_port}/#receipts', 'batches': snapshots,
                        'personalConfigUnchanged': True, 'existingServicesPreserved': True}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
            (OUTPUT / 'report.md').write_text('# F2-07 — Tentativas e andamento\n\n'
                + f"Data: {evidence['checkedAt']}. PostgreSQL: **{len(RESULTS)}/{len(RESULTS)}**.\n\n"
                + '\n'.join('- ' + result for result in RESULTS)
                + '\n\nSomente dados fictícios. Aguardando aprovação antes do 16º commit/push; 15º commit já feito.\n')
            (OUTPUT / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-07 — Testes</title>'
                '<style>body{font:18px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:24px;color:#18352e}li{margin:8px 0}</style>'
                f'<h1>F2-07 — Tentativas e andamento</h1><p>{len(RESULTS)}/{len(RESULTS)} verificações PostgreSQL passaram.</p>'
                f'<p><a href="{evidence["frontendUrl"]}">Abrir aplicação fictícia para revisão</a></p><ul>'
                + ''.join('<li>' + html.escape(result) + '</li>' for result in RESULTS)
                + '</ul><p><a href="evidence.json">Evidência</a> · <a href="report.md">Relatório</a></p>'
                '<p>Leitura válida aguarda F2-08; nenhum download publicado. Testes aguardam aprovação antes do 16º commit/push.</p></html>')
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}; revisão {evidence['frontendUrl']}", flush=True)
        finally:
            if not (args.keep and success):
                run('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    main()
