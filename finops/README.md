# NOVA FinOps — custos e telemetria AWS

Sistema independente, em Python/Bash, com Cost Explorer, CloudWatch, ECS, RDS, NAT, ALB, Logs, histórico SQLite, API e dashboard HTML local.

**Escopo:** conta configurada em `config/dev.env` ou no arquivo local indicado por `NOVA_CONFIG_ENV`, região `us-east-1`, projeto `cloudstart/dev`. A identidade STS precisa corresponder à conta configurada. Não exporte chaves de acesso manualmente.

## Dados reais vs estimados

- **Faturamento:** AWS Cost Explorer / `UnblendedCost` diário por serviço, consultando conta inteira e filtrando por `Project=cloudstart` + `Environment=dev`. Valores podem ter atraso, serem estimados ou sofrer revisões. **Não são custos em tempo real.**
- **Operação quase em tempo real:** ECS running/desired, vCPU/GiB alocados, médias CPU/memória CloudWatch, classes RDS, conexões, NAT, ALB e grupos CloudWatch Logs.
- **Logs opcionais:** com `--logs`, conta até 100 eventos com texto `ERROR` por grupo em 15 minutos. **Não grava conteúdo dos eventos**, apenas contagens e avisos de truncamento.
- **Correlação:** snapshots com timestamp guardados em SQLite, duração das tarefas ECS atuais, vCPU-h e GiB-h provisionados, e custos diários para cruzamento por data. As horas da coorte atual não equivalem a histórico completo de execução. *Não* inventa custo monetário por container: para valores exatos por recurso, configure CUR 2.0/Data Exports, IDs e cost allocation tags.
- **Previsão:** gasto marcado do mês + média dos dias completos × dias restantes. É uma projeção simples, não um orçamento AWS nem previsão garantida.

## Execução (CloudShell)

Use um clone atualizado ou baixe só a pasta do repositório. A branch local divergiu antes; evite rebases se houver commits próprios.

```bash
cd ~/NOVA
git fetch origin main
# Em um checkout atualizado com pasta finops:
bash finops/run.sh collect --days 30 --logs
bash finops/run.sh report --days 30
bash finops/run.sh watch --days 30 --interval 300 --logs
```

O `watch` consulta ECS/CloudWatch a cada >=5 minutos e limita leituras do Cost Explorer a uma por hora (por banco SQLite). **Isso não é streaming AWS.** O script é somente leitura e não instala recursos na conta; chamadas de APIs AWS podem ter custos.

Em outro terminal:

```bash
bash finops/run.sh serve --port 8766
# Abra http://127.0.0.1:8766 no mesmo ambiente (ou use túnel privado).
```

Interface e API `/api/summary`, `/api/history`, `/healthz` ficam restritas ao localhost. **Não publique este serviço em ALB/internet**: não há autenticação própria nem TLS. A interface se atualiza a cada 60s, mas os dados AWS só mudam após coleta do processo separado. CloudShell não garante processos de longa duração.

Exportação CSV:

```bash
bash finops/run.sh export --days 90 --file "$HOME/nova-costs.csv"
```

O histórico fica em `.deploy/finops/<account>/<region>/data.sqlite3`, pasta protegida por permissões Unix. Pode ser perdido se o ambiente CloudShell for descartado; copie-o com segurança ou planeje armazenamento durável.

## Permissões mínimas (somente leitura)

`sts:GetCallerIdentity`, `ce:GetCostAndUsage`, `ecs:DescribeServices`, `ecs:DescribeTaskDefinition`, `cloudwatch:GetMetricStatistics`, `rds:DescribeDBInstances`, `ec2:DescribeNatGateways`, `elasticloadbalancing:DescribeLoadBalancers`, `logs:DescribeLogGroups`, e opcionalmente `logs:FilterLogEvents`. Necessário habilitar **cost allocation tags** no AWS Billing para atribuição completa.

## Precisão, cobertura e custos

- Cost Explorer é atualizado com atraso. Valores do dia corrente podem estar incompletos.
- Tags no Terraform não garantem visibilidade histórica em Cost Explorer. Custos não etiquetados, compartilhados e de outras contas não são rateados.
- `account_billed_usd` inclui todos os gastos da conta, não apenas NOVA.
- A captura de logs usa correspondência literal `ERROR`; falhas com outros textos não são contadas.
- Nem CloudWatch Logs `storedBytes` nem média `IncomingBytes` representam custo faturado exato.
- Métricas ECS/RDS refletem utilização; não multiplique diretamente por valores monetários sem uma tabela de preços e modelo de cobrança válidos.
- API de Cost Explorer pode ser cobrada por solicitação; polling frequente de API não é gratuito por definição.
- O módulo não provisiona CUR, S3, Lambda, EventBridge, budgets, alertas externos, IAM ou Grafana.
- Para produção, faltam coleta gerenciada, armazenamento durável, autenticação, alertas e CUR 2.0.

## Testes

```bash
python3 -m compileall -q finops
python3 -m unittest discover -s finops/tests -v
bash -n finops/run.sh
```

Orçamento opcional: `export NOVA_FINOPS_MONTHLY_BUDGET_USD=100` (alerta apenas na API, nenhum AWS Budget é criado).


## Preços oficiais e AWS Pricing Calculator API

O comando abaixo consulta **AWS Price List Query API** em `us-east-1` e procura SKUs públicos On-Demand compatíveis com o inventário atual; registra somente correspondências não ambíguas.

```bash
bash finops/run.sh pricing
bash finops/run.sh report
```

Para consultar uma **estimativa de workload já existente** na AWS Pricing Calculator (somente leitura):

```bash
bash finops/run.sh pricing --calculator-id SEU_ID_EXISTENTE --force
```

Ou: `export NOVA_FINOPS_CALCULATOR_ID=SEU_ID_EXISTENTE` e execute `pricing --force`.

- IAM adicional: `pricing:GetProducts` e opcionalmente `bcm-pricing-calculator:GetWorkloadEstimate`.
- A região da consulta de preços é `us-east-1`, com localização do produto `US East (N. Virginia)`.
- São usados preços públicos sob demanda (quando um SKU exato e unidade são confirmados); valores sem correspondência são **indisponíveis**, nunca inventados. Os exemplos com 4 e 6 tarefas são **cenários parciais** de 730 horas por mês, não garantias de cobrança.
- A Pricing Calculator API é um serviço distinto da Price List API. A integração consulta estimativas **já criadas**; **não cria** workloads automaticamente, evitando operações de escrita ou cobrança inesperada por estimativa.
- Há custos **não cobertos**, entre eles volume NAT, consumo ALB/LCU, RDS storage/IOPS, transferência de dados, logs, IPv4, ECR e outros. Portanto, nenhum subtotal desta ferramenta deve ser apresentado como custo total da aplicação.
- A comparação com Cost Explorer só faz sentido para períodos e escopos equivalentes. Uma projeção de 730 horas não equivale a uma fatura acumulada de 30 dias.
- `pricing` usa cache no SQLite por 24 horas. `pricing --force` força atualização e pode gerar novas consultas às APIs; `collect` e `watch` continuam independentes.

Histórico antigo sem metadados de conta não é adotado automaticamente: conserve o arquivo original e use o novo banco isolado. Totais sem linhas de faturamento são `null` (indisponíveis), não US$ 0. O dashboard HTML já representa `null` como indisponível.

## INF-33 — revisão de orçamento e cobertura

`bash finops/run.sh budget-review --name NOME_EXISTENTE --max-usd VALOR_APROVADO` verifica um orçamento mensal COST em USD e alertas ACTUAL/FORECASTED com destinatários configurados. Não cria orçamentos, não imprime destinatários e não comprova entrega. IAM adicional: budgets:ViewBudget (verificar autorização das APIs de descrição). Revise filtros e confirmação dos destinatários; orçamento não é limite rígido de gastos.

Os preços Fargate Linux usam usage types exatos x86/ARM; NAT e ALB usam SKUs específicos por hora. As taxas de processamento NAT e LCU são consultadas, porém o subtotal não assume volume de tráfego. Preços são consultados ao vivo somente na fase AWS. Cache de faturamento respeita a janela consultada, respostas vazias preservam histórico, e previsão usa somente dias completos observados no mês corrente. Dados antigos continuam sujeitos a revisão; confira billing_status e billing_refreshed_at. Use diretório privado 0700 para SQLite e backup consistente em armazenamento autorizado; coleta gerenciada durável e notificações reais continuam pendentes.


## Round 18 — Billing scope, durable host and budget alerts
Cost Explorer queries now explicitly select LINKED_ACCOUNT for both totals and tagged costs. If the account type/permissions reject this filter, report unavailable instead of falling back to organization-wide totals. First successful scoped refresh archives prior unverified rows in cost_legacy_unverified; partial refreshes preserve rows for missing scope/day pairs, mark partial and expose coverage count. Neither cached totals nor coverage prove invoice finality. Historical forecast can still include older retained days; review freshness and missing-day status before acting. No CE calls executed in development.

For an authorized persistent Linux host (not ephemeral CloudShell), provision a private 0700 directory on approved encrypted durable storage, set absolute NOVA_FINOPS_DB and NOVA_CONFIG_ENV, and invoke finops/collect-once.sh from a separately configured scheduler no more often than every 15 minutes. It locks locally and returns nonzero for partial/failing collection. Use instance/workload identity, not exported long-lived keys. No scheduler is installed or enabled here. Set the DB path per account/region; bind_account rejects mixing. The backup/verify-backup commands use SQLite online backup API, preserve original file, require an explicit account and a new private output directory, verify integrity and hash. Copy verified backup to authorized durable storage separately; do not copy WAL databases with plain cp or commit data. Example: bash finops/run.sh backup --account <account> --directory <new-private-path>. Use verify-backup with the same flags. Do not overwrite a running DB; recovery is separate.

The optional Terraform finops_budget.tf creates a monthly COST budget with ACTUAL 50/80/100 and FORECASTED 100 percentage alerts through an existing approved SNS topic. Default disabled. Specify approved USD amount and explicit scope: account-total only after verifying actual account billing scope, or linked-account only after verifying management-account filter support (member accounts may reject this filter). The Terraform guard requires an existing same-account topic ARN; it does not create policy/subscribers or prove delivery. Confirm Budgets publish policy, subscription and billing scope first. AWS Budgets notifications can lag and are not a hard cap. No automatic restrictions or shutdown actions. Review prevent_destroy and dedicated plan; do not bypass normal CD guard. IAM/policy, price coverage, real alert delivery and scheduler execution remain unverified. References: https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/budgets_budget and https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-sns-policy.html.


## Persistent Linux user timers (opt-in)
The versioned files in ops/systemd provide collection every 15 minutes, one verified SQLite backup daily, and an independent unauthenticated Grafana probe every 5 minutes. They are not installed by Terraform or by CI. On an approved durable Linux host (not CloudShell), use a dedicated unprivileged account with its own workload IAM identity, pinned clean checkout, and private 0700 data/backup/evidence directories outside the checkout. Copy ops-scheduled.py and config.example.json to ~/.config/nova-ops/ (config.json must be mode 0600). Replace every example value, including exact full release commit and absolute canonical paths; private account metadata must match the reviewed backend. Copy nova-ops@.service and the three .timer files to ~/.config/systemd/user/. Run systemctl --user daemon-reload, review the config, start each service manually and inspect the private *-latest.json before enabling timers with systemctl --user enable --now nova-ops-collect.timer nova-ops-backup.timer nova-ops-probe.timer. A user service requires an active user manager; an administrator must explicitly approve linger or a dedicated always-on host. The probe needs an independently located network for meaningful external evidence. No raw child output, credentials or billing records are sent to journald. PASS/PARTIAL/FAIL are retained as latest private evidence; failed setup may only appear in service status. The backup count ceiling is a safety stop, not retention automation; verify and archive backups independently before reviewed deletion. Costs of host, API requests and durable storage are not capped by timers. This is not a distributed lock, signed provenance, or notification delivery proof. No scheduler enabled in AWS.

## SNS wiring review (no message sent)
Run python3 scripts/sns_delivery_review.py --account ACCOUNT --topic ARN --kind budget --budget-name cloudstart-dev-monthly-cost, or --kind monitoring (add --no-alb for intentionally disabled public ALB). Reviews exact SNS topic owner and standard topic, actual alarm/budget targets, source-scoped resource policy statements and confirmed subscriptions without exposing endpoints. Requires read-only SNS GetTopicAttributes/ListSubscriptionsByTopic/GetSubscriptionAttributes, CloudWatch DescribeAlarms, Budgets view permissions as appropriate. Strict policy shape may reject legitimate alternate policies; KMS authorization needs separate review. Always returns partial exit 2 for completed review because delivery/effective IAM is not proven. No publish, subscribe or resource creation. Use independent approved end-to-end alarm and budget evidence before marking acceptance.

## Optional managed SNS topics
Set enable_managed_notification_topics=true and observability_cost_approved=true only in a separately approved plan. The output nova_notification_topic_arns lists two dedicated KMS-encrypted topics. Review KMS producer permission and topic policy, approve subscribers separately, confirm subscription, then supply the reviewed topic ARN to monitoring_alarm_sns_topic_arn or finops_budget_sns_topic_arn. No recipient or message content in Terraform. Do not enable both optional budget and new topic in one unreviewed plan. The current CD guard deliberately rejects these new resources. AWS references: https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-sns-policy.html and https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Notify_Users_Alarm_Changes.html. Real notification tests and costs pending.

## ECS-native FinOps collection and Grafana

The primary AWS runtime is the dedicated \`finops-collector\` sidecar in the
NOVA monitoring Fargate task. It publishes Cost Explorer and Price List data,
running Fargate capacity, idle-capacity recommendations, and an optional
existing AWS Pricing Calculator estimate to the Zabbix trapper. The three
managed Grafana dashboards (28–30) consume those samples through the current
authenticated Grafana service. The existing local SQLite/CLI collector remains
available for ad-hoc CloudShell analysis, reports and CSV export; it is not
the production continuous collector.

### Runtime configuration

\`finops_collection_interval_seconds\` controls operational sampling
(300–3600 seconds, default 900). Cost Explorer refresh is independently
rate-limited to one refresh per hour. Public Price List refresh is daily.

\`finops_calculator_estimate_id\` is an optional lowercase UUID of an existing
AWS Pricing Calculator workload estimate. The worker performs only
\`GetWorkloadEstimate\`; it does not call create/update/delete APIs.

\`finops_monthly_budget_usd\` is an optional dashboard reference. It does not
create an AWS Budget or set an enforcement limit. The existing
\`finops_enable_budget\` remains false unless a separately approved monthly
threshold and notification destination are configured.

### Data quality and limitations

The worker queries Cost Explorer for the deployment account, then queries the
NOVA scope using the user-defined cost-allocation tags
\`Project=cloudstart\` and \`Environment=dev\`. These tags must be activated in
AWS Billing before tagged costs are available. Total account billed costs and
tag-attributed NOVA costs are separate measures; an empty/unavailable tag
filter is never converted to zero spend.

Fargate vCPU/GiB-hours are sampled from running ECS tasks and task-definition
CPU/memory allocations. They are operational interval samples, not exact
billable usage.
Fargate cost in dashboard 29 is the estimate for the current collection
interval: sampled vCPU/GiB-hours multiplied by exact public On-Demand rates.
It is not a monthly total or an invoice value. The worker publishes it only
when a single CPU architecture and both exact prices are available; mixed
architectures or ambiguous SKU matches remain blank.
 Cost Explorer can lag; recent periods may be estimated or
revised. Public Price List rates are On-Demand and may omit discounts,
Savings Plans, Reserved Instances, credits, taxes, data processing, storage,
IOPS, transfer, and other usage-specific dimensions. The monitoring
run-rate and potential savings are clearly estimates, not realized savings.

Cost Explorer's native daily forecast is preferred for the remaining month,
with daily 85% prediction bounds added to actual month-to-date spend. Summing
those daily bounds produces a component-wise envelope, not a joint 85%
month-level confidence interval. The tagged project uses its own seven-day
rolling estimate, independent of the account forecast. Anomaly
counts are read from Cost Anomaly Detection only when an existing monitor ARN
is configured using `finops_cost_anomaly_monitor_arn`.

The Cost Explorer resource breakdown reports NAT, RDS, ALB, ECR and CloudWatch
service totals when their tagged usage lines exist. CloudWatch is deliberately
an aggregate for the service (logs, metrics, alarms and related charges), not
a Logs-only figure. Unsupported or unambiguous price dimensions remain blank.


**IAM boundary:** ECS shares one task role across containers in a task. The
FinOps statements are an additional inline policy on the existing monitoring
task role; therefore the worker also inherits the monitoring role's current
read-only CloudWatch/RDS/EC2, encrypted dashboard-bundle and ECR inventory
permissions. It has no Secrets Manager read permission and no database
credentials. A separate ECS task/service would be required for an independent
IAM principal, but would add a separate Fargate workload and private Zabbix
networking.

The Pricing Calculator panel appears only when an existing estimate ID is
configured and readable in the account. No estimate is created by the worker.
The sidecar reads AWS telemetry and writes only the two encrypted report snapshots with temporary ECS task credentials and cannot
scale services, change task counts, write budgets, create monitors, or alter
AWS resources.

### Runtime acceptance

The deployment gate requires a current-task CloudWatch event confirming both ECS usage samples were acknowledged by Zabbix, not merely a pricing-age or billing sample. Health checks report missing recent ECS samples as a warning. AWS billing availability, tag coverage and optional estimate/anomaly configuration are separate checks. Failed ECS inventory reads never reuse previous inventory under a new timestamp. The worker does not log account IDs or cluster names.

The worker additionally mirrors tagged MTD project spend into the executive dashboard, and publishes current ECS task health/startup/rollout observations only when known. FinOps source status is sent to NOVA-Collector; account and tagged-billing availability are evaluated separately on each hourly refresh. No additional AWS API requests or write permissions are introduced.


## Private ECS cost report (HTML / spreadsheet / PDF)

The ECS sidecar emits versioned billing and operational aggregates to its
two fixed private SSE-KMS S3 objects in the existing monitoring assets bucket. Billing includes all returned
Cost Explorer SERVICE × USAGE_TYPE groups, separate account and tagged NOVA
scopes, and daily estimated flags. No raw application logs, account identifiers,
credentials or task ARNs are included. Cost aggregates are sensitive business
information: restrict log-reader IAM and exported files accordingly.

The worker samples AWS/Logs IncomingBytes and IncomingLogEvents by six known
ECS log groups, using the last aligned 15-minute window with a five-minute lag.
No raw log messages are queried. IncomingBytes is not billed bytes; the
CloudWatch service and usage-type amounts come from Cost Explorer. Public
Price List rates and capacity estimates are separate from billed totals.
Missing observations stay null, including sparse logs. The snapshot fails explicitly if it exceeds the 2 MB limit.

Use the AWS-authenticated report exporter (see next section). It does not
expose an unauthenticated ECS/ALB endpoint. No new bucket is introduced. The shared task role receives only PutObject for two exact object keys and KMS GenerateDataKey scoped to their S3 encryption contexts. No delete, list or broad read permission is added.


### Export using AWS CloudShell or an authorized workstation

After deploying the ECS worker, run:
    python3 finops/ecs_report.py --account YOUR_AWS_ACCOUNT_ID --output ~/nova-finops-report

The destination must not exist. The exporter accepts snapshots no older than 48 hours from
the existing encrypted snapshots and verifies caller account and encryption. It uses the
AWS CLI, Python standard library and no external packages. Open report.html
locally: filter tables, review source freshness and use "Exportar PDF /
imprimir" to save a PDF via the browser. The bundle also includes a native
multi-sheet Excel XLSX, separate UTF-8 CSV tables and complete JSON. XLSX
preserves numeric values; CSV protects formula-like source labels. No export
contains raw log payloads or secrets. Download via the CloudShell file
download interface; keep the reports private. Operator needs
ecs:DescribeServices, ecs:DescribeTaskDefinition, s3:GetObject on the exact snapshot keys and kms:Decrypt scoped to them. No public report server is opened.

Billing totals and operational samples have independent timestamps and are
not combined. The existing authenticated Grafana dashboards remain the live
interface; the HTML report is an offline snapshot, not an independently
hosted authenticated web service. Further breakdown by resource ID requires
CUR/Data Exports or separately reviewed resource-level billing telemetry.

Billing also requests UsageQuantity alongside UnblendedCost, grouping by SERVICE and USAGE_TYPE in the same Cost Explorer calls. A quantity and effective USD/unit are shown only when all rows have a consistent known unit; no heterogeneous quantities are summed. Public Standard ingestion first-tier reference is resolved from a unique AWS Price List SKU; illustrative per-log-group ingestion is bytes / 1e9 times that reference, not the actual bill or contracted rate. Tiering, free allowances, log class, compression/billing units and storage/query charges can differ. No figure is added to billed totals. AWS references: https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetCostAndUsage.html and https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/cloudwatch_billing.html.

## Post-deploy complete audit (CloudShell)

Run from a trusted checkout after deployment, with the account configuration already generated:

    python3 scripts/nova-validar-tudo.py --account YOUR_AWS_ACCOUNT_ID --repo "$PWD"

The audit verifies AWS account scope, remote state metadata, ECS, ALB, RDS, monitoring, current-task FinOps events, private temporary exports, SNS wiring, and offline repository contracts. It does not apply Terraform, change AWS resources, or transmit passwords. It writes a private nova-validacao-*.txt report in the operator's home directory; raw API responses and financial amounts are excluded. Exit 0 means no failed or skipped checks, 1 means failure, 2 means warnings or skipped checks. Use --skip-terraform to omit static provider validation. Authenticated Grafana/Zabbix UI, PDF rendering, and actual SNS delivery remain manual acceptance checks. AWS API calls can incur normal usage charges.

Financial aggregates are never emitted to CloudWatch Logs; only status and counters remain. The existing private monitoring assets bucket is versioned; prior object versions expire after 30 days under its existing lifecycle. It is not a financial archive: intentional environment teardown can delete snapshots. The operator must preserve approved exports separately. No new AWS resources or broader guard exceptions are required for this change.

## CloudWatch coverage diagnostics
Each collector cycle now emits a separate coverage-detail event with missing/stale contract keys, namespace, metric name, statistic and period. It contains no dimension values, sample values or resource identifiers. The read-only audit prints these identities only when the detail timestamp matches the coverage summary. Missing does not imply a failure or zero: sparse event metrics, delay and unsupported dimensions must be distinguished with live evidence. The healthcheck uses current-task bootstrap evidence and a recent acknowledged collector cycle rather than inspecting a single historical log page.

## ECS task definition size protection
The monolithic monitoring collector no longer embeds the derived dashboard catalog in the ECS environment. It downloads the existing private SHA-256-verified dashboard bundle and derives the same query inventory at startup. The split candidate retains its legacy embedded catalog fallback. The deploy script checks the rendered monitoring container-definition size before exact plan approval, with a conservative 60,000-byte limit below ECS's 65,536-byte maximum. Unknown or oversized payloads fail closed. No additional bucket or IAM access is needed for this change.

## Billing access and price units
The collector uses the exact account primary billing view. Its task role includes `billing:GetBillingViewData` on that view alongside the two Cost Explorer read actions. Known AWS error codes are logged without raw messages or billing payloads. Price units are matched case-insensitively because AWS returns `hours` for Fargate. The audit includes both RDS rates in its denominator and lists missing rate keys. Project/Environment cost allocation tags must be activated by the account administrator; the runtime role does not activate or backfill tags. Historical backfill is an explicit account-wide billing action.

## External FinOps worker source
The monolithic task loads the worker from the existing encrypted private monitoring assets bucket at `finops/worker.py`, using an exact-object read/decrypt grant. The expected SHA-256 is pinned in the task definition; the loader rejects mismatched or oversized bytes before executing. No runtime upload permission to the worker object is granted. On rollback, redeploy the corresponding Git commit to restore the matching worker object before starting its task revision; old tasks with a different pinned digest fail closed if restarted against a newer object. The existing versioned bucket preserves prior versions temporarily. The 60,000-byte deployment guard remains unchanged.

## ECS rollout and Cost Explorer authorization
CloudTrail for the primary billing view request on the live account showed an additional authorization evaluation against the account/region Cost Explorer operation ARN. The policy retains the primary billing view grant and adds only the corresponding exact GetCostAndUsage and GetCostForecast operation ARNs; no wildcard Cost Explorer actions or financial writes. Runtime acceptance still requires a successful ECS billing refresh. The deployment and activation scripts use a bounded 30-minute ECS polling gate (15-second interval), reject failed PRIMARY rollouts and incomplete inventories, and require a single completed deployment, desired running count and zero pending tasks before proceeding.

## Live private FinOps portal (ECS → encrypted S3 → HTTPS browser)
The existing ECS sidecar publishes a self-contained live HTML report to the fixed private SSE-KMS object finops/live-report.html, using the same renderer as the offline exports. The operational default is now 300 seconds; billing remains hourly and Price List daily. The browser refreshes the signed HTML URL every 60 seconds (pauses while filtering or hidden; manual checkbox), and displays publication age and a stale warning. AWS billing is not live second-by-second. The worker caches the current hourly billing aggregate in memory and never substitutes zero for unavailable data. No public ALB route, new bucket, service, database, or public S3 ACL is created. The renderer is downloaded by the existing loader and checked against its SHA-256 digest before execution. The ECS role has exact S3/KMS read permission on the renderer and write permission on the single HTML key; the browser signer needs s3:GetObject and kms:Decrypt for the HTML key. After a successful deployment and publication, in private CloudShell run:

    bash finops/live-url.sh YOUR_AWS_ACCOUNT_ID

Open the generated URL in your own browser. This is a temporary bearer credential over HTTPS, not a user login. Anyone possessing it can access the report until expiry (at most 15 minutes, or earlier if credentials expire). Never send it to chat, logs, screenshots or third parties; avoid displaying the URL bar in a demo. Re-run the command to renew. Existing offline reports remain available. The versioned bucket expires noncurrent objects after 30 days; more frequent publications create additional requests and stored versions. No per-resource exact billing, permanent authenticated ALB portal or guaranteed subminute telemetry is claimed. Browser rendering, reload, expiry and real AWS publication require live acceptance. Rollback restores both matching source assets before old tasks restart; digest mismatches fail closed.

## Expanded private FinOps analytics
The worker now queries bounded monthly Cost Explorer aggregates (up to 13 calendar months including current partial month), separate account and tagged project scope, current-month region/service, purchase type/service and record type/service. It refreshes these independent views daily, never sums overlapping views, retains USD as the authoritative currency, and publishes BCB PTAX USD sell conversion as an indicative BRL reference when available. It also shows per-service actual costs, identifiable transfer usage-type charges and Fargate capacity/shutdown scenarios. The report includes these extra sections in HTML/CSV/XLSX/JSON, without creating a new service, database or bucket. Historical aggregates are rebuilt from Cost Explorer; the existing encrypted current object and 30-day noncurrent versions are not an indefinite archive. Savings Plans/RI purchase-type and charge breakdowns are not utilization/coverage percentages. No commitments are purchased. Resource-ID CUR 2.0, split container allocation, cross-account IAM/role onboarding, exact transfer origin/destination and abandoned resource discovery require a separate approved data/permissions design; no account setting is enabled automatically. Reference: https://docs.aws.amazon.com/cur/latest/userguide/dataexports-create-standard.html ; https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetCostAndUsageWithResources.html. BCB rate is indicative and can be unavailable or dated; no hardcoded exchange rate. Extra Cost Explorer calls are limited to 12 pages per independent daily query; API/S3/KMS charges can apply. Current-month comparison is not a comparison of complete months. RDS exact usage-type price filter is a candidate and must be confirmed in AWS.

### Monitoring-only deploy
From a clean main checkout with the existing account configuration and credentials, run `bash finops/deploy-only.sh EXPECTED_ACCOUNT_ID`. The script pulls main, obtains deployed image tags and current task identity, plans the complete state, blocks changes outside monitoring task/service and two existing source objects/FinOps IAM, checks task size, requires approval of the exact saved plan, applies, verifies the new monitoring revision and latest publication, and confirms frontend/backend definitions and desired counts were preserved. It never builds images, changes credentials, runs application migrations or creates other infrastructure. The monitoring singleton can be unavailable temporarily. No unattended GitHub CD or live AWS execution is implied. The signed URL remains private and short-lived.
