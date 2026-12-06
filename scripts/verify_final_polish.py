"""Verify monthly PDF exports and serve a disposable instance for the final UI review."""

import argparse
from datetime import datetime
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import tempfile
from zoneinfo import ZoneInfo

from verify_environment import ROOT, RESULTS, check, free_port, wait_ready

OUTPUT = ROOT / 'docs/tests/final-polish'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep', action='store_true')
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / 'evidence.json').unlink(missing_ok=True)
    project = f'financial-control-polish-test-{os.getpid()}'
    frontend_port, backend_port = free_port(), free_port()
    while frontend_port == backend_port:
        backend_port = free_port()
    services_before = set(subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines())
    personal_config = ROOT / '.vscode/settings.json'
    personal_hash = hashlib.sha256(personal_config.read_bytes()).hexdigest()
    with tempfile.NamedTemporaryFile(mode='w', prefix='financial-control-polish-', suffix='.env') as config:
        config.write('POSTGRES_DB=financial_control_test\nPOSTGRES_USER=financial_control_test\n'
                     f'POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\nAPP_TIME_ZONE=America/Sao_Paulo\n'
                     f'FRONTEND_PORT={frontend_port}\nBACKEND_PORT={backend_port}\n')
        config.flush()
        compose = ['docker', 'compose', '--project-directory', str(ROOT), '--env-file', config.name, '-p', project]

        def run(*arguments):
            result = subprocess.run([*compose, *arguments], capture_output=True, text=True, timeout=900)
            if '--build' in arguments:
                (OUTPUT / 'compose-build.log').write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError(result.stderr[-3000:])
            return result.stdout.strip()

        def sql(statement):
            return run('exec', '-T', 'database', 'psql', '-U', 'financial_control_test', '-d', 'financial_control_test',
                       '-v', 'ON_ERROR_STOP=1', '-Atc', statement)

        def request(path, direct=False):
            connection = http.client.HTTPConnection('127.0.0.1', backend_port if direct else frontend_port, timeout=30)
            try:
                connection.request('GET', path)
                response = connection.getresponse()
                body, headers = response.read(), dict(response.getheaders())
                return response.status, body, {key.lower(): value for key, value in headers.items()}
            finally:
                connection.close()

        def pdf(month, year=2025, name='monthly-report.pdf'):
            status, body, headers = request(f'/api/reports/monthly/pdf?month={month}&year={year}')
            check(status == 200 and body.startswith(b'%PDF-') and headers['content-type'] == 'application/pdf', 'Download é PDF real, com tipo HTTP correto')
            check(headers.get('cache-control') == 'no-store' and headers.get('x-content-type-options') == 'nosniff'
                  and f'relatorio-mensal-{year:04}-{month:02}.pdf' in headers['content-disposition'], 'PDF privado, sem cache e com nome do período')
            (OUTPUT / name).write_bytes(body)
            text = subprocess.check_output(['pdftotext', '-layout', str(OUTPUT / name), '-'], text=True)
            info = subprocess.check_output(['pdfinfo', str(OUTPUT / name)], text=True)
            pages = int(next(line.split(':')[1] for line in info.splitlines() if line.startswith('Pages:')))
            return text, pages, hashlib.sha256(body).hexdigest()

        success = False
        try:
            run('up', '--build', '-d', '--wait', '--wait-timeout', '180')
            for service in ('frontend', 'backend', 'database'):
                details = json.loads(subprocess.check_output(['docker', 'inspect', run('ps', '-q', service)], text=True))[0]
                bindings = [binding for values in details['NetworkSettings']['Ports'].values() for binding in values or []]
                check(not bindings if service == 'database' else bindings and all(item['HostIp'] == '127.0.0.1' for item in bindings),
                      f'{service}: acesso permanece local')
            for path in ('/assets/financial-control.png', '/assets/favicon-32.png'):
                status, body, _ = request(path)
                check(status == 200 and body.startswith(b'\x89PNG'), f'Marca servida localmente: {path}')
            sql("""INSERT INTO finance.categories(name) VALUES ('Alimentação'), ('Salário');
                INSERT INTO finance.transactions(type,amount,category_id,movement_date,description) VALUES
                ('INCOME',1000.00,2,'2025-11-01','Renda fictícia'),
                ('EXPENSE',80.00,1,'2025-11-10','Café e alimentação fictícios');""")
            before = sql('SELECT row_to_json(t) FROM finance.transactions t ORDER BY id')
            text, pages, _ = pdf(11)
            check(pages == 1 and all(value in text for value in ('novembro de 2025', 'R$ 1.000,00', 'R$ 80,00', 'R$ 920,00',
                  'Alimentação', 'Salário', '01/11/2025', '10/11/2025', 'Café e alimentação fictícios')), 'PDF de uma página reproduz período, acentos, resumo, categorias e lançamentos')
            report = json.loads(request('/api/reports/monthly?month=11&year=2025')[1])
            check((report['income'], report['expenses'], report['balance'], report['transactionCount']) == ('1000.00','80.00','920.00',2),
                  'PDF e relatório mensal derivam dos mesmos valores exatos')
            text, empty_pages, _ = pdf(1, name='empty-report.pdf')
            check(empty_pages == 1 and 'Nenhum lançamento neste período.' in text and 'R$ 0,00' in text,
                  'Mês vazio produz PDF completo com zeros e indicação explícita')
            for query in ('', '?month=13&year=2025', '?month=11&year=10000', '?month=11&year=2025.5'):
                for direct in (False, True):
                    status, body, _ = request('/api/reports/monthly/pdf' + query, direct)
                    check(status == 400 and 'fields' in json.loads(body), 'Período inválido rejeitado antes do PDF na API direta/proxy')
            check(sql('SELECT row_to_json(t) FROM finance.transactions t ORDER BY id') == before, 'Exportar PDFs ou rejeitar períodos não modifica os lançamentos')
            sql("""INSERT INTO finance.transactions(type,amount,category_id,movement_date,description)
                SELECT 'EXPENSE',0.10,1,'2025-12-01', repeat('Compra fictícia com descrição detalhada. ',6)||'registro-'||n
                FROM generate_series(1,44) n;""")
            text, many_pages, _ = pdf(12, name='multipage-report.pdf')
            check(many_pages > 1 and 'R$ -4,40' in text and '44)' in text and 'registro-44' in text,
                  'Relatório multipágina mantém todas as linhas e soma decimal exata de 44 × 0,10')
            check(all(f'{index} / {many_pages}' in text for index in range(1, many_pages + 1)), 'Todas as páginas têm numeração e total corretos')
            check(text.count('Descrição') == many_pages, 'Cabeçalho dos lançamentos repetido em cada página')
            for name in ('monthly-report.pdf', 'empty-report.pdf', 'multipage-report.pdf'):
                subprocess.run(['pdftoppm', '-scale-to', '1300', '-png', str(OUTPUT / name), str(OUTPUT / name.removesuffix('.pdf'))],
                               check=True, capture_output=True, timeout=45)
            sql("""UPDATE finance.categories SET name='Mercado atualizado' WHERE id=1;
                UPDATE finance.transactions SET amount=90.30 WHERE movement_date='2025-11-10';""")
            text, _, _ = pdf(11, name='updated-report.pdf')
            check('Mercado atualizado' in text and 'R$ 90,30' in text and 'R$ 909,70' in text and 'R$ 80,00' not in text,
                  'Nova exportação reflete edição vigente e renomeação das categorias')
            sql("UPDATE finance.categories SET name='Alimentação' WHERE id=1; UPDATE finance.transactions SET amount=80.00 WHERE movement_date='2025-11-10'")
            run('stop', 'database')
            status, body, _ = request('/api/reports/monthly/pdf?month=11&year=2025', direct=True)
            check(status == 503 and not body.startswith(b'%PDF-') and 'message' in json.loads(body), 'Banco indisponível retorna falha sanitizada, sem PDF de sucesso')
            run('start', 'database'); wait_ready(f'http://127.0.0.1:{backend_port}/api/actuator/health/readiness')
            text, _, _ = pdf(11)
            check('R$ 920,00' in text, 'Download recupera os valores anteriores após retorno do banco')
            run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180')
            text, _, digest = pdf(11)
            check('R$ 920,00' in text and 'Café e alimentação fictícios' in text, 'Recriação preserva dados e exportação mensal')
            check(hashlib.sha256(personal_config.read_bytes()).hexdigest() == personal_hash, 'Configuração pessoal preservada')
            check(services_before.issubset(subprocess.check_output(['docker', 'ps', '--format', '{{.ID}}'], text=True).splitlines()), 'Serviços anteriores preservados')
            evidence = {'stage':'final-polish','checkedAt':datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
                        'checks':len(RESULTS),'results':RESULTS,'project':project,'backendPort':backend_port,
                        'frontendUrl':f'http://127.0.0.1:{frontend_port}/#reports','pdfPages':{'monthly':pages,'empty':empty_pages,'many':many_pages},
                        'pdfSha256':digest,'syntheticOnly':True,'personalConfigUnchanged':True,'previousServicesPreserved':True}
            (OUTPUT / 'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
            (OUTPUT / 'report.md').write_text('# Acabamento final e relatório PDF\n\n'
                + f"{len(RESULTS)}/{len(RESULTS)} verificações PostgreSQL/PDF passaram.\n\n" + '\n'.join('- '+result for result in RESULTS)
                + '\n\nRevisão visual dos PDFs/interface e aprovação serão registradas após os testes. Sem commit/push.\n')
            success=True
            print(f"PASSOU: {len(RESULTS)}/{len(RESULTS)}; revisão {evidence['frontendUrl']}",flush=True)
        finally:
            if not (args.keep and success): run('down','--volumes','--remove-orphans')


if __name__ == '__main__':
    main()
