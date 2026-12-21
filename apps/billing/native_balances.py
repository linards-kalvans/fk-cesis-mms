"""Single-statement D4/D5 invoice balances shared by the Hub and portal."""

from datetime import date
from decimal import Decimal
from typing import cast
from zoneinfo import ZoneInfo

from django.db.models import (
    Case,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce, Round
from django.utils import timezone

from .models import NativeInvoiceCorrection, NativePaymentAllocation

RIGA = ZoneInfo("Europe/Riga")
_MONEY = DecimalField(max_digits=12, decimal_places=2)


def riga_today() -> date:
    return cast(date, timezone.localdate(timezone=RIGA))


def with_balances(documents):
    """Apply to an already scoped invoice queryset, never widen visibility."""

    # Aggregate independently so multiple credits cannot multiply payments.
    def amount_sum(rows):
        totals = rows.order_by().values("document_id").annotate(total=Sum("amount"))
        return Coalesce(
            Subquery(totals.values("total")), Decimal("0.00"), output_field=_MONEY
        )

    corrections = NativeInvoiceCorrection.objects.filter(document_id=OuterRef("pk"))
    allocations = NativePaymentAllocation.objects.filter(
        document_id=OuterRef("pk"),
        reversal__isnull=True,
        receipt__value_date__lte=riga_today(),
    )
    return documents.annotate(
        voided=Exists(corrections.filter(kind="void")),
        credits=amount_sum(corrections.filter(kind="credit")),
        paid_to_date=amount_sum(allocations),
    ).annotate(
        balance=Case(
            When(voided=True, then=Value(Decimal("0.00"))),
            default=Round(F("amount") - F("credits") - F("paid_to_date"), 2),
            output_field=_MONEY,
        ),
    )
