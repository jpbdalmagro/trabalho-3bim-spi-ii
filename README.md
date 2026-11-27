# Trabalho 3º Bimestre — SPI II

Aplicação web para consulta de dados de servidores do Poder Executivo Federal, desenvolvida na disciplina de Sistemas para Internet II (FURG). O sistema permite pesquisar por nome, cargo/profissão, UF e órgão (por nome ou sigla), combinar filtros e consultar nomes por similaridade.

## Tecnologias e estrutura

- **Backend:** Python, Flask e Gunicorn.
- **Frontend:** Next.js (React).
- **Banco de dados:** PostgreSQL, com índices B-tree e GIN/`pg_trgm`.
- **Execução:** Docker Compose, com PostgreSQL, um importador de execução única, API e frontend.

```text
.
├── backend/              # API, Gunicorn e teste de requisições paralelas
├── frontend/             # Aplicação Next.js
├── db/                   # Arquivos de dados, esquema SQL e script de importação
├── docker-compose.yml
└── README.md
```

## Execução e deploy com Docker Compose

Na raiz do projeto, inicie a aplicação com Docker e o plugin Compose.

```bash
docker compose up -d --build
```

O PostgreSQL inicia primeiro. O serviço `importador` cria o esquema, carrega os arquivos e prepara os índices. A API aguarda a conclusão da carga, e o frontend aguarda a API responder. A primeira inicialização processa cerca de 1,5 milhão de vínculos. Para acompanhar o progresso, use `docker compose logs -f importador`. O estado `Exited (0)` nesse serviço indica que a carga terminou com sucesso.

| Serviço | Endereço local |
| --- | --- |
| Frontend | http://localhost:3000 |
| API | http://localhost:8000/api/servidores |
| Saúde da API | http://localhost:8000/health |
| PostgreSQL | `127.0.0.1:5432` (banco e usuário `spi`) |

No deploy, o navegador consulta `/api/servidores` no mesmo domínio do frontend. O Next.js encaminha a requisição à API pela rede do Compose. Se o navegador precisar acessar diretamente um domínio próprio da API, defina `NEXT_PUBLIC_API_URL` antes do build. No servidor de destino, defina `POSTGRES_PASSWORD` antes da criação do volume. A senha padrão de desenvolvimento é `spi`. Em um volume existente, use a senha já configurada no PostgreSQL. A porta local do banco pode ser configurada com `DB_HOST_PORT`.

## Execução local com o Neon já populado

Use Python 3.14 com `venv` e `pip`, além de Node.js 20.9 ou superior com npm. O Node.js 18 do sistema precisa ser substituído ou selecionado por meio de um gerenciador de versões. Mantenha `DATABASE_URL` no `.env.local` da raiz. Para esta execução, os dois processos iniciam diretamente no terminal.

No primeiro terminal, a partir da raiz, instale as dependências do backend e inicie a API.

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
env -u DATABASE_URL REQUIRE_NEON=1 FLASK_SKIP_DOTENV=1 backend/.venv/bin/python \
  -m flask --app backend.main run --host 127.0.0.1 --port 8000
```

O comando remove um eventual `DATABASE_URL` herdado do terminal e permite que o backend leia seus arquivos de ambiente. Com `REQUIRE_NEON=1`, o Flask recusa o início se a URL não identificar um único host do Neon e um banco. Cada sessão também verifica o destino e a negociação SSL. Fora desse modo, o comportamento padrão do projeto continua disponível. Confira [backend/.env.example](backend/.env.example).

No segundo terminal, a partir da raiz, instale as dependências do frontend e inicie o Next.js.

```bash
cd frontend
npm ci
API_URL=http://127.0.0.1:8000 NEXT_PUBLIC_API_URL= npm run dev -- --hostname 127.0.0.1 --port 3000
```

Abra [a aplicação](http://127.0.0.1:3000). O Next.js encaminha as buscas para a [API em execução local](http://127.0.0.1:8000). Use o endpoint de saúde e faça uma busca pela rota do frontend para testar o encaminhamento.

```bash
curl --fail-with-body -sS http://127.0.0.1:8000/health
curl --fail-with-body -sS 'http://127.0.0.1:3000/api/servidores?orgao=FURG&uf=RS&limite=5'
```

O endpoint de saúde deve responder HTTP 200 com `status: healthy`, `database_provider: neon`, `database_name: neondb` e `database_ssl: true`. A busca deve retornar `itens` e `paginacao`. Na interface, pesquise **FURG** no campo Órgão, aplique **RS** e abra **Ver detalhes** de um resultado. Use um nome completo retornado para testar a pesquisa exata ou parte do nome para testar a pesquisa por similaridade.

## Deploy individual no Render

Depois de publicar a branch `deploy-individual` no fork, crie dois **Web Services** no painel do Render, começando pela API.

| Campo | API | Frontend |
| --- | --- | --- |
| Repository | `jpbdalmagro/trabalho-3bim-spi-ii` | `jpbdalmagro/trabalho-3bim-spi-ii` |
| Branch | `deploy-individual` | `deploy-individual` |
| Name sugerido | `spi2-jpbdalmagro-api` | `spi2-jpbdalmagro-web` |
| Language | Docker | Docker |
| Instance Type | Free | Free |
| Region | Virginia | Virginia |
| Root Directory | `backend` | `frontend` |
| Dockerfile Path | `./Dockerfile` | `./Dockerfile` |
| Docker Build Context | `.` | `.` |
| Docker Command e Pre-Deploy Command | Deixe em branco | Deixe em branco |
| Health Check Path | `/` | `/` |
| Auto-Deploy | Off para publicar manualmente | Off para publicar manualmente |

| Serviço | Variável | Valor |
| --- | --- | --- |
| API | `DATABASE_URL` | URL PostgreSQL do Neon guardada no teu `.env.local` |
| API | `REQUIRE_NEON` | `1` |
| API | `PORT` | `10000` |
| Frontend | `API_URL` | `https://spi2-jpbdalmagro-api.onrender.com` se esse for o domínio gerado |
| Frontend | `PORT` | `10000` |

A API usa Gunicorn com um worker e quatro threads por padrão. O frontend é compilado e executado com Node.js 22. Ambos escutam em `0.0.0.0` e leem a porta do ambiente. No Render, configure `DATABASE_URL` e `REQUIRE_NEON` apenas na API. O frontend usa o domínio HTTPS público da API para encaminhar a rota `/api/servidores`. Use o domínio efetivamente exibido no painel, sem o sufixo `/api`. O Dockerfile recebe `API_URL` durante o build, então uma mudança no domínio requer um novo build do frontend. Deixe `NEXT_PUBLIC_API_URL` ausente para usar o encaminhamento pelo Next.js.

Os dois serviços executam apenas a aplicação. Os CSVs, o Docker de importação e os arquivos de ambiente ficam fora das imagens. O health check automático usa `/` para verificar cada processo sem consultar o Neon a cada sondagem. Depois que a API estiver disponível, teste manualmente `/health` no domínio da API e pesquise `FURG` pelo frontend. A resposta de saúde deve indicar `database_provider: neon` e `database_ssl: true`.

Os dois serviços Free compartilham 750 horas mensais por workspace. Cada serviço pode hibernar após 15 minutos sem tráfego de entrada. O primeiro acesso à interface e à API pode precisar esperar os dois processos iniciarem. A comunicação entre eles usa HTTPS público porque serviços Free não recebem tráfego pela rede privada do Render. [Limites do plano Free](https://render.com/docs/free) · [Configuração de Docker no Render](https://render.com/docs/docker) · [Diretórios em um monorepo](https://render.com/docs/monorepo-support).

### Criação do esquema e carga inicial no Neon

Na raiz do repositório, configure `DATABASE_URL` no ambiente ou no arquivo `.env.local` ignorado pelo Git. Prefira a URL da conexão direta do Neon para a carga. O importador valida o host e o banco e exige uma sessão SSL. Instale as dependências e crie só o esquema.

```bash
python3 -m venv db/.venv
db/.venv/bin/python -m pip install -r db/requirements.txt
db/.venv/bin/python db/csv_read_tool.py esquema --destino neon
```

Quando for a hora de carregar os CSVs, execute na raiz.

```bash
db/.venv/bin/python db/csv_read_tool.py carga-inicial --destino neon
```

Se uma etapa falhar, acrescente `--debug` ao comando para ver o tipo de erro, o arquivo e a linha. Para falhas do PostgreSQL, a saída inclui o SQLSTATE quando disponível. O diagnóstico omite a mensagem bruta do driver, que pode conter credenciais ou dados do CSV.

A carga inicial exige o esquema criado e cancela se houver linhas em `carreiras`, `aposentadorias`, `totais_carreira` ou `importacoes`. As duas bases, os índices de consulta e a atualização de `orgaos` são processados em uma transação. Para usar as mesmas etapas com o PostgreSQL local, selecione `--destino local`. Se o `.env.local` contiver a URL do Neon, execute o comando local com `DATABASE_URL=` no ambiente para usar as variáveis `DB_*`.

### Dados e atualização automática

As duas bases completas estão incluídas no repositório em gzip. Os arquivos são lidos diretamente da imagem do importador.

| Arquivo em `db/` | Competência | Campos de origem | Vínculos |
| --- | --- | ---: | ---: |
| `CARREIRA_082026.csv.gz` | Agosto de 2026 | 8 | 1.092.162 |
| `APOSENTADOS_082025_FULL.csv.gz` | Agosto de 2025 | 18 | 414.671 |

As tabelas `carreiras` e `aposentadorias` preservam as colunas de cada fonte. Códigos e matrículas são textuais para manter zeros à esquerda. Valores monetários usam `numeric` e datas usam `date`. As 133 linhas de totais da base de carreiras ficam em `totais_carreira`. A visão `servidores` reúne os vínculos para a API. O catálogo `orgaos` associa as siglas informadas na base de aposentadorias aos nomes correspondentes das duas bases. A UF pertence à unidade pagadora da base de carreiras.

No modo automático local usado pelo Compose, o SHA-256 de cada arquivo é comparado com a tabela `importacoes`. Quando um arquivo muda, seus registros anteriores são substituídos. A carga usa `COPY` em fluxo e uma transação para os dois arquivos, com bloqueio para execuções simultâneas. Em caso de falha, a transação é revertida. O volume `postgres_data` mantém os dados após `docker compose down`. Ao atualizar um volume do projeto antigo, a tabela original fica disponível em `servidores_legado`.

Fontes dos registros no Portal Brasileiro de Dados Abertos

- [Gestão de Pessoas do Executivo Federal — Aposentados](https://dados.gov.br/dados/conjuntos-dados/gestao-de-pessoas-executivo-federal--aposentados)
- [Gestão de Pessoas do Executivo Federal — Carreiras/Cargos](https://dados.gov.br/dados/conjuntos-dados/gestao-de-pessoas-executivo-federal---carreiras--cargos)

Algumas universidades usam uma sigla diferente da folha. A visão `siglas_universidades` acrescenta essas formas à busca. Por exemplo, `UFPel` e `FUFPEL` encontram o mesmo órgão, e `UNILA` identifica uma universidade que só aparece em carreiras. As correspondências usam as denominações das bases e os cadastros institucionais. [Lista de órgãos do Arquivo Nacional](https://www.gov.br/arquivonacional/pt-br/siga/informes/arquivo-nacional-inicia-ciclo-de-aplicacao-do-imgd-2026/lista_de_orgaos) · [Quadro A.1 do Ipea](https://repositorio.ipea.gov.br/bitstream/11058/13150/1/Digitalizacao_e_tecnologias_Capitulo_11.pdf)

## API de servidores

**Endpoint principal:** `GET /api/servidores`

| Parâmetro              | Comportamento                                                                    |
| ----------------------- | -------------------------------------------------------------------------------- |
| `nome`                | Correspondência exata, desconsiderando diferenças de maiúsculas e minúsculas |
| `similar`             | Similaridade por `pg_trgm` ou correspondência parcial com `ILIKE`           |
| `cargo`               | Correspondência parcial do cargo/profissão                                     |
| `orgao`               | Trecho do nome do órgão ou sigla, como `FURG` ou `UFRGS`                                |
| `uf`                  | Sigla de UF, como `RS` ou `DF`                                               |
| `pagina` ou `page`  | Número da página, iniciado em 1 (padrão: 1)                                   |
| `limite` ou `limit` | Quantidade por página (padrão: 20; máximo: 100)                               |
| `ordenar`             | `nome-asc`, `nome-desc` ou `remuneracao-desc`                              |

Os filtros podem ser combinados. Na ausência de ordenação explícita, buscas com `similar` são ordenadas por relevância; as demais utilizam `nome-asc`.

Exemplos:

```http
GET /api/servidores?nome=Maria%20Silva
GET /api/servidores?cargo=analista&uf=RS
GET /api/servidores?orgao=FURG
GET /api/servidores?orgao=furg&uf=RS
GET /api/servidores?orgao=universidade&pagina=2&limite=20
GET /api/servidores?similar=maria&limite=20
```

O retorno de sucesso é um JSON com os campos `itens` (lista de servidores) e `paginacao` (`pagina`, `limite`, `total`, `total_paginas`, `tem_anterior` e `tem_proxima`). Cada item inclui `id`, `cpf`, `nome`, `cargo`, `orgao`, `sigla_orgao`, `uf`, `tipo_vinculo` e `remuneracao`, conforme os valores armazenados. A pesquisa por `FURG` encontra 4.222 vínculos da Universidade Federal do Rio Grande nas edições incluídas. Aplicar também uma UF seleciona apenas vínculos com esse estado informado.

Para consultar um registro completo, use `GET /api/servidores/{id}` com um ID retornado na busca. O objeto `detalhes` traz os campos específicos da fonte. A interface apresenta esses campos em **Ver detalhes**.

A API valida os parâmetros e utiliza consultas SQL parametrizadas. As respostas de erro também são JSON, com `erro`, `codigo`, `status` e, quando aplicável, `campo`.

| HTTP | Situação                                                     |
| ---- | -------------------------------------------------------------- |
| 400  | Parâmetros inválidos, duplicados ou entradas não permitidas |
| 404  | Registro ou nome não encontrado, página ou rota inexistente              |
| 405  | Método HTTP não permitido                                    |
| 429  | Limite de requisições excedido (`Retry-After`)             |
| 500  | Erro interno ou falha de consulta não classificada            |
| 503  | Banco indisponível ou sobrecarga temporária                  |
| 504  | Consulta ao banco excedeu o tempo limite                       |

## Concorrência e teste de sobrecarga

O Gunicorn utiliza o modelo `gthread`. A API implementa limite de requisições por IP da conexão, controle de concorrência por semáforo e timeout de consultas ao PostgreSQL. Requisições encaminhadas pelo Next.js compartilham o IP desse serviço. Os endpoints `/` e `/health` não passam pelos limitadores de requisições. Os limites de taxa e concorrência são mantidos **na memória de cada processo do Gunicorn**, não são globais entre os workers.

| Variável                   |         Padrão |
| --------------------------- | --------------: |
| `GUNICORN_WORKERS`        |           `4` |
| `GUNICORN_THREADS`        |           `8` |
| `QUERY_TIMEOUT_MS`        |        `5000` |
| `RATE_LIMIT_REQUESTS`     |         `120` |
| `RATE_LIMIT_WINDOW`       | `60` segundos |
| `MAX_CONCURRENT_REQUESTS` |          `20` |
| `CONCURRENCY_TIMEOUT_MS`  |         `250` |

Para executar o procedimento de teste previsto no código, com os serviços iniciados e o banco populado:

```bash
python3 backend/teste_paralelo.py
```
