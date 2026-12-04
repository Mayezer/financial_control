# Financial Control

Aplicação individual e local em Java 25, Spring Boot, Angular e PostgreSQL. Estão implementados o ambiente inicial, a criação, listagem e renomeação de categorias (F1-03) e o cadastro de entradas e saídas (F1-04). Proteção contra envios repetidos, consulta e alteração de lançamentos e relatórios seguem nas próximas etapas do [FSD](docs/FSD.md).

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

O `.env` define as credenciais, o fuso e as portas do host. A API usa `/api`, e a interface encaminha esse caminho ao backend sem CORS ou serviços externos. Fora do Compose, o backend assume `127.0.0.1`; no contêiner ele atende na rede interna, com a publicação do host restrita ao loopback. O fuso configurado determina o dia atual para rejeitar datas futuras nos lançamentos, independentemente do fuso do navegador ou contêiner.

Os três serviços iniciam sem root. As imagens atualizam os pacotes da distribuição na compilação. O PostgreSQL usa a imagem base 18.6, com o mesmo formato de dados e volume; inicia diretamente como o usuário do sistema `postgres`, dispensando o auxiliar `gosu`. Isso não altera os privilégios da conta SQL da aplicação, cuja separação da conta administrativa está registrada como recomendação em [F1-02-security](docs/tests/F1-02-security.md).

Para parar: `docker compose down`. O volume `postgres-data` preserva os dados após parada ou recriação dos contêineres. O comando `docker compose down --volumes` apaga os dados; use-o somente para descartar uma base de testes. Alterar a senha no `.env` não altera a senha de um banco já inicializado.

## Categorias

Abra **Categorias** na navegação ou na [seção local](http://127.0.0.1:4200/#categories). A lista começa vazia: crie sua primeira categoria pelo nome e use **Renomear** para alterá-la. Renomear mantém o identificador. Nome vazio ou composto apenas por espaços é rejeitado na interface e na API. Não há exclusão de categorias nesta etapa.

A API oferece `GET /api/categories`, `POST /api/categories` com `{"name":"Alimentação"}` e `PUT /api/categories/{id}` com o novo nome. A listagem retorna objetos `id` e `name`, usados também na seleção do formulário de lançamentos.

## Registrar entradas e saídas

Abra **Lançamentos** na navegação ou no [formulário local](http://127.0.0.1:4200/#transactions). Selecione Entrada ou Saída, informe valor positivo em reais, categoria existente e data da movimentação. A descrição é opcional. Sem categorias, a tela orienta criar a primeira em **Categorias** e impede a gravação. **Atualizar categorias e data** recarrega essas referências sem apagar o formulário.

Digite o valor sem separador de milhar: `1000,00`, `80,00` ou `0,10`. Ponto decimal também é aceito, como `80.00`. Zero, negativos, letras e mais de duas casas são rejeitados, sem arredondamento. A data deve existir no calendário e ser até o dia atual no fuso da aplicação, inicialmente `America/Sao_Paulo`. A interface consulta essa referência no backend antes de enviar o cadastro e indica os erros por campo. Após falha, os campos permanecem preenchidos.

`GET /api/transactions/context` retorna `today` (`AAAA-MM-DD`) e `timeZone`. `POST /api/transactions` recebe:

```json
{
  "type": "EXPENSE",
  "amount": "80.00",
  "categoryId": 1,
  "movementDate": "2026-11-10",
  "description": "Compras da semana"
}
```

Use o identificador real de uma categoria. Os tipos são `INCOME` e `EXPENSE`. Na API, `amount` deve ser uma **string decimal com ponto**, preservada como `BigDecimal` no Java e `numeric` no PostgreSQL; números JSON e vírgulas são rejeitados nesse contrato para evitar conversões com perda de precisão. A resposta HTTP 201 inclui o identificador e os campos persistidos, mantendo o valor em string. Campos inválidos retornam HTTP 400 com `message` e `fields`; indisponibilidade do banco retorna HTTP 503 sem confirmar a gravação. A migração V3 adiciona a tabela de lançamentos ao volume existente.

O botão fica indisponível durante o envio. A identidade de solicitações e a recuperação segura de respostas perdidas serão implementadas em F1-05; nesta etapa, repetir um cadastro após perder a resposta pode criar outro registro. Listagem, filtros, edição, exclusão e relatórios pertencem às etapas seguintes.

## Verificações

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
python3 scripts/verify_transactions.py
```

A verificação do ambiente cobre inicialização do zero, conexão, migrações Flyway V1/V2/V3, API direta e via interface, portas, persistência após reinício e recriação, indisponibilidade e recuperação do banco. A verificação de categorias cobre criação, listagem, renomeação com a mesma identidade, validação pela API e recuperação de falhas com PostgreSQL real. A de lançamentos cobre entrada de R$ 1.000,00 e saída de R$ 80,00, mensagens por campo, rejeições sem gravação parcial, decimais exatos, reinício, recriação e falha/recuperação. Os testes Java de valores e calendário rodam na compilação do backend pelo Docker, incluindo a virada do dia em UTC ainda pertencente ao dia anterior em São Paulo. Cada script remove apenas seu próprio projeto Compose e volume descartável. O resultado verificado fica em [STATUS](docs/STATUS.md) e no [relatório F1-04](docs/tests/F1-04.md); as limitações estão em [ERRORS](docs/ERRORS.md).

A limpeza conserva as imagens de compilação, inclusive as compartilhadas com o ambiente principal. A [revisão de segurança antes da conexão ao GitHub](docs/tests/F1-02-security.md) registra as análises de dependências, segredos, imagens e endpoints locais.

## Versionamento e decisões

O código pode ser enviado ao GitHub após a aprovação dos testes pelo responsável, conforme a orientação de 04/12/2026. A aplicação, os dados e os arquivos pessoais continuam locais. `.env`, dependências, artefatos compilados e dados de execução ficam fora do Git.

As versões diretas estão no `pom.xml` e no `package.json`, com lockfile npm. Referências: [compatibilidade do Spring Boot](https://docs.spring.io/spring-boot/system-requirements.html), [compatibilidade do Angular](https://angular.dev/reference/versions), [publicação de portas Docker](https://docs.docker.com/engine/network/port-publishing/) e [persistência no PostgreSQL 18](https://docs.docker.com/guides/postgresql/immediate-setup-and-data-persistence/).
