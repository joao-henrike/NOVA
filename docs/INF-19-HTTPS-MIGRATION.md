# INF-19 — HTTPS / ACM / DNS migration (development)

Implementation prepared; no certificate, DNS entry or AWS resource has been created in this PR. An authorized public hostname and an ISSUED ACM certificate in the same account/region are required. No domain is assumed. HTTPS is opt-in; HTTP dev remains the default.

## Before any AWS test

- Use a dedicated authorized development hostname. Request or select a certificate in ACM us-east-1; validate domain ownership using the DNS records from ACM. Do not commit private keys, validation credentials or passwords.
- Use the account-specific NOVA configuration. Point the approved subdomain to the current ALB DNS using an authorized CNAME (or a Route 53 alias for a zone you control). Check the DNS records; avoid repointing a production hostname.
- Run the read-only ACM preflight:
  `python3 scripts/https-acm-preflight.py --account "$EXPECTED_AWS_ACCOUNT_ID" --region "$AWS_REGION" --certificate "$TF_VAR_acm_certificate_arn" --domain "$TF_VAR_alb_domain_name"`
- Export both TF_VAR_acm_certificate_arn and TF_VAR_alb_domain_name in the reviewed local deployment environment; persist those non-secret values in account metadata. Set the matching GitHub Environment variables NOVA_ACM_CERTIFICATE_ARN and NOVA_ALB_DOMAIN_NAME before any CD or rebuild. A partial pair is invalid. Keep the normal application-only guard unchanged; it must refuse initial TLS infrastructure changes.
- Review Google/Apple OAuth provider callback registrations and stored redirect URIs for the new HTTPS hostname (only when configured). Do not change unrelated credentials. Verify authenticated workflows after migration; public probes do not prove OAuth works.

## Separate infrastructure plan, never automatic application

Use the currently deployed immutable image tags (not an unrelated commit), the existing Grafana password and application secret ARNs, account and canonical backend. Follow the existing reconciliation procedure with deploy_application=true and start_application_services=true. Use a private temporary directory with umask 077; never upload plan JSON or state. Produce a saved normal plan and run:

`python3 scripts/check-https-plan.py /private/path/plan.json`

This is an address/action guard, not a substitute for reviewing every changed attribute and known/unknown value. Reject any unexpected changes; do not broaden the guard to make a plan pass. The expected changes are port 80 in place, new port 443 listener and ingress, route replacements, backend cookie and Grafana task configuration. Existing HTTPS states may move the old http_redirect address to http without deleting the listener. A maintenance window is required: listener/rule changes are not atomic. No automatic apply, state mutation or rollback is provided in this round.

## Acceptance after explicit approval in a later round

`bash scripts/verify-public-https.sh "$ALB_DNS" "$TF_VAR_alb_domain_name"`

Check canonical 301 (path and query retained), valid certificate without bypass, public and direct ALB HTTPS routes (SNI preserved), protected route returns 401, healthy target groups, and authenticated backend/Grafana sessions with secure cookies. Confirm Grafana collector and internal health checks still work. Compare the AWS DNS mapping to the intended ALB and check for DNS propagation. Test rollback in a disposable environment first. Do not use a production or active dev migration for an unreviewed test.

## Limitations

ACM issuance/DNS changes, live migration and rollback, OAuth provider-side configuration, and actual cookie inspection remain unvalidated. The HTTP listener is reused to avoid duplicate port-80 creation. HTTPS Grafana uses an explicit public root URL and secure cookies; its internal listener remains HTTP. ALB-to-target traffic remains HTTP on private subnets; end-to-end TLS is a separate design decision.
