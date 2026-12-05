"""Verify F2-08 XLSX contents, atomic publication and retention with disposable PostgreSQL."""

import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import html
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready
from verify_receipt_uploads import multipart

OUTPUT = ROOT / 'docs/tests/F2-08'
CORPUS = ROOT / 'docs/tests/F2-01'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def inspect_workbook(content, expected):
    with ZipFile(io.BytesIO(content)) as archive:
        strings = [''.join(item.itertext()) for item in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
        sheet = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        rows = sheet.findall('s:sheetData/s:row', NS)
        styles = ET.fromstring(archive.read('xl/styles.xml'))
        formats = {item.get('numFmtId'): item.get('formatCode') for item in styles.findall('s:numFmts/s:numFmt', NS)}
        cell_styles = styles.findall('s:cellXfs/s:xf', NS)
        check(len(rows) == len(expected) + 1 and all(len(row) == 4 for row in rows), 'XLSX completo: quatro colunas e uma linha por documento')
        check([strings[int(cell.find('s:v', NS).text)] for cell in rows[0]] == ['Data', 'Valor', 'Nome', 'Arquivo de origem'],
              'Cabeçalhos exatos e na ordem aprovada')
        check(not sheet.findall('.//s:f', NS) and not any('vba' in name.lower() or 'externalLinks/' in name for name in archive.namelist()),
              'Sem fórmulas executáveis, links externos ou macros em nomes e arquivos')
        for row, item in zip(rows[1:], expected):
            day, amount, name, filename = list(row)
            expected_serial = Decimal((date.fromisoformat(item['emissionDate']) - date(1899, 12, 30)).days)
            style = cell_styles[int(day.get('s', '0'))].get('numFmtId')
            check(day.get('t') != 's' and Decimal(day.find('s:v', NS).text) == expected_serial
                  and formats.get(style) == 'dd/mm/yyyy', 'Data tipada preserva exatamente o dia de calendário')
            check(amount.get('t') != 's' and Decimal(amount.find('s:v', NS).text) == Decimal(item['amount']),
                  'Valor numérico preserva os centavos exatos')
            check(name.get('t') == filename.get('t') == 's'
                  and strings[int(name.find('s:v', NS).text)] == item['issuerName']
                  and strings[int(filename.find('s:v', NS).text)] == item['filename'],
                  'Nome e origem são textos literais, com acentos e ordem preservados')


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
    project = f'financial-control-f208-test-{os.getpid()}'
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-f208-', suffix='.env') as config:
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
            request_headers = {'X-Receipt-Upload': '1'}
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

        def expected(ids):
            return [{**cases[key]['expected']['fields'], 'filename': samples[key][0]} for key in ids]

        def seed_legacy(amount='80.00', emission='2025-11-10'):
            batch_id, original_id, attempt_id = (str(uuid.uuid4()) for _ in range(3))
            sql(f"""BEGIN;
                INSERT INTO finance.receipt_batches(id,status,file_count,total_bytes,upload_confirmed_at,originals_expire_at)
                    VALUES('{batch_id}','WAITING',1,1,now()-interval '8 days',now()-interval '1 day');
                INSERT INTO finance.receipt_originals(id,batch_id,position,filename,media_type,size_bytes,sha256,page_count)
                    VALUES('{original_id}','{batch_id}',1,'=nota.pdf','application/pdf',1,repeat('a',64),1);
                INSERT INTO finance.receipt_attempts(id,batch_id,status,stage,started_at,finished_at)
                    VALUES('{attempt_id}','{batch_id}','VALIDATED','AWAITING_PUBLICATION',now()-interval '10 seconds',now());
                INSERT INTO finance.receipt_attempt_documents(attempt_id,original_id,emission_date,amount,issuer_name)
                    VALUES('{attempt_id}','{original_id}','{emission}',{amount},'=SUM(A1:A2)');
                COMMIT;""")
            return batch_id, attempt_id

        success = False
        try:
            print('Compilando e subindo F2-08 em Compose isolado…', flush=True)
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            check(sql('SELECT version FROM flyway_schema_history WHERE success ORDER BY installed_rank') == '1\n2\n3\n4\n5\n6\n7\n8',
                  'Migrações V1–V8 aplicadas uma vez com PostgreSQL real')
            for service in ('frontend', 'backend', 'database'):
                details = json.loads(subprocess.check_output(['docker', 'inspect', f'{project}-{service}-1'], text=True))[0]
                bindings = [entry for entries in details['NetworkSettings']['Ports'].values() if entries for entry in entries]
                check(not bindings if service == 'database' else bool(bindings) and all(entry['HostIp'] == '127.0.0.1' for entry in bindings),
                      f'Acesso {service}: banco interno e interface/API somente no loopback')
            _, category, _ = request('POST', '/categories', payload={'name': 'F2-08 fictícia'})
            status, _, _ = request('POST', '/transactions', payload={'type': 'INCOME', 'amount': '1000.00',
                'categoryId': category['id'], 'movementDate': '2025-11-01', 'description': 'Teste fictício F2-08'},
                headers={'Idempotency-Key': '00000000-0000-4000-8000-000000000008'})
            check(status == 201, 'Lançamento financeiro fictício anterior à exportação confirmado')
            ledger, financial = request(path='/transactions')[1], request(path='/reports/monthly?month=11&year=2025')[1]

            valid_id = upload(['S01', 'S02', 'S03'])
            valid = wait_batch(valid_id, lambda b: b['status'] == 'COMPLETED', 'CA-04: PDF textual, digitalizado e JPG geram um único lote Concluído')
            check(valid['attempts'][0]['status'] == 'COMPLETED' and valid['attempts'][0]['processed'] == 3
                  and valid['spreadsheet']['available'], 'Conclusão registra todos os documentos e resultado disponível')
            published = datetime.fromisoformat(valid['spreadsheet']['publishedAt'].replace('Z', '+00:00'))
            expiry = datetime.fromisoformat(valid['spreadsheet']['expiresAt'].replace('Z', '+00:00'))
            check(expiry - published == timedelta(days=7), 'Planilha tem 168 horas próprias desde a publicação')
            status, content, headers = download(valid_id)
            check(status == 200 and headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                  and headers['cache-control'] == 'no-store' and headers['x-content-type-options'] == 'nosniff'
                  and f'comprovantes-{valid_id}.xlsx' in headers['content-disposition'], 'Download autorizado como attachment XLSX sem cache')
            digest = hashlib.sha256(content).hexdigest()
            check(digest == valid['spreadsheet']['sha256'] and len(content) == valid['spreadsheet']['sizeBytes'], 'Bytes baixados conferem com hash e tamanho persistidos')
            (OUTPUT / 'ca04.xlsx').write_bytes(content)
            inspect_workbook(content, expected(['S01', 'S02', 'S03']))
            check(download(valid_id, direct=True)[1] == content and download(valid_id)[1] == content and batch(valid_id) == valid,
                  'Download direto, por proxy e repetido reutiliza exatamente os mesmos bytes e prazos')
            check(sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{valid_id}'") == '1'
                  and sql(f"SELECT count(*) FROM finance.receipt_attempts WHERE batch_id='{valid_id}'") == '1', 'Consultas e downloads não duplicam tentativa ou planilha')
            check(request(path=f'/receipt-batches/{uuid.uuid4()}/spreadsheet')[0] == 404
                  and request(path='/receipt-batches/invalid/spreadsheet')[0] == 400, 'Backend rejeita lote inexistente e identificador inválido')
            cors = request('OPTIONS', f'/receipt-batches/{valid_id}/spreadsheet', headers={'Origin': 'https://external.invalid', 'Access-Control-Request-Method': 'GET'})
            check('access-control-allow-origin' not in cors[2], 'Download não libera leitura de conteúdo para origem externa')

            failed_id = upload(['S01', 'S02', 'S07'])
            failed = wait_batch(failed_id, lambda b: b['status'] == 'FAILED', 'CA-05: dois válidos e um sem total falham como lote inteiro')
            issue = failed['attempts'][0]['issues'][0]
            check(failed['spreadsheet'] is None and issue['field'] == 'AMOUNT' and issue['code'] == 'MISSING'
                  and issue['originalId'] == failed['files'][2]['id'] and download(failed_id)[0] == 409,
                  'Erro identifica arquivo/campo e não expõe nenhuma planilha parcial')

            sql("""CREATE FUNCTION finance.f208_fail_publication() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'private-publication-sentinel'; END $$;
                CREATE TRIGGER f208_fail_publication BEFORE UPDATE ON finance.receipt_batches
                FOR EACH ROW WHEN (NEW.status='COMPLETED') EXECUTE FUNCTION finance.f208_fail_publication();""")
            publication_id = upload(['S01'])
            publication = wait_batch(publication_id, lambda b: b['status'] == 'FAILED', 'Falha injetada após INSERT da planilha encerra lote como Falhou')
            sql('DROP TRIGGER f208_fail_publication ON finance.receipt_batches; DROP FUNCTION finance.f208_fail_publication()')
            check(publication['attempts'][0]['cause'] == 'XLSX_PUBLICATION_FAILED' and publication['attempts'][0]['stage'] == 'PUBLISHING'
                  and publication['attempts'][0]['action'] == 'REPROCESS' and publication['spreadsheet'] is None,
                  'Falha de publicação registra etapa e causa técnica controladas')
            check(sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{publication_id}'") == '0'
                  and download(publication_id)[0] == 409, 'Rollback remove os bytes inseridos e impede download antes do commit')
            logs = run('logs', '--no-color', 'backend')
            check(f"receipt_attempt={publication['attempts'][0]['id']} stage=PUBLISHING cause=XLSX_PUBLICATION_FAILED" in logs
                  and 'private-publication-sentinel' not in logs, 'Log de publicação identifica tentativa/etapa/causa sem diagnóstico privado')

            sql("""CREATE FUNCTION finance.f208_delay_publication() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM pg_sleep(4); RETURN NEW; END $$;
                CREATE TRIGGER f208_delay_publication BEFORE UPDATE ON finance.receipt_batches
                FOR EACH ROW WHEN (NEW.status='COMPLETED') EXECUTE FUNCTION finance.f208_delay_publication();""")
            delayed_id = upload(['S01'])
            wait_batch(delayed_id, lambda b: b['status'] == 'PROCESSING' and b['attempts'][0]['stage'] == 'PUBLISHING',
                       'Publicação em andamento permanece Em processamento')
            check(download(delayed_id)[0] == 409 and sql(f"SELECT count(*) FROM finance.receipt_spreadsheets WHERE batch_id='{delayed_id}'") == '0',
                  'Outra conexão não vê bytes ainda não confirmados nem libera download')
            wait_batch(delayed_id, lambda b: b['status'] == 'COMPLETED', 'Somente o commit publica resultado e conclusão juntos')
            sql('DROP TRIGGER f208_delay_publication ON finance.receipt_batches; DROP FUNCTION finance.f208_delay_publication()')

            run('stop', 'backend')
            legacy_id, legacy_attempt = seed_legacy()
            precision_id, _ = seed_legacy(amount='10000000000000.01')
            date_id, _ = seed_legacy(emission='1899-12-31')
            print('Executando falha de geração e resultado tardio contra PostgreSQL real…', flush=True)
            with (OUTPUT / 'build-java.log').open('w') as log:
                subprocess.run(['docker', 'build', '--target', 'build', '-t', 'financial-control-f208-tests', str(ROOT / 'backend')],
                               check=True, stdout=log, stderr=subprocess.STDOUT, timeout=900)
            test_container = f'{project}-java'
            try:
                with (OUTPUT / 'publication-java.log').open('w') as log:
                    subprocess.run(['docker', 'run', '--name', test_container, '--network', f'{project}_database',
                                    '--env-file', config.name, '--env', 'RECEIPT_XLSX_INTEGRATION=1',
                                    'financial-control-f208-tests', 'mvn', '-B', '-ntp', '-o', '-Dtest=ReceiptSpreadsheetIntegrationTest', 'test'],
                                   check=True, stdout=log, stderr=subprocess.STDOUT, timeout=120)
                shutil.rmtree(OUTPUT / 'java', ignore_errors=True)
                subprocess.run(['docker', 'cp', f'{test_container}:/workspace/target/surefire-reports', str(OUTPUT / 'java')],
                               check=True, capture_output=True, timeout=30)
            finally:
                subprocess.run(['docker', 'rm', '-f', test_container], capture_output=True, timeout=30)
            check(True, 'Falha real de geração persiste causa sem download; resultado tardio preserva interrupção (Java/PostgreSQL)')
            check('XLSX_GENERATION_FAILED' in (OUTPUT / 'publication-java.log').read_text()
                  and 'private-generation-sentinel' not in (OUTPUT / 'publication-java.log').read_text(),
                  'Falha de geração usa log controlado sem mensagem privada da exceção')
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            legacy = wait_batch(legacy_id, lambda b: b['status'] == 'COMPLETED', 'Migração aproveita leitura validada F2-07 mesmo com originais expirados')
            check(len(legacy['attempts']) == 1 and legacy['attempts'][0]['id'] == legacy_attempt and not legacy['originalsAvailable'],
                  'Publicação da leitura pendente mantém identidade e não relê originais ausentes')
            legacy_content = download(legacy_id)[1]
            inspect_workbook(legacy_content, [{'emissionDate': '2025-11-10', 'amount': '80.00', 'issuerName': '=SUM(A1:A2)', 'filename': '=nota.pdf'}])
            for batch_id, code, field in ((precision_id, 'XLSX_PRECISION', 'AMOUNT'), (date_id, 'XLSX_DATE_RANGE', 'EMISSION_DATE')):
                rejected = wait_batch(batch_id, lambda b: b['status'] == 'FAILED', f'{code}: exportação não altera dados fora do limite XLSX')
                issue = rejected['attempts'][0]['issues'][0]
                check(issue['code'] == code and issue['field'] == field and issue['originalId'] == rejected['files'][0]['id']
                      and rejected['attempts'][0]['action'] == 'NEW_UPLOAD' and download(batch_id)[0] == 409,
                      'Limitação da célula identifica campo/arquivo e impede exportação parcial')

            sql(f"UPDATE finance.receipt_batches SET upload_confirmed_at=now()-interval '8 days', originals_expire_at=now()-interval '1 day' WHERE id='{valid_id}'")
            check(not batch(valid_id)['originalsAvailable'] and download(valid_id)[1] == content,
                  'Originais expirados não invalidam planilha ainda disponível')
            sql(f"UPDATE finance.receipt_spreadsheets SET published_at=now()-interval '8 days',expires_at=now()-interval '1 day' WHERE batch_id='{delayed_id}'")
            expired = batch(delayed_id)
            check(expired['status'] == 'COMPLETED' and not expired['spreadsheet']['available'] and expired['originalsAvailable']
                  and download(delayed_id)[0] == 410, 'Planilha expira logicamente antes da limpeza, independentemente dos originais')
            run('restart', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            check(sql(f"SELECT content IS NULL FROM finance.receipt_spreadsheets WHERE batch_id='{delayed_id}'") == 't'
                  and batch(delayed_id)['spreadsheet'] == expired['spreadsheet'] and download(delayed_id)[0] == 410,
                  'Limpeza remove bytes expirados preservando hash, prazo e histórico')
            check(sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{valid_id}' AND content IS NOT NULL") == '0'
                  and download(valid_id)[1] == content and batch(valid_id)['spreadsheet'] == valid['spreadsheet'],
                  'Limpeza dos originais preserva os bytes e o prazo independente da planilha')
            snapshots = [batch(key) for key in (valid_id, failed_id, publication_id, legacy_id, precision_id, date_id, delayed_id)]
            run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180')
            check([batch(item['id']) for item in snapshots] == snapshots and download(valid_id)[1] == content,
                  'Recriação dos três serviços preserva estados, problemas e a mesma planilha confirmada')
            check(request(path='/transactions')[1] == ledger and request(path='/reports/monthly?month=11&year=2025')[1] == financial,
                  'Exportação, falhas, limpeza e reinícios preservam extrato e relatórios financeiros')
            logs = run('logs', '--no-color', 'backend')
            check('private-publication-sentinel' not in logs and 'private-generation-sentinel' not in logs
                  and all(sample[0] not in logs for sample in samples.values()), 'Logs excluem diagnósticos internos e nomes de comprovantes')
            check(hashlib.sha256(config_path.read_bytes()).hexdigest() == personal_hash, 'Configuração pessoal do editor preservada')
            services_after = subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()
            check(set(services_before).issubset(services_after), 'Todos os serviços preexistentes preservados')
            evidence = {'stage': 'F2-08', 'checkedAt': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks': len(RESULTS), 'results': RESULTS, 'project': project,
                        'frontendUrl': f'http://127.0.0.1:{frontend_port}/#receipts', 'batches': snapshots,
                        'workbookSha256': digest, 'personalConfigUnchanged': True, 'existingServicesPreserved': True}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
            (OUTPUT / 'report.md').write_text('# F2-08 — Geração, publicação e download\n\n'
                + f"Data: {evidence['checkedAt']}. PostgreSQL/XLSX: **{len(RESULTS)}/{len(RESULTS)}**.\n\n"
                + '\n'.join('- ' + result for result in RESULTS)
                + '\n\nSomente dados fictícios. Aguardando aprovação dos testes antes do 17º commit/push; 16º commit já feito.\n')
            (OUTPUT / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-08 — Testes</title>'
                '<style>body{font:18px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:24px;color:#18352e}li{margin:8px 0}a{color:#08694a}</style>'
                f'<h1>F2-08 — Geração, publicação e download</h1><p>{len(RESULTS)}/{len(RESULTS)} verificações passaram.</p>'
                f'<p><a href="{evidence["frontendUrl"]}">Abrir aplicação fictícia para revisão</a> · <a href="ca04.xlsx" download>Baixar XLSX do CA-04</a></p><ul>'
                + ''.join('<li>' + html.escape(result) + '</li>' for result in RESULTS)
                + '</ul><p><a href="evidence.json">Evidência</a> · <a href="report.md">Relatório</a></p>'
                '<p>Testes aguardam aprovação antes do 17º commit/push. Nenhum dado pessoal foi usado.</p></html>')
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}; revisão {evidence['frontendUrl']}", flush=True)
        finally:
            if not (args.keep and success):
                run('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    main()
