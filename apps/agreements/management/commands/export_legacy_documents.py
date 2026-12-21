"""Operator tool: export DocuSeal-generated agreement PDFs into the legacy archive.

In this deployment DocuSeal never collected signatures; it only generated the
agreement PDF. Signing happened manually in the Latvian eParaksts portal. So the
document DocuSeal serves is, for this workflow, the independently attested
ORIGINAL unsigned PDF and is captured as
``unsigned`` / ``attested_primary_unsigned`` -- the only basis the offline staff
and shadow routes will serve for ``generated`` / ``sent`` agreements.

A submission DocuSeal reports as ``completed`` is treated conservatively: it may
contain DocuSeal-applied fields or signatures, so it is captured with the generic
``provider_attested_unsigned`` basis and flagged for owner review instead of being
promoted to an attested original.

Nothing is written unless ``--apply`` is passed. Re-running the same export
replays identical artifacts and returns ``unchanged``; it never overwrites.
"""

from __future__ import annotations

import datetime
import base64
import hashlib
import io
import json
import urllib.parse

from django.core.management.base import BaseCommand, CommandError

from apps.agreements.legacy_archive import (
    LegacyArtifactCapture,
    import_legacy_artifact,
)
from apps.agreements.models import Agreement
from apps.integrations import docuseal
from apps.integrations.docuseal import _request, _require_config

MAX_BYTES = 20 * 1024 * 1024


def _blob_reference(url: str) -> str:
    """Best-effort provenance: DocuSeal signs its file URLs with a blob ref.

    The token is an opaque JSON envelope plus a signature, so it is only used
    for the manifest, never as artifact identity.
    """
    token = urllib.parse.urlparse(url).path.rstrip("/").split("/")[-2]
    try:
        padded = token.rstrip("-=").replace("-", "+").replace("_", "/")
        padded += "=" * (-len(padded) % 4)
        decoded = base64.b64decode(padded)
        payload = json.loads(decoded.split(b"]")[0] + b"]")
    except Exception:
        return ""
    if isinstance(payload, list) and payload and isinstance(payload[0], str):
        return payload[0]
    return ""


def _submission_meta(api_url: str, api_key: str, submission_id: str) -> dict:
    resp = _request(
        "GET",
        f"{api_url}/submissions/{submission_id}",
        api_key,
        allow_redirects=False,
    )
    try:
        payload = resp.json()
    finally:
        resp.close()
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        data: dict = payload["data"]
        return data
    return payload if isinstance(payload, dict) else {}


def _download(api_url: str, api_key: str, url: str) -> bytes:
    resp = _request("GET", url, api_key, stream=True, allow_redirects=False)
    try:
        buffer = io.BytesIO()
        for chunk in resp.iter_content(chunk_size=64 * 1024):
            buffer.write(chunk)
            if buffer.tell() > MAX_BYTES:
                raise CommandError("artifact exceeds the 20 MiB archive limit")
        return buffer.getvalue()
    finally:
        resp.close()


class Command(BaseCommand):
    help = (
        "Export DocuSeal-generated agreement PDFs into the legacy archive "
        "(dry-run by default)."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument("--apply", action="store_true", dest="apply")
        parser.add_argument(
            "--agreement-id",
            action="append",
            type=int,
            default=[],
            dest="agreement_ids",
        )
        parser.add_argument(
            "--include-evidence",
            action="store_true",
            dest="include_evidence",
        )
        parser.add_argument("--manifest", dest="manifest", default="")

    def handle(self, *args, **options) -> None:
        dry_run = not bool(options["apply"])
        api_url, api_key, _ = _require_config()

        queryset = (
            Agreement.objects.exclude(external_provider="")
            .exclude(external_id="")
            .order_by("pk")
        )
        if options["agreement_ids"]:
            queryset = queryset.filter(pk__in=options["agreement_ids"])
        if not queryset.exists():
            raise CommandError("no linked DocuSeal agreements selected")

        manifest: list[dict] = []
        for agreement in queryset:
            row = {
                "agreement_id": agreement.pk,
                "submission_id": agreement.external_id,
                "agreement_state": agreement.state,
                "dry_run": dry_run,
            }
            try:
                documents = docuseal.list_submission_documents(agreement.external_id)
            except Exception as exc:  # provider taxonomy stays opaque downstream
                row.update(result="error", error=type(exc).__name__)
                manifest.append(row)
                continue
            if not documents:
                row.update(result="no_documents")
                manifest.append(row)
                continue

            selected = next(
                (d for d in documents if d.content_type == "application/pdf"),
                documents[0],
            )
            # Document URLs are short-lived signed links, so they cannot carry
            # artifact identity. The one-document-per-submission workflow makes
            # the provider's document position the stable identity; a re-render
            # therefore replays as a conflict instead of a silent second artifact.
            document_index = documents.index(selected)
            artifact_id = f"document-{document_index}"
            meta = _submission_meta(api_url, api_key, agreement.external_id)
            completed = str(meta.get("status", "")) == "completed"
            basis = (
                "provider_attested_unsigned"
                if completed
                else "attested_primary_unsigned"
            )
            data = _download(api_url, api_key, selected.url)
            if len(data) < 8 or not data.startswith(b"%PDF-"):
                row.update(result="not_pdf", bytes=len(data))
                manifest.append(row)
                continue

            capture = LegacyArtifactCapture(
                source_namespace=docuseal_namespace(),
                source_submission_id=str(agreement.external_id),
                source_artifact_id=artifact_id,
                kind="unsigned",
                classification_basis=basis,
                captured_at=datetime.datetime.now(datetime.timezone.utc),
                size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                source=io.BytesIO(data),
            )
            outcome = import_legacy_artifact(
                capture, agreement_id=agreement.pk, dry_run=dry_run
            )
            row.update(
                result=outcome.outcome.value,
                error_code=outcome.error_code,
                bytes=len(data),
                sha256=capture.sha256,
                basis=basis,
                artifact_id=capture.source_artifact_id,
                document_index=document_index,
                document_name=selected.filename,
                blob_reference=_blob_reference(selected.url),
                provider_status=meta.get("status", ""),
                review="completed_submission" if completed else "",
            )
            manifest.append(row)

            if options["include_evidence"] and meta.get("audit_log_url"):
                evidence = _download(api_url, api_key, meta["audit_log_url"])
                evidence_capture = LegacyArtifactCapture(
                    source_namespace=docuseal_namespace(),
                    source_submission_id=str(agreement.external_id),
                    source_artifact_id="audit-log",
                    kind="evidence",
                    classification_basis="provider_attested_evidence",
                    captured_at=datetime.datetime.now(datetime.timezone.utc),
                    size_bytes=len(evidence),
                    sha256=hashlib.sha256(evidence).hexdigest(),
                    source=io.BytesIO(evidence),
                )
                evidence_outcome = import_legacy_artifact(
                    evidence_capture, agreement_id=agreement.pk, dry_run=dry_run
                )
                row["evidence"] = {
                    "result": evidence_outcome.outcome.value,
                    "error_code": evidence_outcome.error_code,
                    "bytes": len(evidence),
                    "sha256": evidence_capture.sha256,
                }

        payload = {
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "namespace": docuseal_namespace(),
            "dry_run": dry_run,
            "rows": manifest,
        }
        text = json.dumps(payload, indent=1, ensure_ascii=False)
        if options["manifest"]:
            with open(options["manifest"], "w", encoding="utf-8") as handle:
                handle.write(text)
        self.stdout.write(text)


def docuseal_namespace() -> str:
    from apps.agreements.legacy_archive import configured_source_namespace

    return configured_source_namespace()
