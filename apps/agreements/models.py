"""Agreement domain model — internal state machine + DocuSeal reservations."""

from __future__ import annotations

from django.db import models

from apps.core.models import TimeStampedModel
from apps.documents.storage import PrivateDocumentStorage

private_document_storage = PrivateDocumentStorage()

# Bound for generated agreement artifacts (render output and ready reads).
MAX_GENERATED_DOCUMENT_BYTES = 20 * 1024 * 1024

# Bound for one preserved legacy provider artifact.
MAX_LEGACY_ARTIFACT_BYTES = 20 * 1024 * 1024


class LegacyArtifactKind(models.TextChoices):
    """What the preserved bytes are, as attested by the capture source."""

    SIGNED = "signed", "Parakstīts"
    UNSIGNED = "unsigned", "Neparakstīts"
    EVIDENCE = "evidence", "Parakstīšanas pierādījums"
    UNKNOWN = "unknown", "Nezināms"


class LegacyClassificationBasis(models.TextChoices):
    """Why the capture source classified the artifact as it did."""

    PROVIDER_ATTESTED_SIGNED = (
        "provider_attested_signed",
        "Pakalpojuma sniedzēja apliecināts parakstīts",
    )
    PROVIDER_ATTESTED_UNSIGNED = (
        "provider_attested_unsigned",
        "Pakalpojuma sniedzēja apliecināts neparakstīts",
    )
    # Independently attested ORIGINAL primary PDF, not a generic unsigned
    # artifact. Only valid for ``kind="unsigned"``. Offline staff/shadow
    # reads require this exact basis so a stray unsigned capture can never
    # be substituted for the confirmed original.
    ATTESTED_PRIMARY_UNSIGNED = (
        "attested_primary_unsigned",
        "Apliecināts oriģinālais neparakstītais primārais fails",
    )
    PROVIDER_ATTESTED_EVIDENCE = (
        "provider_attested_evidence",
        "Pakalpojuma sniedzēja apliecināts pierādījums",
    )
    UNKNOWN = "unknown", "Nav apliecinājuma"


class LegacyAgreementArchive(TimeStampedModel):
    """Provider-independent identity for one preserved legacy submission.

    Identity is the explicit ``(source_namespace, source_submission_id)`` pair.
    The optional link to the live ``Agreement`` clears on deletion; it is never
    used to derive archive identity and is never reattached implicitly.
    """

    source_namespace = models.CharField(max_length=32)
    source_submission_id = models.CharField(max_length=128)
    agreement = models.ForeignKey(
        "Agreement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="legacy_archives",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("source_namespace", "source_submission_id"),
                name="uniq_legacy_archive_source_identity",
            )
        ]
        ordering = ("-created_at",)
        verbose_name = "Mantotais līguma arhīvs"
        verbose_name_plural = "Mantotie līgumu arhīvi"

    def __str__(self) -> str:
        return f"Legacy archive #{self.pk} ({self.source_namespace})"


class LegacyAgreementArtifact(TimeStampedModel):
    """One exact, privately preserved provider artifact for an archive."""

    archive = models.ForeignKey(
        LegacyAgreementArchive,
        on_delete=models.CASCADE,
        related_name="artifacts",
    )
    source_artifact_id = models.CharField(max_length=128)
    kind = models.CharField(max_length=16, choices=LegacyArtifactKind.choices)
    classification_basis = models.CharField(
        max_length=32, choices=LegacyClassificationBasis.choices
    )
    captured_at = models.DateTimeField()
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    file = models.FileField(
        storage=private_document_storage,
        upload_to="agreements/legacy/%Y/%m/",
        max_length=255,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("archive", "source_artifact_id"),
                name="uniq_legacy_artifact_source_identity",
            )
        ]
        ordering = ("-created_at",)
        verbose_name = "Mantotais līguma fails"
        verbose_name_plural = "Mantotie līguma faili"

    def __str__(self) -> str:
        return f"Legacy artifact #{self.pk} ({self.kind})"


class AgreementPDFShadow(TimeStampedModel):
    """Private comparison output only, never an operative/signed agreement."""

    class Status(models.TextChoices):
        PENDING = "pending", "Gaida apstrādi"
        READY = "ready", "Sagatavots"
        FAILED = "failed", "Neizdevās"

    agreement = models.ForeignKey("Agreement", on_delete=models.CASCADE, related_name="pdf_shadows")
    primary_external_id = models.CharField(max_length=128)
    template_version = models.CharField(max_length=64)
    signing_path = models.CharField(max_length=16)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    snapshot = models.JSONField(default=dict)
    provenance = models.JSONField(default=dict)
    file = models.FileField(storage=private_document_storage, upload_to="agreements/shadow/%Y/%m/", max_length=255, blank=True)
    file_size = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=("agreement", "primary_external_id", "template_version"),
            name="unique_agreement_pdf_shadow_submission",
        )]
        ordering = ("-created_at",)
        verbose_name = "Līguma PDF salīdzinājums"
        verbose_name_plural = "Līgumu PDF salīdzinājumi"

    def __str__(self):
        return f"PDF shadow #{self.pk} / agreement #{self.agreement_id} / {self.status}"

    @property
    def can_retry(self):
        from datetime import timedelta
        from django.utils import timezone

        # Worker timeout is 60s. Allow recovery after a killed/lost job without
        # requiring another DocuSeal submission or overwriting a ready artifact.
        return bool(self.snapshot) and (
            self.status == self.Status.FAILED or (
                self.status == self.Status.PENDING
                and self.updated_at < timezone.now() - timedelta(minutes=5)
            )
        )


class Agreement(TimeStampedModel):
    """Per-member membership agreement.

    Member→Agreement is many-to-one via FK + a partial UniqueConstraint on
    ``is_current``. At most one row per member can carry ``is_current=True``.
    Voiding keeps ``is_current=True`` so the void state stays visible until
    a regenerate explicitly archives it (flips ``is_current=False``) and
    creates a fresh row.
    """

    class State(models.TextChoices):
        GENERATED = "generated", "Sagatavots"
        SENT = "sent", "Nosūtīts parakstīšanai"
        SIGNED = "signed", "Parakstīts"
        VOID = "void", "Atcelts"
        SUPERSEDED = "superseded", "Aizvietots"
        DISCONTINUED = "discontinued", "Pārtraukts"

    class SigningPath(models.TextChoices):
        ELECTRONIC = "electronic", "Elektroniski"
        PAPER = "paper", "Ar roku, papīra dokuments"

    class DocumentBackend(models.TextChoices):
        DOCUSEAL = "docuseal", "DocuSeal"
        LOCAL = "local", "Lokāli ģenerēts PDF"

    member = models.ForeignKey(
        "members.Member",
        on_delete=models.CASCADE,
        related_name="agreements",
    )
    is_current = models.BooleanField(default=True)
    state = models.CharField(
        max_length=16,
        choices=State.choices,
        default=State.GENERATED,
    )
    signing_path = models.CharField(
        max_length=16,
        choices=SigningPath.choices,
        default=SigningPath.ELECTRONIC,
    )
    # Durable per-row document routing. Chosen once at creation from
    # ``settings.AGREEMENT_DOCUMENT_MODE``; a later mode change affects only
    # newly created rows. Immutable after creation — see ``save()``.
    document_backend = models.CharField(
        max_length=16,
        choices=DocumentBackend.choices,
        default=DocumentBackend.DOCUSEAL,
    )
    agreement_number = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
    )

    # Lifecycle timestamps
    generated_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.TextField(blank=True, default="")

    # Slice D reservations — DocuSeal adapter populates these; Slice C ignores.
    external_provider = models.CharField(max_length=32, blank=True, default="")
    external_id = models.CharField(max_length=128, blank=True, default="")
    external_state = models.CharField(max_length=64, blank=True, default="")
    external_url = models.URLField(blank=True, default="")
    external_error_code = models.CharField(max_length=64, blank=True, default="")

    # P9: agreement owns the billing intent that the signed transition will
    # realise. Staff sets these on the review detail; create_agreement_for_member
    # preselects the default plan + derived month when one is available.
    billing_plan = models.ForeignKey(
        "billing.MembershipPlan",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="agreements",
    )
    first_billing_month = models.CharField(max_length=7, blank=True, default="")

    # P16-A: exactly-one-current signed artifact directly on the Agreement.
    # Replacement saves the new private file + this metadata in one atomic
    # block and deletes the old storage object only on commit. P16-B adds
    # verification fields later — none exist here.
    signed_artifact = models.FileField(
        upload_to="agreements/signed/%Y/%m/%d/",
        storage=private_document_storage,
        max_length=255,
        blank=True,
        default="",
    )
    signed_artifact_original_filename = models.CharField(
        max_length=255, blank=True, default=""
    )
    signed_artifact_content_type = models.CharField(
        max_length=255, blank=True, default=""
    )
    signed_artifact_file_size = models.PositiveIntegerField(default=0)
    signed_artifact_uploaded_at = models.DateTimeField(null=True, blank=True)
    signed_artifact_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["member"],
                condition=models.Q(is_current=True),
                name="one_current_agreement_per_member",
            ),
        ]

    def save(self, *args, **kwargs) -> None:
        """Write ``document_backend`` once, at creation.

        Existing routing must survive stale ORM instances, admin edits and a
        later ``AGREEMENT_DOCUMENT_MODE`` change. When a save touches this field
        on an existing row, the persisted value wins: a full save silently keeps
        it (no divergent routing is written), while an explicit
        ``update_fields=["document_backend", ...]`` write fails loudly.
        """
        if self.pk is not None:
            update_fields = kwargs.get("update_fields")
            if update_fields is None or "document_backend" in update_fields:
                persisted = (
                    type(self)
                    .objects.filter(pk=self.pk)
                    .values_list("document_backend", flat=True)
                    .first()
                )
                if persisted is not None and persisted != self.document_backend:
                    if update_fields is not None:
                        raise ValueError("document_backend is immutable")
                    self.document_backend = persisted
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Agreement(member={self.member_id}, state={self.state})"

    def get_absolute_url(self) -> str:
        """Return the admin change-page URL for the application that
        approved this agreement's member, or an empty string when the
        member has no source application (defensive). Django admin uses
        this for the VIEW ON SITE button — staff transitions happen on
        the application change page (review panels), which is the entry
        point now that the bespoke review detail view is gone.
        """
        from django.urls import reverse

        application = getattr(self.member, "source_application", None)
        if application is None:
            return ""
        url: str = reverse(
            "admin:registrations_registrationapplication_change",
            args=[application.id],
        )
        return url


class GeneratedAgreementDocument(TimeStampedModel):
    """Private, immutable locally generated agreement PDF.

    One durable async-job result per agreement. ``snapshot`` holds the frozen
    render input only while the document is pending/failed; it is cleared on a
    successful publication so a retry can never read changed guardian data.
    The snapshot is deliberately never exposed through admin, audit metadata,
    logs or exports.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Gaida apstrādi"
        READY = "ready", "Sagatavots"
        FAILED = "failed", "Neizdevās"

    class ErrorCode:
        """Generic, PII-free codes shared by services and the worker."""

        GENERATION_UNAVAILABLE = "document_generation_unavailable"
        QUEUE_FAILED = "queue_failed"
        VERSION_MISMATCH = "version_mismatch"
        RENDER_FAILED = "render_failed"
        INVALID_OUTPUT = "invalid_output"
        NOT_RETRYABLE = "not_retryable"
        NOT_READY = "document_not_ready"
        UNAVAILABLE = "document_unavailable"
        INTEGRITY = "document_integrity"

    agreement = models.OneToOneField(
        Agreement,
        on_delete=models.CASCADE,
        related_name="generated_document",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    template_version = models.CharField(max_length=64)
    signing_path = models.CharField(max_length=16)
    snapshot = models.JSONField(default=dict)
    provenance = models.JSONField(default=dict)
    file = models.FileField(
        storage=private_document_storage,
        upload_to="agreements/generated/%Y/%m/",
        max_length=255,
        blank=True,
    )
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    ready_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Ģenerētais līguma dokuments"
        verbose_name_plural = "Ģenerētie līguma dokumenti"

    def __str__(self) -> str:
        return (
            f"GeneratedAgreementDocument(agreement={self.agreement_id}, "
            f"state={self.status})"
        )


class AgreementLifecycleEvent(models.Model):
    """Parent-visible business history for an agreement.

    Distinct from AuditEvent: this is domain state, not the operator/forensic
    trail. It survives as readable history and is shown in the parent portal.
    """

    class EventType(models.TextChoices):
        MINOR_AMENDMENT = "minor_amendment", "Neliels labojums"
        MATERIAL_AMENDMENT_STARTED = (
            "material_amendment_started",
            "Sākta būtiska izmaiņu procedūra",
        )
        SUPERSEDED = "superseded", "Aizvietots ar jaunu līgumu"
        DISCONTINUED = "discontinued", "Dalība pārtraukta"
        CREDIT_NOTE_CREATED = "credit_note_created", "Izveidots kredītrēķins"
        CREDIT_NOTE_APPLIED = "credit_note_applied", "Kredīts piemērots rēķinam"
        CREDIT_NOTE_FAILED = "credit_note_failed", "Kredītrēķina izveide neizdevās"

    agreement = models.ForeignKey(
        Agreement,
        on_delete=models.CASCADE,
        related_name="lifecycle_events",
    )
    event_type = models.CharField(
        max_length=32,
        choices=EventType.choices,
    )
    note = models.TextField(blank=True, default="")
    effective_date = models.DateField(null=True, blank=True)
    actor_label = models.CharField(max_length=255, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_event_type_display()} @ {self.agreement_id}"
