"""Agreement-platform boundary — stub + DocuSeal dispatch.

Mirrors apps/integrations/ocr.py. The boundary owns the exception
taxonomy; the real provider (apps/integrations/docuseal.py) imports and
raises these. Mode is selected by settings.AGREEMENT_PROVIDER_MODE
("stub" default, "docuseal" in production, "disabled" is an explicit
fail-closed refusal that never falls through to stub or transport).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from django.conf import settings

_DISABLED_MODE = "disabled"


class AgreementPlatformError(Exception):
    """Base for all agreement-platform errors."""


class AgreementPlatformConfigError(AgreementPlatformError):
    """Missing/invalid config or unknown provider mode — permanent."""


class AgreementPlatformAuthError(AgreementPlatformError):
    """Authentication failed (401/403) — permanent."""


class AgreementPlatformNotFoundError(AgreementPlatformError):
    """Submission not found (404 on sync/archive) — permanent."""


class AgreementPlatformTransientError(AgreementPlatformError):
    """5xx / timeout / connection error — retryable."""


class AgreementPlatformDisabledError(AgreementPlatformError):
    """Explicitly disabled provider mode — permanent, non-retryable refusal.

    Raised before any transport, stub dispatch, queue write or lifecycle
    mutation. Never map this to a retry: the operator disabled the provider
    deliberately.
    """


def _mode() -> str:
    return getattr(settings, "AGREEMENT_PROVIDER_MODE", "stub")


def provider_disabled() -> bool:
    """True only for the explicit ``disabled`` provider mode."""
    return _mode() == _DISABLED_MODE


def ensure_provider_enabled() -> None:
    """Fail closed before provider work when the explicit mode is disabled.

    Public so workers, lifecycle services, previews and the concrete provider
    share one refusal instead of re-implementing the mode check.
    """
    if provider_disabled():
        raise AgreementPlatformDisabledError("agreement provider is disabled")


@dataclass(frozen=True)
class SubmissionResult:
    external_id: str
    external_url: str
    external_state: str  # "pending" | "completed" | "archived"
    generation_snapshot: dict | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class DocumentResult:
    filename: str
    url: str
    content_type: str


@dataclass(frozen=True)
class DocumentStream:
    """Streaming bytes for a generated agreement document.

    ``chunks`` is a one-shot iterator that always closes the upstream response
    in a ``finally`` block (even on consumer-side iteration errors) so a partial
    fetch never leaks a connection. Disposition is applied by the agreement-layer
    proxy — the platform layer is disposition-agnostic.
    """

    filename: str
    content_type: str
    chunks: Iterator[bytes]


def _stub_create(agreement) -> SubmissionResult:
    snapshot = None
    if getattr(settings, "AGREEMENT_PDF_SHADOW_ENABLED", False):
        try:
            from apps.integrations.docuseal import _build_field_payload

            snapshot = {"fields": _build_field_payload(agreement),
                        "signing_path": agreement.signing_path}
        except Exception:
            # Optional comparison data must never change existing stub behavior.
            pass
    return SubmissionResult(
        external_id=f"stub-{agreement.id}",
        external_url=f"https://stub.invalid/{agreement.id}",
        external_state="pending",
        generation_snapshot=snapshot,
    )


def _stub_sync(external_id: str) -> SubmissionResult:
    return SubmissionResult(
        external_id=external_id,
        external_url=f"https://stub.invalid/{external_id}",
        external_state="completed",
    )


def _stub_documents(external_id: str) -> list[DocumentResult]:
    return [
        DocumentResult(
            filename=f"agreement-{external_id}.pdf",
            url=f"https://stub.invalid/{external_id}/agreement.pdf",
            content_type="application/pdf",
        )
    ]


def _stub_stream(external_id: str) -> DocumentStream:
    """Deterministic PDF bytes for stub mode — yields the %PDF- magic header."""
    payload = b"%PDF-1.4 stub"
    return DocumentStream(
        filename=f"agreement-{external_id}.pdf",
        content_type="application/pdf",
        chunks=iter([payload]),
    )


def fetch_template_documents() -> list[bytes]:
    """Return blank template PDFs, without creating agreements/submissions."""
    ensure_provider_enabled()
    mode = _mode()
    if mode == "stub":
        import pymupdf

        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((72, 90), "FK Cesis - agreement template (STUB)", fontsize=16)
            page.insert_text((72, 130), "Preview only. Not a signing document.")
            return [document.tobytes()]
    if mode == "docuseal":
        from apps.integrations import docuseal

        return docuseal.fetch_template_documents()
    raise AgreementPlatformConfigError("unknown agreement provider mode")


def create_submission(agreement, send_email: bool = True) -> SubmissionResult:
    # Disabled mode is checked before every other branch: no stub, transport,
    # queue or legacy cutoff may produce simulated success.
    ensure_provider_enabled()
    # Durable backend boundary: local rows never enter a provider pipeline,
    # and the cutoff stops new DocuSeal sessions at the last possible boundary.
    if getattr(agreement, "document_backend", "docuseal") != "docuseal":
        raise AgreementPlatformConfigError(
            "local agreements do not use a provider submission"
        )
    if not bool(getattr(settings, "AGREEMENT_DOCUSEAL_CREATE_ENABLED", True)):
        raise AgreementPlatformConfigError("docuseal creation is disabled")
    mode = _mode()
    if mode == "stub":
        return _stub_create(agreement)
    if mode == "docuseal":
        from apps.integrations import docuseal

        return docuseal.create_submission(agreement, send_email=send_email)
    raise AgreementPlatformConfigError(f"unknown agreement provider mode: {mode}")


def sync_submission(external_id: str) -> SubmissionResult:
    ensure_provider_enabled()
    mode = _mode()
    if mode == "stub":
        return _stub_sync(external_id)
    if mode == "docuseal":
        from apps.integrations import docuseal

        return docuseal.sync_submission(external_id)
    raise AgreementPlatformConfigError(f"unknown agreement provider mode: {mode}")


def archive_submission(external_id: str) -> None:
    ensure_provider_enabled()
    mode = _mode()
    if mode == "stub":
        return None
    if mode == "docuseal":
        from apps.integrations import docuseal

        docuseal.archive_submission(external_id)
        return None
    raise AgreementPlatformConfigError(f"unknown agreement provider mode: {mode}")


def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    # Disabled mode must not accept an event: returning False makes the
    # endpoint refuse with 403 before any lookup or lifecycle mutation.
    if provider_disabled():
        return False
    mode = _mode()
    if mode == "stub":
        return True
    if mode != "docuseal":
        # An unsupported mode must not accidentally inherit the concrete
        # DocuSeal verifier. Refuse the event (403) instead.
        return False
    from apps.integrations import docuseal

    return docuseal.verify_webhook_signature(raw_body, signature_header)


def list_submission_documents(external_id: str) -> list[DocumentResult]:
    ensure_provider_enabled()
    mode = _mode()
    if mode == "stub":
        return _stub_documents(external_id)
    if mode == "docuseal":
        from apps.integrations import docuseal

        return docuseal.list_submission_documents(external_id)
    raise AgreementPlatformConfigError(f"unknown agreement provider mode: {mode}")


def stream_submission_document(external_id: str) -> DocumentStream:
    """Stream a generated agreement document through the active provider.

    Stub mode yields a deterministic ``%PDF-`` payload without HTTP. DocuSeal
    mode delegates to ``apps.integrations.docuseal.stream_submission_document``
    which selects the best document and fetches it server-side with
    ``stream=True``. Disposition is intentionally not a parameter — the
    agreement-layer proxy applies it on top of the stream.
    """
    ensure_provider_enabled()
    mode = _mode()
    if mode == "stub":
        return _stub_stream(external_id)
    if mode == "docuseal":
        from apps.integrations import docuseal

        return docuseal.stream_submission_document(external_id)
    raise AgreementPlatformConfigError(f"unknown agreement provider mode: {mode}")
