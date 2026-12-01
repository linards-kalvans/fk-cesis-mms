"""Read-only staff retrieval for preserved legacy agreement artifacts.

This admin never edits, uploads, deletes or contacts a provider. It exposes
safe metadata only (never the private storage path) and serves exact verified
bytes as an audited attachment. Missing, corrupt or unauditable bytes are
refused instead of streamed.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseNotAllowed,
)
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html

from apps.agreements.legacy_archive import (
    LegacyArchiveError,
    open_verified_legacy_artifact,
)
from apps.agreements.models import LegacyAgreementArtifact
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent


@admin.register(LegacyAgreementArtifact)
class LegacyAgreementArtifactAdmin(admin.ModelAdmin):
    """Read-only archive artifact browser with an audited attachment route."""

    list_display = (
        "id",
        "archive",
        "kind",
        "classification_basis",
        "captured_at",
        "size_bytes",
        "download_link",
    )
    list_filter = ("kind", "classification_basis")
    search_fields = ("archive__source_namespace", "source_artifact_id")
    readonly_fields = (
        "archive",
        "source_artifact_id",
        "kind",
        "classification_basis",
        "captured_at",
        "size_bytes",
        "sha256",
        "created_at",
        "updated_at",
        "download_link",
    )
    fields = readonly_fields
    ordering = ("-created_at",)

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def get_urls(self):
        custom = [
            path(
                "<int:object_id>/download/",
                self.admin_site.admin_view(self.download_view),
                name="agreements_legacyagreementartifact_download",
            ),
        ]
        return custom + super().get_urls()

    @admin.display(description="Lejupielāde")
    def download_link(self, obj: LegacyAgreementArtifact) -> Any:
        if not obj.pk:
            return "—"
        return format_html(
            '<a href="{}">Lejupielādēt</a>',
            reverse(
                "admin:agreements_legacyagreementartifact_download",
                args=[obj.pk],
            ),
        )

    def download_view(self, request: Any, object_id: int) -> HttpResponse:
        """Stream one verified artifact as an attachment after auditing it."""
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        if not self.has_view_permission(request):
            raise PermissionDenied
        artifact = get_object_or_404(
            LegacyAgreementArtifact, pk=object_id
        )
        try:
            stream = open_verified_legacy_artifact(artifact)
        except LegacyArchiveError:
            raise Http404 from None

        event = record_audit_event(
            action=str(AuditEvent.Action.DOCUMENT_DOWNLOADED),
            actor=request.user,
            target=artifact,
            target_type="legacyagreementartifact",
            metadata={"kind": artifact.kind, "disposition": "attachment"},
            request=request,
        )
        if event is None:
            stream.close()
            return HttpResponse(status=500)

        response = FileResponse(
            stream,
            as_attachment=True,
            filename=f"legacy-artifact-{artifact.pk}.bin",
            content_type="application/octet-stream",
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
