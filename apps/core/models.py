"""Abstract base model — auto-timestamps."""

from django.conf import settings
from django.db import models


class TimeStampedModel(models.Model):
    """Abstract model with ``created_at`` and ``updated_at``."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class AuditEvent(models.Model):
    """Append-only audit record of a sensitive staff/system action.

    Immutable by design — no updated_at. The target is a denormalized string
    snapshot so the row survives the target's deletion (we audit deletions).
    """

    class Action(models.TextChoices):
        APPLICATION_APPROVED = "application_approved", "Application approved"
        APPLICATION_REJECTED = "application_rejected", "Application rejected"
        APPLICATION_FIX_REQUESTED = "application_fix_requested", "Application fix requested"
        APPLICATION_CORRECTIONS_RESOLVED = (
            "application_corrections_resolved",
            "Application corrections resolved",
        )
        APPLICATION_DATA_EDITED = (
            "application_data_edited",
            "Application data edited by staff",
        )
        TRAINING_GROUP_ASSIGNED = "training_group_assigned", "Training group assigned"
        TRAINING_GROUP_CLEARED = "training_group_cleared", "Training group cleared"
        DOCUMENT_PREVIEWED = "document_previewed", "Document previewed"
        DOCUMENT_DOWNLOADED = "document_downloaded", "Document downloaded"
        DOCUMENT_DELETED = "document_deleted", "Document deleted"
        AGREEMENT_SENT = "agreement_sent", "Agreement sent"
        AGREEMENT_SIGNED = "agreement_signed", "Agreement signed"
        AGREEMENT_VOIDED = "agreement_voided", "Agreement voided"
        AGREEMENT_SYNC_FAILED = "agreement_sync_failed", "Agreement sync failed"
        BILLING_PUSH_TRIGGERED = "billing_push_triggered", "Billing push triggered"
        PAYMENT_SYNC_TRIGGERED = "payment_sync_triggered", "Payment sync triggered"
        INVOICE_PUSH_FAILED = "invoice_push_failed", "Invoice push failed"
        INVOICE_SEND_FAILED = "invoice_send_failed", "Invoice send failed"
        PAYMENT_SYNC_FAILED = "payment_sync_failed", "Payment sync failed"
        DATA_EXPORTED = "data_exported", "Data exported"
        BILLING_RECORD_CONFIRMED = "billing_record_confirmed", "Billing record confirmed"
        LOCAL_DISCOUNT_APPLIED = "local_discount_applied", "Local discount applied"
        LOCAL_DISCOUNT_CHANGED = "local_discount_changed", "Local discount changed"
        LOCAL_DISCOUNT_REVOKED = "local_discount_revoked", "Local discount revoked"
        TRAINING_GROUPS_MERGED = "training_groups_merged", "Training groups merged"
        AGREEMENT_MINOR_AMENDED = "agreement_minor_amended", "Agreement minor amended"
        AGREEMENT_MATERIAL_AMENDMENT_STARTED = (
            "agreement_material_amendment_started",
            "Agreement material amendment started",
        )
        AGREEMENT_SUPERSEDED = "agreement_superseded", "Agreement superseded"
        MEMBER_DISCONTINUED = "member_discontinued", "Member discontinued"
        BILLING_CREDIT_CREATED = "billing_credit_created", "Billing credit created"
        BILLING_CREDIT_FAILED = "billing_credit_failed", "Billing credit failed"
        BILLING_CREDIT_APPLIED = "billing_credit_applied", "Billing credit applied"
        BILLING_PLAN_ASSIGNED = "billing_plan_assigned", "Billing plan assigned"
        BILLING_RECORD_RENEWED = "billing_record_renewed", "Billing record renewed"
        UNSIGNED_BILLING_APPROVED = "unsigned_billing_approved", "Billing approved pending signature"
        BILLING_RECORD_REASSIGNED = (
            "billing_record_reassigned",
            "Billing record reassigned",
        )
        BILLING_RECORD_RECREATED = (
            "billing_record_recreated",
            "Billing record recreated",
        )
        BILLING_RECORD_AMOUNT_OVERRIDDEN = (
            "billing_record_amount_overridden",
            "Billing record amount overridden",
        )
        MEMBER_EXPORT_TEMPLATE_MUTATED = (
            "member_export_template_mutated",
            "Member export template mutated",
        )
        MEMBER_EXPORT_RUN = "member_export_run", "Member export run"
        SIGNED_ARTIFACT_UPLOADED = (
            "signed_artifact_uploaded",
            "Parakstītā līguma augšupielāde",
        )
        MEDICAL_PERMIT_UPLOADED = (
            "medical_permit_uploaded",
            "Veselības apliecība augšupielādēta",
        )
        MEDICAL_PERMIT_REPLACED = (
            "medical_permit_replaced",
            "Veselības apliecība aizvietota",
        )
        MEDICAL_PERMIT_CONFIRMED = (
            "medical_permit_confirmed",
            "Veselības apliecība apstiprināta",
        )
        MEDICAL_PERMIT_CONFIRMATION_CLEARED = (
            "medical_permit_confirmation_cleared",
            "Veselības apliecības apstiprinājums noņemts",
        )
        MEDICAL_PERMIT_PREVIEWED = (
            "medical_permit_previewed",
            "Veselības apliecība priekšskatīta",
        )
        MEDICAL_PERMIT_DOWNLOADED = (
            "medical_permit_downloaded",
            "Veselības apliecība lejupielādēta",
        )
        NATIVE_INVOICE_ISSUED = (
            "native_invoice_issued",
            "Native invoice issued",
        )
        NATIVE_INVOICE_DOWNLOADED = (
            "native_invoice_downloaded",
            "Native invoice downloaded",
        )
        NATIVE_INVOICE_DELIVERY = (
            "native_invoice_delivery",
            "Native invoice test delivery",
        )
        NATIVE_INVOICE_ACCESS = (
            "native_invoice_access",
            "Native invoice accessed by parent",
        )
        NATIVE_INVOICE_CORRECTION = (
            "native_invoice_correction",
            "Native invoice correction (TEST only)",
        )
        NATIVE_PAYMENT_RECEIPT_RECORDED = (
            "native_payment_receipt_recorded",
            "Native payment receipt recorded (TEST only)",
        )
        NATIVE_PAYMENT_ALLOCATED = (
            "native_payment_allocated",
            "Native payment allocated (TEST only)",
        )
        NATIVE_PAYMENT_ALLOCATION_REVERSED = (
            "native_payment_allocation_reversed",
            "Native payment allocation reversed (TEST only)",
        )
        NATIVE_FINANCIAL_REGISTER_EXPORTED = (
            "native_financial_register_exported",
            "Native financial register exported (TEST only)",
        )
        NATIVE_QUARANTINE_DECISION = "native_quarantine_decision", "Statement quarantine review"
        NATIVE_RECEIPT_CLASSIFIED = "native_receipt_classified", "TEST receipt classification"
        NATIVE_PAYER_MEMORY = "native_payer_memory", "TEST payer association"
        NATIVE_RECEIPT_REVIEW = "native_receipt_review", "TEST receipt review"
        NATIVE_STATEMENT_DOWNLOAD = "native_statement_download", "Statement original download"
        NATIVE_STATEMENT_DETAILS = "native_statement_details", "Statement payment details viewed"
        NATIVE_STATEMENT_IMPORTED = (
            "native_statement_imported",
            "Native bank statement imported (TEST only)",
        )

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    actor_label = models.CharField(max_length=255, blank=True, default="")
    action = models.CharField(max_length=64, choices=Action.choices)
    target_type = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    target_repr = models.CharField(max_length=255, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["target_type", "target_id"]),
            models.Index(fields=["action"]),
        ]

    def __str__(self) -> str:
        ts = self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "unsaved"
        return f"{ts} {self.action} {self.target_repr}".strip()
