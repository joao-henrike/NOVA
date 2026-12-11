#!/usr/bin/env python3
"""NOVA: auditoria pós-deploy, sem alterações AWS e sem imprimir credenciais."""
import argparse
import collections
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

REGION = 'us-east-1'
BASE = 'cloudstart-dev'
CLUSTER = BASE + '-cluster'
SERVICES = [BASE + '-' + s for s in ('frontend', 'backend', 'monitoring')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account', required=True)
    parser.add_argument('--repo', type=Path, default=Path.home() / 'NOVA')
    parser.add_argument('--skip-terraform', action='store_true', help='Não baixar providers para validação estática')
    args = parser.parse_args()
    if not re.fullmatch(r'\d{12}', args.account):
        parser.error('ID da conta inválido')
    os.umask(0o077)
    repo = args.repo.expanduser().resolve()
    config = repo / '.deploy' / f'account-{args.account}.env'
    env = dict(os.environ, AWS_PAGER='', AWS_DEFAULT_REGION=REGION, NOVA_CONFIG_ENV=str(config))
    report = Path.home() / ('nova-validacao-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S-%f') + '.txt')
    counts = collections.Counter()
    report_file = report.open('x', encoding='utf-8')

    def say(status, label, details=''):
        counts[status] += 1
        line = f'[{status:4}] {label}: {details}'
        print(line, flush=True)
        report_file.write(line + '\n')
        report_file.flush()

    def command(argv, timeout=180):
        return subprocess.run(argv, cwd=repo, env=env, capture_output=True,
                              text=True, errors='replace', timeout=timeout)

    def aws(*argv):
        proc = command(['aws', *argv, '--region', REGION, '--output', 'json', '--no-cli-pager'])
        if proc.returncode:
            # Print only the AWS error category, not request data or raw output.
            code = re.search(r'An error occurred \(([A-Za-z0-9_.-]{1,80})\)', proc.stderr)
            raise RuntimeError(code.group(1) if code else f'AWS CLI exit {proc.returncode}')
        return json.loads(proc.stdout)

    def checked(label, fn, failure='FAIL'):
        try:
            return fn()
        except (RuntimeError, ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError) as exc:
            detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            say(failure, label, detail)
            return None

    def local(label, argv, timeout=300, health=False):
        try:
            p = command(argv, timeout=timeout)
            output = p.stdout + '\n' + p.stderr
            status = 'PASS' if p.returncode == 0 else 'FAIL'
            details = f'exit={p.returncode}'
            if health:
                match = re.search(r'PASS: (\d+) \| WARN: (\d+) \| FAIL: (\d+)', output)
                if match:
                    details = f'PASS={match[1]} WARN={match[2]} FAIL={match[3]}'
                    if p.returncode == 0 and int(match[2]):
                        status = 'WARN'
                for line in output.splitlines():
                    if re.match(r'^\[(WARN|FAIL)\]', line):
                        # Existing healthcheck uses a fixed-width label. Never emit raw log messages.
                        label_only = line[7:52].strip()
                        if re.fullmatch(r'[A-Za-z0-9 /_.():-]{1,45}', label_only):
                            say('INFO', 'Diagnóstico healthcheck', label_only)
            else:
                match = re.search(r'Ran (\d+) tests?', output)
                if match:
                    details += f'; testes={match[1]}'
                for match in re.finditer(r'^(?:FAIL|ERROR): (test_[A-Za-z0-9_]+)', output, re.M):
                    say('INFO', 'Teste com falha', match[1])
                for match in re.finditer(r'^Should (?:allow|reject): ([A-Za-z0-9 _.-]{1,100})$', output, re.M):
                    say('INFO', 'Contrato com falha', match[1])
            say(status, label, details)
        except (OSError, subprocess.SubprocessError) as exc:
            say('FAIL', label, type(exc).__name__)

    def events(group, stream, pattern, hours=2):
        return aws('logs', 'filter-log-events', '--log-group-name', group,
                   '--log-stream-names', stream, '--start-time', str(int((time.time()-hours*3600)*1000)),
                   '--filter-pattern', pattern).get('events', [])

    def latest(group, stream, event):
        found = []
        for item in events(group, stream, '{ $.event = "' + event + '" }'):
            try:
                row = json.loads(item['message'])
                stamp = row.get('timestamp')
                if row.get('event') == event and isinstance(stamp, (int, float)) and 0 <= time.time()-stamp <= 7200:
                    found.append(row)
            except (ValueError, TypeError, KeyError):
                continue
        return max(found, key=lambda row: row['timestamp'], default=None)

    def finish():
        summary = ' | '.join(f'{s}={counts[s]}' for s in ('PASS', 'FAIL', 'WARN', 'SKIP'))
        print('\nRESUMO: ' + summary)
        report_file.write('\nRESUMO: ' + summary + '\n')
        report_file.close()
        print('RELATÓRIO:', report)
        return 1 if counts['FAIL'] else 2 if counts['WARN'] or counts['SKIP'] else 0

    print('NOVA | VALIDAÇÃO SOMENTE LEITURA |', dt.datetime.now(dt.timezone.utc).isoformat())
    if not repo.is_dir() or not config.is_file():
        say('FAIL', 'Configuração local', 'Repositório ou metadata da conta ausente')
        return finish()
    identity = checked('Identidade AWS', lambda: aws('sts', 'get-caller-identity', '--query', 'Account'))
    if identity != args.account:
        say('FAIL', 'Escopo AWS', 'Conta incorreta ou não verificável; auditoria abortada')
        return finish()
    say('PASS', 'Identidade AWS', f'Conta esperada, região {REGION}')
    revision = command(['git', 'rev-parse', 'HEAD'])
    commit = revision.stdout.strip()
    say('PASS' if revision.returncode == 0 and re.fullmatch(r'[0-9a-f]{40}', commit) else 'FAIL',
        'Commit local', commit[:12] if re.fullmatch(r'[0-9a-f]{40}', commit) else 'Indisponível')
    status = command(['git', 'status', '--porcelain'])
    say('PASS' if status.returncode == 0 and not status.stdout.strip() else 'WARN', 'Checkout', 'Limpo' if not status.stdout.strip() and status.returncode == 0 else 'Alterações locais ou consulta falhou')

    def state():
        meta = aws('s3api', 'head-object', '--bucket', 'cloudstart-nova-terraform-state-' + args.account,
                   '--key', 'cloudstart/dev/terraform.tfstate', '--expected-bucket-owner', args.account,
                   '--query', '{size:ContentLength,encryption:ServerSideEncryption}')
        say('PASS' if meta.get('size', 0) > 0 else 'FAIL', 'State remoto S3', 'Objeto localizado, sem ler o conteúdo')
        say('PASS' if meta.get('encryption') else 'WARN', 'Criptografia do state', 'Presente' if meta.get('encryption') else 'Não confirmada')
    checked('State remoto S3', state)

    local('Healthcheck oficial (ECS, ALB, HTTP, RDS, VPC, NAT, ECR, secrets metadata)', ['bash', 'scripts/nova-healthcheck.sh'], timeout=360, health=True)

    def inspect_services():
        data = aws('ecs', 'describe-services', '--cluster', CLUSTER, '--services', *SERVICES)
        by_name = {s['serviceName']: s for s in data.get('services', [])}
        for name in SERVICES:
            svc = by_name.get(name)
            if not svc:
                say('FAIL', name, 'Serviço não encontrado')
                continue
            desired, running, pending = (svc.get(k, -1) for k in ('desiredCount', 'runningCount', 'pendingCount'))
            stable = (svc.get('status') == 'ACTIVE' and desired > 0 and running == desired and pending == 0
                      and len(svc.get('deployments', [])) == 1
                      and svc['deployments'][0].get('rolloutState') == 'COMPLETED')
            say('PASS' if stable else 'FAIL', name, f'running={running}/{desired} pending={pending}; revisão={svc.get("taskDefinition", "").rsplit(":",1)[-1]}')
        return by_name.get(BASE + '-monitoring')
    monitoring = checked('Serviços ECS', inspect_services)

    def monitor_task():
        arns = aws('ecs', 'list-tasks', '--cluster', CLUSTER, '--service-name', BASE+'-monitoring', '--desired-status', 'RUNNING').get('taskArns', [])
        if len(arns) != 1:
            raise RuntimeError('Esperada exatamente uma task de monitoramento ativa')
        task = aws('ecs', 'describe-tasks', '--cluster', CLUSTER, '--tasks', arns[0])['tasks'][0]
        say('PASS' if task.get('taskDefinitionArn') == monitoring.get('taskDefinition') else 'FAIL', 'Revisão monitoring', 'Comparada com o serviço ECS')
        containers = {c['name']: c for c in task.get('containers', [])}
        for name in ('grafana', 'zabbix-server', 'zabbix-web', 'monitoring-bootstrap', 'grafana-db-init'):
            c = containers.get(name)
            if not c:
                say('FAIL', name, 'Container ausente')
                continue
            if name == 'grafana-db-init':
                ok = c.get('lastStatus') == 'STOPPED' and c.get('exitCode') == 0
                say('PASS' if ok else 'FAIL', name, 'Inicialização persistente')
            else:
                ok = c.get('lastStatus') == 'RUNNING' and c.get('healthStatus') != 'UNHEALTHY'
                if name in ('grafana', 'monitoring-bootstrap'):
                    ok = ok and c.get('healthStatus') == 'HEALTHY'
                say('PASS' if ok else 'FAIL', name, f'{c.get("lastStatus")} / {c.get("healthStatus", "UNKNOWN")}')
        task_id = arns[0].rsplit('/', 1)[-1]
        stream = 'monitoring-bootstrap/monitoring-bootstrap/' + task_id
        def collector():
            recent = events('/ecs/'+BASE+'/monitoring', stream, '"NOVA monitoring verification passed"', 0.75)
            say('PASS' if recent else 'FAIL', 'Coletor Zabbix', 'Ciclo confirmado na task atual' if recent else 'Sem ciclo bem-sucedido nos últimos 45 minutos')
            row = latest('/ecs/'+BASE+'/monitoring', stream, 'nova_monitoring_cycle')
            if row:
                fields = {k: row[k] for k in ('expected','available','fresh','missing','stale','not_applicable','errors') if isinstance(row.get(k), (int,float))}
                good = row.get('status') in ('ok', 'degraded') and row.get('fresh', 0) > 0 and row.get('errors', 1) == 0
                status = 'PASS' if good and not row.get('missing') and not row.get('stale') else 'WARN' if good else 'FAIL'
                say(status, 'Cobertura CloudWatch', json.dumps(fields, sort_keys=True))
                detail = latest('/ecs/'+BASE+'/monitoring', stream, 'nova_monitoring_coverage_detail')
                if detail and detail.get('timestamp') == row.get('timestamp'):
                    for item in detail.get('series', []):
                        fields = [item.get(k) for k in ('key','namespace','metric','statistic','status')]
                        if all(isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9/_.-]{1,100}', v) for v in fields) and fields[-1] in ('missing','stale'):
                            say('INFO', 'Métrica CloudWatch', ' | '.join(fields))
                elif row.get('missing') or row.get('stale'):
                    say('INFO', 'Diagnóstico individual', 'Requer coletor atualizado; sem lista no ciclo atual')
            else:
                say('WARN', 'Cobertura CloudWatch', 'Evento estruturado recente ausente')
        checked('Coletor Zabbix / cobertura', collector)
        if 'finops-collector' not in containers:
            say('SKIP', 'FinOps ECS', 'Sidecar ainda não implantado')
            say('SKIP', 'Faturamento, tarifas, ingestão e exportações reais', 'Dependem do sidecar')
            return
        c = containers['finops-collector']
        say('PASS' if c.get('lastStatus') == 'RUNNING' and c.get('healthStatus') == 'HEALTHY' else 'FAIL', 'FinOps ECS', f'{c.get("lastStatus")} / {c.get("healthStatus", "UNKNOWN")}')
        group, stream = '/ecs/'+BASE+'/finops', 'finops-collector/finops-collector/'+task_id
        def finops():
            row = latest(group, stream, 'nova_finops_cycle')
            ok = row and row.get('status') == 'ok' and row.get('ecs_samples_sent') is True and row.get('metrics_sent', 0) >= 2
            say('PASS' if ok else 'FAIL', 'FinOps coleta ECS', 'Amostras vCPU/GiB confirmadas no Zabbix' if ok else 'Sem confirmação recente de entrega')
            import importlib.util
            if not (repo/'finops/ecs_report.py').is_file():
                say('SKIP', 'FinOps relatórios', 'Exportador ausente no checkout')
                return
            spec = importlib.util.spec_from_file_location('nova_ecs_report', repo/'finops/ecs_report.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            payload = module.fetch(args.account)
            started = dt.datetime.fromisoformat(task['startedAt'].replace('Z', '+00:00')).timestamp()
            def current(value):
                return value if value and value['timestamp'] >= started and 0 <= time.time()-value['timestamp'] <= 7200 else None
            bill, op = current(payload['billing']), current(payload['operational'])
            for key, label in [('account','Cost Explorer conta'), ('project','Cost Explorer tags NOVA')]:
                scope = (bill or {}).get(key) or {}
                ok = scope.get('available') is True and isinstance(scope.get('total_usd'), (int,float))
                say('PASS' if ok else 'WARN', label, 'Dados presentes' if ok else 'Sem relatório válido / billing indisponível')
            groups = ((op or {}).get('logs') or {}).get('groups', [])
            known = sum(r.get('incoming_bytes') is not None for r in groups)
            say('PASS' if len(groups) == 6 and known == 6 else 'WARN', 'Ingestão de logs', f'Grupos={len(groups)}; com bytes conhecidos={known}; ausência não é zero')
            rates = (op or {}).get('rates') or {}
            rds_rates = (op or {}).get('rds_rates') or []
            all_rates = list(rates.values()) + [r.get('usd_per_hour') for r in rds_rates]
            priced = sum(isinstance(v, (int,float)) for v in all_rates)
            say('PASS' if priced and priced == len(all_rates) else 'WARN', 'Price List', f'Tarifas disponíveis={priced}/{len(all_rates)}')
            for key, value in rates.items():
                if value is None and re.fullmatch(r'[a-z0-9_]+', key):
                    say('INFO', 'Tarifa indisponível', key)
            for r in rds_rates:
                if r.get('usd_per_hour') is None and r.get('component') in ('application', 'monitoring'):
                    say('INFO', 'Tarifa RDS indisponível', r['component'])
            if (bill or {}).get('metrics', {}).get('nova.d28.calculator_estimate_usd') is None:
                say('SKIP', 'Pricing Calculator', 'Estimativa existente não configurada ou indisponível')
            else:
                say('PASS', 'Pricing Calculator', 'Valor de estimativa presente')
            if bill or op:
                if (repo/'finops/ecs_report.py').is_file():
                    # Validate export with actual structured reports in a temporary private directory.
                    # No actual financial report is retained or included in the diagnostic.
                    import importlib.util
                    import tempfile
                    import zipfile
                    spec = importlib.util.spec_from_file_location('nova_ecs_report', repo/'finops/ecs_report.py')
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    payload = {'generated_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'currency':'USD', 'billing':bill, 'operational':op}
                    with tempfile.TemporaryDirectory(prefix='nova-report-test-') as tmp:
                        out = Path(tmp)/'report'
                        module.export(payload, out)
                        with zipfile.ZipFile(out/'report.xlsx') as z:
                            valid = z.testzip() is None and 'xl/workbook.xml' in z.namelist()
                        valid = valid and all((out/f).stat().st_size > 0 for f in ('report.html','report.json','table-01.csv'))
                        say('PASS' if valid else 'FAIL', 'Exportação HTML/XLSX/CSV/JSON', 'Arquivos temporários validados; conteúdo não incluído no relatório')
                else:
                    say('SKIP', 'Exportações', 'Exportador ausente no checkout local')
            else:
                say('SKIP', 'Exportações reais', 'Sem relatório ECS recente')
        checked('FinOps relatórios', finops)
    if monitoring:
        checked('Task de monitoramento', monitor_task)
    else:
        say('SKIP', 'Coleta ECS', 'Serviço de monitoramento não localizado')

    def alerts():
        name = BASE+'-frontend-no-healthy-targets'
        rows = aws('cloudwatch','describe-alarms','--alarm-names',name).get('MetricAlarms',[])
        topic = f'arn:aws:sns:{REGION}:{args.account}:{BASE}-frontend-alerts'
        if not rows:
            say('FAIL', 'Alarme frontend', 'Não encontrado')
        else:
            a = rows[0]
            wired = (a.get('ActionsEnabled') and topic in a.get('AlarmActions',[]) and topic in a.get('OKActions',[])
                     and a.get('MetricName') == 'HealthyHostCount' and a.get('TreatMissingData') == 'breaching')
            say('PASS' if wired else 'FAIL','CloudWatch → SNS','Configuração de queda e recuperação')
            state = a.get('StateValue')
            say('PASS' if state == 'OK' else 'FAIL' if state == 'ALARM' else 'WARN','Estado alarme frontend', state if state in ('OK','ALARM','INSUFFICIENT_DATA') else 'Desconhecido')
        subs = aws('sns','list-subscriptions-by-topic','--topic-arn',topic).get('Subscriptions',[])
        confirmed = sum(str(s.get('SubscriptionArn','')).startswith('arn:aws:sns:') for s in subs)
        pending = sum(s.get('SubscriptionArn') == 'PendingConfirmation' for s in subs)
        say('PASS' if confirmed else 'WARN','Inscrições SNS',f'Confirmadas={confirmed}; pendentes={pending}; destinatários omitidos')
        say('SKIP','Entrega real de e-mail','Nenhuma mensagem de teste enviada')
    checked('Alertas SNS', alerts)

    # Offline, no cloud writes. Existing repository contracts and fixtures only.
    local('Doctor', ['make','doctor'])
    local('Validação local', ['make','validate'])
    local('Contratos de deploy', ['make','test-deployment-contracts'])
    local('Operações simuladas', ['make','ops-test'])
    if (repo/'monitoring/grafana/validate.py').is_file():
        local('Estrutura dashboards Grafana', ['python3','monitoring/grafana/validate.py'])
    else:
        say('SKIP','Estrutura dashboards','Validador ausente')
    if (repo/'finops/tests').is_dir():
        local('Testes offline FinOps', ['python3','-m','unittest','discover','-s','finops/tests','-q'], timeout=300)
    if (repo/'monitoring/tests').is_dir():
        local('Testes offline monitoramento', ['python3','-m','unittest','discover','-s','monitoring/tests','-q'], timeout=300)
    if args.skip_terraform:
        say('SKIP','Terraform validate','Opção --skip-terraform')
    else:
        local('Terraform validate (providers locais/baixados, sem apply)', ['make','tf-validate'], timeout=600)
    say('SKIP','Login Grafana / Zabbix e queries individuais','Requer sessão HTTPS ou acesso privado autenticado; nenhuma senha enviada por HTTP')
    say('SKIP','PDF visual / fluxo de negócio autenticado','Requer navegador e validação controlada')
    return finish()


if __name__ == '__main__':
    sys.exit(main())
