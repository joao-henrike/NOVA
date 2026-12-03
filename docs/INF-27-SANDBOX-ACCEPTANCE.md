# INF-27 — Sandbox acceptance, phase 1

No AWS calls were executed while developing this commit. Run the new checks only after code integration and explicit authorization, with an independent AWS sandbox account and a known protected account. The tool does not provision resources or accept the protected account as the sandbox. The declared protected account must be verified by the operator; the tool cannot discover every protected AWS account.

## Offline tests

Run make sandbox-acceptance-test. CI runs these mock fixtures through the existing offline pipeline.

## Later live validation

Use verified sandbox account metadata (NOVA_CONFIG_ENV) and a private, new evidence directory. Run scripts/sandbox_acceptance.py with explicit sandbox-account, protected-account, budget-name, max-usd, phase (preflight or postdeploy) and evidence-dir arguments. The monthly AWS Budget and reported spend are checked before postdeploy queries. Budget data can lag and is not a spending cap; separately authorize estimated deployment/restore/teardown cost. The dedicated versioned state bucket must already exist and have all public access blocks. Any missing prerequisite is a failure. The script only issues read APIs, emits sanitized check results and never exports raw state, plans, credentials or tokens.

Acceptance sequence:
1. Confirm authorized dedicated account, budget, isolated state, no existing workload conflicts, and no simultaneous deployment. Review preflight.
2. Review the exact commit and guarded plans, then independently authorize first deploy in sandbox.
3. Verify ECS running/desired/revision stability, ALB target health, RDS private/encrypted/available, operational HTTP/TLS health, and authenticated application functions with test-only accounts.
4. Repeat deployment with the identical commit and image digests; inspect a fresh normal plan using actual deployment variables. Require no managed changes and record independent commit/identity/timestamp evidence. The pure plan_check helper rejects incomplete or mutating plans but cannot attest provenance by itself.
5. Test shutdown/resume and compare database invariants, targets, metrics and capacity. Test encrypted snapshot restore to isolated private network, not active databases. Record actual RTO/RPO.
6. Review teardown plan and snapshots, obtain separate approval, run the controlled teardown only in sandbox, inventory residues, and review actual/estimated costs.

The live collector records PASS, FAIL, or SKIP per check. Exit 1 means failure; exit 2 means partial coverage. It intentionally cannot emit full PASS before separate mutating steps and business/data evidence are implemented. No automatic deploy, restore, teardown or rollback executor exists in this tool. Do not enable destructive CI or claim INF-27 complete based only on this report.
