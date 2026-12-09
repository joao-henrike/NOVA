# NOVA split monitoring — task-definition candidate

## Escopo e ativação

O arquivo monitoring_split_tasks.tf define quatro famílias Fargate isoladas: Zabbix Server, Zabbix Web, Grafana (com um sidecar Nginx de reverse proxy mTLS) e Collector. O registro é controlado pela variável monitoring_split_task_definitions_candidate, cujo padrão é false.

O registro cria somente revisões de task definition. Ele não cria serviços ECS, não inicia tasks, não invoca RunTask, não registra instâncias no Cloud Map, não anexa target groups do ALB, não inicializa PostgreSQL e não altera a task/service combinado existente. O inicializador fresh do banco dividido também continua sendo apenas uma task definition separada; não deve ser lançado automaticamente.

A flag exige sandbox dev revisado e distinto, namespace Cloud Map privado e candidatos de rede, identidades separadas, imagens wrapper imutáveis, task definition independente do DB init, CA RDS e DNs exatos para os certificados. O candidato ainda não está aprovado para apply, cutover ou produção.

## Limites por task

| Task family | Containers da aplicação | Perfis materializados | Intenção de acesso a secrets |
|---|---|---|---|
| zabbix-server | Zabbix Server | zabbix-server | Certificado/chave privada do servidor, CA de clientes e credencial própria do banco Zabbix |
| zabbix-web | Zabbix Web/Nginx | zabbix-web | Certificado/chave do Nginx, CA de confiança dos clientes, CA do Zabbix Server, identidade cliente do frontend e credencial do banco Zabbix |
| grafana | Grafana + proxy Nginx mTLS | grafana-zabbix-client, grafana-proxy-server | Admin/db/encryption do Grafana, identidade cliente Grafana→Zabbix e identidade do servidor proxy |
| collector | Collector | collector-sender, collector-grafana-proxy-client, collector-zabbix-web-client, collector-grafana-datasource-client | Identidades cliente do Collector para sender/APIs, senha admin do Grafana e senha API do Zabbix; nenhuma chave privada de servidor |

Cada task tem execution role e task role ECS próprios. O Collector precisa de uma cópia da identidade cliente datasource do Grafana porque a rotina atual de inicialização configura o datasource pelo endpoint API do Grafana. Ele envia essa chave/certificado como material seguro de datasource ao Grafana. Uma task bootstrap one-shot separada poderá remover essa autorização adicional no futuro. O Collector não recebe as chaves privadas de servidor do Zabbix Server, Zabbix Web ou proxy Grafana.

Cada task executa um sidecar curto de materialização. Ele grava apenas os perfis permitidos para aquela task em volumes locais da própria task. Chaves privadas ficam em modo 0400; certificados e CAs em 0444; diretórios de perfil em 0700 e pertencentes ao UID/GID consumidor. Os containers de aplicação montam os diretórios TLS em modo read-only. O init container também prepara a propriedade dos volumes temporários/de dados antes do start do serviço.

O Collector usa uma imagem AWS Lambda Python 3.12 fixada por digest para disponibilizar boto3 sem pip install no startup. O ECS substitui o entrypoint da imagem Lambda para executar os scripts Python como um container comum de longa duração. O digest exato ainda precisa ser revisado e testado em Fargate. A documentação AWS descreve a imagem base Python e os SDKs incluídos no runtime: https://docs.aws.amazon.com/lambda/latest/dg/python-image.html. O digest torna a versão do SDK incluída reproduzível.

## Digests obrigatórios para registrar as tasks split

O gate Terraform de registro split exige referências imutáveis no formato `imagem@sha256:<64 hex>` para **Zabbix Server**, **Zabbix Web** e **Grafana**, além dos digests já exigidos para o runtime Python, Nginx e PostgreSQL 16 do inicializador fresh. Tags de versão como `alpine-7.4.15` e `13.2.3` não satisfazem esse gate.

Os valores de `config/dev.tfvars` continuam usando tags de versão intencionalmente, pois pertencem ao serviço combinado atual. Não copie esses valores para a ativação split. Obtenha os digests das imagens exatas a partir dos registros upstream, confirme arquitetura/plataforma suportada pelo Fargate, valide os artefatos e forneça os overrides somente no workspace privado do sandbox. Não grave credenciais nem bundles PEM em tfvars versionado.

A validação offline `test_all_split_application_images_require_immutable_digests` protege essa separação: preserva as tags do serviço combinado e exige digests apenas quando o candidato de task definitions split é habilitado. A precondição não publica imagens, não aplica Terraform e não homologa o runtime.

## Contrato das imagens oficiais Zabbix 7.4

As variáveis TLS foram conferidas contra os arquivos de ambiente oficiais da branch 7.4 do projeto `zabbix/zabbix-docker`:
- [`.env_srv`](https://github.com/zabbix/zabbix-docker/blob/7.4/env_vars/.env_srv): `ZBX_TLSLISTEN`, `ZBX_TLSCAFILE`, `ZBX_TLSCERTFILE`, `ZBX_TLSKEYFILE`, `ZBX_TLS_FRONTENDACCEPT`, `ZBX_TLSFRONTENDCERTISSUER`, `ZBX_TLSFRONTENDCERTSUBJECT`, `ZBX_DBTLSCONNECT` e `ZBX_DBTLSCAFILE`.
- [`.env_web`](https://github.com/zabbix/zabbix-docker/blob/7.4/env_vars/.env_web): `ZBX_SERVER_TLS_ACTIVE`, `ZBX_SERVER_TLS_CAFILE`, `ZBX_SERVER_TLS_KEYFILE`, `ZBX_SERVER_TLS_CERTFILE`, `ZBX_SERVER_TLS_CERT_ISSUER`, `ZBX_SERVER_TLS_CERT_SUBJECT`, além dos parâmetros TLS do PostgreSQL.

A imagem upstream de Zabbix Web Nginx 7.4 inclui `/etc/nginx/includes/server-ssl.conf` no servidor HTTPS declarado em `nginx_ssl.conf`; o wrapper deste candidato substitui exatamente esse include e exige certificado cliente no listener HTTPS. O listener HTTP 8080 mantém seu caminho original. Os contratos offline verificam estes nomes e o caminho de include, mas não substituem inspeção da imagem digest final e um teste real de container.

## Caminhos privados de rede

- Collector → proxy mTLS Grafana: TCP 8443.
- Collector → API Zabbix Web: TCP 8443 com certificado cliente.
- Datasource Grafana → API Zabbix Web: TCP 8443 com certificado cliente próprio.
- Collector → trapper Zabbix: TCP 10051 com certificado cliente.
- Frontend Zabbix Web → Zabbix Server: TCP 10051 com sua identidade cliente.
- Somente health checks do Zabbix Server: HTTP TCP 8080 para Zabbix Web e HTTP na `grafana_container_port` para Grafana (padrão 3000). Essas duas rotas só aceitam o security group do Zabbix Server; não expõem nenhuma dessas portas ao Collector nem ao ALB. O ALB público, quando habilitado, alcança apenas o listener HTTP do Grafana na porta configurada.

O próprio listener HTTP do Grafana OSS não é configurado para aceitar mTLS de entrada. O sidecar Nginx termina mTLS na porta 8443 e encaminha somente para o listener loopback do Grafana. O Collector usa esse proxy para a API Grafana; o ALB público, se habilitado, envia o tráfego de navegador ao listener HTTP normal do Grafana.

## Esquema requerido dos secrets do Secrets Manager

Estes são os seletores exatos de campos JSON consumidos pelas task definitions. Eles documentam nomes de campos, não valores de secrets. Nenhum valor é criado por este candidato.

| Secret slot | Payload |
|---|---|
| grafana-admin | Objeto JSON com password |
| grafana-db | String secreta bruta (senha própria do banco Grafana) |
| grafana-encryption | String secreta bruta (chave de criptografia dos dados Grafana) |
| zabbix-db | String secreta bruta (senha própria do banco Zabbix) |
| zabbix-api | String secreta bruta (senha API própria do Zabbix) |
| zabbix-server-tls | Objeto JSON com server_certificate_pem, server_private_key_pem, client_ca_pem |
| zabbix-web-tls | Objeto JSON com nginx_certificate_pem, nginx_private_key_pem, dh_parameters_pem, web_client_ca_pem, zabbix_server_ca_pem, zabbix_web_client_certificate_pem, zabbix_web_client_private_key_pem |
| grafana-zabbix-client-tls | Objeto JSON com ca_pem, client_certificate_pem, client_private_key_pem |
| collector-sender-tls | Objeto JSON com ca_pem, client_certificate_pem, client_private_key_pem |
| grafana-proxy-server-tls | Objeto JSON com server_certificate_pem, server_private_key_pem, client_ca_pem |
| collector-grafana-proxy-client-tls | Objeto JSON com ca_pem, client_certificate_pem, client_private_key_pem |
| collector-zabbix-web-client-tls | Objeto JSON com ca_pem, client_certificate_pem, client_private_key_pem |

A CA do RDS não é segredo. Ela é fornecida separadamente por rds_ca_bundle_pem, validada contra rds_ca_bundle_sha256 e materializada como rds-ca.pem para os clientes PostgreSQL com verify-full.

O contrato dos 12 payloads está em [`split-secret-bundle.schema.json`](split-secret-bundle.schema.json), no formato JSON Schema Draft 2020-12. Para validar um bundle de staging guardado fora do repositório, use por exemplo:

~~~bash
check-jsonschema --schemafile monitoring/split-secret-bundle.schema.json /caminho/seguro/split-secret-bundle.json
~~~

O bundle é apenas um formato temporário de staging: cada entrada top-level deve ser enviada como SecretString separado para o slot correspondente. **Um bundle preenchido não deve ser versionado:** nunca versione PEM, senha ou export de Secrets Manager. O schema valida nomes, tipos, campos obrigatórios, limites e delimitadores PEM; não substitui validação criptográfica de cadeia, SAN/hostname, validade, correspondência certificado/chave nem handshakes reais.


## Teste local de handshake mTLS

O teste offline `finops/tests/test_monitoring_mtls_handshake.py` gera uma CA, um certificado servidor e certificados cliente efêmeros usando OpenSSL em diretório temporário. Ele chama diretamente `monitoring.bootstrap.register_https_client()` e cobre:
- handshake mTLS válido com TLS 1.2 ou superior;
- rejeição de cliente sem certificado e de certificado cliente assinado por CA não confiável;
- rejeição de CA de servidor não confiável e hostname/SAN incorreto;
- rejeição de certificado e chave privada que não formam um par.

Os arquivos são apagados no cleanup do teste e nenhum PEM é versionado. Essa matriz verifica a semântica local da implementação Python/OpenSSL; ela **não** valida os certificados finais, seus SANs/DNs, o listener Nginx/Zabbix real, o DNS Cloud Map, security groups, Secrets Manager ou os handshakes entre tasks Fargate. Esses continuam sendo gates de integração em sandbox.

## Aceitação ainda necessária antes do cutover

1. Revisar um Terraform plan exato em sandbox dev dedicada; confirmar que cada JSON de task definition fica abaixo do limite ECS de 64 KiB.
2. Popular os esquemas exatos de secret por processo controlado fora do Terraform; testar recuperação de secrets e acesso IAM positivo/negativo por execution role.
3. Validar cadeia de certificados, SAN/hostname, expiração, issuer/subject DN e correspondência entre certificado e chave privada usando as imagens imutáveis exatas.
4. Executar handshakes mTLS reais positivos e negativos em cada caminho, incluindo CA não confiável, hostname errado, certificado cliente errado e ausência de certificado cliente.
5. Confirmar a criação do schema Zabbix/Grafana em banco fresh e o comportamento de clients DB; nenhuma migração de banco existente está incluída.
6. Confirmar root URL do Grafana com ALB HTTP/HTTPS, todos os health checks, acknowledgements do sender Zabbix, requisições do datasource Grafana e atualização dos samples.
7. Obter autorização explícita separada para RunTask do DB init fresh, registro de serviços e cutover de writer único. Preservar revisão da task/service existente e sequência de rollback.

Este candidato não popula secrets, não cria certificados, não registra serviços, não executa tasks, não aplica Terraform e não faz cutover.


## Distinguished names (DNs) por direção TLS

O candidato exige três pares independentes de issuer/subject. Não reutilize o DN do certificado cliente do frontend como identidade do certificado servidor:

| Variáveis Terraform | Certificado cujo DN é verificado | Componente que valida |
|---|---|---|
| `monitoring_split_collector_sender_issuer`, `monitoring_split_collector_sender_subject` | Certificado cliente do Collector sender | Host trapper do Zabbix Server |
| `monitoring_split_zabbix_web_client_issuer`, `monitoring_split_zabbix_web_client_subject` | Certificado cliente do frontend Zabbix Web | Zabbix Server, na lista de certificados frontend permitidos |
| `monitoring_split_zabbix_server_cert_issuer`, `monitoring_split_zabbix_server_cert_subject` | Certificado servidor do Zabbix Server | Frontend Zabbix Web, ao validar o peer |

Os seis valores são independentes, validados como ASCII imprimível e limitados a 1.024 caracteres; todos são obrigatórios para registrar as task definitions. A cadeia CA/SAN/hostname e a correspondência entre certificado e chave ainda precisam ser validadas com os materiais reais antes de qualquer execução.


## UID/GID e escopo privilegiado dos init containers

Os quatro containers efêmeros `tls-materializer` declaram explicitamente `user = 0:0`, pois precisam criar os arquivos e ajustar a propriedade dos volumes Fargate. Cada sidecar recebe somente os secret slots do respectivo componente e termina antes do container de aplicação iniciar. Os processos de aplicação usam identidades explícitas: Zabbix Server e Zabbix Web `1997:1995`, Grafana `472:0` e Collector `10001:10001`. O proxy Nginx mantém seu entrypoint master root e reduz os workers pelo usuário padrão da imagem. Não compartilhe volumes TLS entre tasks.
