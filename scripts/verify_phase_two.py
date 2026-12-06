"""Verify F2-11 acceptance and phase-two regressions using only synthetic receipts."""

import argparse
from datetime import date, datetime, timedelta
import hashlib
import html
import http.client
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready
from verify_receipt_spreadsheets import inspect_workbook
from verify_receipt_uploads import multipart
from verify_receipt_validation import FIELDS

OUTPUT = ROOT / 'docs/tests/F2-11'
CORPUS = ROOT / 'docs/tests/F2-01'


def future_receipt(day):
    # A separate live-calendar fixture leaves every approved reference byte unchanged.
    lines = ['RECIBO FICTICIO', 'Emissor: Mercado Aurora',
             f'Data de emiss\u00e3o: {day:%d/%m/%Y}', 'Total pago: R$ 80,00']
    stream = ('BT /F1 18 Tf 50 750 Td ' + ' 0 -35 Td '.join(f'({line}) Tj' for line in lines) + ' ET').encode('cp1252')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
               f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream']
    content, offsets = b'%PDF-1.4\n', [0]
    for index, item in enumerate(objects, 1):
        offsets.append(len(content))
        content += f'{index} 0 obj\n'.encode() + item + b'\nendobj\n'
    xref = len(content)
    content += f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode()
    content += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets[1:])
    return content + f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep', action='store_true', help='Keep the isolated synthetic instance for browser review.')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename in ('evidence.json', 'report.md', 'index.html'):
        (OUTPUT / filename).unlink(missing_ok=True)
    manifest = json.loads((CORPUS / 'manifest.json').read_text())
    check(manifest['syntheticOnly'] is True and len(manifest['cases']) == 15, 'Corpus aprovado: 15 documentos fictícios')
    cases, samples = {}, {}
    for case in manifest['cases']:
        source = (CORPUS / case['file']).resolve()
        check(source.is_relative_to((CORPUS / 'samples').resolve())
              and hashlib.sha256(source.read_bytes()).hexdigest() == case['sha256'], f"Integridade {case['id']}")
        cases[case['id']] = case
        samples[case['id']] = (source.name, source.read_bytes(), 'application/octet-stream')
    personal_config = ROOT / '.vscode/settings.json'
    personal_hash = hashlib.sha256(personal_config.read_bytes()).hexdigest() if personal_config.exists() else None
    services_before = set(subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines())

    regressions = {}
    for name in ('verify_receipt_validation', 'verify_receipt_uploads', 'verify_receipt_processing',
                 'verify_receipt_spreadsheets', 'verify_receipt_reprocessing', 'verify_receipt_recovery', 'verify_environment'):
        destination = OUTPUT / 'regressions' / name
        destination.mkdir(parents=True, exist_ok=True)
        print(f'Executando {name} em ambiente isolado…', flush=True)
        code = ('import importlib, sys; from pathlib import Path; '
                'module = importlib.import_module(sys.argv[1]); module.OUTPUT = Path(sys.argv[2]); '
                'sys.argv = [sys.argv[1]]; module.main()')
        with (destination / 'run.log').open('w') as log:
            result = subprocess.run([sys.executable, '-c', code, name, str(destination)], cwd=ROOT / 'scripts',
                                    stdout=log, stderr=subprocess.STDOUT, timeout=1200)
        if result.returncode:
            raise RuntimeError(f'{name}: {(destination / "run.log").read_text()[-4000:]}')
        evidence = destination / 'evidence.json'
        regressions[name] = json.loads(evidence.read_text()) if evidence.exists() else {'exitCode': 0}
        check(True, f'Regressão {name}: passou')
    for label, command in (('angular-tests', ['npm', '--prefix', 'frontend', 'test']),
                           ('angular-build', ['npm', '--prefix', 'frontend', 'run', 'build'])):
        with (OUTPUT / f'{label}.log').open('w') as log:
            subprocess.run(command, cwd=ROOT, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        check(True, f'{label}: passou')

    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    project = f'financial-control-f211-test-{os.getpid()}'
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-f211-', suffix='.env') as config:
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
            request_headers = {'X-Receipt-Upload': '1', 'X-Receipt-Reprocess': '1', 'Idempotency-Key': str(uuid4())}
            if boundary:
                request_headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
            if payload is not None:
                body = json.dumps(payload).encode()
                request_headers['Content-Type'] = 'application/json'
            request_headers.update(headers or {})
            connection = http.client.HTTPConnection('127.0.0.1', backend_port if direct else frontend_port, timeout=30)
            try:
                connection.request(method, '/api' + path, body, request_headers)
                response = connection.getresponse()
                raw = response.read()
                try:
                    result = json.loads(raw) if raw else None
                except (ValueError, UnicodeDecodeError):
                    result = raw
                return response.status, result
            finally:
                connection.close()

        def batch(batch_id):
            status, listing = request()
            if status != 200:
                raise AssertionError('Consulta local indisponível')
            return next(item for item in listing['batches'] if item['id'] == batch_id)

        def upload(ids):
            status, result = request('POST', files=[samples[key] for key in ids])
            check(status == 201 and result['status'] == 'WAITING' and result['spreadsheet'] is None,
                  f"Envio confirmado sem resultado antecipado: {', '.join(ids)}")
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                found = batch(result['id'])
                if found['status'] in ('COMPLETED', 'FAILED', 'INTERRUPTED'):
                    return found
                time.sleep(.2)
            raise AssertionError(f'Lote {ids} não terminou')

        def download(batch_id, **kwargs):
            return request(path=f'/receipt-batches/{batch_id}/spreadsheet', **kwargs)

        success = False
        try:
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            check(request()[1] == {'batches': [], 'timeZone': 'America/Sao_Paulo'}, 'Instância nova, sem lotes ou contas')
            for service in ('frontend', 'backend', 'database'):
                details = json.loads(subprocess.check_output(['docker', 'inspect', run('ps', '-q', service)], text=True))[0]
                bindings = [binding for values in details['NetworkSettings']['Ports'].values() for binding in values or []]
                check(not bindings if service == 'database' else bindings and all(b['HostIp'] == '127.0.0.1' for b in bindings),
                      f'{service}: restrição local conforme modo aprovado')
            check(request(path='/actuator/health/readiness', direct=True) == (200, {'status': 'UP'}),
                  'API direta local verifica PostgreSQL real')
            status, category = request('POST', '/categories', payload={'name': 'Aceitação fictícia F2-11'})
            check(status == 201, 'Categoria financeira fictícia criada')
            for kind, amount in (('INCOME', '1000.00'), ('EXPENSE', '80.00')):
                check(request('POST', '/transactions', payload={'type': kind, 'amount': amount, 'categoryId': category['id'],
                      'movementDate': '2025-11-10', 'description': 'F2-11: dados fictícios'})[0] == 201,
                      f'Lançamento financeiro {kind} anterior ao processamento')
            ledger = request(path='/transactions')
            financial = request(path='/reports/monthly?month=11&year=2025')
            check(financial[1]['balance'] == '920.00', 'Saldo de referência R$ 920,00')
            today = date.fromisoformat(request(path='/transactions/context')[1]['today'])
            results, completed = [], []
            for key, case in cases.items():
                expected = case['expected']
                # S15 is future only against the corpus clock, not indefinitely against the live application.
                if key == 'S15' and today >= date(2026, 12, 5):
                    expected = {'status': 'accepted', 'fields': {**cases['S01']['expected']['fields'], 'emissionDate': '2026-12-05'}}
                found = upload([key])
                attempt = found['attempts'][-1]
                check(attempt['processed'] == 1 and len(found['attempts']) == 1, f'{key}: um documento e uma tentativa persistidos')
                if expected['status'] == 'accepted':
                    status, content = download(found['id'])
                    check(found['status'] == 'COMPLETED' and status == 200
                          and hashlib.sha256(content).hexdigest() == found['spreadsheet']['sha256'], f'{key}: publicação completa e hash confirmado')
                    inspect_workbook(content, [{**expected['fields'], 'filename': samples[key][0]}])
                    completed.append(found)
                else:
                    check(found['status'] == 'FAILED' and attempt['action'] == 'NEW_UPLOAD'
                          and {(i['field'], i['code']) for i in attempt['issues']} ==
                          {(FIELDS[i['field']], i['reason'].upper()) for i in expected['errors']}
                          and all(i['originalId'] == found['files'][0]['id'] for i in attempt['issues']),
                          f'{key}: arquivo, campo e motivo reproduzem o gabarito; orientação de novo envio')
                    check(found['spreadsheet'] is None and download(found['id'])[0] == 409
                          and download(found['id'], direct=True)[0] == 409, f'{key}: download parcial bloqueado na API direta e proxy')
                results.append({'caseId': key, 'batchId': found['id'], 'expected': expected, 'status': found['status']})

            future = future_receipt(today + timedelta(days=1))
            (OUTPUT / 'future-live.pdf').write_bytes(future)
            samples['FUTURE_LIVE'] = ('future-live.pdf', future, 'application/pdf')
            live_future = upload(['FUTURE_LIVE'])
            check(live_future['status'] == 'FAILED' and live_future['attempts'][0]['issues'][0]['field'] == 'EMISSION_DATE'
                  and live_future['attempts'][0]['issues'][0]['code'] == 'INVALID' and download(live_future['id'])[0] == 409,
                  'Emissão de amanhã rejeitada no calendário real, sem modificar o corpus aprovado')

            valid = upload(['S01', 'S02', 'S03'])
            check(valid['status'] == 'COMPLETED', 'CA-04: PDF textual, digitalizado e JPG concluem juntos')
            status, content = download(valid['id'])
            check(status == 200, 'CA-04: download liberado após publicação integral')
            inspect_workbook(content, [{**cases[key]['expected']['fields'], 'filename': samples[key][0]} for key in ('S01', 'S02', 'S03')])
            (OUTPUT / 'ca04.xlsx').write_bytes(content)
            failed = upload(['S01', 'S03', 'S07'])
            check(failed['status'] == 'FAILED' and failed['spreadsheet'] is None and download(failed['id'])[0] == 409
                  and failed['attempts'][0]['issues'][0]['originalId'] == failed['files'][2]['id']
                  and failed['attempts'][0]['issues'][0]['field'] == 'AMOUNT', 'CA-05: terceiro arquivo sem total invalida o lote inteiro')
            for label, start, end in (('originais', valid['uploadConfirmedAt'], valid['originalsExpireAt']),
                                      ('planilha', valid['spreadsheet']['publishedAt'], valid['spreadsheet']['expiresAt'])):
                check(datetime.fromisoformat(end) - datetime.fromisoformat(start) == timedelta(hours=168), f'Retenção de {label}: 168 horas exatas')
            expired_id = completed[0]['id']
            expired_content = download(expired_id)[1]
            sql(f"UPDATE finance.receipt_batches SET upload_confirmed_at=now()-interval '8 days', originals_expire_at=now()-interval '1 day' WHERE id='{expired_id}'")
            check(not batch(expired_id)['originalsAvailable'] and download(expired_id)[1] == expired_content,
                  'Expiração dos originais não impede download da planilha dentro do próprio prazo')
            sql(f"UPDATE finance.receipt_spreadsheets SET published_at=now()-interval '8 days', expires_at=now()-interval '1 day' WHERE batch_id='{expired_id}'")
            expired = batch(expired_id)
            check(not expired['spreadsheet']['available'] and download(expired_id)[0] == 410,
                  'Planilha expirada bloqueada antes da limpeza física')
            run('restart', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            for original in expired['files']:
                original['stored'] = False
            check(sql(f"SELECT content IS NULL FROM finance.receipt_spreadsheets WHERE batch_id='{expired_id}'") == 't'
                  and sql(f"SELECT count(*) FROM finance.receipt_originals WHERE batch_id='{expired_id}' AND content IS NOT NULL") == '0'
                  and batch(expired_id) == expired, 'Limpeza remove somente bytes expirados e conserva metadados e prazos')
            before = request()[1]
            run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180')
            check(request()[1] == before and download(valid['id'])[1] == content,
                  'Recriação dos três serviços preserva lotes, tentativas, campos e os mesmos bytes publicados')
            run('exec', '-T', '-u', 'root', 'backend', 'sh', '-c',
                'mv /usr/bin/tesseract /usr/bin/tesseract.real; '
                'printf \'#!/bin/sh\nsleep 20\nexec /usr/bin/tesseract.real "$@"\n\' > /usr/bin/tesseract; '
                'chmod 755 /usr/bin/tesseract')
            status, review = request('POST', files=[samples['S01'], samples['S02']])
            check(status == 201, 'Lote de revisão confirmado antes da queda')
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                active = batch(review['id'])
                if active['status'] == 'PROCESSING' and active['attempts'][-1]['processed'] == 1:
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Lote de revisão não alcançou leitura parcial')
            run('kill', '-s', 'SIGKILL', 'backend')
            run('start', 'backend')
            wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            run('exec', '-T', '-u', 'root', 'backend', 'mv', '/usr/bin/tesseract.real', '/usr/bin/tesseract')
            review = batch(review['id'])
            check(review['status'] == 'INTERRUPTED' and review['attempts'][0]['processed'] == 1
                  and review['attempts'][0]['action'] == 'REPROCESS' and review['originalsAvailable']
                  and download(review['id'])[0] == 409, 'CA-06: queda real deixa lote interrompido elegível para um clique na interface')
            check(request(path='/transactions') == ledger and request(path='/reports/monthly?month=11&year=2025') == financial,
                  'Processamento integral, falhas, expiração e recriação preservam lançamentos e totais financeiros')
            logs = run('logs', '--no-color', 'backend')
            check(all(sample[0] not in logs for sample in samples.values())
                  and all(c['expected']['fields']['issuerName'] not in logs for c in cases.values() if c['expected']['fields']),
                  'Logs não contêm nomes de arquivos nem campos dos comprovantes fictícios')
            check(personal_hash == (hashlib.sha256(personal_config.read_bytes()).hexdigest() if personal_config.exists() else None),
                  'Configuração pessoal preservada')
            check(services_before.issubset(subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()),
                  'Todos os serviços preexistentes preservados')
            evidence = {'stage': 'F2-11', 'checkedAt': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks': len(RESULTS), 'results': RESULTS, 'project': project,
                        'frontendUrl': f'http://127.0.0.1:{frontend_port}/#receipts', 'backendPort': backend_port,
                        'keptForReview': args.keep, 'syntheticOnly': True, 'referenceDate': manifest['referenceDate'],
                        'applicationDate': today.isoformat(), 'references': results, 'futureLiveBatchId': live_future['id'],
                        'ca04BatchId': valid['id'], 'ca05BatchId': failed['id'], 'expiredBatchId': expired_id,
                        'reviewBatchId': review['id'],
                        'regressions': regressions, 'financialDataUnchanged': True, 'personalConfigUnchanged': True,
                        'accountIsolation': 'not applicable: approved single-user local mode'}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
            note = ('S15 contém 05/12/2026 e usa relógio fixo 04/12/2026 na regressão de referência. '
                    'Na aplicação vale o dia atual; uma amostra adicional de amanhã confirma a rejeição de data futura.')
            (OUTPUT / 'report.md').write_text('# F2-11 — Aceitação final da fase 2\n\n'
                + f"Data: {evidence['checkedAt']}. **{len(RESULTS)}/{len(RESULTS)}** verificações finais.\n\n"
                + note + '\n\n' + '\n'.join('- ' + result for result in RESULTS)
                + '\n\nRegressões completas em regressions/, Angular e build nos logs locais. '
                  'O fluxo pela interface e a aprovação do responsável são registrados após a execução automática. '
                  '19º commit já feito; aguardar aprovação antes do 20º commit/push.\n')
            (OUTPUT / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>F2-11 — Testes</title>'
                '<style>body{font:18px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:24px;color:#18352e}li{margin:8px 0}a{color:#08694a}</style>'
                f'<h1>F2-11 — Aceitação final da fase 2</h1><p>{len(RESULTS)}/{len(RESULTS)} verificações automáticas passaram.</p>'
                f'<p><a href="{evidence["frontendUrl"]}">Abrir aplicação fictícia</a> · <a href="ca04.xlsx" download>Planilha CA-04</a></p>'
                f'<p>{html.escape(note)}</p><ul>' + ''.join('<li>' + html.escape(result) + '</li>' for result in RESULTS)
                + '</ul><p><a href="evidence.json">Evidência</a> · <a href="report.md">Relatório</a></p>'
                '<p>Aguardando revisão pela interface e aprovação antes do 20º commit/push.</p></html>')
            success = True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}. Revisão: {evidence['frontendUrl']}", flush=True)
        finally:
            if not (args.keep and success):
                run('down', '--volumes', '--remove-orphans')


if __name__ == '__main__':
    main()
