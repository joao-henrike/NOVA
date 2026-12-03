#!/usr/bin/env python3
"""Fail-closed lifecycle plan contract. Never prints raw plan attributes."""
import json
import re
import sys

NETWORK = re.compile(r'aws_(?:nat_gateway\.this\[.+\]|eip\.nat\[.+\]|route_table\.private_app\[.+\]|lb\.this\[0\]|lb_target_group\.(?:frontend|backend|grafana)\[0\]|lb_listener\.(?:http|http_redirect|https)\[0\]|lb_listener_rule\.(?:backend|grafana)\[0\]|vpc_security_group_(?:ingress|egress)_rule\.(?:alb_http|alb_https|alb_to_frontend|alb_to_backend|alb_to_grafana|frontend_from_alb|backend_from_alb|monitoring_from_alb)(?:\[0\])?)')
ALARM = {"aws_cloudwatch_metric_alarm.grafana_no_healthy_target[0]", "aws_cloudwatch_metric_alarm.monitoring_alb_503[0]"}
DYNAMIC = {"alb","tg_frontend","tg_backend","tg_grafana","nat_a","nat_b","nat_c","target_arns","https_url"}


def changed(a,b):
    return {k for k in a.keys() | b.keys() if a.get(k)!=b.get(k)}


def monitoring_revision(c):
    b,n=c.get("before"),c.get("after")
    if not isinstance(b,dict) or not isinstance(n,dict):
        return False
    unknown = c.get("after_unknown", {})
    if not isinstance(unknown, dict) or any(v for k, v in unknown.items() if k not in {"arn", "arn_without_revision", "id", "revision", "tags_all"}):
        return False
    if changed(b,n)-{"arn","arn_without_revision","id","revision","tags_all","container_definitions"}:
        return False
    try:
        old,new=(json.loads(x["container_definitions"]) for x in (b,n))
        if [x["name"] for x in old]!=[x["name"] for x in new]:
            return False
        for a,z in zip(old,new):
            if a["name"]!="monitoring-bootstrap":
                if a!=z:
                    return False
                continue
            if changed(a,z)-{"environment"}:
                return False
            x,y=({e["name"]:e["value"] for e in d["environment"]} for d in (a,z))
            if len(x)!=len(a["environment"]) or len(y)!=len(z["environment"]):
                return False
            if changed(x,y)-{"NOVA_RESOURCE_VARS"}:
                return False
            vx,vy=(json.loads(e["NOVA_RESOURCE_VARS"]) for e in (x,y))
            if changed(vx,vy)-DYNAMIC:
                return False
        return True
    except (ValueError,KeyError,TypeError,AttributeError):
        return False


def check(mode,plan):
    if mode not in {"shutdown","resume"} or not isinstance(plan.get("resource_changes"),list) or plan.get("errored") or plan.get("complete") is False:
        raise ValueError("Invalid plan")
    errors=[]
    for r in plan["resource_changes"]:
        addr,c=r["address"],r["change"]
        a=c["actions"]
        if r["mode"]!="managed" or a==["no-op"]:
            continue
        if addr=="aws_ecs_task_definition.monitoring":
            ok=a in (["delete","create"],["create","delete"]) and monitoring_revision(c)
        elif addr in ALARM:
            ok=a==(["delete"] if mode=="shutdown" else ["create"])
        elif addr in {"aws_ecs_service.frontend","aws_ecs_service.backend","aws_ecs_service.monitoring"}:
            b,n=c.get("before"),c.get("after")
            allowed={"load_balancer","task_definition"} if addr.endswith(".monitoring") else {"load_balancer"}
            unknown=c.get("after_unknown",{})
            ok=a==["update"] and isinstance(b,dict) and isinstance(n,dict) and not (changed(b,n)-allowed) and isinstance(unknown,dict) and not any(v for k,v in unknown.items() if k not in allowed)
            if ok and (b.get("task_definition")!=n.get("task_definition") or c.get("after_unknown",{}).get("task_definition")):
                ok=addr.endswith(".monitoring") and any(x["address"]=="aws_ecs_task_definition.monitoring" and monitoring_revision(x["change"]) for x in plan["resource_changes"])
        elif NETWORK.fullmatch(addr):
            ok=a in (["update"],["delete"]) if mode=="shutdown" else a in (["update"],["create"])
        else:
            ok=False
        if not ok:
            errors.append(addr+" ("+",".join(a)+")")
    return errors


def main():
    try:
        with open(sys.argv[2],encoding="utf-8") as f:
            errors=check(sys.argv[1],json.load(f))
        for e in errors:
            print("Rejected: "+e,file=sys.stderr)
        return int(bool(errors))
    except (ValueError,KeyError,TypeError,OSError,IndexError) as exc:
        print("Plan guard blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
