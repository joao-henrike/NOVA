#!/usr/bin/env python3
"""Read private ECS FinOps aggregates and export an offline, self-contained report."""
import argparse
import csv
import datetime as dt
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import zipfile

UTC = dt.timezone.utc
GROUP = "/ecs/cloudstart-dev/finops"
EVENTS = ("nova_finops_billing_report", "nova_finops_operational_report")


def aws(*args):
    response = subprocess.run(["aws", *args, "--region", "us-east-1",
                               "--output", "json", "--no-cli-pager"],
                              capture_output=True, text=True, check=True, timeout=180)
    return json.loads(response.stdout)


def valid_report(report, kind):
    return (isinstance(report, dict) and report.get("event") == kind
            and report.get("version") == 1 and report.get("currency") == "USD"
            and type(report.get("timestamp")) is int
            and 0 <= dt.datetime.now(UTC).timestamp() - report["timestamp"] <= 172800)


def fetch(account):
    import tempfile
    if not re.fullmatch(r"\d{12}", account):
        raise ValueError("Informe o ID da conta AWS esperada.")
    if aws("sts", "get-caller-identity")["Account"] != account:
        raise ValueError("Conta AWS divergente. Exportação bloqueada.")
    service = aws("ecs", "describe-services", "--cluster", "cloudstart-dev-cluster",
                  "--services", "cloudstart-dev-monitoring")["services"][0]
    env = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"],
              "--query", "taskDefinition.containerDefinitions[?name=='finops-collector'].environment[] | [?name=='NOVA_FINOPS_REPORT_BUCKET' || name=='NOVA_FINOPS_REPORT_KMS_ARN']")
    config = {v["name"]: v["value"] for v in env}
    bucket = config["NOVA_FINOPS_REPORT_BUCKET"]
    kms = config["NOVA_FINOPS_REPORT_KMS_ARN"]
    if not bucket.startswith("cloudstart-dev-mon-") or not kms.startswith("arn:aws:kms:us-east-1:" + account + ":key/"):
        raise ValueError("Destino de relatórios fora do escopo esperado.")
    reports = {}
    with tempfile.TemporaryDirectory(prefix="nova-finops-read-") as directory:
        for kind, key in zip(EVENTS, ("finops/latest-billing.json", "finops/latest-operational.json")):
            path = Path(directory) / "snapshot.json"
            try:
                meta = aws("s3api", "get-object", "--bucket", bucket, "--key", key,
                           "--expected-bucket-owner", account, str(path))
                if meta.get("ServerSideEncryption") != "aws:kms" or meta.get("SSEKMSKeyId") != kms:
                    raise ValueError("Criptografia inesperada.")
                if path.stat().st_size > 2_000_000:
                    raise ValueError("Limite de tamanho.")
                report = json.loads(path.read_text(encoding="utf-8"))
                reports[kind] = report if valid_report(report, kind) else None
            except subprocess.CalledProcessError as exc:
                if not re.search(r"\((NoSuchKey|404|NotFound)\)", exc.stderr or ""):
                    raise
                reports[kind] = None
            finally:
                path.unlink(missing_ok=True)
    return {"generated_at": dt.datetime.now(UTC).isoformat(), "billing": reports[EVENTS[0]],
            "operational": reports[EVENTS[1]], "currency": "USD"}


def date_text(timestamp):
    if not timestamp:
        return "Indisponível"
    return dt.datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")


def num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def currency(value):
    return f"US$ {value:,.4f}" if num(value) else "Indisponível"


def source_status(report, now, threshold):
    if not report:
        return "INDISPONÍVEL"
    age = now.timestamp() - report["timestamp"]
    return "ATUAL" if 0 <= age <= threshold else "DESATUALIZADO"


def tabular(report):
    bill = report.get("billing") or {}
    op = report.get("operational") or {}
    rows = {
        "Resumo": [["Indicador", "Valor", "Unidade", "Fonte"],
                   ["Conta MTD", (bill.get("account") or {}).get("total_usd"), "USD", "Cost Explorer"],
                   ["NOVA MTD por tags", (bill.get("project") or {}).get("total_usd"), "USD", "Cost Explorer"],
                   ["Início UTC", bill.get("period_start"), "", "Cost Explorer"],
                   ["Fim exclusivo UTC", bill.get("period_end_exclusive"), "", "Cost Explorer"],
                   ["Coleta billing UTC", date_text(bill.get("timestamp")), "", "ECS"],
                   ["Coleta operacional UTC", date_text(op.get("timestamp")), "", "ECS"],
                   ["Atualização preços UTC", date_text(op.get("pricing_timestamp")), "", "AWS Price List"]],
        "Custos por uso": [["Escopo", "Serviço AWS", "Usage type", "USD MTD", "Quantidade faturada", "Unidade", "USD efetivo/unidade"]],
        "Histórico diário": [["Escopo", "Data UTC", "USD", "Estimado pela AWS"]],
        "Logs": [["Componente", "Bytes recebidos", "Eventos recebidos", "Início UTC", "Fim UTC", "Simulação ingestão USD"]],
        "Preços oficiais": [["Tarifa", "Preço USD por unidade"]],
        "Métricas": [["Origem", "Métrica", "Valor"]],
        "ECS": [["Componente", "Running", "Desired"]],
    }
    for scope in ("account", "project"):
        value = bill.get(scope) or {}
        for row in value.get("usage", []):
            rows["Custos por uso"].append([scope, row["service"], row["usage_type"], row["usd"], row.get("quantity"), row.get("unit"), row.get("effective_usd_per_unit")])
        for row in value.get("days", []):
            rows["Histórico diário"].append([scope, row["date"], row["usd"], str(row["estimated"])])
    logs = op.get("logs") or {}
    for row in logs.get("groups", []):
        rows["Logs"].append([row["component"], row["incoming_bytes"], row["incoming_events"], logs.get("start"), logs.get("end"), row.get("illustrative_ingestion_usd")])
    for key, value in sorted((op.get("rates") or {}).items()):
        rows["Preços oficiais"].append([key, value])
    for row in op.get("rds_rates", []):
        rows["Preços oficiais"].append(["rds_" + row["component"] + "_hour", row["usd_per_hour"]])
    for source, data in (("Billing", bill), ("Operacional", op)):
        for key, value in sorted((data.get("metrics") or {}).items()):
            rows["Métricas"].append([source, key, value])
    for row in op.get("ecs", []):
        rows["ECS"].append([row["component"], row["running"], row["desired"]])
    extended = bill.get("extended") or {}
    sections = extended.get("sections") or {}
    if extended:
        rows["Fontes ampliadas"] = [["Consulta diária", "Status", "Coleta UTC"]]
        rows["Análise ampliada"] = [["Escopo", "Período", "Dimensão 1", "Dimensão 2", "USD", "Estimado"]]
        for name, section in sorted(sections.items()):
            rows["Fontes ampliadas"].append([name, section["status"], date_text(extended.get("timestamp"))])
            for row in section.get("rows", []):
                keys = row["keys"]
                rows["Análise ampliada"].append([name, row["period"], keys[0], keys[1] if len(keys)>1 else "", row["usd"], str(row["estimated"])])
        fx = extended.get("fx") or {}
        rate = fx.get("brl_per_usd")
        rows["Câmbio PTAX"] = [["Escopo", "USD MTD", "BRL referência", "BRL por USD", "Data PTAX"]]
        for scope in ("account", "project"):
            amount = (bill.get(scope) or {}).get("total_usd")
            rows["Câmbio PTAX"].append([scope, amount, amount * rate if num(amount) and num(rate) else None, rate, fx.get("date")])
        totals = {}
        for name in ("account_monthly", "project_monthly"):
            for item in (sections.get(name) or {}).get("rows", []):
                key = (name, item["period"])
                totals[key] = totals.get(key, 0) + item["usd"]
        rows["Comparação mensal"] = [["Escopo", "Mês", "USD", "Variação USD vs mês anterior disponível", "Observação"]]
        for (name, month), amount in sorted(totals.items()):
            date = dt.date.fromisoformat(month)
            previous = (date - dt.timedelta(days=1)).replace(day=1).isoformat()
            prior = totals.get((name, previous))
            current = month[:7] == report["generated_at"][:7]
            rows["Comparação mensal"].append([name, month, amount, amount-prior if prior is not None and not current else None,
                                               "MTD parcial" if current else "Mês calendário; sujeito a ajustes AWS"])
    if "scenarios" in op:
        rows["Cenários Fargate"] = [["Cenário", "Frontend", "Backend", "Monitoring", "Horas", "USD/h em execução", "USD período", "Diferença USD"]]
        for row in op["scenarios"]:
            rows["Cenários Fargate"].append([row["name"], row["frontend"], row["backend"], row["monitoring"], row["hours"],
                                            row["usd_per_hour"], row["usd"], row["difference_usd"]])
    # Actual charges for all services and transfer usage; independent overlapping breakdowns.
    if bill:
        rows["Serviços e transferência"] = [["Escopo", "Serviço", "USD MTD", "USD tipos de transferência identificados"]]
        for scope in ("account", "project"):
            totals = {}
            transfer = {}
            for row in (bill.get(scope) or {}).get("usage", []):
                name = row["service"]
                totals[name] = totals.get(name, 0) + row["usd"]
                usage = row["usage_type"].lower()
                if "datatransfer" in usage or "data-transfer" in usage:
                    transfer[name] = transfer.get(name, 0) + row["usd"]
            for name, amount in sorted(totals.items(), key=lambda item: abs(item[1]), reverse=True):
                rows["Serviços e transferência"].append([scope, name, amount, transfer.get(name)])
    return rows


def csv_cell(value):
    # Neutralize spreadsheet formula interpretation of externally sourced text.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def xml_text(value):
    text = str(value)
    text = "".join(c for c in text if c in "\t\n\r" or ord(c) >= 32)
    return html.escape(text, quote=True)


def xlsx(path, tables):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        types = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                 '<Default Extension="xml" ContentType="application/xml"/>',
                 '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>']
        sheets, links = [], []
        for n, (name, rows) in enumerate(tables.items(), 1):
            sheets.append(f'<sheet name="{xml_text(name)}" sheetId="{n}" r:id="rId{n}"/>')
            links.append(f'<Relationship Id="rId{n}" Type="{office}/worksheet" Target="worksheets/sheet{n}.xml"/>')
            types.append(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
            output = []
            for i, row in enumerate(rows, 1):
                cells = []
                for j, value in enumerate(row):
                    ref = chr(65 + j) + str(i)
                    if value is None:
                        continue
                    if num(value):
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{xml_text(value)}</t></is></c>')
                output.append(f'<row r="{i}">{"".join(cells)}</row>')
            width = max(len(r) for r in rows)
            z.writestr(f"xl/worksheets/sheet{n}.xml",
                       f'<worksheet xmlns="{ns}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="{width}" width="25" customWidth="1"/></cols><sheetData>{"".join(output)}</sheetData><autoFilter ref="A1:{chr(64+width)}{len(rows)}"/></worksheet>')
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' + "".join(types) + "</Types>")
        z.writestr("_rels/.rels", f'<Relationships xmlns="{rel_ns}"><Relationship Id="rId1" Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{office}"><sheets>{"".join(sheets)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{rel_ns}">{"".join(links)}</Relationships>')


def render(report, tables):
    esc = lambda v: html.escape("Indisponível" if v is None else str(v), quote=True)
    bill = report.get("billing") or {}
    op = report.get("operational") or {}
    now = dt.datetime.fromisoformat(report["generated_at"])
    billing_status = source_status(report.get("billing"), now, 7200) if any((bill.get(scope) or {}).get("available") for scope in ("account", "project")) else "INDISPONÍVEL"
    operational_status = source_status(report.get("operational"), now, 1800)
    metrics = bill.get("metrics") or {}
    cards = [
        ("Conta AWS · MTD", currency((bill.get("account") or {}).get("total_usd")), "Cost Explorer · conta"),
        ("NOVA · MTD", currency((bill.get("project") or {}).get("total_usd")), "Cost Explorer · tags"),
        ("Previsão conta", currency(metrics.get("nova.d28.account_forecast_month_usd")), "Forecast nativo"),
        ("Previsão NOVA", currency(metrics.get("nova.d28.forecast_month_usd")), "Estimativa móvel"),
        ("Estimativa Fargate", currency((op.get("metrics") or {}).get("nova.d29.fargate_cost_estimated_usd")), "Amostra de capacidade, não fatura"),
        ("Calculator existente", currency(metrics.get("nova.d28.calculator_estimate_usd")), "AWS Pricing Calculator"),
    ]
    card_html = "".join(f'<article><small>{esc(label)}</small><strong>{esc(value)}</strong><span>{esc(source)}</span></article>' for label, value, source in cards)
    sections = []
    for name, rows in tables.items():
        if name == "Resumo":
            continue
        header = "".join(f"<th>{esc(v)}</th>" for v in rows[0])
        body = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in row) + "</tr>" for row in rows[1:])
        sections.append(f'<section><h2>{esc(name)}</h2><div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{body or "<tr><td>Sem dados disponíveis</td></tr>"}</tbody></table></div></section>')
    service_totals = {}
    chart_scope = "project" if (bill.get("project") or {}).get("available") else "account"
    for row in (bill.get(chart_scope) or {}).get("usage", []):
        service_totals[row["service"]] = service_totals.get(row["service"], 0) + row["usd"]
    if not service_totals:
        service_totals = {}
    maximum = max((abs(v) for v in service_totals.values()), default=1) or 1
    bars = "".join(f'<div class="bar"><span>{esc(k)}</span><div><i style="width:{abs(v)/maximum*100:.2f}%"></i></div><b>{esc(currency(v))}</b></div>' for k, v in sorted(service_totals.items(), key=lambda item: abs(item[1]), reverse=True))
    return """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>NOVA | FinOps Cost Intelligence</title>
<style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#121e31;--line:#293b55;--text:#e6efff;--muted:#a1b1c8;--accent:#53d9c4}
*{box-sizing:border-box}body{background:var(--bg);color:var(--text);font:15px system-ui,sans-serif;margin:0}main{max-width:1500px;margin:auto;padding:32px}header{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}h1{font-size:clamp(26px,4vw,42px);margin:6px 0}h2{font-size:19px}small,span,p{color:var(--muted)}.eyebrow{letter-spacing:.2em;color:var(--accent);font-size:12px;font-weight:700}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px;margin:24px 0}article,section{background:var(--panel);border:1px solid var(--line);padding:20px;border-radius:12px}article strong{display:block;font-size:28px;margin:10px 0}article span{font-size:12px}section{margin:18px 0}.notice{border-left:4px solid var(--accent);padding:12px 16px;background:var(--panel);line-height:1.6}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;font-size:13px}th,td{padding:10px 12px;border-bottom:1px solid var(--line)}th{color:var(--accent);white-space:nowrap}td:last-child{font-variant-numeric:tabular-nums}.bar{display:grid;grid-template-columns:minmax(140px,1fr) 2fr 130px;gap:12px;align-items:center;padding:8px 0}.bar>div{height:10px;background:#203047;border-radius:6px}.bar i{display:block;height:10px;background:var(--accent);border-radius:6px}button,input{padding:10px;border:1px solid var(--line);background:var(--panel);color:var(--text);border-radius:8px}input{width:min(100%,420px)}button{cursor:pointer}@media(max-width:650px){main{padding:16px}.bar{grid-template-columns:1fr}.bar b{font-size:12px}}@media print{ :root{color-scheme:light;--bg:#fff;--panel:#fff;--text:#102038;--muted:#40516b;--line:#b9c7d5;--accent:#13766a}main{padding:0}button,input{display:none}article{break-inside:avoid}section{border:0;padding:8px 0}.scroll{overflow:visible}tr{break-inside:avoid}thead{display:table-header-group}body{font-size:11px}table{font-size:10px}}
</style></head><body><main>""" + f"""
<header><div><div class="eyebrow">NOVA / FINANCIAL OPERATIONS</div><h1>Cost Intelligence</h1><p>Relatório privado · USD · {esc(report["generated_at"])}</p></div><button id="print">Exportar PDF / imprimir</button></header>
<div class="notice">Billing: <b>{esc(billing_status)}</b> · {esc(date_text(bill.get("timestamp")))}<br>Operacional: <b>{esc(operational_status)}</b> · {esc(date_text(op.get("timestamp")))}<br>Período: {esc(bill.get("period_start"))} até {esc(bill.get("period_end_exclusive"))} (exclusivo).<br>Conta e projeto por tags são escopos sobrepostos; não somar. Estimativas e telemetria não são fatura. Valores negativos podem incluir ajustes. Ausência não equivale a zero.</div>
<div class="grid">{card_html}</div>
<section><h2>Distribuição por serviço · {esc("NOVA por tags" if chart_scope == "project" else "Conta AWS")}</h2>{bars or "<p>Sem custos disponíveis.</p>"}</section>
<label for="filter">Filtrar tabelas</label> <input id="filter" type="search" placeholder="Serviço, usage type, métrica...">
{"".join(sections)}
<footer><p>As análises por serviço, região, tipo de compra e tipo de registro são visões sobrepostas: não somar. PTAX venda é referência indicativa, não câmbio da fatura. Cenários cobrem somente Fargate, excluem impostos, RDS, NAT, ALB, storage e demais serviços. Transferência identifica tipos de uso por nome; não mede origem/destino. Fontes: AWS Cost Explorer, Price List, Pricing Calculator (opcional), ECS, CloudWatch Metrics, BCB. Logs: bytes/eventos recebidos, não bytes faturados. Simulação de ingestão usa primeira faixa pública Standard × GB decimal, sem descontos ou tier efetivo; não adicionar à fatura. USD efetivo/unidade é custo líquido do grupo dividido por quantidade de unidade única, não tarifa contratual. Arquivo confidencial; não publique.</p></footer>
<script>document.getElementById('print').addEventListener('click',()=>window.print());document.getElementById('filter').addEventListener('input',e=>{{const q=e.target.value.toLowerCase();document.querySelectorAll('tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q));}});</script></main></body></html>"""


def render_live(report, interval):
    """Self-contained private HTML; no external requests except same-URL reload."""
    if type(interval) is not int or not 300 <= interval <= 3600:
        raise ValueError("Invalid collection interval")
    generated = dt.datetime.fromisoformat(report["generated_at"])
    if generated.tzinfo is None:
        raise ValueError("Missing UTC offset")
    stamp = int(generated.timestamp())
    page = render(report, tabular(report))
    page = page.replace("</head>", '<meta name="referrer" content="no-referrer"></head>', 1)
    controls = (
        '<section><strong>Portal FinOps · atualização automática</strong>'
        '<p>O ECS publica a cada ' + str(interval) + ' segundos; faturamento depende da AWS. '
        'Esta página consulta apenas o relatório privado, nunca as APIs de faturamento.</p>'
        '<label><input type="checkbox" id="live-refresh" checked style="width:auto"> '
        'Atualizar a página a cada 60 segundos (pausar para filtrar ou imprimir)</label>'
        '<p id="live-age" role="status">Verificando idade da publicação…</p></section>'
    )
    script = (
        '<script>(()=>{const published=' + str(stamp) + ',limit=' + str(interval * 2) + ';'
        'const age=()=>{const s=Math.max(0,Math.floor(Date.now()/1000-published));'
        'document.getElementById("live-age").textContent=(s>limit?"ATENÇÃO: publicação desatualizada · ":"Publicação · ")+s+" s atrás";};'
        'age();setInterval(age,1000);setInterval(()=>{if(document.getElementById("live-refresh").checked'
        '&&!document.getElementById("filter").value&&!document.hidden)location.reload();},60000);'
        '})();</script>'
    )
    return page.replace("</header>", "</header>" + controls, 1).replace("</body>", script + "</body>", 1)


def export(report, directory):
    os.umask(0o077)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    tables = tabular(report)
    (directory / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (directory / "report.html").write_text(render(report, tables), encoding="utf-8")
    xlsx(directory / "report.xlsx", tables)
    for index, (_, rows) in enumerate(tables.items(), 1):
        with (directory / f"table-{index:02}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerows([[csv_cell(v) for v in row] for row in rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--output", type=Path, required=True, help="New private directory")
    args = parser.parse_args()
    try:
        report = fetch(args.account)
        if not report["billing"] and not report["operational"]:
            raise ValueError("Nenhum relatório ECS disponível nas últimas 48 horas.")
        export(report, args.output)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, "Exportação bloqueada: " + type(exc).__name__ + "\n")
    print("Relatórios privados gerados: HTML, XLSX, JSON e CSV. PDF via imprimir no HTML.")


if __name__ == "__main__":
    main()
