# Financial Control

Aplicação individual e local em Java 25, Spring Boot, Angular e PostgreSQL. Estão implementados o ambiente inicial e a criação, listagem e renomeação de categorias (F1-03). Lançamentos e relatórios serão entregues nas próximas etapas do [FSD](docs/FSD.md).

## Preparar e executar

Pré-requisitos: Docker Engine 28 ou superior e Docker Compose com suporte a `--wait`. As portas são publicadas apenas em `127.0.0.1`; o banco permanece em uma rede interna, compartilhada somente com o backend. Interface e API também compartilham uma rede bridge para permitir o encaminhamento das portas locais. A primeira compilação baixa dependências e imagens públicas.

Crie a configuração local com uma senha aleatória (o comando preserva um `.env` existente):

```bash
python3 - <<'PY'
import os
import secrets
from pathlib import Path

path = Path('.env')
if not path.exists():
    content = Path('.env.example').read_text().replace(
        'POSTGRES_PASSWORD=\n', f'POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n')
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
        file.write(content)
PY
docker compose up --build -d --wait
```

Abra a [interface local](http://127.0.0.1:4200). A [verificação direta da API](http://127.0.0.1:8080/api/actuator/health/readiness) retorna `UP` quando o PostgreSQL está disponível. Sem banco, a API retorna HTTP 503; a tela permite verificar novamente. Não há login neste modo individual.

O `.env` define as credenciais, o fuso e as portas do host. A API usa `/api`, e a interface encaminha esse caminho ao backend sem CORS ou serviços externos. Fora do Compose, o backend assume `127.0.0.1`; no contêiner ele atende na rede interna, com a publicação do host restrita ao loopback. O fuso configurado será utilizado nas regras de data das etapas seguintes.

Os três serviços iniciam sem root. As imagens atualizam os pacotes da distribuição na compilação. O PostgreSQL usa a imagem base 18.6, com o mesmo formato de dados e volume; inicia diretamente como o usuário do sistema `postgres`, dispensando o auxiliar `gosu`. Isso não altera os privilégios da conta SQL da aplicação, cuja separação da conta administrativa está registrada como recomendação em [F1-02-security](docs/tests/F1-02-security.md).

Para parar: `docker compose down`. O volume `postgres-data` preserva os dados após parada ou recriação dos contêineres. O comando `docker compose down --volumes` apaga os dados; use-o somente para descartar uma base de testes. Alterar a senha no `.env` não altera a senha de um banco já inicializado.

## Categorias e verificação

Abra **Categorias** na navegação ou na [seção local](http://127.0.0.1:4200/#categories). A lista começa vazia: crie sua primeira categoria pelo nome e use **Renomear** para alterá-la. Renomear mantém o identificador. Nome vazio ou composto apenas por espaços é rejeitado na interface e na API. Não há exclusão de categorias nesta etapa.

A API oferece `GET /api/categories`, `POST /api/categories` com `{"name":"Alimentação"}` e `PUT /api/categories/{id}` com o novo nome. A listagem retorna objetos `id` e `name`; a seleção desses objetos no formulário de lançamentos será implementada em F1-04.

```bash
# Interface: Node.js compatível e npm, sem contêineres.
cd frontend
npx --yes npm@11.21.3 ci
npm test
npm run build
cd ..

# Integração real: cria e remove um projeto Docker isolado com dados fictícios.
python3 scripts/verify_environment.py
python3 scripts/verify_categories.py
```

A verificação do ambiente cobre inicialização do zero, conexão, migrações Flyway V1/V2, API direta e via interface, portas, persistência após reinício e recriação, indisponibilidade e recuperação do banco. A verificação de categorias cobre criação, listagem, renomeação com a mesma identidade, validação pela API e recuperação de falhas com PostgreSQL real. Cada script remove apenas seu próprio projeto Compose e volume descartável. O resultado verificado fica em [STATUS](docs/STATUS.md) e as limitações em [ERRORS](docs/ERRORS.md).

A limpeza conserva as imagens de compilação, inclusive as compartilhadas com o ambiente principal. A [revisão de segurança antes da conexão ao GitHub](docs/tests/F1-02-security.md) registra as análises de dependências, segredos, imagens e endpoints locais.

## Versionamento e decisões

O código pode ser enviado ao GitHub após a aprovação dos testes pelo responsável, conforme a orientação de 04/12/2026. A aplicação, os dados e os arquivos pessoais continuam locais. `.env`, dependências, artefatos compilados e dados de execução ficam fora do Git.

As versões diretas estão no `pom.xml` e no `package.json`, com lockfile npm. Referências: [compatibilidade do Spring Boot](https://docs.spring.io/spring-boot/system-requirements.html), [compatibilidade do Angular](https://angular.dev/reference/versions), [publicação de portas Docker](https://docs.docker.com/engine/network/port-publishing/) e [persistência no PostgreSQL 18](https://docs.docker.com/guides/postgresql/immediate-setup-and-data-persistence/).
