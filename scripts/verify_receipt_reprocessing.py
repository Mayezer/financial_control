"""Verify F2-09 reprocessing, concurrent retries and lost responses with disposable PostgreSQL."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import html
import http.client
import json
import os
import secrets
import subprocess
import tempfile
import time
import uuid
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready
from verify_receipt_uploads import multipart
from verify_receipt_spreadsheets import inspect_workbook

OUTPUT = ROOT / 'docs/tests/F2-09'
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
    project = f'financial-control-f209-test-{os.getpid()}'
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-f209-', suffix='.env') as config:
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

        def clone_interrupted(source, expired=False, missing=False):
            batch_id, attempt_id = str(uuid.uuid4()), str(uuid.uuid4())
            # Copy only approved synthetic documents into a distinct, terminal interrupted batch.
            sql(f"""BEGIN;
                INSERT INTO finance.receipt_batches
                  SELECT '{batch_id}','INTERRUPTED',file_count,total_bytes,
                    now()-interval '{8 if expired else 0} days',now()+interval '{-1 if expired else 7} days'
                  FROM finance.receipt_batches WHERE id='{source}';
                INSERT INTO finance.receipt_originals
                  SELECT gen_random_uuid(),'{batch_id}',position,filename,media_type,size_bytes,sha256,page_count,
                    {'NULL' if missing else 'content'} FROM finance.receipt_originals WHERE batch_id='{source}';
                INSERT INTO finance.receipt_attempts(id,batch_id,status,stage,started_at,finished_at,cause,action)
                  VALUES('{attempt_id}','{batch_id}','INTERRUPTED','READING_VALIDATING',now()-interval '10 seconds',
                    now()-interval '5 seconds','PROCESS_STOPPED','REPROCESS');
                INSERT INTO finance.receipt_attempt_documents(attempt_id,original_id,emission_date,amount,issuer_name)
                  SELECT '{attempt_id}',o.id,d.emission_date,d.amount,d.issuer_name
                  FROM finance.receipt_originals o JOIN finance.receipt_originals src ON src.batch_id='{source}' AND src.position=o.position
                  JOIN finance.receipt_attempt_documents d ON d.original_id=src.id
                  JOIN finance.receipt_attempts a ON a.id=d.attempt_id AND a.status='COMPLETED'
                  WHERE o.batch_id='{batch_id}' AND o.position=1;
                COMMIT;""")
            return batch_id, attempt_id

        success = False
        try:
            print('Compilando e subindo F2-09 em Compose isolado…', flush=True)
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            check(sql('SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank') == '1\n2\n3\n4\n5\n6\n7\n8',
                  'Esquema V1–V8 preservado; reprocessamento não exige migração')
            for service in ('frontend', 'backend', 'database'):
                details = json.loads(subprocess.check_output(['docker', 'inspect', f'{project}-{service}-1'], text=True))[0]
                bindings = [entry for entries in details['NetworkSettings']['Ports'].values() if entries for entry in entries]
                check(not bindings if service == 'database' else bool(bindings) and all(entry['HostIp'] == '127.0.0.1' for entry in bindings),
                      f'{service}: acesso local e banco sem porta publicada')
            _, category, _ = request('POST', '/categories', payload={'name': 'F2-09 fictícia'})
            check(request('POST', '/transactions', payload={'type': 'INCOME', 'amount': '1000.00',
                'categoryId': category['id'], 'movementDate': '2025-11-01', 'description': 'Teste fictício F2-09'},
                headers={'Idempotency-Key': str(uuid.uuid4())})[0] == 201, 'Lançamento fictício anterior confirmado')
            ledger, financial = request(path='/transactions')[1], request(path='/reports/monthly?month=11&year=2025')[1]

            sql("""CREATE FUNCTION finance.f209_fail_publication() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'private-retry-sentinel'; END $$;
                CREATE TRIGGER f209_fail_publication BEFORE UPDATE ON finance.receipt_batches
                FOR EACH ROW WHEN (NEW.status='COMPLETED') EXECUTE FUNCTION finance.f209_fail_publication();""")
            valid_id = upload(['S01', 'S02', 'S03'])
            first = wait_batch(valid_id, lambda b: b['status'] == 'FAILED', 'Falha técnica real de publicação persiste tentativa e todos os originais')
            first_attempt = first['attempts'][0]['id']
            check(first['attempts'][0]['action'] == 'REPROCESS' and first['originalsAvailable'] and first['spreadsheet'] is None,
                  'Falha técnica elegível, sem resultado parcial')
            with ThreadPoolExecutor(max_workers=8) as pool:
                responses = list(pool.map(lambda _: retry(valid_id, first_attempt), range(8)))
            check(all(status in (200, 202) for status, _, _ in responses) and sum(status == 202 for status, _, _ in responses) == 1,
                  'CA-07: oito pedidos paralelos aceitam uma única retomada')
            second = wait_batch(valid_id, lambda b: b['status'] == 'FAILED' and len(b['attempts']) == 2,
                                'Reprocessamento que também falha fica registrado como nova tentativa')
            check(second['attempts'][0] == first['attempts'][0] and second['files'] == first['files']
                  and second['originalsExpireAt'] == first['originalsExpireAt'], 'Histórico anterior, identidades e prazo não são alterados')
            check(second['attempts'][1]['processed'] == 3 and second['attempts'][1]['id'] != first_attempt,
                  'Nova tentativa relê todos os três documentos, inclusive os já validados')
            check(retry(valid_id, first_attempt)[0] == 200 and batch(valid_id) == second,
                  'Repetir pedido antigo após nova falha não cria uma terceira tentativa')
            time.sleep(2)
            check(batch(valid_id) == second, 'Falhas técnicas não são reprocessadas automaticamente')
            check(sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{valid_id}'") == '0',
                  'Duas falhas de publicação não deixam resultado publicado')
            sql('DROP TRIGGER f209_fail_publication ON finance.receipt_batches; DROP FUNCTION finance.f209_fail_publication()')
            source_attempt = second['attempts'][-1]['id']

            # Fail after the queue UPDATE, proving transaction rollback rather than a mocked rejection.
            sql("""CREATE FUNCTION finance.f209_fail_queue() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'private-queue-sentinel'; END $$;
                CREATE TRIGGER f209_fail_queue AFTER UPDATE ON finance.receipt_batches
                FOR EACH ROW WHEN (NEW.status='WAITING') EXECUTE FUNCTION finance.f209_fail_queue();""")
            check(retry(valid_id, source_attempt)[0] == 503 and batch(valid_id) == second,
                  'Falha depois de enfileirar faz rollback integral e não confirma retomada')
            sql('DROP TRIGGER f209_fail_queue ON finance.receipt_batches; DROP FUNCTION finance.f209_fail_queue()')

            # Read only HTTP headers, discard the body after server-side commit, then repeat the same request.
            connection = http.client.HTTPConnection('127.0.0.1', frontend_port, timeout=20)
            connection.request('POST', f'/api/receipt-batches/{valid_id}/reprocess', json.dumps({'attemptId': source_attempt}),
                               {'Content-Type': 'application/json', 'X-Receipt-Reprocess': '1'})
            connection.getresponse()
            connection.close()
            replay = retry(valid_id, source_attempt)
            check(replay[0] == 200 and replay[2]['cache-control'] == 'no-store',
                  'Resposta descartada após commit: repetição consulta a mesma retomada sem duplicar')
            valid = wait_batch(valid_id, lambda b: b['status'] == 'COMPLETED', 'Lote conclui após nova leitura integral e uma publicação')
            check(len(valid['attempts']) == 3 and valid['attempts'][-1]['processed'] == 3
                  and valid['attempts'][:2] == second['attempts'], 'Sucesso mantém as duas falhas anteriores e registra três documentos novos')
            content = download(valid_id)[1]
            digest = hashlib.sha256(content).hexdigest()
            (OUTPUT / 'reprocessed.xlsx').write_bytes(content)
            inspect_workbook(content, expected(['S01', 'S02', 'S03']))
            for observed in [first_attempt, source_attempt, valid['attempts'][-1]['id']]:
                check(retry(valid_id, observed)[1] == valid and download(valid_id)[1] == content,
                      'Lote concluído reaproveita a mesma planilha para qualquer pedido pertencente ao lote')
            check(sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{valid_id}'") == '1'
                  and sql(f"SELECT count(*) FROM finance.receipt_attempts WHERE batch_id='{valid_id}'") == '3',
                  'Um resultado por lote e nenhuma tentativa adicional após conclusão')

            interrupted_id, interrupted_attempt = clone_interrupted(valid_id)
            before_interruption = batch(interrupted_id)
            check(before_interruption['attempts'][0]['processed'] == 1, 'Interrupção persistida preserva leitura parcial anterior')
            check(retry(interrupted_id, interrupted_attempt)[0] == 202, 'Interrupção com originais disponíveis aceita reprocessamento')
            interrupted = wait_batch(interrupted_id, lambda b: b['status'] == 'COMPLETED', 'Retomada de interrupção conclui o lote inteiro')
            check(len(interrupted['attempts']) == 2 and interrupted['attempts'][0] == before_interruption['attempts'][0]
                  and interrupted['attempts'][1]['processed'] == 3, 'Releitura integral não reaproveita apenas os documentos já lidos')
            inspect_workbook(download(interrupted_id)[1], expected(['S01', 'S02', 'S03']))

            failed_id = upload(['S01', 'S07'])
            failed = wait_batch(failed_id, lambda b: b['status'] == 'FAILED', 'Conteúdo sem total falha com indicação do documento/campo')
            status, error, _ = retry(failed_id, failed['attempts'][-1]['id'])
            check(status == 409 and 'novo lote' in error['message'] and batch(failed_id) == failed
                  and download(failed_id)[0] == 409, 'Erro de conteúdo exige novo envio sem tentativa ou planilha adicional')
            expired_id, expired_attempt = clone_interrupted(valid_id, expired=True)
            missing_id, missing_attempt = clone_interrupted(valid_id, missing=True)
            for key, observed in [(expired_id, expired_attempt), (missing_id, missing_attempt)]:
                snapshot = batch(key)
                status, error, _ = retry(key, observed, direct=True)
                check(status == 410 and 'Envie os arquivos novamente' in error['message'] and batch(key) == snapshot,
                      'Originais expirados ou ausentes exigem novo envio também pela API direta')

            status, _, _ = retry(valid_id, first_attempt, headers={'X-Receipt-Reprocess': ''})
            check(status == 403, 'Cabeçalho próprio obrigatório impede formulário externo')
            check(retry(valid_id, failed['attempts'][0]['id'])[0] == 409, 'Tentativa de outro lote é rejeitada')
            check(retry(str(uuid.uuid4()), first_attempt)[0] == 404, 'Lote inexistente retorna 404')
            for payload in ({}, {'attemptId': 'invalid'}, {'attemptId': None}):
                check(request('POST', f'/receipt-batches/{valid_id}/reprocess', payload=payload)[0] == 400,
                      'Identidade de tentativa ausente ou inválida retorna 400')
            check(retry('invalid', first_attempt)[0] == 400, 'Identidade inválida de lote retorna 400')
            cors = request('OPTIONS', f'/receipt-batches/{valid_id}/reprocess', headers={'Origin': 'https://external.invalid',
                           'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'X-Receipt-Reprocess'})
            check('access-control-allow-origin' not in cors[2], 'Reprocessamento não libera CORS para outra origem')

            # Queued batches do not reserve originals. Simulate expiry between accepted queueing and worker claim.
            run('stop', 'backend')
            queued_id, queued_attempt = clone_interrupted(valid_id)
            sql(f"UPDATE finance.receipt_batches SET status='WAITING',upload_confirmed_at=now()-interval '8 days',"
                f"originals_expire_at=now()-interval '1 day' WHERE id='{queued_id}'")
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            time.sleep(2)
            queued = batch(queued_id)
            check(len(queued['attempts']) == 1 and not queued['originalsAvailable']
                  and sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{queued_id}' AND content IS NOT NULL") == '0',
                  'Fila expirada antes da reserva não relê nem protege originais da limpeza')
            # Repeated queued requests also need actionable expiry guidance.
            check(retry(queued_id, queued_attempt)[0] == 410, 'Pedido ainda em espera com originais expirados orienta novo envio')

            sql(f"UPDATE finance.receipt_batches SET upload_confirmed_at=now()-interval '8 days',originals_expire_at=now()-interval '1 day' WHERE id='{valid_id}'")
            valid = batch(valid_id)
            check(not valid['originalsAvailable'] and retry(valid_id, source_attempt)[1] == valid and download(valid_id)[1] == content,
                  'Resultado disponível é reutilizado mesmo com originais expirados')
            sql(f"UPDATE finance.receipt_spreadsheets SET published_at=now()-interval '8 days',expires_at=now()-interval '1 day' WHERE batch_id='{interrupted_id}'")
            expired_result = batch(interrupted_id)
            check(retry(interrupted_id, interrupted_attempt)[0] == 410 and batch(interrupted_id) == expired_result,
                  'Planilha expirada exige novo lote mesmo com originais disponíveis')
            check(sql("SELECT count(*) FROM (SELECT batch_id FROM finance.receipt_attempts WHERE status='PROCESSING' GROUP BY batch_id HAVING count(*)>1) duplicates") == '0',
                  'Índice de reserva preserva no máximo uma tentativa ativa por lote')
            run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180')
            check(batch(valid_id)['attempts'] == valid['attempts'] and retry(valid_id, source_attempt)[1]['spreadsheet'] == valid['spreadsheet']
                  and download(valid_id)[1] == content, 'Após recriar serviços, pedido perdido reutiliza identidades, prazos e bytes confirmados')
            check(request(path='/transactions')[1] == ledger and request(path='/reports/monthly?month=11&year=2025')[1] == financial,
                  'Reprocessamentos, falhas e recriação preservam lançamentos e totais financeiros')
            logs = run('logs', '--no-color', 'backend')
            check('private-retry-sentinel' not in logs and 'private-queue-sentinel' not in logs
                  and all(sample[0] not in logs for sample in samples.values()), 'Logs não expõem nomes de comprovantes nem causas privadas')
            check(hashlib.sha256(config_path.read_bytes()).hexdigest() == personal_hash, 'Configuração pessoal preservada')
            services_after = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
            check(set(services_before).issubset(services_after), 'Todos os serviços preexistentes preservados')

            # Leave an eligible interrupted batch for the owner's manual test.
            review_source = upload(['S01'])
            wait_batch(review_source, lambda b: b['status'] == 'COMPLETED', 'Documento fictício adicional preparado para revisão manual')
            review_id, review_attempt = clone_interrupted(review_source)
            evidence = {'stage': 'F2-09', 'checkedAt': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks': len(RESULTS), 'results': RESULTS, 'project': project,
                        'frontendUrl': f'http://127.0.0.1:{frontend_port}/#receipts',
                        'backendPort': backend_port, 'reviewBatchId': review_id, 'reviewAttemptId': review_attempt,
                        'workbookSha256': digest, 'parallelResponses': [item[0] for item in responses],
                        'completedBatch': batch(valid_id), 'personalConfigUnchanged': True, 'existingServicesPreserved': True}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
            (OUTPUT / 'report.md').write_text('# F2-09 — Reprocessamento\n\n'
                + f"Data: {evidence['checkedAt']}. PostgreSQL: **{len(RESULTS)}/{len(RESULTS)}**.\n\n"
                + '\n'.join('- ' + result for result in RESULTS)
                + '\n\nSomente dados fictícios. Aguardando aprovação dos testes antes do 18º commit/push; 17º commit já feito.\n')
            (OUTPUT / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-09 — Testes</title>'
                '<style>body{font:18px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:24px;color:#18352e}li{margin:8px 0}a{color:#08694a}</style>'
                f'<h1>F2-09 — Reprocessamento</h1><p>{len(RESULTS)}/{len(RESULTS)} verificações passaram.</p>'
                f'<p><a href="{evidence["frontendUrl"]}">Abrir aplicação fictícia para testar Reprocessar</a> · <a href="reprocessed.xlsx" download>Baixar XLSX reprocessado</a></p>'
                f'<p>Lote de revisão: {review_id}. Clique em Reprocessar para reler o comprovante fictício.</p><ul>'
                + ''.join('<li>' + html.escape(result) + '</li>' for result in RESULTS)
                + '</ul><p><a href="evidence.json">Evidência</a> · <a href="report.md">Relatório</a></p>'
                '<p>Testes aguardam aprovação antes do 18º commit/push.</p></html>')
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}; revisão {evidence['frontendUrl']}", flush=True)
        finally:
            if not (args.keep and success):
                run('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    main()
