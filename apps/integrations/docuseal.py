"""DocuSeal self-hosted provider — HTTP transport, HMAC verify, field maps.

Raises the boundary exception taxonomy from
apps.integrations.agreement_platform directly (no second mapping layer).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Iterator
from urllib.parse import urlsplit

import requests
from django.conf import settings

from apps.integrations.agreement_platform import (
    AgreementPlatformAuthError,
    AgreementPlatformConfigError,
    AgreementPlatformNotFoundError,
    AgreementPlatformTransientError,
    DocumentResult,
    DocumentStream,
    SubmissionResult,
    ensure_provider_enabled,
)

logger = logging.getLogger(__name__)

_TIMEOUT = 15  # seconds


def _require_config() -> tuple[str, str, int]:
    api_url = getattr(settings, "DOCUSEAL_API_URL", "")
    api_key = getattr(settings, "DOCUSEAL_API_KEY", "")
    template_id = getattr(settings, "DOCUSEAL_TEMPLATE_ID", "")
    if not api_url or not api_key:
        raise AgreementPlatformConfigError("DocuSeal API URL/key not configured")
    try:
        template_int = int(template_id)
    except (TypeError, ValueError) as exc:
        raise AgreementPlatformConfigError(
            f"DOCUSEAL_TEMPLATE_ID is not an integer: {template_id!r}"
        ) from exc
    return api_url.rstrip("/"), api_key, template_int


def _build_submitter(agreement) -> dict:
    # No `role` key: the template defines its own submitter role name, and
    # DocuSeal rejects a mismatching role once `values` are supplied. Omitting
    # it lets DocuSeal map our single submitter onto the template's role.
    guardian = agreement.member.guardian
    return {
        "email": guardian.email,
        "name": guardian.display_name,
    }


def _build_field_payload(agreement) -> dict:
    # agreement_date is intentionally omitted: the DocuSeal template
    # auto-fills the current date on that field, so we must not send it.
    if not agreement.agreement_number:
        raise AgreementPlatformConfigError("agreement number is missing")
    member = agreement.member
    guardian = member.guardian
    application = getattr(member, "source_application", None)
    child_address = getattr(application, "member_actual_address", "")
    return {
        "agreement_number": agreement.agreement_number,
        "child_name": member.full_name,
        "child_personal_id": member.personal_id,
        "child_birth_date": (
            member.birth_date.strftime("%d.%m.%Y") if member.birth_date else ""
        ),
        "child_address": child_address,
        "guardian_name": guardian.display_name,
        "guardian_personal_id": guardian.personal_id,
        "guardian_address": guardian.address,
        "guardian_email": guardian.email,
        "guardian_phone": guardian.phone,
    }


def _normalize_state(raw: str) -> str:
    if raw == "completed":
        return "completed"
    if raw in {"archived", "expired"}:
        return "archived"
    return "pending"


def _submission_url(api_url: str, payload: dict) -> str:
    submitters = payload.get("submitters") or []
    if submitters and submitters[0].get("slug"):
        return f"{api_url}/s/{submitters[0]['slug']}"
    return str(payload.get("url", ""))


def _request(method: str, url: str, api_key: str, **kwargs) -> requests.Response:
    # Defense in depth: every outbound provider call passes through here, so
    # the explicit fence cannot be bypassed by a future caller.
    ensure_provider_enabled()
    headers = {"X-Auth-Token": api_key, **kwargs.pop("headers", {})}
    try:
        resp = requests.request(
            method, url, headers=headers, timeout=_TIMEOUT, **kwargs
        )
    except requests.Timeout as exc:
        raise AgreementPlatformTransientError(f"timeout: {exc}") from exc
    except requests.RequestException as exc:
        raise AgreementPlatformTransientError(f"connection error: {exc}") from exc

    status = resp.status_code
    if status in (401, 403):
        resp.close()
        raise AgreementPlatformAuthError(f"auth failed: {status}")
    if status == 404:
        resp.close()
        raise AgreementPlatformNotFoundError("not found")
    if status >= 500:
        resp.close()
        raise AgreementPlatformTransientError(f"server error: {status}")
    if status >= 400:
        detail = resp.text
        resp.close()
        raise AgreementPlatformConfigError(f"request rejected: {status} {detail}")
    return resp


def create_submission(agreement, send_email: bool = True) -> SubmissionResult:
    ensure_provider_enabled()
    api_url, api_key, template_int = _require_config()
    # Prefill as readonly fields, not a `values` map: readonly fields are
    # non-interactive, so the signer skips field-by-field re-confirmation and
    # goes straight to the signature fields.
    field_payload = _build_field_payload(agreement)
    shadow_enabled = getattr(settings, "AGREEMENT_PDF_SHADOW_ENABLED", False)
    signing_path = getattr(agreement, "signing_path", "") if shadow_enabled else ""
    fields = [
        {"name": name, "default_value": value, "readonly": True}
        for name, value in field_payload.items()
    ]
    submitter = {
        **_build_submitter(agreement),
        "fields": fields,
    }
    body = {
        "template_id": template_int,
        "submitters": [submitter],
        "send_email": send_email,
    }
    resp = _request("POST", f"{api_url}/submissions", api_key, json=body)
    payload = resp.json()
    # DocuSeal returns an array of submitter objects, one per submitter. The
    # submission id (used for sync + webhook matching) is `submission_id`, and
    # the signing-page URL is `embed_src`.
    submitter = payload[0] if isinstance(payload, list) and payload else {}
    return SubmissionResult(
        external_id=str(submitter.get("submission_id", "")),
        external_url=str(submitter.get("embed_src", "")),
        external_state=_normalize_state(submitter.get("status", "pending")),
        generation_snapshot=(
            {"fields": field_payload, "signing_path": signing_path}
            if shadow_enabled else None
        ),
    )


def sync_submission(external_id: str) -> SubmissionResult:
    ensure_provider_enabled()
    api_url, api_key, _ = _require_config()
    resp = _request("GET", f"{api_url}/submissions/{external_id}", api_key)
    payload = resp.json()
    return SubmissionResult(
        external_id=str(payload.get("id", external_id)),
        external_url=_submission_url(api_url, payload),
        external_state=_normalize_state(payload.get("status", "pending")),
    )


def archive_submission(external_id: str) -> None:
    ensure_provider_enabled()
    api_url, api_key, _ = _require_config()
    _request("DELETE", f"{api_url}/submissions/{external_id}", api_key)


def _reject_redirect(response: requests.Response) -> None:
    """Never follow a redirect: it can move credentials to another origin."""
    if 300 <= response.status_code < 400:
        raise AgreementPlatformConfigError("provider redirect rejected")


def list_submission_documents(external_id: str) -> list[DocumentResult]:
    ensure_provider_enabled()
    api_url, api_key, _ = _require_config()
    resp = _request(
        "GET",
        f"{api_url}/submissions/{external_id}/documents",
        api_key,
        allow_redirects=False,
    )
    try:
        _reject_redirect(resp)
        try:
            payload = resp.json()
        except ValueError as exc:
            # Malformed JSON body — never leak a raw ValueError out of the
            # adapter. Treat as an invalid provider response (terminal config
            # contract failure); the caller maps it to a Latvian admin message.
            raise AgreementPlatformConfigError(
                f"invalid JSON in DocuSeal documents response: {exc}"
            ) from exc
    finally:
        resp.close()
    if not isinstance(payload, dict):
        return []
    raw_docs = payload.get("documents")
    if not isinstance(raw_docs, list):
        return []
    results: list[DocumentResult] = []
    for item in raw_docs:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not url:
            continue
        results.append(
            DocumentResult(
                filename=str(item.get("filename", "")),
                url=url,
                content_type=str(item.get("content_type", "")),
            )
        )
    return results


def _template_document_origin(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"} or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or "*" in parsed.netloc
    ):
        raise AgreementPlatformConfigError("invalid template document origin")
    port = parsed.port
    return parsed.scheme, parsed.hostname, port if port is not None else (443 if parsed.scheme == "https" else 80)


def fetch_template_documents() -> list[bytes]:
    """Read the blank template only; never create a submission or send email.

    Trust the API origin plus explicitly configured template blob origins.
    Fetch without the API key and without redirects to avoid credential leaks
    and arbitrary outbound requests. Bound the combined download to 20 MiB.
    """
    ensure_provider_enabled()
    api_url, api_key, template_id = _require_config()
    response = _request(
        "GET", f"{api_url}/templates/{template_id}", api_key, allow_redirects=False
    )
    try:
        payload = response.json()
        documents = payload.get("documents") if isinstance(payload, dict) else None
        if not isinstance(documents, list) or not 1 <= len(documents) <= 20:
            raise AgreementPlatformConfigError("invalid template documents")
        allowed_origins = {_template_document_origin(api_url)}
        for origin in getattr(settings, "DOCUSEAL_TEMPLATE_ALLOWED_ORIGINS", []):
            parsed = urlsplit(origin)
            if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                raise AgreementPlatformConfigError("template allowlist requires origins, not URLs")
            allowed_origins.add(_template_document_origin(origin))
        results = []
        total = 0
        for document in documents:
            url = document.get("url") if isinstance(document, dict) else None
            if not isinstance(url, str):
                raise AgreementPlatformConfigError("missing template document URL")
            if _template_document_origin(url) not in allowed_origins:
                raise AgreementPlatformConfigError("untrusted template document URL")
            # This path bypasses ``_request`` (no API key is sent), so guard
            # the sink itself as well as the public entry point.
            ensure_provider_enabled()
            with requests.get(url, timeout=_TIMEOUT, stream=True, allow_redirects=False) as blob:
                if blob.status_code != 200:
                    raise AgreementPlatformTransientError("template download unavailable")
                chunks = []
                for chunk in blob.iter_content(chunk_size=64 * 1024):
                    total += len(chunk)
                    if total > 20 * 1024 * 1024:
                        raise AgreementPlatformConfigError("template documents exceed size limit")
                    chunks.append(chunk)
                results.append(b"".join(chunks))
        return results
    except (ValueError, AttributeError) as exc:
        raise AgreementPlatformConfigError("invalid template response") from exc
    except requests.RequestException as exc:
        raise AgreementPlatformTransientError("template download unavailable") from exc


def stream_submission_document(external_id: str) -> DocumentStream:
    """Stream the generated agreement PDF through Django, server-side.

    Selection rule: prefer the first ``application/pdf`` document so the
    consumer gets a true PDF; fall back to the first available document when
    the submission has no PDF (e.g. paper path with only an attachment). An
    empty document list maps to ``AgreementPlatformNotFoundError`` so the
    caller can surface a Latvian admin message instead of leaking upstream
    state.

    The fetch reuses the existing ``_request`` helper so the standard
    auth/not-found/transient/config taxonomy applies, and ``stream=True``
    keeps the upstream response unbuffered. The chunk iterator calls
    ``response.close()`` in ``finally`` so a consumer-side iteration error
    never leaks a connection to DocuSeal.

    No ``disposition`` argument here — the agreement-layer proxy applies
    ``inline`` vs. ``attachment`` after the stream lands in Django.
    """
    ensure_provider_enabled()
    api_url, api_key, _ = _require_config()
    documents = list_submission_documents(external_id)
    selected = next(
        (item for item in documents if item.content_type == "application/pdf"),
        documents[0] if documents else None,
    )
    if selected is None:
        raise AgreementPlatformNotFoundError("submission document not found")
    # Signed-document blobs are trusted only on the configured API origin.
    # DOCUSEAL_TEMPLATE_ALLOWED_ORIGINS is template-only and must not widen
    # this boundary. Validate before sending the API token anywhere.
    if _template_document_origin(selected.url) != _template_document_origin(api_url):
        raise AgreementPlatformConfigError("untrusted submission document URL")
    response = _request(
        "GET", selected.url, api_key, stream=True, allow_redirects=False,
    )
    try:
        _reject_redirect(response)
    except AgreementPlatformConfigError:
        response.close()
        raise

    def chunks() -> Iterator[bytes]:
        try:
            yield from response.iter_content(chunk_size=64 * 1024)
        finally:
            response.close()

    return DocumentStream(
        filename=selected.filename,
        content_type=selected.content_type,
        chunks=chunks(),
    )


_WEBHOOK_TOLERANCE_SECONDS = 300


def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    """Verify a DocuSeal ``X-Docuseal-Signature`` header.

    DocuSeal sends ``[timestamp].[signature]`` where the signature is the
    hex HMAC-SHA256 of ``[timestamp].[raw_body]``. Requests older than the
    tolerance window are rejected to blunt replay attacks.
    """
    ensure_provider_enabled()
    secret = getattr(settings, "DOCUSEAL_WEBHOOK_SECRET", "")
    if not secret or not signature_header:
        return False
    timestamp, _, signature = signature_header.partition(".")
    if not timestamp or not signature:
        return False
    try:
        ts = float(timestamp)
    except ValueError:
        return False
    if abs(time.time() - ts) > _WEBHOOK_TOLERANCE_SECONDS:
        return False
    signed = timestamp.encode() + b"." + raw_body
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
