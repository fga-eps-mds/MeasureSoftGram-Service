# MeasureSoftGram-Service

## Badges

[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=coverage)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Maintainability Rating](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=sqale_rating)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Reliability Rating](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=reliability_rating)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Security Rating](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Bugs](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=bugs)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Code Smells](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=code_smells)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=vulnerabilities)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Duplicated Lines (%)](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=duplicated_lines_density)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Technical Debt](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=sqale_index)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)
[![Lines of Code](https://sonarcloud.io/api/project_badges/measure?project=fga-eps-mds_2026.2-MeasureSoftGram-Service&metric=ncloc)](https://sonarcloud.io/summary/new_code?id=fga-eps-mds_2026.2-MeasureSoftGram-Service)


## O que é

O **MeasureSoftGram-Service** é a API backend responsável por conter e manipular os dados do MeasureSoftGram: métricas, metas de configuração, análises realizadas, etc. Utiliza a arquitetura MVC / Django REST Framework para estruturação e organização do serviço.

## Como Executar o Projeto

A forma oficial e recomendada de inicializar e interagir com o ambiente de desenvolvimento é através dos comandos do **`Makefile`**.

### 1. Configurar as variáveis de ambiente

A pasta `env-vars/` é **gitignored** (contém credenciais). O repositório traz uma pasta `env-vars-example/` com os templates dos arquivos de ambiente. Para criar a sua pasta de variáveis de ambiente:

```bash
make env
```

*(Copia `env-vars-example/` para `env-vars/` sem sobrescrever arquivos já existentes).*

Os arquivos esperados em `env-vars/` são:

- `.postgres.env` — credenciais do Postgres (`POSTGRES_HOST`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PORT`, `POSTGRES_PASSWORD`).
- `.service.env` — `DEBUG`, `SECRET_KEY`, `GITHUB_CLIENT_ID`, `GITHUB_SECRET`, `GITLAB_CLIENT_ID`, `GITLAB_SECRET`, `GITHUB_TOKEN_ENCRYPTION_KEYS`, `LOGIN_REDIRECT_URL`, etc.

Edite os valores que precisar (em desenvolvimento, os defaults do `env-vars-example` já funcionam para subir o backend).

#### 1.1. Configurar o GitHub OAuth App (login com GitHub em dev)

Os defaults de `GITHUB_CLIENT_ID` / `GITHUB_SECRET` no `env-vars-example/.service.env` são placeholders (`CL13NT1D` / `S3CR3T`): a API sobe, mas o **login real com GitHub** requer um OAuth App próprio:

1. Acesse **GitHub → Settings → Developer settings → OAuth Apps → New OAuth App** (<https://github.com/settings/developers>).
2. Preencha:
   - **Application name**: livre (ex: `MeasureSoftGram (dev)`).
   - **Homepage URL**: `http://127.0.0.1:3000`
   - **Authorization callback URL**: `http://127.0.0.1:3000` — precisa coincidir com o `LOGIN_REDIRECT_URL`. O backend usa esse valor como `callback_url` na troca do `code` (`src/accounts/views.py`); em dev o callback é o próprio frontend, que recebe o `?code=` do GitHub e o repassa ao backend.
3. Clique em **Register application** e gere um **client secret**.
4. Configure os valores em `env-vars/.service.env`:

   ```env
   GITHUB_CLIENT_ID=<client id do OAuth App>
   GITHUB_SECRET=<client secret gerado>
   LOGIN_REDIRECT_URL=http://127.0.0.1:3000
   ```

5. Reinicie o serviço (`make restart`).

> **Produção:** Use um OAuth App separado com a *Authorization callback URL* apontando para o domínio real de produção e as credenciais no `env-vars/.service.env` do servidor. Os placeholders de PROD estão comentados no `env-vars-example/.service.env`.

#### 1.2. Configurar a aplicação OAuth do GitLab (login com GitLab em dev)

O login com GitLab é opcional: sem `GITLAB_CLIENT_ID` / `GITLAB_SECRET` a API sobe normalmente e o endpoint `POST /api/v1/accounts/gitlab/validate/` responde `valid: false` ("Backend GitLab credentials are not configured"). Para o **login real com GitLab**, crie uma aplicação OAuth própria:

1. Acesse **GitLab → Edit profile → Applications → Add new application** (<https://gitlab.com/-/user_settings/applications>).
2. Preencha:
   - **Name**: livre (ex: `MeasureSoftGram (dev)`).
   - **Redirect URI**: `http://127.0.0.1:3000` — precisa coincidir com o `LOGIN_REDIRECT_URL`, assim como no GitHub. O backend usa esse valor como `callback_url` na troca do `code` (`GitlabLoginViewSet` em `src/accounts/views.py`).
   - **Confidential**: marcado.
   - **Scopes**: `read_user`, `openid`, `profile` e `email` (os mesmos pedidos pelo Front e configurados em `SOCIALACCOUNT_PROVIDERS["gitlab"]`). Sem eles o GitLab responde `invalid_scope`.
3. Clique em **Save application** e copie o **Application ID** e o **Secret** (o secret só é exibido uma vez).
4. Configure os valores em `env-vars/.service.env`:

   ```env
   GITLAB_CLIENT_ID=<application id>
   GITLAB_SECRET=<secret>
   LOGIN_REDIRECT_URL=http://127.0.0.1:3000
   ```

5. No Front, configure o mesmo `GITLAB_CLIENT_ID` (variável de build do Next.js) e reinicie o serviço (`make restart`).

Endpoints envolvidos: `POST /api/v1/accounts/gitlab/validate/` (verificação das credenciais antes do redirecionamento) e `POST /api/v1/accounts/gitlab/login/` (troca do `code` pelo Token da API). O token de acesso do GitLab é salvo no campo `gitlab_access_token`, cifrado com a mesma chave da seção 1.3.

> **Produção:** Use uma aplicação OAuth separada com a *Redirect URI* apontando para o domínio real de produção e as credenciais no `env-vars/.service.env` do servidor.

### 1.3. Configurar a chave de cifragem dos tokens

Antes de migrar o banco ou iniciar a stack, gere uma chave Fernet exclusiva
para o ambiente e preencha `GITHUB_TOKEN_ENCRYPTION_KEYS` em
`env-vars/.service.env`. Veja os comandos e as instruções de backup em
[Segurança](docs/seguranca.md). O template deixa essa chave vazia de propósito.

### 2. Setup Completo da Stack (Do zero ao ambiente pronto)

Para criar os arquivos de ambiente (se não existirem), construir as imagens Docker, subir os containers e aguardar o healthcheck da API:

```bash
make setup
```

A API estará disponível em [http://localhost:8080/](http://localhost:8080/).

### 3. Desenvolvimento com Hot-Reload

Para rodar a aplicação em desenvolvimento com sincronização de código e reinstalação automática de dependências em tempo real (`develop.watch` no `docker-compose.yml`):

```bash
make dev
```

### 4. Carga Inicial de Dados (Seed)

Para popular os dados iniciais de entidades suportadas e os dados de demonstração dos dashboards:

```bash
make seed
```

A demonstração usa o mesmo pipeline da Action: cada `QualityAnalysis` (AQ) tem métricas,
medidas, subcaracterísticas, características e TSQMI com o mesmo `analysis_id`, repositório
e instante de coleta, além da configuração usada. O payload inclui dívida técnica
(`sqale_debt_ratio`); as notas das badges A–E também são calculadas pelo Core. O exemplo
N/A permanece sem análise.

O `load_initial_data --fake-data` cria duas releases contínuas por produto e 35 análises
por repositório comum: histórico a cada três dias, amostras nos limites das releases e
uma coleta anterior à primeira janela. As badges usam uma AQ completa por faixa.
A AQ não tem FK para release: a consulta compara seu `created_at` com `[start_at, end_at]`
em data local. Uma coleta fora da janela permanece no histórico do repositório.

Sem `--fake-data` ou `CREATE_FAKE_DATA=TRUE`, o comando carrega somente a metodologia.
Produção mantém `CREATE_FAKE_DATA=FALSE` (sem dados de demonstração e sem usuário `admin/admin`).
Nenhum administrador é criado sem `SUPERADMIN_*`.
O usuário de demonstração vem de `SEED_GITHUB_USERNAME` e `SEED_GITHUB_EMAIL`.

Outros comandos de gerenciamento úteis para saneamento e testes (BUG05.04 / E2E de sistema):

- `python manage.py limpar_seed_demo`: remove os dados de demonstração locais sem afetar organizações reais importadas do GitHub/GitLab.
- `python manage.py seed_e2e`: prepara a massa determinística usada pela suíte E2E de sistema na Platform (`sis-01` a `sis-05`).

> **Pesos qualitativos (AHP):** as comparações par a par e a razão de consistência (CR) são armazenadas de forma imutável em `ReleaseConfigurationComparison` (relacionada 1:1 com `ReleaseConfiguration`), expostas nos endpoints `ahp/scale` e `ahp/calculate` do produto.

#### Reconstruir a massa de homologação (Task 36.05)

Execute na instalação do Service que recebeu a 36.06 e esta alteração. Faça um backup
antes de reconstruir a massa:

```bash
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > homolog-antes-msg36.dump
docker compose exec service python manage.py migrate
docker compose exec service python manage.py load_initial_data --reset-demo-analyses
docker compose exec service python manage.py check_demo_analyses
```

O reset apaga as AQs antigas e suas cinco camadas em cascata **somente nas organizações
locais de demonstração**. Organizações importadas do GitHub ou GitLab são preservadas,
mesmo quando têm nomes iguais aos exemplos. As releases existentes são preservadas.
A limpeza e a recarga formam uma transação: se o cálculo falhar, a massa anterior volta.
Repetir o reset mantém as contagens, sem acumular análises.

`check_demo_analyses` é uma auditoria sem escrita. Falha com código de saída diferente de
zero se encontrar camada ausente, repositório ou timestamp divergente, AQ parcial,
configuração ausente/de outro produto, nota fora de [0, 1] ou timeline descontínua.
Também informa quantas AQs estão dentro e fora das janelas/seleções de releases.
Dados falsos antigos em produtos reais, sem identificação de origem, exigem avaliação
separada; o reset não tenta adivinhar quais registros devem ser removidos.

Na homologação, confira as duas releases e os dados de realizado/TSQMI por repositório.
O primeiro dia e o último dia de cada janela devem incluir as respectivas AQs. A coleta
anterior à primeira release deve aparecer no histórico do repositório e ficar fora das
releases. Confira também as badges A–E e N/A. A auditoria não substitui essa validação visual.

#### Histórico adicional

O `seed_demo_data` gera coletas a cada três dias nos últimos 180 dias. Por padrão, seleciona
somente repositórios locais de demonstração, preservando os exemplos de badges. Pula
repositórios que já possuem AQ. Quando o produto ainda não possui release, cria uma
janela para o período; mantém planejamentos existentes.

Opções (`docker compose exec service python manage.py seed_demo_data ...`):

- `--days N`: dias de histórico (padrão 180).
- `--repos "repo-a,repo-b"`: seleciona explicitamente os nomes, inclusive fora das organizações de demo; use com cuidado ao limpar.
- `--clean-all`: remove AQs dos repositórios selecionados e recria todas as cinco camadas juntas.
- `--clean-tsqmi`: alias de `--clean-all`; não remove uma camada isolada.

#### Conferir o nível Métrica da Distribuição Estatística

No front, abra um produto, escolha a segunda release de demonstração e um repositório, vá em **Distribuição Estatística** e selecione o nível **Métrica** com `total_issues` (ou outra métrica do GitHub). Devem aparecer o histograma, a densidade e a dispersão na escala da métrica.

Pela API, com o token de um membro da organização (o `msgramteste`, criado pelo `load_initial_data`):

```bash
# ids da segunda release de demonstração e dos repositórios do produto
docker compose exec service python manage.py shell -c "from releases.models import Release; [print(r.product.organization_id, r.product_id, r.id, r.release_name, list(r.product.repositories.values_list('id', 'name'))) for r in Release.objects.filter(release_name__endswith=' - Release 2')]"

TOKEN=$(docker compose exec -T service python manage.py drf_create_token msgramteste | awk '{print $3}')
curl -H "Authorization: Token $TOKEN" \
  "http://localhost:8080/api/v1/organizations/<org>/products/<produto>/analysis-distribution/?release_id=<release>&repository_id=<repositorio>&level=metric&key=total_issues"
```

A resposta traz em `entity.analyses` uma análise por coleta da release, com os valores na escala original da métrica. Os parâmetros do endpoint estão em [src/endpoints.md](src/endpoints.md#distribuição-entre-as-análises-us2103).

### 5. Configurar os Git Hooks (Pre-commit)

Para garantir a padronização do código e das mensagens de commit no repositório local (validação de Conventional Commits, formatação com Black/isort e linter com Flake8), instale os hooks do git:

```bash
make hooks
```

> O comando detecta automaticamente o gerenciador disponível (`pre-commit`, `uv`, `uvx` ou `pip3`) e instala os hooks de `pre-commit` e `commit-msg`.

---

## Principais Comandos do Makefile

O `Makefile` centraliza todos os comandos essenciais para a operação do projeto:

| Comando | Descrição |
|---|---|
| `make setup` | Setup completo: copia env-vars, builda imagens, sobe a stack e aguarda o healthcheck |
| `make dev` | Sobe a stack com **hot-reload** (`docker compose up --watch`) |
| `make up` | Sobe todos os containers em segundo plano (`docker compose up -d`) |
| `make down` | Para e remove os containers da stack (`docker compose down`) |
| `make restart` | Reinicia todos os containers |
| `make logs` | Exibe e acompanha os logs em tempo real (`docker compose logs -f`) |
| `make ps` | Mostra o status atual dos containers |
| `make build` | Realiza o build das imagens Docker sem cache |
| `make rebuild` | Recria a stack (`down` + `build` + `up`) |
| `make clear` | Remove containers, volumes e órfãos (`docker compose down -v --remove-orphans`) |
| `make seed` | Popula o banco com dados iniciais e de demonstração |
| `make hooks` | Instala os git hooks do pre-commit (Conventional Commits + Linters) |
| `make migrate` | Executa as migrações do banco de dados no container |
| `make migrations` | Cria novas migrações Django (`makemigrations`) |
| `make shell` | Abre o shell interativo do Django (`manage.py shell`) |
| `make superuser` | Cria um superusuário no Django |
| `make bash` | Abre um terminal interativo dentro do container do serviço |
| `make test` | Executa a suíte de testes com pytest (`pytest -v`) |
| `make test-cov` | Executa os testes com relatório de cobertura |
| `make test-smoke` | Executa os smoke tests do modelo matemático |
| `make lint` | Executa a verificação estática com `flake8` |
| `make format` | Formata o código com `black` e `isort` |
| `make migrations-check` | Verifica models sem migration gerada (checagem do CI) |
| `make check` | Executa todas as checagens do CI localmente (`lint` + `test` + `migrations-check`) |

> 📖 **documentação completa:** Para mais detalhes sobre a arquitetura do sistema, integração com outros módulos e guias de uso, acesse a [Documentação Oficial do MeasureSoftGram](https://fga-eps-mds.github.io/MeasureSoftGram-Docs/) e a seção específica do [Componente Service](https://fga-eps-mds.github.io/MeasureSoftGram-Docs/docs/componente-service).

---

## Endpoints

A documentação interativa das rotas da API (Swagger / OpenAPI) está disponível em:
- [http://localhost:8080/swagger/](http://localhost:8080/swagger/)

---

## Como Rodar os Testes

> **Aviso Importante sobre o Banco de Dados:**
> A suíte de testes deste projeto exige **obrigatoriamente um banco PostgreSQL** rodando. O código utiliza funções nativas exclusivas do Postgres (como o comando DISTINCT ON) para lidar com histórico e métricas, o que torna **impossível** rodar os testes utilizando um banco em memória mais simples como o SQLite.

Para facilitar e não exigir que você instale o Postgres na sua máquina física, a solução recomendada é sempre rodar os testes utilizando o container do Docker Compose, já passando a variável de ambiente de testes para garantir que o banco não entre em conflito com os dados de desenvolvimento.


### Via Makefile (Recomendado)

```bash
# Executa todos os testes
make test

# Executa testes com relatório de cobertura
make test-cov

# Executa os smoke tests do modelo matemático
make test-smoke

# Validação completa (lint + testes + migrations)
make check
```

### Localmente com `uv` (Fora do Docker)

O gerenciamento de dependências utiliza [`uv`](https://github.com/astral-sh/uv) com `pyproject.toml` e `uv.lock`.

1. Instale o `uv` (caso ainda não tenha):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
2. Sincronize as dependências:
   ```bash
   uv sync
   ```
3. Execute os testes:
   ```bash
   uv run pytest
   ```

---

## Informações Adicionais

- **Docker Hub:** [MeasureSoftGram Service](https://hub.docker.com/r/measuresoftgram/service)
- **Documentação:** [MeasureSoftGram Docs](https://fga-eps-mds.github.io/MeasureSoftGram-Docs/)
- **Guia de Contribuição:** Veja nosso [Guia de Contribuição](https://fga-eps-mds.github.io/MeasureSoftGram-Docs/docs/como-contribuir) e o arquivo [CONTRIBUTING.md](CONTRIBUTING.md).

## Licença

Este projeto está sob a licença AGPL-3.0.
