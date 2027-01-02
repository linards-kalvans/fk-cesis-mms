"""Billing domain models — local membership plan + per-member billing record.

Slice A is local only: no Invoice Ninja calls. The Invoice Ninja sync fields
arrive in Slice B.
"""

from __future__ import annotations

from decimal import Decimal
import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q

from apps.core.models import TimeStampedModel


class PaymentStatus(models.TextChoices):
    UNPAID = "unpaid", "Nav apmaksāts"
    PARTIAL = "partial", "Daļēji apmaksāts"
    PAID = "paid", "Apmaksāts"


class MembershipPlan(TimeStampedModel):
    """Staff-editable billing configuration. Exactly one row is expected to be
    active at a time (enforced by convention + the active-plan lookup, not a DB
    constraint, so staff can stage a next-season plan as inactive)."""

    name = models.CharField(max_length=255)
    season = models.CharField(max_length=16)
    currency = models.CharField(max_length=8, default="EUR")
    annual_amount = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("300.00")
    )
    installment_count = models.PositiveSmallIntegerField(default=1)
    first_installment_month = models.PositiveSmallIntegerField(default=9)
    payment_due_day = models.PositiveSmallIntegerField(
        default=20,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Mēneša diena, kad iestājas maksājuma termiņš (1–31).",
    )
    skip_months = models.CharField(
        max_length=32,
        default="7,12",
        blank=True,
        help_text='Mēneši (1–12) bez rēķina, ar komatu, piem. "7,12" (jūlijs, decembris).',
    )
    is_active = models.BooleanField(default=False)
    external_product_id = models.CharField(max_length=64, blank=True, default="")

    # P9: explicit default plan marker + cutoff day for the first billing month.
    is_default = models.BooleanField(default=False)
    billing_start_cutoff_day = models.PositiveSmallIntegerField(
        default=20,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text=(
            "Mēneša diena, līdz kurai pirmais rēķina mēnesis ir tekošais mēnesis."
        ),
    )

    @property
    def skip_months_list(self) -> list[int]:
        months: set[int] = set()
        for part in self.skip_months.split(","):
            part = part.strip()
            if part.isdigit() and 1 <= int(part) <= 12:
                months.add(int(part))
        return sorted(months)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=Q(is_default=True),
                name="one_default_membership_plan",
            ),
            models.CheckConstraint(
                condition=Q(is_default=False) | Q(is_active=True),
                name="default_membership_plan_must_be_active",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.is_default and not self.is_active:
            raise ValidationError(
                {"is_default": "Noklusējuma plānam jābūt aktīvam."}
            )

    def save(self, *args, **kwargs):
        """Persist the plan, atomically handing the default marker over.

        Saving an active plan with ``is_default=True`` clears any other
        default AND writes the new row inside one transaction, so a failed
        save rolls the clearing back with it (the partial unique constraint
        never fires on a legitimate replacement, and a failed handover never
        leaves the system without a default). ``update_fields`` saves that
        omit ``is_default`` never touch other defaults (the in-memory flag is
        stale after a handover). An inactive ``is_default=True`` save skips
        the handover so the DB CHECK constraint stays the only guard."""
        update_fields = kwargs.get("update_fields")
        if (
            self.is_default
            and self.is_active
            and (update_fields is None or "is_default" in update_fields)
        ):
            with transaction.atomic():
                # A renewal issuer can hold the older plan while locking the
                # newer plan. Serialize rare default handovers in the same
                # order, including a default changed while we were waiting.
                list(
                    type(self).objects.select_for_update(no_key=True)
                    .order_by("pk")
                    .values_list("pk", flat=True)
                )
                type(self).objects.filter(is_default=True).exclude(
                    pk=self.pk
                ).update(is_default=False)
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return str(self.name)


class BillingRecord(TimeStampedModel):
    """One per (member, season). Money fields are snapshotted at creation so a
    later plan edit never silently mutates an existing draft. `final_amount`
    equals `manual_amount_override` when an admin sets one, else
    `base_amount - discount_amount`."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Sagatavots"
        CONFIRMED = "confirmed", "Apstiprināts"

    class PaymentMode(models.TextChoices):
        UPFRONT = "upfront", "Vienā maksājumā"
        INSTALLMENTS = "installments", "Pa daļām"

    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="billing_records"
    )
    plan = models.ForeignKey(
        MembershipPlan, on_delete=models.PROTECT, related_name="billing_records"
    )
    agreement = models.ForeignKey(
        "agreements.Agreement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="billing_records",
    )
    external_membership = models.ForeignKey(
        "members.ExternalMembership",
        on_delete=models.PROTECT,
        null=True,
        editable=False,
        related_name="season_records",
    )
    season = models.CharField(max_length=16)

    base_amount = models.DecimalField(max_digits=8, decimal_places=2)
    is_full_price = models.BooleanField(default=True)
    sibling_discount_percent_applied = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00")
    )
    discount_amount = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    final_amount = models.DecimalField(max_digits=8, decimal_places=2)

    payment_mode = models.CharField(
        max_length=16, choices=PaymentMode.choices, default=PaymentMode.INSTALLMENTS
    )
    full_price_opt_out = models.BooleanField(default=False)

    # P9: override the plan's first_installment_month anchor for this record.
    first_billing_month = models.CharField(max_length=7, blank=True, default="")

    # P15: nullable snapshot of scheduled installments for this record. NULL
    # means the legacy full plan schedule applies; non-null means the record
    # was created (or reassigned) to a partial-year calendar window and the
    # materialization must use the saved count.
    scheduled_installment_count = models.PositiveSmallIntegerField(null=True, blank=True)

    manual_amount_override = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    manual_override_reason = models.TextField(blank=True, default="")

    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    external_status = models.CharField(max_length=16, blank=True, default="")
    external_error_code = models.CharField(max_length=64, blank=True, default="")
    payment_status = models.CharField(
        max_length=16, choices=PaymentStatus.choices, blank=True, default=""
    )
    payment_synced_at = models.DateTimeField(null=True, blank=True)
    payment_error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["member", "season"],
                name="one_billing_record_per_member_per_season",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.member} — {self.season} — {self.final_amount} {self.plan.currency}"


class BillingInvoice(TimeStampedModel):
    """One Invoice Ninja invoice per installment of a BillingRecord (upfront =
    a single row). Materialized at push time from derive_installment_schedule;
    holds the external invoice id + sync status (payment status arrives in
    Slice C)."""

    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.CASCADE, related_name="invoices"
    )
    sequence = models.PositiveSmallIntegerField()
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    # The calendar month this installment pays for, snapshotted (first day of
    # that month) when the row is materialised. Past-due catch-up moves
    # ``due_date`` forward, so the due date can no longer say what the money is
    # for; the parent-facing invoice note reads this snapshot instead. NULL
    # only for rows that predate the column — the migration backfills them from
    # their original due date, which was the pre-catch-up definition.
    covered_month = models.DateField(null=True, blank=True)

    external_invoice_id = models.CharField(max_length=64, blank=True, default="")
    external_status = models.CharField(max_length=16, blank=True, default="")
    external_error_code = models.CharField(max_length=64, blank=True, default="")
    # P12: parent-safe invoice URL. Filled only by payment sync (never
    # synthesized from base URL + id). Empty when the provider response does
    # not carry a known safe URL field.
    external_url = models.URLField(blank=True, default="")
    payment_status = models.CharField(
        max_length=16, choices=PaymentStatus.choices, blank=True, default=""
    )
    paid_to_date = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("0.00")
    )
    balance = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    last_payment_date = models.DateField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True, default="")

    external_cancellation_action = models.CharField(max_length=16, blank=True, default="")
    external_cancellation_status = models.CharField(max_length=16, blank=True, default="")
    external_cancellation_error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["billing_record", "sequence"],
                name="one_invoice_per_record_sequence",
            ),
        ]

    def __str__(self):
        return f"{self.billing_record_id} #{self.sequence} — {self.amount}"

    @property
    def is_due_date_rolled(self) -> bool:
        """True when past-due catch-up moved this installment's due date out of
        the month it covers, so the due date alone no longer says what the
        money is for. False for drafts that were never re-dated and for legacy
        rows without a snapshot."""
        covered = self.covered_month
        if covered is None:
            return False
        covered_year: int = covered.year
        covered_month: int = covered.month
        return (self.due_date.year, self.due_date.month) != (
            covered_year,
            covered_month,
        )


class BillingAdjustment(TimeStampedModel):
    """A credit note or other adjustment created to correct a member's billing,
    typically when participation is discontinued. External state is tracked
    independently so failed credit notes become retryable admin work."""

    class Kind(models.TextChoices):
        CREDIT_NOTE = "credit_note", "Kredītrēķins"

    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.CASCADE, related_name="adjustments"
    )
    invoice = models.ForeignKey(
        BillingInvoice,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="adjustments",
    )
    agreement_event = models.ForeignKey(
        "agreements.AgreementLifecycleEvent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="adjustments",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    reason = models.TextField(blank=True, default="")

    external_credit_id = models.CharField(max_length=128, blank=True, default="")
    external_status = models.CharField(max_length=16, blank=True, default="pending")
    external_error_code = models.CharField(max_length=64, blank=True, default="")
    applied_to_external_invoice_id = models.CharField(
        max_length=64, blank=True, default=""
    )
    requires_staff_apply = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="billing_adjustments_created",
    )

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.billing_record_id} — {self.amount} — {self.external_status}"


class NativeInvoiceSequence(TimeStampedModel):
    """Monotonic per-series counter for native invoice numbers.

    A dedicated row (rather than ``MAX(number) + 1``) makes number allocation
    a locked read-modify-write, so two concurrent confirmations can never mint
    the same number. Only the native issuance service touches this model.
    """

    series = models.CharField(max_length=32, unique=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self) -> str:
        return f"{self.series}: {self.last_number}"


class NativeInvoiceDocument(TimeStampedModel):
    """Immutable evidence of one locally issued native invoice installment.

    This is the *issued evidence* lifecycle, separate from the stored scheduled
    obligation on :class:`BillingRecord`/:class:`BillingInvoice`. It snapshots
    every value printed on the PDF (parties, plan, amount, covered month, issue
    and due dates) and keeps the canonical PDF bytes in the private row, so a
    later party, plan or record edit can never change an issued document.

    Rows are never edited or deleted through the application: the admin is
    read-only, and the service only creates one row per
    ``(billing_record, covered_month)`` in the same atomic transaction that
    allocates the number and records the issuance audit.
    """

    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.PROTECT, related_name="native_invoices"
    )
    series = models.CharField(max_length=32)
    number = models.PositiveIntegerField()
    covered_month = models.CharField(max_length=7)
    # Empty for monthly documents. Annual charges use the first month as
    # their issuance key and preserve every covered month independently.
    upfront_months = models.JSONField(default=list, blank=True, editable=False)

    @property
    def period_label(self) -> str:
        if self.upfront_months:
            return f"Vienā maksājumā · {self.upfront_months[0]}–{self.upfront_months[-1]}"
        return str(self.covered_month)

    issue_date = models.DateField()
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    currency = models.CharField(max_length=8, default="EUR")

    # Printed-fact snapshots. The PDF renders these, not live related rows.
    # The guardian personal ID is deliberately never printed, stored or logged.
    member_name = models.CharField(max_length=255)
    member_personal_id = models.CharField(max_length=32, blank=True, default="")
    guardian_name = models.TextField(blank=True, default="")
    plan_name = models.CharField(max_length=255, blank=True, default="")
    season = models.CharField(max_length=16, blank=True, default="")

    # Canonical PDF bytes live in the evidence row, not on a filesystem. The
    # row, its number and the issuance audit commit in one atomic database
    # transaction, so a rollback can never orphan a PDF (and a commit failure
    # cannot leave a document without its evidence).
    pdf_bytes = models.BinaryField(editable=False)
    content_type = models.CharField(max_length=255, default="application/pdf")
    file_size = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")

    issued_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoices_issued",
    )

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["billing_record", "covered_month"],
                name="one_native_invoice_per_covered_month",
            ),
            models.UniqueConstraint(
                fields=["series", "number"],
                name="unique_native_invoice_number",
            ),
        ]
        permissions = [
            ("issue_native_invoice", "Can issue native invoices"),
            ("correct_local_invoice", "Can preview and confirm local invoice corrections"),
            ("deliver_native_invoice", "Can deliver native invoices (test sink)"),
            ("email_local_invoice", "Can email local invoices to verified guardians"),
            ("recover_local_invoice_delivery", "Can review and close local invoice delivery attempts"),
            (
                "recover_native_invoice_delivery",
                "Can recover native invoice test delivery (test sink)",
            ),
            (
                "correct_native_invoice",
                "Can preview and confirm native invoice corrections (TEST only)",
            ),
        ]

    @property
    def number_display(self) -> str:
        return f"{self.series}-{self.number:04d}"

    def __str__(self) -> str:
        return f"{self.number_display} — {self.covered_month}"


class NativeInvoiceDeliveryAttempt(TimeStampedModel):
    """Durable record of one synthetic test delivery of an issued document.

    Exactly one attempt exists per document (``OneToOneField``): the initial
    delivery reserves it, in its own committed transaction, *before* the
    synthetic sink is touched. A repeated or concurrent confirmation therefore
    reuses the existing attempt and never sends a second message.

    ``pending`` is the committed intent. ``accepted`` means the in-memory sink
    accepted the message — never delivery to a person; ``failed`` means the
    sink raised; ``unknown`` means the sink returned an uncertain result;
    ``rejected`` means the sink *proved* a pre-acceptance refusal, so an
    explicit retry of the same intent is allowed; ``closed`` means staff closed
    the attempt without another send. No automatic retry exists, and only
    redacted outcome data is stored: never the recipient address, the portal
    link or a raw exception message.

    ``failed`` and ``unknown`` are *ambiguous*: neither the exception around
    the sink nor a missing acknowledgement can prove that a message was not
    accepted, and a legacy ``failed`` row therefore never becomes retryable
    merely because it says ``failed``.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Nav pabeigts — jāpārbauda manuāli"
        ACCEPTED = "accepted", "Pieņemts (sintētisks sinks)"
        REJECTED = "rejected", "Noraidīts pirms pieņemšanas"
        FAILED = "failed", "Neizdevās (nezināms iznākums)"
        UNKNOWN = "unknown", "Nezināms"
        CLOSED = "closed", "Slēgts bez atkārtota sūtījuma"

    document = models.OneToOneField(
        NativeInvoiceDocument,
        on_delete=models.PROTECT,
        related_name="delivery_attempt",
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    # Redacted classification only ("sink_exception", "sink_uncertain", ...).
    outcome_code = models.CharField(max_length=64, blank=True, default="")
    # Bare RFC Message-ID for local SMTP. Legacy and synthetic attempts stay blank.
    smtp_message_id = models.CharField(
        max_length=320, blank=True, default="", db_default="", editable=False
    )
    requested_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoice_delivery_attempts",
    )
    finished_at = models.DateTimeField(null=True, blank=True)
    # When the *current* reservation was committed: set on the initial intent
    # and re-set on the one permitted retry, so the stranded-pending threshold
    # ages the live reservation rather than the original intent. Legacy rows
    # without a value fall back to ``created_at``.
    reserved_at = models.DateTimeField(null=True, blank=True)
    # Set once, when an explicit retry of the original rejection is reserved.
    # A retry that is itself refused is still a consumed retry: the same
    # original intent id can never invoke another send.
    retried_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "native invoice test delivery attempt"

    @property
    def delivery_label(self) -> str:
        if self.outcome_code == "smtp_accepted":
            return "SMTP serveris pieņēma"
        return str(self.get_status_display())

    def __str__(self) -> str:
        return f"{self.document_id} — {self.status}"


class NativeInvoiceDeliveryEvent(TimeStampedModel):
    """Append-only history of one delivery intent.

    The durable intent stays one row (:class:`NativeInvoiceDeliveryAttempt`);
    every transition is appended here so the earlier attempt and its outcome
    remain reviewable: the initial or recovery reservation, a proven
    pre-acceptance rejection, the synthetic acceptance, an ambiguous failure or
    uncertainty, an explicit staff closure and a genuine late acknowledgement.

    Only redacted kinds and classification codes are stored — never the
    recipient address, the portal link, the PDF or a raw exception message.
    """

    class Kind(models.TextChoices):
        RESERVED = "reserved", "Rezervēts"
        REJECTED = "rejected", "Noraidīts pirms pieņemšanas"
        ACCEPTED = "accepted", "Pieņemts (sintētisks sinks)"
        FAILED = "failed", "Neizdevās — nezināms iznākums"
        UNKNOWN = "unknown", "Nezināms iznākums"
        CLOSED = "closed", "Slēgts bez atkārtota sūtījuma"

    #: The short English token the staff history shows for each kind. Deliberately
    #: only ever the tokens that actually apply to this attempt.
    TOKENS = {
        "reserved": "reserved",
        "rejected": "rejected",
        "accepted": "synthetic accepted",
        "failed": "failed",
        "unknown": "unknown",
        "closed": "closed",
    }

    attempt = models.ForeignKey(
        NativeInvoiceDeliveryAttempt,
        on_delete=models.CASCADE,
        related_name="events",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    # Redacted classification only ("sink_exception", "sink_verified_rejection").
    outcome_code = models.CharField(max_length=64, blank=True, default="")
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoice_delivery_events",
    )

    class Meta:
        verbose_name = "native invoice test delivery event"
        ordering = ("pk",)

    @property
    def token(self) -> str:
        if self.outcome_code.startswith("smtp_") or self.outcome_code == "year_changed_before_send":
            return str(self.outcome_code)
        return str(self.TOKENS.get(self.kind, self.kind))

    def __str__(self) -> str:
        return f"{self.attempt_id} — {self.kind}"


class NativeInvoiceCorrection(TimeStampedModel):
    """Durable, append-only correction event for a native invoice or
    scheduled obligation.

    ``credit`` and ``void`` correct an already issued document; ``cancel``
    cancels an explicitly selected unissued installment (materialized row) or a
    derived covered month. The event preserves the actor and the required
    free-text reason for the domain record, but audit metadata never copies the
    reason or any identity/PDF data.
    """

    class Kind(models.TextChoices):
        CREDIT = "credit", "Kredīts"
        VOID = "void", "Anulēts"
        CANCEL = "cancel", "Atcelts"

    # Cancellations have no document to identify their profile. Historical
    # corrections and synthetic TEST events always retain the blank marker.
    local_series = models.CharField(max_length=32, blank=True, default="")
    billing_record = models.ForeignKey(
        BillingRecord,
        on_delete=models.PROTECT,
        related_name="native_corrections",
    )
    covered_month = models.CharField(max_length=7, blank=True, default="")
    document = models.ForeignKey(
        NativeInvoiceDocument,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="corrections",
    )
    installment = models.ForeignKey(
        BillingInvoice,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="native_corrections",
    )
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoice_corrections",
    )
    reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(
                fields=["billing_record", "covered_month", "kind"],
                condition=Q(kind="cancel"),
                name="one_native_cancel_per_record_month",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} ({self.covered_month or self.pk})"


class NativeInvoicePaymentEvidence(TimeStampedModel):
    """Immutable synthetic payment-state evidence bound to one issued document.

    This is deliberately TEST-only evidence, created solely through the
    process-owned fixture allowlist boundary. A missing row never means zero.
    """

    document = models.ForeignKey(
        NativeInvoiceDocument,
        on_delete=models.PROTECT,
        related_name="payment_evidence",
    )
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoice_payment_evidence",
    )
    source_id = models.CharField(max_length=255)
    state = models.CharField(max_length=64)

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(
                fields=["document", "source_id", "state"],
                name="unique_native_payment_evidence_source_state",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.document_id} {self.state} {self.source_id}"


class NativeInvoiceTerminationEvidence(TimeStampedModel):
    """Durable, record-bound synthetic termination evidence (TEST only).

    Created exclusively by the internal allowlist boundary; never writable by
    HTTP. Preview and confirmation require both the current process-owned
    mapping and a matching durable row.
    """

    record = models.ForeignKey(
        BillingRecord,
        on_delete=models.PROTECT,
        related_name="termination_evidence",
    )
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_invoice_termination_evidence",
    )
    source_id = models.CharField(max_length=255)

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(
                fields=["record", "source_id"],
                name="unique_native_termination_evidence_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.record_id} {self.source_id}"


class NativeReceiptSource(models.Model):
    """Durable source IDs for detecting incomplete registers after configuration changes."""

    source = models.CharField(max_length=255, primary_key=True, editable=False)


class NativePaymentReceipt(TimeStampedModel):
    """Synthetic TEST-only bank receipt (W2 D5).

    Identity is ``(source, reference)``: the stable synthetic source/account
    key plus the explicit ``fixture:`` transaction reference a later statement
    importer will share. Receipts are append-only; an exact identity replay
    returns the original row and a changed payload under the same identity is a
    conflict. The raw reference is displayed only on authorized staff surfaces
    and is never copied into audit metadata or logs.
    """

    source = models.CharField(max_length=255)
    reference = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="EUR")
    value_date = models.DateField()
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_payment_receipts",
    )

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(
                fields=["source", "reference"],
                name="unique_native_payment_receipt_identity",
            ),
        ]
        permissions = [
            (
                "record_native_payment_receipt",
                "Can record native payment receipts (TEST only)",
            ),
            (
                "view_native_financial_register",
                "Can view the native financial register (TEST only)",
            ),
            (
                "export_native_financial_register",
                "Can export the native financial register (TEST only)",
            ),
        ]

    def __str__(self) -> str:
        # Deliberately omits the raw transaction reference.
        return f"receipt {self.pk}"


class NativePaymentAllocation(TimeStampedModel):
    """Append-only allocation of one synthetic receipt to one issued invoice."""

    receipt = models.ForeignKey(
        NativePaymentReceipt,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    document = models.ForeignKey(
        NativeInvoiceDocument,
        on_delete=models.PROTECT,
        related_name="payment_allocations",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_payment_allocations",
    )

    class Meta:
        ordering = ("pk",)
        permissions = [
            (
                "allocate_native_payment_receipt",
                "Can allocate native payment receipts (TEST only)",
            ),
        ]

    def __str__(self) -> str:
        return f"allocation {self.pk}"


class NativePaymentAllocationReversal(TimeStampedModel):
    """One linked reversal of a mistaken allocation; retains the allocation row."""

    allocation = models.OneToOneField(
        NativePaymentAllocation,
        on_delete=models.PROTECT,
        related_name="reversal",
    )
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_payment_allocation_reversals",
    )
    reason = models.TextField()

    class Meta:
        ordering = ("pk",)
        permissions = [
            (
                "reverse_native_payment_allocation",
                "Can reverse native payment allocations (TEST only)",
            ),
        ]

    def __str__(self) -> str:
        # Deliberately omits the free-text reason.
        return f"reversal {self.pk}"


class NativeStatementImport(TimeStampedModel):
    """Durable, transaction-wide idempotency evidence for one TEST import (W2 D7).

    Stores the operation identity, source key, keyed account binding,
    actor and counts. Raw bank statements, account
    identifiers and transaction data are never persisted here.
    """

    operation_id = models.CharField(max_length=64, unique=True)
    original_digest = models.CharField(
        max_length=64, blank=True, default="", editable=False
    )
    source = models.CharField(max_length=255)
    fidavista_binding = models.CharField(
        max_length=64, blank=True, default="", editable=False
    )
    camt_account_binding = models.CharField(
        max_length=64, blank=True, default="", editable=False
    )
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_statement_imports",
    )
    receipts_created = models.PositiveIntegerField(default=0)
    existing_receipts = models.PositiveIntegerField(default=0)
    quarantined = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("pk",)

    def __str__(self) -> str:
        return f"statement import {self.pk}"


class NativeStatementQuarantine(TimeStampedModel):
    """Durable TEST statement quarantine row, separate from ledger totals.

    The opaque ``identifier`` is safe for the D6 redacted export; the optional
    synthetic ``reference`` and the actionable ``reason`` are shown only on the
    permissioned D7 surface. Bank account identifiers and raw statement bytes
    are never stored.
    """

    value_date = models.DateField(null=True, editable=False)
    statements = models.ManyToManyField(
        NativeStatementImport, related_name="exceptions"
    )
    source = models.CharField(max_length=255)
    reference = models.CharField(max_length=255, blank=True, default="")
    identifier = models.CharField(max_length=255, unique=True)
    dedup_key = models.CharField(max_length=64, unique=True)
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    currency = models.CharField(max_length=8, default="EUR")
    reason = models.CharField(max_length=500)
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="native_statement_quarantines",
    )

    class Meta:
        ordering = ("pk",)
        permissions = [
            (
                "view_native_statement_import",
                "Can view native bank statement import (TEST only)",
            ),
            (
                "import_native_statement",
                "Can preview and import native bank statements (TEST only)",
            ),
            (
                "view_native_statement_bank_details",
                "Can view synthetic bank account details (TEST only)",
            ),
        ]

    def __str__(self) -> str:
        return f"statement quarantine {self.pk}"


class NativeStatementOriginal(models.Model):
    """Private encrypted XML. Delete independently of permanent ledger evidence."""

    statement = models.OneToOneField(NativeStatementImport, on_delete=models.PROTECT)
    ciphertext = models.BinaryField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        default_permissions = ()
        permissions = [
            (
                "retain_native_statement",
                "Bank importer (TEST) – retain and read originals",
            )
        ]


class NativeQuarantineDecision(models.Model):
    """Append-only staff review. Deferral keeps the exception open."""

    class Action(models.TextChoices):
        RECORD = "record", "Reģistrēt ieņēmumu"
        LINK = "link", "Saistīt ar esošu ieņēmumu"
        IGNORE = "ignore", "Ignorēt"
        DEFER = "defer", "Atlikt"

    quarantine = models.ForeignKey(
        NativeStatementQuarantine, on_delete=models.PROTECT, related_name="decisions"
    )
    action = models.CharField(max_length=8, choices=Action.choices)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    receipt = models.ForeignKey(
        NativePaymentReceipt, null=True, on_delete=models.PROTECT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["quarantine"],
                condition=~models.Q(action="defer"),
                name="one_final_quarantine_decision",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(action__in=["link", "record"], receipt__isnull=False)
                    | models.Q(action__in=["defer", "ignore"], receipt__isnull=True)
                ),
                name="quarantine_decision_receipt_consistent",
            ),
        ]


class NativeReceiptClassification(models.Model):
    """Append-only TEST routing history. No raw bank descriptions or names."""

    receipt = models.ForeignKey(
        NativePaymentReceipt, on_delete=models.PROTECT, related_name="classifications"
    )
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=12)
    kind = models.CharField(max_length=12)
    reason = models.CharField(max_length=255)
    document = models.ForeignKey(
        NativeInvoiceDocument, null=True, on_delete=models.PROTECT
    )
    members = models.JSONField(default=list)

    class Meta:
        ordering = ("-pk",)
        constraints = [
            models.UniqueConstraint(
                fields=["receipt"],
                condition=Q(action="import"),
                name="unique_receipt_initial_match",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=["invoice", "unknown", "other"]),
                name="valid_receipt_class",
            ),
        ]


class NativeStatementEntry(models.Model):
    """Pointer into the expiring encrypted original. No copied payment text."""

    original = models.ForeignKey(NativeStatementOriginal, on_delete=models.CASCADE)
    row_index = models.PositiveIntegerField()
    receipt = models.OneToOneField(
        NativePaymentReceipt, null=True, on_delete=models.PROTECT
    )
    quarantine = models.ForeignKey(
        NativeStatementQuarantine, null=True, on_delete=models.PROTECT
    )

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["original", "row_index"], name="unique_original_entry"
            ),
            models.CheckConstraint(
                condition=Q(receipt__isnull=False, quarantine__isnull=True)
                | Q(receipt__isnull=True, quarantine__isnull=False),
                name="statement_entry_one_target",
            ),
        ]


class NativePayerLink(models.Model):
    """Explicit staff association supported by a particular receipt."""

    source = models.CharField(max_length=255)
    digest = models.CharField(max_length=64)
    receipt = models.ForeignKey(NativePaymentReceipt, on_delete=models.PROTECT)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT)
    actor = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=("receipt", "member"), name="payer_link_receipt_member_unique"
            )
        ]


class NativeReceiptReview(models.Model):
    """An explanation applies only to the material facts that staff reviewed."""

    receipt = models.ForeignKey(NativePaymentReceipt, on_delete=models.PROTECT)
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    fingerprint = models.CharField(max_length=64)
    action = models.CharField(max_length=12)
    reason = models.CharField(max_length=16)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()


class RecoveryHold(models.Model):
    """Database-local interlock. No application route may clear a hold."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()


class LocalDiscount(models.Model):
    """Confirmed reduction of an individual billing charge. Keep the agreed schedule and issued evidence intact."""

    class Kind(models.TextChoices):
        PERCENT = "percent", "Procenti"
        FIXED = "fixed", "Summa mēnesī"

    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.PROTECT, related_name="local_discounts"
    )
    month = models.CharField(max_length=7)
    payment_mode = models.CharField(
        max_length=16,
        choices=BillingRecord.PaymentMode.choices,
        default=BillingRecord.PaymentMode.INSTALLMENTS,
    )
    series = models.CharField(max_length=32)
    original_amount = models.DecimalField(max_digits=8, decimal_places=2)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    kind = models.CharField(max_length=7, choices=Kind.choices)
    value = models.DecimalField(max_digits=8, decimal_places=2)
    reason = models.CharField(max_length=240)
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        "auth.User", on_delete=models.PROTECT, null=True, blank=True,
        related_name="revoked_local_discounts",
    )
    revocation_reason = models.CharField(max_length=240, blank=True, default="")
    replaces = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="replacement",
    )

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["billing_record", "month"],
                condition=Q(revoked_at__isnull=True),
                name="unique_active_local_discount_month",
            ),
            models.CheckConstraint(
                condition=(
                    Q(revoked_at__isnull=True, revoked_by__isnull=True, revocation_reason="")
                    | (Q(revoked_at__isnull=False, revoked_by__isnull=False) & ~Q(revocation_reason=""))
                ),
                name="consistent_local_discount_revocation",
            ),
            models.CheckConstraint(
                condition=(
                    Q(amount__gte=0, amount__lt=models.F("original_amount"), value__gt=0)
                    & (Q(kind="fixed") | Q(kind="percent", value__lte=100))
                    & ~Q(reason="")
                ),
                name="valid_local_discount",
            ),
        ]


class UnsignedBillingApproval(models.Model):
    """Staff authorization for local billing while one agreement is unsigned."""

    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.PROTECT, related_name="unsigned_approvals"
    )
    agreement = models.ForeignKey("agreements.Agreement", on_delete=models.PROTECT)
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    reason = models.CharField(max_length=240)
    # Store only internal identifiers and the financial terms the operator reviewed.
    snapshot = models.JSONField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        permissions = [("approve_unsigned", "Can approve local billing without a signed agreement")]
        constraints = [
            models.CheckConstraint(condition=~Q(reason=""), name="unsigned_billing_approval_has_reason"),
        ]
