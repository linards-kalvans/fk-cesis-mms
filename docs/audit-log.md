# Audit log — operator guide

How to read and use the audit trail (FK Cēsis MMS, P7 Slice A).

## What it is

Every sensitive staff or system action is recorded as an immutable **`AuditEvent`** row:
*who* did *what*, to *which object*, *when*, and (for browser actions) *from where*. The log is
**append-only** — it cannot be edited or deleted through the app, even by superusers. Rows are
automatically pruned after a retention window (default 2 years; see [Retention](#retention)).

## Where to read it

Django admin → **Core → Audit events** (`/admin/core/auditevent/`). Staff login required; there
is no parent-facing view.

The changelist shows, per event:

| Column | Meaning |
|--------|---------|
| **Created at** | When the action happened (server local time, Europe/Riga). |
| **Action** | What happened (see the [catalog](#event-catalog)). |
| **Actor label** | Who did it — a staff email, a parent's email, or `system: <job>` for automated jobs. |
| **Target type** / (repr) | Which object (e.g. `registrationapplication`, `document`, `agreement`, `billingrecord`) and a human label. |
| **IP address** | Client IP for browser-originated actions (document views, review actions); blank for automated jobs. |

Click a row to see full detail, including **Metadata** (small structured context such as
`{"from_status": "submitted", "to_status": "approved"}` or `{"error_code": "unavailable"}`) and
the **user agent**.

## Finding things

- **Filter** (right sidebar): by **action**, by **target type**, and by **created date**.
- **Date drill-down**: the date hierarchy bar at the top (year → month → day).
- **Search box**: matches **actor label**, **target repr**, and **target id**.

Common questions:

- To check who approved billing while a signature was pending, filter by **Billing approved pending signature** and search for the billing record ID. The event references the agreement and approval. The reason remains on the protected approval record.

- *"Who viewed/downloaded this child's ID document?"* — filter Action = `Document previewed` /
  `Document downloaded`, then search the document id (the `target_id`), or search the child's name
  if it appears in `target_repr`. The IP column shows where from.
- *"Everything that happened to application #42"* — search `42` (matches `target_id`); optionally
  filter target type = `registrationapplication`.
- *"Everything a given staff member did"* — search their email (matches `actor_label`).
- *"All recent failures"* — filter Action by the `… failed` events (`Invoice push failed`,
  `Invoice send failed`, `Payment sync failed`, `Agreement sync failed`).

## Event catalog

**Registration review** (staff): `application_approved`, `application_rejected`,
`application_fix_requested`, `application_corrections_resolved`.
**Members** (staff): `training_group_assigned`, `training_group_cleared`.
**Documents**: `document_previewed`, `document_downloaded` (staff, with IP), `document_deleted`
(on replace — actor is the parent; or staff admin delete).
**Agreements**: `agreement_sent`, `agreement_signed` (arrives from the DocuSeal webhook →
`system`), `agreement_voided`, `agreement_sync_failed`.

**Individual discounts** — `local_discount_applied` records each confirmed monthly reduction against its discount ID, with the billing record ID and covered month in metadata. Browser confirmations include request audit details. The staff reason stays in [discount history](local-billing.md#individual-discounts). The approving account is protected from deletion.

**Billing**: `billing_push_triggered`, `payment_sync_triggered` (staff admin actions);
`invoice_push_failed`, `invoice_send_failed`, `payment_sync_failed` (automated jobs).
**Exports**: `data_exported` — a staff CSV export of members or registrations. Metadata records
`count` (rows), `sensitive` (whether the gated full-PII export was used), and `format`; the
exported rows themselves are **not** stored.

**Deliberately NOT recorded:** routine *successful* automated runs (each nightly payment sync,
each successful invoice send) — only state changes, staff-triggered actions, and failures are
logged, to keep the trail signal-rich. Parent-portal browsing/reads are not audited.

### Manual correction resolution

`application_corrections_resolved` records a real staff transition from `fix_requested` to `submitted`, including a pretracking application with zero correspondence rows. The row-locked service resolves all unresolved attempts and schedules one fail-safe audit call after commit. A submitted/no-unresolved replay performs no update or second audit; inconsistent submitted/unresolved history is rejected. Audit failure still follows the existing fail-safe policy, so audit delivery is not guaranteed.

The event uses structural `target_type="registrationapplication"` and application ID with the fixed generic label `Registration application correction resolution`, not the application's PII-bearing string representation. Metadata contains exactly `from_status`, `to_status`, `resolved_count` and `source` (`staff_manual`). It contains no subject, body, review note, name, contact or provider data. The staff actor remains identifying audit data under normal retention; this service call does not pass a request for IP/user-agent capture.

Correction correspondence is separate from the audit trail. Its `actor` requested the correction; nullable `resolved_by` identifies the staff resolver, and `resolution_source` distinguishes `staff_manual` from `parent_resubmission`. Parent resubmission has no resolving staff FK and does not emit this new staff-resolution event. Deleting the resolving user sets the FK to null but retains manual source/time. Send-time snapshots/outcomes are not rewritten by either resolver; backend acceptance still does not mean delivery. Correspondence follows application CASCADE deletion, not audit pruning.

Apply `registrations/0014_applicationcorrectionmessage_resolution.py` and choices-only `core/0013_alter_auditevent_action.py` before new readers/writers. The selective backfill labels only previously resolved rows as parent resubmission, leaves unresolved source blank and all historical resolving users null. It does not infer missing sends.

The independent Hub rejection, document-void and membership-discontinuation forms retain existing audit/email behavior. In particular, the pre-existing `member_discontinued` audit includes reason text; the new event's strictly structural metadata guarantee does not retroactively redact that event. A queued invoice archive/cancel is not proof of remote completion; consult persisted cancellation outcomes.

## What's stored (and what isn't)

Stored: actor (+ a label snapshot that survives the user being deleted), action, a denormalized
target snapshot (survives the target being deleted), small redacted metadata, IP + user-agent for
browser actions, and the timestamp.

**Never stored** in an audit row: Latvian personal ID codes, document file contents, email message
bodies, OTP codes, magic-link tokens, or API keys. Structural events use statuses, error codes,
document kinds, group names, and database IDs; the existing discontinuation event also stores
the staff-supplied reason, so operators must not place sensitive identity/contact data in it.
`actor_label` and `ip_address` do hold identifying
data by design (that is the point of an audit trail) and are bounded by the retention window.

## Retention

Audit events older than **`AUDIT_RETENTION_DAYS`** (env, default **730** = 2 years) are deleted by
a nightly background job (`prune_audit_events`, registered as the `audit-retention-prune` django-q
Schedule, runs at `AUDIT_PRUNE_HOUR`, default 02:00 local). The job runs in the `qcluster` worker.

To change the window, set `AUDIT_RETENTION_DAYS` in the environment (`.env`) and restart the
`qcluster` worker. Lowering it prunes older rows on the next nightly run.

## Power-user queries (shell)

For ad-hoc analysis beyond the admin filters, the ORM is available:

```bash
uv run python manage.py shell
```
```python
from apps.core.models import AuditEvent

# All document downloads in the last 30 days, newest first:
from django.utils import timezone
import datetime
since = timezone.now() - datetime.timedelta(days=30)
AuditEvent.objects.filter(action=AuditEvent.Action.DOCUMENT_DOWNLOADED, created_at__gte=since)

# Everything for one application:
AuditEvent.objects.filter(target_type="registrationapplication", target_id="42")
```

## Notes / limitations

- The trail records actions taken **through the app and its admin**. Direct database edits (e.g.
  `manage.py shell`, raw SQL) are **not** audited.
- Audit writing is **fail-safe**: if recording an event ever errors, the underlying action still
  succeeds and the failure is logged to the application log — so a missing event never indicates a
  failed business action, only a failed *recording*. Such failures are rare and surface in the
  `qcluster`/web logs as a `record_audit_event failed for action=…` warning.
