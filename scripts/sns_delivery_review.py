#!/usr/bin/env python3
"""Read-only SNS wiring review; never publishes messages or changes subscriptions."""
import argparse
import fnmatch
import json
import re
import subprocess
import sys
from nova_config import load_config
from rds_restore_review import aws

ALARMS=("grafana-no-healthy-target","alb-503","collector-heartbeat-missing",
        "collector-cycle-failure","grafana-invalid-password")

def array(value):
    return value if isinstance(value,list) else [value]

def topic_scope(topic,account,region):
    if not re.fullmatch(r"arn:aws:sns:"+re.escape(region)+":"+account+r":[A-Za-z0-9_-]{1,256}",topic):
        raise ValueError("Exact standard same-account SNS topic required")

def policy_review(policy,topic,account,principal,sources):
    # Intentionally recognizes a narrow resource-policy shape, not IAM simulation.
    # Additional conditions, denies and broad publishers require manual review.
    statements=array(policy["Statement"])
    recognized=set()
    review_required=False
    for s in statements:
        actions=[str(a).lower() for a in array(s.get("Action",[]))]
        if "NotAction" in s or "NotResource" in s or "NotPrincipal" in s:
            review_required=True
            continue
        if not any(fnmatch.fnmatchcase("sns:publish",a) for a in actions):
            continue
        if not any(fnmatch.fnmatchcase(topic,str(r)) for r in array(s.get("Resource",[]))):
            continue
        if s.get("Effect")!="Allow":
            review_required=True
            continue
        p=s.get("Principal")
        if p=={"AWS":"arn:aws:iam::"+account+":root"}:
            # Account administration is not service delivery evidence.
            continue
        if p!={"Service":principal} or actions!=["sns:publish"] or s.get("Resource")!=topic:
            review_required=True
            continue
        conditions=s.get("Condition",{})
        account_condition=conditions.get("StringEquals",{})
        source_op=[k for k in ("ArnEquals","ArnLike","StringLike") if k in conditions]
        if (len(source_op)!=1 or set(conditions)!={"StringEquals",source_op[0]}
                or account_condition!={"aws:SourceAccount":account}
                or set(conditions[source_op[0]])!={"aws:SourceArn"}):
            review_required=True
            continue
        patterns=array(conditions[source_op[0]]["aws:SourceArn"])
        # Exact sources, or the documented same-account Budgets wildcard.
        allowed=set(sources)
        if principal=="budgets.amazonaws.com":
            allowed|={f"arn:aws:budgets::{account}:*",f"arn:aws:budgets::{account}:budget/*"}
        if not patterns or any(p not in allowed for p in patterns):
            review_required=True
            continue
        for source in sources:
            if any((source==p if source_op[0]=="ArnEquals" else fnmatch.fnmatchcase(source,p)) for p in patterns):
                recognized.add(source)
    return {"recognized_source_count":len(recognized),"expected_source_count":len(sources),
            "all_sources_recognized":recognized==set(sources),"manual_policy_review_required":review_required}

def pages(call,region,service,operation,key,*args):
    rows=[]
    token=None
    seen=set()
    for _ in range(100):
        req=list(args)
        if token:
            req+=["--next-token",token]
        result=call(region,service,operation,*req,"--no-paginate")
        if not isinstance(result.get(key),list):
            raise ValueError("Missing inventory")
        rows.extend(result[key])
        token=result.get("NextToken")
        if not token:
            return rows
        if token in seen:
            raise ValueError("Pagination loop")
        seen.add(token)
    raise ValueError("Inventory limit exceeded")

def subscriptions(call,region,topic,account):
    rows=pages(call,region,"sns","list-subscriptions-by-topic","Subscriptions","--topic-arn",topic)
    counts={"confirmed_unfiltered":0,"pending":0,"filtered":0,"other":0}
    seen=set()
    for s in rows:
        arn=s["SubscriptionArn"]
        if arn in ("PendingConfirmation","Deleted"):
            counts["pending" if arn=="PendingConfirmation" else "other"]+=1
            continue
        if arn in seen or not arn.startswith(topic+":") or s["TopicArn"]!=topic or s["Owner"]!=account:
            raise ValueError("Subscription identity mismatch")
        seen.add(arn)
        attrs=call(region,"sns","get-subscription-attributes","--subscription-arn",arn)["Attributes"]
        if attrs.get("TopicArn")!=topic or attrs.get("Owner")!=account:
            raise ValueError("Subscription attributes scope mismatch")
        if attrs.get("PendingConfirmation")!="false":
            counts["pending"]+=1
        elif json.loads(attrs.get("FilterPolicy","{}")):
            counts["filtered"]+=1
        elif attrs.get("Protocol") in ("email","email-json","https","sqs","lambda","sms"):
            counts["confirmed_unfiltered"]+=1
        else:
            counts["other"]+=1
    return counts

def alarm_wiring(call,region,account,topic,include_alb):
    names=["cloudstart-dev-"+s for s in ALARMS if include_alb or s not in ("grafana-no-healthy-target","alb-503")]
    rows=pages(call,region,"cloudwatch","describe-alarms","MetricAlarms","--alarm-names",*names)
    by_name={x["AlarmName"]:x for x in rows}
    if len(rows)!=len(names) or set(by_name)!=set(names):
        raise ValueError("Expected alarm inventory unavailable")
    wired=0
    for name in names:
        r=by_name[name]
        if r["AlarmArn"]!=f"arn:aws:cloudwatch:{region}:{account}:alarm:{name}":
            raise ValueError("Alarm ARN mismatch")
        if r.get("ActionsEnabled") is True and r.get("AlarmActions")==[topic]:
            wired+=1
    return {"expected":len(names),"wired":wired},[by_name[n]["AlarmArn"] for n in names]

def budget_wiring(call,region,account,topic,name):
    budget=call(region,"budgets","describe-budget","--account-id",account,"--budget-name",name)["Budget"]
    if budget["BudgetName"]!=name or budget["TimeUnit"]!="MONTHLY" or budget["BudgetType"]!="COST" or budget["BudgetLimit"]["Unit"]!="USD":
        raise ValueError("Expected monthly USD budget")
    rows=pages(call,region,"budgets","describe-notifications-for-budget","Notifications","--account-id",account,"--budget-name",name)
    expected={("ACTUAL",50),("ACTUAL",80),("ACTUAL",100),("FORECASTED",100)}
    wired=set()
    for r in rows:
        key=(r["NotificationType"],r["Threshold"])
        if key not in expected or r["ThresholdType"]!="PERCENTAGE" or r["ComparisonOperator"]!="GREATER_THAN":
            continue
        req={k:r[k] for k in ("NotificationType","ComparisonOperator","Threshold","ThresholdType")}
        subs=pages(call,region,"budgets","describe-subscribers-for-notification","Subscribers","--account-id",account,
                   "--budget-name",name,"--notification",json.dumps(req))
        if any(x["SubscriptionType"]=="SNS" and x["Address"]==topic for x in subs):
            wired.add(key)
    return {"expected":len(expected),"wired":len(wired)},[f"arn:aws:budgets::{account}:budget/{name}"]

def review(a,call=aws,config=load_config):
    c=config()
    account,region=c["EXPECTED_AWS_ACCOUNT_ID"],c["AWS_REGION"]
    if a.account!=account or call(region,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("Account mismatch")
    topic_scope(a.topic,account,region)
    attrs=call(region,"sns","get-topic-attributes","--topic-arn",a.topic)["Attributes"]
    if attrs.get("TopicArn")!=a.topic or attrs.get("Owner")!=account or attrs.get("FifoTopic")=="true":
        raise ValueError("Topic scope mismatch")
    if a.kind=="monitoring":
        wiring,sources=alarm_wiring(call,region,account,a.topic,not a.no_alb)
        principal="cloudwatch.amazonaws.com"
    else:
        if not a.budget_name:
            raise ValueError("Budget name required")
        wiring,sources=budget_wiring(call,region,account,a.topic,a.budget_name)
        principal="budgets.amazonaws.com"
    policy=policy_review(json.loads(attrs["Policy"]),a.topic,account,principal,sources)
    subs=subscriptions(call,region,a.topic,account)
    kms=bool(attrs.get("KmsMasterKeyId"))
    ready=(wiring["wired"]==wiring["expected"] and policy["all_sources_recognized"]
           and not policy["manual_policy_review_required"] and subs["confirmed_unfiltered"]>0 and not kms)
    if call(region,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("Account changed")
    return {"account":account,"region":region,"kind":a.kind,"status":"CONFIG_REVIEWED" if ready else "REVIEW_REQUIRED",
            "wiring":wiring,"policy":policy,"subscriptions":subs,"kms_policy_review_required":kms,
            "effective_permission_verified":False,"delivery_verified":False,"notification_sent":False}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    p.add_argument("--topic",required=True)
    p.add_argument("--kind",choices=["monitoring","budget"],required=True)
    p.add_argument("--budget-name")
    p.add_argument("--no-alb",action="store_true")
    a=p.parse_args()
    try:
        print(json.dumps(review(a),indent=2))
        return 2
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print("SNS review blocked: "+type(exc).__name__,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
