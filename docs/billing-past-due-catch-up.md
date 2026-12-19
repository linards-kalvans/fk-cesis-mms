# Past-due installment catch-up (roll-forward)

*Staff-facing behaviour reference. Implementation:*
*`apps.billing.services.roll_forward_past_due_installments` +*
*`apps.billing.services.next_regular_billable_due_date`, called by*
*`apps.integrations.tasks.push_billing_record` before any invoice is created in*
*Invoice Ninja.*

## What it fixes

Installments are materialised from the plan's calendar. When a season starts in
the past — or when a record sits unsent for weeks — a record can carry
installments whose `due_date` is already behind us. Pushing those would hand
Invoice Ninja invoices that arrive already overdue, with no realistic chance of
being paid before they are chased.

So, **before a push creates any remote invoice**, every past-due installment of
that record that is still entirely local is moved onto a single catch-up date.

## Which date is used

The next **regular** billable due date strictly **after** the calculation date
(today, in Riga time). "Regular" means the plan's own calendar:

* months listed in the plan's **skip months** (`skip_months`, default `7,12` —
  July and December) are skipped;
* the day is the plan's **payment due day** (`payment_due_day`, default 20),
  clamped to the length of that month (31 → 28/29 in February, etc.);
* December rolls into January of the next year.

Example, calculated on 2026-12-10 with `skip_months = 7,12` and
`payment_due_day = 20`: the catch-up date is **2027-01-20**.

Every past-due installment of one record lands on that **same** date. Each row
keeps its own **amount** and **sequence**: catch-up changes *when* money is due,
never *how much* or in how many installments. An upfront record therefore stays
a single invoice.

## What is never touched

* an installment due **today** (only dates strictly before today count);
* future installments;
* anything already at Invoice Ninja (it has an invoice id), anything already
  **emailed** to a parent, and anything **cancelled** locally.

A record that already mixes pushed and unpushed installments keeps the pushed
ones exactly where they are and only re-dates the unpushed ones.

## What each invoice says it is for

Moving a due date must never change what the parent is paying for. Every
installment therefore carries a **covered month**, snapshotted on the row
(`BillingInvoice.covered_month`, first day of that month) at the moment the
installment is materialised — while the schedule still holds the installment's
own month. The Invoice Ninja public note reads that snapshot:

> Maksājums par 2026. gada septembri

Three installments (September, October, November) can all be due on
2027-01-20 and each still names its own month. Amounts and sequences are
untouched, so the parent sees three invoices for three different months that
happen to share one payment date — never one month charged three times.

Why a snapshot instead of a calculation:

* the **plan is mutable** — staff can edit `skip_months`, `payment_due_day` or
  `installment_count`, so re-deriving the period later cannot be proven
  correct;
* the **due date is now mutable** — it is exactly what catch-up changes;
* the row is the only place that knows what it was created for, so it is the
  only authoritative source.

**Migration choice.** `billing/0016_billinginvoice_covered_month` adds the
column and backfills every existing row with `due_date`'s month. That backfill
is provably correct: before catch-up existed, `due_date`'s month *was* the
period — it was the only definition the note ever used, and no pre-catch-up row
has been re-dated. The migration's reverse is a no-op because a rolled-forward
row's original period cannot be reconstructed from its due date; dropping the
column is the only safe undo.

**Retries and plan edits.** `materialize_installments` returns the existing rows
untouched, so a retry never re-snapshots, and a later plan edit cannot rewrite
an existing row's period (only an explicit reassignment, which deletes and
re-materialises the schedule on purpose, produces new periods).

**Legacy rows** with no snapshot (only possible if the column is null, e.g. a
row inserted by hand) fall back to their due month — stated here so nobody
mistakes the fallback for a derivation.

## Installments whose push result is unknown

A row that carries a **failed** push status but no Invoice Ninja invoice id was
*attempted* against the provider. Whether that attempt actually created a remote
invoice cannot be known from Django alone (the provider may have accepted the
request while the local save crashed). Re-dating such a row could make Django and
Invoice Ninja disagree about the due date, so catch-up **declines to re-date it**
and leaves the row for staff to resolve.

If a later push then hits Invoice Ninja's *"number has already been taken"*
recovery and finds the existing remote invoice, the recovered invoice must
**prove** it matches the installment:

* a **different** due date → the push stops with **`due_date_conflict`**;
* **no verifiable `due_date` in the provider response** → the push also stops
  with **`due_date_conflict`**. Absence of a date is not evidence that the dates
  agree, so the id is never adopted blind.

> Invoice Ninja jau ir rēķins ar šo numuru, bet ar citu termiņu. Pārbaudiet to
> manuāli Invoice Ninja un izlabojiet termiņu.

That is deliberate: the invoice is neither adopted nor silently re-dated. Staff
open the invoice in Invoice Ninja, decide which date is correct, fix it there if
needed, and retry the push.

There is also an unavoidable residual window: a crash *between* the provider
accepting a create and Django storing the returned id leaves the row looking
untouched (no id, blank status), so catch-up will re-date it. The
`due_date_conflict` guard above is what keeps that from becoming a silent
disagreement — it fails the push instead of adopting a remote invoice that
cannot be shown to match.

## A plan that can never produce a date

If the plan's stored month configuration cannot yield a real calendar date —
every month listed in `skip_months`, a payment due day below 1, or a season /
first billing month that is not a calendar month — neither materialisation nor
catch-up can compute a due date. The push stops **before any provider call** (no
product, no client, no invoice) and records the permanent code
**`schedule_unavailable`**:

> Nevar aprēķināt rēķina termiņu: plānā norādītie maksājumu datumi nav derīgi.
> Pārbaudiet plāna maksājuma dienu un mēnešus.

The copy is about invalid billing dates on purpose: the code covers every
impossible-calendar-value case, not only skipped months. Those cases used to
escape as a bare date error and abort the worker, leaving the record stuck in
`pending`; they are now classified the same way, so the failure is bounded and
visible.

Nothing is derived when nothing needs it: an `schedule_unavailable` plan whose
record already has installments and **no past-due rows** pushes normally, and a
record with no past-due rows is never re-dated just because its plan's month
configuration is odd.

It is not retried (a retry cannot change a plan), and the record is left
`failed` rather than `pending`, so the push action stays available once staff fix
the plan. The code describes the local schedule only — it never claims anything
about remote invoices from earlier attempts.

## What staff see in the Hub

Once installment rows exist, the agreement card stops rendering the plan-derived
grid and shows the **stored** installments instead (`Rēķinu termiņi`), because
catch-up has made the derived grid untrue. Each row shows the month it pays for
and its actual payment date, with a note that overdue installments can be moved
to a later month; locally cancelled installments are excluded and that exclusion
is stated. Before rows exist the card keeps the calculated grid
(`Aprēķinātais grafiks`) and says so plainly: those are calculated dates, a date
that is already past due **will be moved** to the next billable date at push
time, so the real dates can differ. The step-6 invoice table marks a re-dated row
with `par <mēnesis>` under its due date. Its own `Rēķinu priekšskatījums` (shown
before any installment exists) carries the same disclosure — a preview date that
is already past due will be moved at push, so the real due dates can differ.

## Interaction with automatic sending

The nightly autosend sweep keeps its existing rule unchanged: a draft invoice is
issued and emailed once today is **on/after the 1st of its due month**
(`is_invoice_due_to_send`). Consequences of catch-up:

* catch-up target in a **later month** — nothing is sent until the 1st of that
  month;
* catch-up target still inside the **current month** (possible when the plan's
  due day is still ahead and that month is not skipped) — the invoice can be
  issued and emailed by the **very next sweep**, i.e. catch-up and send can
  happen the same night;
* a pushed installment that was already past due and was *not* re-dated still
  matches the rule and continues to be sent as a catch-up reminder.

## Related

* `docs/milestones.md` — billing milestone history.
* `apps/billing/services.py` — schedule derivation, catch-up, autosend predicate.
* `apps/billing/messages.py` — the public note, read from `covered_month`.
* `apps/billing/migrations/0016_billinginvoice_covered_month.py` — snapshot +
  backfill.
* `apps/integrations/invoice_ninja.py` — duplicate-number recovery and the
  fail-closed `due_date_conflict` guard.
