"""Verify F2-10 crash recovery, unpublished candidates and committed results with disposable PostgreSQL."""

import argparse
from datetime import datetime
import hashlib
import html
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from threading import Event, Thread
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready
from verify_receipt_uploads import multipart
from verify_receipt_spreadsheets import inspect_workbook

OUTPUT = ROOT / 'docs/tests/F2-10'
CORPUS = ROOT / 'docs/tests/F2-01'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep', action='store_true', help='Preserva apenas a instância fictícia para revisão.')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / 'evidence.json').unlink(missing_ok=True)
    manifest = json.loads((CORPUS / 'manifest.json').read_text())
    check(manifest['syntheticOnly'] is True, 'Somente documentos fictícios aprovados')
    cases, samples = {}, {}
    for case in manifest['cases']:
        source = (CORPUS / case['file']).resolve()
        check(source.is_relative_to((CORPUS / 'samples').resolve())
              and hashlib.sha256(source.read_bytes()).hexdigest() == case['sha256'], f"Integridade {case['id']}")
        cases[case['id']] = case
        samples[case['id']] = (source.name, source.read_bytes(), 'application/octet-stream')
    config_path = ROOT / '.vscode/settings.json'
    personal_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()
    services_before = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    project = f'financial-control-f210-test-{os.getpid()}'
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-f210-', suffix='.env') as config:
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

        def request(method='GET', path='/receipt-batches', files=None, payload=None, headers=None, direct=False):
            body, boundary = multipart(files) if files is not None else (None, None)
            request_headers = {'X-Receipt-Upload': '1', 'X-Receipt-Reprocess': '1'}
            if boundary:
                request_headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
            if payload is not None:
                body = json.dumps(payload).encode()
                request_headers['Content-Type'] = 'application/json'
            request_headers.update(headers or {})
            connection = http.client.HTTPConnection('127.0.0.1', backend_port if direct else frontend_port, timeout=20)
            try:
                connection.request(method, '/api' + path, body, request_headers)
                response = connection.getresponse()
                raw, response_headers = response.read(), dict(response.getheaders())
                try:
                    result = json.loads(raw) if raw else None
                except (ValueError, UnicodeDecodeError):
                    result = raw
                return response.status, result, {key.lower(): value for key, value in response_headers.items()}
            finally:
                connection.close()

        def batch(batch_id):
            status, listing, _ = request()
            if status != 200:
                raise AssertionError('Consulta local indisponível')
            return next(item for item in listing['batches'] if item['id'] == batch_id)

        def wait_batch(batch_id, predicate, label):
            deadline = time.monotonic() + 70
            while time.monotonic() < deadline:
                found = batch(batch_id)
                if predicate(found):
                    check(True, label)
                    return found
                time.sleep(.1)
            raise AssertionError(label)

        def upload(ids):
            status, result, _ = request('POST', files=[samples[case] for case in ids])
            check(status == 201 and result['status'] == 'WAITING' and result['spreadsheet'] is None,
                  'Envio confirma originais sem antecipar conclusão ou download')
            return result['id']

        def download(batch_id, direct=False):
            return request(path=f'/receipt-batches/{batch_id}/spreadsheet', direct=direct)

        def retry(batch_id, attempt_id, **kwargs):
            return request('POST', f'/receipt-batches/{batch_id}/reprocess', payload={'attemptId': attempt_id}, **kwargs)

        def expected(ids):
            return [{**cases[key]['expected']['fields'], 'filename': samples[key][0]} for key in ids]

        def restart_after_crash():
            run('kill', '-s', 'SIGKILL', 'backend')
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')

        def slow_ocr():
            run('exec', '-T', '-u', 'root', 'backend', 'sh', '-c',
                'mv /usr/bin/tesseract /usr/bin/tesseract.real; '
                'printf \'#!/bin/sh\nsleep 20\nexec /usr/bin/tesseract.real "$@"\n\' > /usr/bin/tesseract; '
                'chmod 755 /usr/bin/tesseract')

        def restore_ocr():
            run('exec', '-T', '-u', 'root', 'backend', 'mv', '/usr/bin/tesseract.real', '/usr/bin/tesseract')

        def assert_originals(before, after):
            check(after['files'] == before['files'] and after['originalsAvailable']
                  and after['uploadConfirmedAt'] == before['uploadConfirmedAt']
                  and after['originalsExpireAt'] == before['originalsExpireAt'],
                  'Queda preserva identidades, metadados e prazo original do envio confirmado')
            check(sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{after['id']}' "
                      "AND content IS NOT NULL AND encode(sha256(content),'hex')=sha256") == str(len(before['files'])),
                  'Todos os bytes originais continuam íntegros após a queda')

        def assert_interrupted(before, stage):
            after = batch(before['id'])
            previous = before['attempts'][-1]
            current = after['attempts'][-1]
            check(after['status'] == 'INTERRUPTED' and len(after['attempts']) == len(before['attempts'])
                  and current['id'] == previous['id'] and current['status'] == 'INTERRUPTED'
                  and current['cause'] == 'PROCESS_STOPPED' and current['action'] == 'REPROCESS'
                  and current['stage'] == stage and current['originalId'] == previous['originalId']
                  and current['startedAt'] == previous['startedAt'] and current['finishedAt'] is not None
                  and current['processed'] == previous['processed'],
                  f'{stage}: reinício encerra a mesma tentativa com etapa, causa, progresso e horários')
            assert_originals(before, after)
            check(after['spreadsheet'] is None and download(after['id'])[0] == 409
                  and download(after['id'], direct=True)[0] == 409
                  and sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{after['id']}'") == '0',
                  'Resultado não confirmado continua ausente do banco e bloqueado na API direta/proxy')
            return after

        def recover(before, ids):
            attempt = before['attempts'][-1]
            status, queued, _ = retry(before['id'], attempt['id'])
            check(status == 202 and queued['status'] == 'WAITING', 'Um pedido reprocessa a interrupção elegível')
            completed = wait_batch(before['id'], lambda b: b['status'] == 'COMPLETED',
                                   'Nova tentativa relê o lote inteiro e publica uma planilha completa')
            check(completed['attempts'][:-1] == before['attempts'] and len(completed['attempts']) == len(before['attempts']) + 1
                  and completed['attempts'][-1]['id'] != attempt['id']
                  and completed['attempts'][-1]['processed'] == len(ids),
                  'Reprocessamento preserva o histórico interrompido e confere todos os documentos')
            assert_originals(before, completed)
            status, content, _ = download(before['id'])
            check(status == 200 and hashlib.sha256(content).hexdigest() == completed['spreadsheet']['sha256'],
                  'Planilha reprocessada confere com o hash publicado')
            inspect_workbook(content, expected(ids))
            check(sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{before['id']}'") == '1'
                  and retry(before['id'], attempt['id'])[1] == completed and download(before['id'])[1] == content,
                  'Repetir pedido antigo reutiliza a única planilha sem reler ou renovar prazos')
            return completed, content

        success = False
        try:
            print('Compilando e subindo F2-10 em Compose isolado…', flush=True)
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            check(sql('SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank') == '1\n2\n3\n4\n5\n6\n7\n8',
                  'Migrações V1–V8 preservadas; recuperação não altera o schema')
            for service in ('frontend', 'backend', 'database'):
                details = json.loads(subprocess.check_output(['docker', 'inspect', f'{project}-{service}-1'], text=True))[0]
                bindings = [entry for entries in details['NetworkSettings']['Ports'].values() if entries for entry in entries]
                check(not bindings if service == 'database' else bool(bindings) and all(entry['HostIp'] == '127.0.0.1' for entry in bindings),
                      f'{service}: acesso continua local e banco não publica porta')
            _, category, _ = request('POST', '/categories', payload={'name': 'F2-10 fictícia'})
            status, _, _ = request('POST', '/transactions', payload={'type': 'INCOME', 'amount': '1000.00',
                'categoryId': category['id'], 'movementDate': '2025-11-01', 'description': 'Teste fictício F2-10'},
                headers={'Idempotency-Key': '00000000-0000-4000-8000-000000000010'})
            check(status == 201, 'Lançamento fictício anterior às quedas confirmado')
            ledger, financial = request(path='/transactions')[1], request(path='/reports/monthly?month=11&year=2025')[1]

            baseline_id = upload(['S01'])
            baseline = wait_batch(baseline_id, lambda b: b['status'] == 'COMPLETED', 'Planilha anterior às quedas confirmada')
            baseline_content = download(baseline_id)[1]

            slow_ocr()
            reading_id = upload(['S01', 'S02', 'S03'])
            reading = wait_batch(reading_id, lambda b: b['status'] == 'PROCESSING' and b['attempts'][-1]['processed'] == 1
                                 and b['attempts'][-1]['originalId'] == b['files'][1]['id'],
                                 'CA-06: queda preparada após ler o primeiro PDF e durante OCR do segundo')
            check(download(reading_id)[0] == 409, 'Leitura parcial não libera download')
            restart_after_crash()
            restore_ocr()
            interrupted_reading = assert_interrupted(reading, 'READING_VALIDATING')
            run('restart', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            check(batch(reading_id) == interrupted_reading, 'Segundo reinício não cria tentativa nem altera o horário da interrupção')
            recovered_reading, reading_content = recover(interrupted_reading, ['S01', 'S02', 'S03'])
            (OUTPUT / 'recovered-reading.xlsx').write_bytes(reading_content)

            # The trigger runs after candidate bytes and attempt completion are written, before their transaction commits.
            sql("""CREATE FUNCTION finance.f210_hold_publication() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  IF NOT EXISTS (SELECT 1 FROM finance.receipt_spreadsheets WHERE batch_id=NEW.id AND octet_length(content)>0)
                    THEN RAISE EXCEPTION 'candidate-not-generated'; END IF;
                  PERFORM pg_sleep(15); RETURN NEW;
                END $$;
                CREATE TRIGGER f210_hold_publication BEFORE UPDATE ON finance.receipt_batches
                FOR EACH ROW WHEN (NEW.status='COMPLETED') EXECUTE FUNCTION finance.f210_hold_publication();""")
            publishing_id = upload(['S01', 'S04'])
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if sql("SELECT count(*) FROM pg_stat_activity WHERE wait_event='PgSleep' "
                       "AND query LIKE '%UPDATE finance.receipt_batches SET status%'") == '1':
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Publicação não alcançou o checkpoint após gerar o candidato')
            publishing = batch(publishing_id)
            check(publishing['status'] == 'PROCESSING' and publishing['attempts'][-1]['stage'] == 'PUBLISHING'
                  and publishing['attempts'][-1]['processed'] == 2, 'Checkpoint real após gerar/inserir o XLSX e antes do commit')
            check(download(publishing_id)[0] == 409 and download(publishing_id, direct=True)[0] == 409
                  and publishing['spreadsheet'] is None
                  and sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{publishing_id}'") == '0',
                  'Candidato completo ainda não confirmado é invisível a outras conexões')
            restart_after_crash()
            sql('DROP TRIGGER f210_hold_publication ON finance.receipt_batches; DROP FUNCTION finance.f210_hold_publication()')
            interrupted_publishing = assert_interrupted(publishing, 'PUBLISHING')
            recovered_publishing, publishing_content = recover(interrupted_publishing, ['S01', 'S04'])
            (OUTPUT / 'recovered-publication.xlsx').write_bytes(publishing_content)

            # Hold a completed poll at a local intermediary, then crash the app before the client receives any response.
            response_ready, discard_response = Event(), Event()
            held = {}

            class LostResponse(BaseHTTPRequestHandler):
                def do_GET(self):
                    try:
                        held['response'] = request(direct=True)
                    finally:
                        response_ready.set()
                    discard_response.wait(30)
                    self.close_connection = True

                def log_message(self, *arguments):
                    pass

            with HTTPServer(('127.0.0.1', 0), LostResponse) as proxy:
                thread = Thread(target=proxy.handle_request, daemon=True)
                thread.start()
                client = http.client.HTTPConnection('127.0.0.1', proxy.server_port, timeout=30)
                try:
                    client.request('GET', '/api/receipt-batches')
                    check(response_ready.wait(20) and held['response'][0] == 200
                          and next(b for b in held['response'][1]['batches'] if b['id'] == publishing_id) == recovered_publishing,
                          'CA-09: banco confirmou publicação; intermediário reteve a resposta antes da entrega ao cliente')
                    run('kill', '-s', 'SIGKILL', 'backend')
                    discard_response.set()
                    try:
                        client.getresponse()
                        raise AssertionError('Resposta deveria ter sido perdida')
                    except http.client.RemoteDisconnected:
                        check(True, 'Queda real acontece antes de qualquer resposta chegar ao cliente')
                finally:
                    discard_response.set()
                    client.close()
                    thread.join(5)
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            for before, content in ((baseline, baseline_content), (recovered_reading, reading_content), (recovered_publishing, publishing_content)):
                check(batch(before['id']) == before and download(before['id'])[1] == content
                      and download(before['id'], direct=True)[1] == content,
                      'CA-09: reinício mantém lote concluído, mesma tentativa, bytes, hash e prazos')

            run('stop', 'backend')
            with (OUTPUT / 'build-java.log').open('w') as log:
                subprocess.run(['docker', 'build', '--target', 'build', '-t', 'financial-control-f210-tests', str(ROOT / 'backend')],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=900)
            test_container = f'{project}-java'
            try:
                with (OUTPUT / 'recovery-java.log').open('w') as log:
                    subprocess.run(['docker', 'run', '--name', test_container, '--network', f'{project}_database',
                                    '--env-file', config.name, '--env', 'RECEIPT_XLSX_INTEGRATION=1',
                                    'financial-control-f210-tests', 'mvn', '-B', '-ntp', '-o', '-Dtest=ReceiptSpreadsheetIntegrationTest', 'test'],
                                   check=True, stdout=log, stderr=subprocess.STDOUT, timeout=120)
                shutil.rmtree(OUTPUT / 'java', ignore_errors=True)
                subprocess.run(['docker', 'cp', f'{test_container}:/workspace/target/surefire-reports', str(OUTPUT / 'java')],
                               check=True, capture_output=True, timeout=30)
            finally:
                subprocess.run(['docker', 'rm', '-f', test_container], capture_output=True, timeout=30)
            suite = ET.parse(OUTPUT / 'java/TEST-com.financialcontrol.ReceiptSpreadsheetIntegrationTest.xml').getroot()
            java_totals = {key: int(suite.get(key, '0')) for key in ('tests', 'failures', 'errors', 'skipped')}
            check(java_totals['tests'] == 7 and all(java_totals[key] == 0 for key in ('failures', 'errors', 'skipped')),
                  'Java/PostgreSQL 7/7: três etapas abandonadas, publicação tardia, recuperação atômica e resultado confirmado')
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')

            snapshots = [batch(item['id']) for item in (baseline, recovered_reading, recovered_publishing)]
            run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180')
            check([batch(item['id']) for item in snapshots] == snapshots
                  and download(reading_id)[1] == reading_content and download(publishing_id)[1] == publishing_content
                  and download(baseline_id)[1] == baseline_content,
                  'Recriação dos três serviços preserva todos os lotes, histórico e planilhas anteriores')

            # Leave a genuine crash-recovered batch for manual review, without synthesizing its interrupted state.
            slow_ocr()
            review_id = upload(['S01', 'S02'])
            review_active = wait_batch(review_id, lambda b: b['status'] == 'PROCESSING' and b['attempts'][-1]['processed'] == 1
                                      and b['attempts'][-1]['originalId'] == b['files'][1]['id'],
                                      'Lote de revisão alcançou leitura real antes da queda')
            restart_after_crash()
            restore_ocr()
            review = assert_interrupted(review_active, 'READING_VALIDATING')
            check(request(path='/transactions')[1] == ledger and request(path='/reports/monthly?month=11&year=2025')[1] == financial,
                  'Quedas, rollback, reprocessamento e recriação preservam extrato e totais financeiros')
            check(sql("SELECT count(*) FROM finance.receipt_spreadsheets") == '3'
                  and sql("SELECT count(*) FROM finance.receipt_attempts WHERE status='PROCESSING'") == '0',
                  'Somente três resultados confirmados; nenhuma tentativa abandonada permanece ativa')
            logs = run('logs', '--no-color', 'backend')
            check(all(sample[0] not in logs for sample in samples.values())
                  and all(case['expected']['fields']['issuerName'] not in logs for case in cases.values() if case['expected']['fields'])
                  and 'private-recovery-sentinel' not in logs, 'Logs não expõem comprovantes, campos extraídos nem diagnóstico privado')
            check(hashlib.sha256(config_path.read_bytes()).hexdigest() == personal_hash, 'Configuração pessoal preservada')
            services_after = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
            check(set(services_before).issubset(services_after), 'Todos os serviços preexistentes preservados')
            evidence = {'stage': 'F2-10', 'checkedAt': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks': len(RESULTS), 'results': RESULTS, 'project': project, 'java': java_totals,
                        'frontendUrl': f'http://127.0.0.1:{frontend_port}/#receipts', 'backendPort': backend_port,
                        'reviewBatchId': review_id, 'reviewAttemptId': review['attempts'][-1]['id'],
                        'batches': snapshots + [review], 'personalConfigUnchanged': True, 'existingServicesPreserved': True,
                        'crashes': ['READING_VALIDATING', 'PUBLISHING_BEFORE_COMMIT', 'COMPLETED_BEFORE_RESPONSE', 'MANUAL_REVIEW']}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
            (OUTPUT / 'report.md').write_text('# F2-10 — Recuperação após queda\n\n'
                + f"Data: {evidence['checkedAt']}. PostgreSQL: **{len(RESULTS)}/{len(RESULTS)}**; Java/PostgreSQL **7/7**.\n\n"
                + '\n'.join('- ' + result for result in RESULTS)
                + '\n\nCA-09 usa intermediário HTTP local que retém e descarta a resposta de consulta já confirmada; '
                  'o worker publica de forma assíncrona. SIGKILL acontece antes de entregar qualquer resposta ao cliente.\n'
                + '\nSomente dados fictícios. Aguardando aprovação antes do 19º commit/push; 18º commit já feito.\n')
            (OUTPUT / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-10 — Testes</title>'
                '<style>body{font:18px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:24px;color:#18352e}li{margin:8px 0}a{color:#08694a}</style>'
                f'<h1>F2-10 — Recuperação após queda</h1><p>{len(RESULTS)}/{len(RESULTS)} verificações e 7/7 testes Java/PostgreSQL passaram.</p>'
                f'<p><a href="{evidence["frontendUrl"]}">Abrir aplicação fictícia e testar Reprocessar</a></p>'
                f'<p>Lote interrompido por queda real: {review_id}. Use Reprocessar para reler os dois comprovantes.</p>'
                '<p><a href="recovered-reading.xlsx" download>Planilha após queda na leitura</a> · '
                '<a href="recovered-publication.xlsx" download>Planilha após queda na publicação</a></p><ul>'
                + ''.join('<li>' + html.escape(result) + '</li>' for result in RESULTS)
                + '</ul><p><a href="evidence.json">Evidência</a> · <a href="report.md">Relatório</a></p>'
                '<p>Testes aguardam aprovação antes do 19º commit/push.</p></html>')
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}; revisão {evidence['frontendUrl']}", flush=True)
        finally:
            if not (args.keep and success):
                run('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    main()
