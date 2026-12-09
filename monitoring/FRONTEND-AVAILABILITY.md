# NOVA — Demonstração controlada de indisponibilidade do Nginx

## O que acontece

O frontend Nginx roda no serviço ECS `cloudstart-dev-frontend`. O controlador de demonstração reduz somente o `desiredCount` desse serviço a zero. Backend, bancos de dados, Zabbix e Grafana continuam ativos; o ALB deixa de encontrar targets saudáveis para a aplicação e responde com erro de indisponibilidade.

O controlador captura antes da alteração:

- quantidade de tasks desejada;
- limites mínimo e máximo do Application Auto Scaling;
- estados anteriores de suspensão do autoscaling.

Durante a demonstração, define temporariamente o mínimo como zero e suspende scaling dinâmico e agendado para impedir que o ECS recrie o frontend. A recuperação restaura primeiro o número original de tasks, aguarda estabilização e então restaura exatamente os limites e estados anteriores do autoscaling.

O snapshot fica em `.deploy/nginx-demo-state.json`, com permissões restritas. Ele não contém credenciais.

## Monitoramento

- O bootstrap cria o cenário HTTP `NOVA frontend availability` no host `NOVA-Monitoring`, verificando o endpoint público `/health` a cada minuto.
- A trigger `NOVA frontend unavailable` é ativada quando o cenário falha.
- O dashboard Grafana `NOVA | Frontend Availability` mostra UP/DOWN, tempo de resposta e histórico da falha.
- O alarme CloudWatch monitora `AWS/ApplicationELB / HealthyHostCount` do target group frontend. A AWS só publica essa métrica enquanto há targets registrados; por isso, dados ausentes são tratados como DOWN. Duas janelas de um minuto acionam ALARM; quando os targets saudáveis retornam, o alarme volta a OK.
- SNS envia e-mail tanto na queda quanto na recuperação. A inscrição por e-mail precisa ser confirmada pelo destinatário.

O e-mail usa SNS/CloudWatch, separado do Zabbix. Assim, o aviso continua independente do processo Zabbix/Grafana que apresenta o dashboard.

## Deploy da funcionalidade

Depois de atualizar a branch `main`, execute o fluxo de deploy já adotado pelo projeto para aplicar o novo alarme/tópico SNS e a nova revisão de monitoring. O bootstrap cria o cenário Zabbix e o dashboard após a revisão de monitoring estabilizar.

Depois do deploy, solicite a inscrição do endereço autorizado:

```bash
bash scripts/nginx-demo.sh subscribe-email SEU_EMAIL
```

Abra a mensagem da AWS SNS e clique em **Confirm subscription**. Sem essa confirmação, o tópico não entrega mensagens para o endereço.

## Comandos

```bash
# Status atual
bash scripts/nginx-demo.sh status

# Derrubar apenas o frontend por três minutos e restaurar automaticamente
bash scripts/nginx-demo.sh down --for 3m

# Restaurar imediatamente (pode ser executado em outro terminal)
bash scripts/nginx-demo.sh up
```

A duração padrão é três minutos e o limite máximo é quinze minutos. O temporizador começa depois que o ECS confirma que o serviço frontend parou. O script permanece em primeiro plano durante a janela; mantenha o CloudShell aberto até a restauração. Ctrl+C/SIGTERM tenta restaurar imediatamente. Se a sessão for encerrada à força, o snapshot permanece e a recuperação manual é `bash scripts/nginx-demo.sh up`.

## Limites de segurança

O controlador exige que a identidade AWS corresponda ao `EXPECTED_AWS_ACCOUNT_ID` do arquivo `NOVA_CONFIG_ENV` selecionado (ou ao único `.deploy/account-*.env` encontrado). Ele recusa executar se não localizar o serviço, target group, autoscaling target ou tasks ativas. Não usa `terraform`, não para o cluster, não altera backend/RDS e não modifica os dashboards operacionais existentes.
