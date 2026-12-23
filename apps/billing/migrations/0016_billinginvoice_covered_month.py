"""Snapshot the covered month of every existing installment row.

Why a snapshot at all: the parent-facing Invoice Ninja note used to derive the
billed period from ``due_date`` (see ``apps.billing.messages``). Past-due
catch-up moves ``due_date`` forward, so several installments can end up sharing
one due date while covering different months. The covered period therefore has
to live on the row instead of being re-derived from a mutable due date (or from
the plan, which staff can edit afterwards).

Why this backfill is provably correct for legacy rows: before catch-up existed,
the note WAS ``due_date``'s month — that was the only definition of the billed
period. So the original due month is the recorded covered month for every
pre-existing row, and no row in a pre-catch-up database has been re-dated.
"""

from django.db import migrations, models


def _backfill_covered_month(apps, schema_editor):
    BillingInvoice = apps.get_model("billing", "BillingInvoice")
    batch: list = []
    for invoice in BillingInvoice.objects.only("pk", "due_date").iterator(
        chunk_size=500
    ):
        invoice.covered_month = invoice.due_date.replace(day=1)
        batch.append(invoice)
        if len(batch) >= 500:
            BillingInvoice.objects.bulk_update(batch, ["covered_month"])
            batch = []
    if batch:
        BillingInvoice.objects.bulk_update(batch, ["covered_month"])


class Migration(migrations.Migration):

    dependencies = [
        ("billing", "0015_billingrecord_scheduled_installment_count"),
    ]

    operations = [
        migrations.AddField(
            model_name="billinginvoice",
            name="covered_month",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(
            _backfill_covered_month,
            # Reversing would discard a snapshot the due date can no longer
            # reproduce for a rolled-forward row; the column drop in the
            # reverse of AddField is the only safe undo.
            migrations.RunPython.noop,
        ),
    ]
