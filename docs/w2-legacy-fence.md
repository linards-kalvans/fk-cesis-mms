# W2 D8 Invoice Ninja runtime fence

Set `W2_NATIVE_ONLY=true` in both web and django-q2 process environments. Keep
the native operations, issuance and delivery switches closed until their
respective release gates are satisfied. Candidate startup requires empty
`INVOICE_NINJA_API_URL` and `INVOICE_NINJA_API_KEY`, the default
`INVOICE_PROVIDER_MODE=stub` and `BILLING_AUTOSEND_ENABLED=false`. The legacy
stub is also fenced so it cannot fabricate external IDs or payment projections.
MMS uses the PostgreSQL ORM broker, which has no Redis dependency.

## Remaining dependencies and behavior

| Surface | Dependency and disposition |
| --- | --- |
| Provider dispatch and HTTP | `apps/integrations/invoice_platform.py` dispatches product, client, invoice, payment, send, archive, cancel and credit operations. Native-only mode fences dispatch, direct Invoice Ninja configuration access and HTTP transport. The latter also checks the durable recovery hold immediately before a request. |
| Queue and schedules | `apps/integrations/tasks.py` retains all legacy dotted paths so jobs in an upgraded or restored queue can be consumed safely. Push, archive, cancel, credit, one-record sync, scheduled sync and scheduled send all exit before changes when fenced. Enqueuers do the same, including before a push can mark a record pending. `billing/0005` and `0009` seed `billing-payment-sync` and `billing-send-due-invoices`. Schedule rows remain available as evidence and can still produce harmless jobs until the operator retires them. |
| Django admin and Hub | Per-record push, bulk push, payment sync, credit retry and guardian family actions refuse stale requests with Latvian feedback. The Hub shares the per-record admin handler, including when a legacy submission requests confirmation and push in one action. External invoice cancellation on discontinuation refuses before any state change in the native-only runtime. Local billing obligations and native corrections retain their own paths. |
| Signals, data and read models | Agreement signing still snapshots local obligations. Provider mappings, projections, legacy identifiers, status badges and historical audit remain readable. The parent portal displays legacy rows without a provider link and rejects their direct proxy URLs in native-only mode. There is no provider history migration or backfill in W2. |
| Commands and scripts | `backfill_billing` creates local billing records and `purge_statement_originals` handles retention. The standalone `scripts.validate_invoice_ninja_credit` sandbox probe uses HTTP directly and exits when the native-only, pause or recovery setting is on. Exclude it and any copies from operational procedures. |
| Local build | `compose.yaml` contains PostgreSQL 18, web and qcluster only. Web runs migrations and Gunicorn. Container health is checked with `/healthz`, and qcluster uses the same database and private volume. Neither entry point needs an Invoice Ninja service. |
| Deployment repository | Read-only source review of the adjacent `fk-cesis` checkout at `9a50b99` found `football_club_stack/templates/env.j2`, `docker-compose.yml.j2`, defaults, Vault validation, health checks and checkpoint tasks still tied to Invoice Ninja. The Compose template injects legacy provider variables into web and qcluster and defines Invoice Ninja, nginx, MariaDB and Redis. Validate each service's remaining consumers before retirement. |
| Backup repository | At the same deployment checkout, `backup/templates/backup.sh.j2` and backup defaults cover Invoice Ninja volumes alongside MMS PostgreSQL and private uploads. Remove the native backup job's dependency on those legacy artifacts before cutover. Retain historical backups under their existing access and retention rules. |

## Operator procedure before any authorized cutover

1. Inspect runtime image identities, environment variable presence, service
   dependencies, scheduled job names and states, pending financial-job counts
   and running workers. Report counts and states only. Keep URLs, job payloads
   and credentials out of evidence.
2. Pause financial work and stop every old worker and scheduler. An old binary
   cannot enforce this application's fence. Verify provider-side automations
   are halted under the authorized provider procedure. Reconcile every
   interrupted operation and any pending, failed or unclear legacy result.
3. Preserve the observed schedule configuration. Under change authorization,
   retire the two legacy schedules and any renamed duplicates targeting
   `apps.integrations.tasks.sync_billing_payments` and
   `apps.integrations.tasks.send_due_invoices`. Keep unrelated schedules.
4. Start matching candidate web and worker images with native-only
   configuration, no legacy credentials or reachable provider, and native
   write and delivery gates closed. Use network controls to deny Invoice Ninja
   access regardless of application configuration. Verify queue, logs and
   ledger evidence to establish that stale jobs were fenced. Django now records
   those consumed jobs as completed, which is not evidence that the underlying
   financial work executed. Retain the queue inventory taken before startup.
5. Keep the native-only fence enabled throughout recovery and contingency.
   Re-enabling legacy automation risks retrying unresolved work. Review
   pending legacy identifiers and mismatch evidence in the cutover record.

For the schedule inventory, run this bounded query only inside the operator's
approved read-only database session. It projects counts and scheduler state.
Broker payloads and schedule arguments may contain identifiers.

```sql
BEGIN READ ONLY;
SELECT func, schedule_type, count(*) AS schedules,
       count(*) FILTER (WHERE repeats <> 0) AS active_schedules
FROM django_q_schedule
WHERE func IN (
  'apps.integrations.tasks.sync_billing_payments',
  'apps.integrations.tasks.send_due_invoices'
)
GROUP BY func, schedule_type
ORDER BY func, schedule_type;
SELECT count(*) AS total_broker_rows FROM django_q_ormq;
ROLLBACK;
```

The broker total includes unrelated jobs. Determine which pending jobs are
financial under the approved operator procedure before stopping the old
workers. Counts and image identities cannot establish the state of external
provider automations.

## Isolated verification

The focused regression suite exercises all legacy job and enqueue entry points
with database access prohibited. It also checks the provider dispatch and
HTTP boundaries, a persisted recovery hold, the stale Hub/admin POST with
valid CSRF and the old parent redirect.

```sh
uv run pytest -q tests/integrations/test_native_only_legacy_fence.py \
  tests/billing/test_admin_confirm_audit.py \
  tests/billing/test_discontinuation_adjustments.py \
  tests/registrations/test_parent_invoice_proxy.py
```

The D8 worker check used a disposable PostgreSQL 18.6 database and private file
roots, with no dotenv loading, Invoice Ninja endpoint, credentials or services.
One synthetic legacy record, one draft provider invoice and one pending
adjustment were created. All seven legacy dotted task paths were queued without
a worker. Real Gunicorn and qcluster processes started with native-only mode
enabled and native writes closed. The web health endpoint returned HTTP 200.
The worker consumed all seven jobs and left the three rows and billing audit
counts unchanged. A connect-only `strace -f -e trace=connect` of both processes
observed only the loopback PostgreSQL connection. Use the same probe when
replaying the queue after restart into a disposable database.

The Invoice Ninja integration, administration and portal regression run passed
309 tests on SQLite. The broader integration, discontinuation, admin, Hub and
parent proxy run passed 340 tests on PostgreSQL 18.6. A subsequent focused
test confirmed that a native-only request cannot cancel a legacy invoice. This worker check covers the stale-job part of FIN-13.
The native financial cycle and backup rehearsal are covered separately in the
D9 evidence. The adjacent deployment configuration was inspected as source
only. Operator evidence and production deployment authorization remain open.
