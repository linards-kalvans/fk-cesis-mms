"""Read-only DocuSeal capture pilot for the legacy agreement archive.

Downloads candidate artifacts from the configured DocuSeal instance, computes
size and SHA-256, cross-checks the digest against the provider's own file
address, and runs import_legacy_artifact(..., dry_run=True) for each.

Writes nothing: dry-run validates, hashes and checks association only.
Prints a manifest as JSON; no member identity or document content is emitted.
"""

import datetime
import hashlib
import io
import json
import os
import urllib.parse
import urllib.request

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fk_cesis_mms.settings")
import django  # noqa: E402

django.setup()

from apps.agreements.legacy_archive import (  # noqa: E402
    LegacyArtifactCapture,
    import_legacy_artifact,
)

BASE = os.environ["DOCUSEAL_API_URL"].rstrip("/")
KEY = os.environ["DOCUSEAL_API_KEY"]
NS = os.environ.get("LEGACY_ARCHIVE_SOURCE_NAMESPACE", "docuseal")

# (submission_id, kind, classification_basis, agreement_id or None)
TARGETS = [
    (19, "signed", "provider_attested_signed", None),      # completed + audit log
    (74, "unsigned", "provider_attested_unsigned", 11),    # pending, MMS row 11
]


def api(path: str) -> dict:
    req = urllib.request.Request(BASE + path, headers={"X-Auth-Token": KEY})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload: dict = json.loads(resp.read().decode())
        return payload


manifest = []
for submission_id, kind, basis, agreement_id in TARGETS:
    payload = api(f"/submissions/{submission_id}/documents")
    for doc in payload.get("documents") or []:
        url = doc["url"]
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        digest = hashlib.sha256(data).hexdigest()
        parts = urllib.parse.urlparse(url).path.rstrip("/").split("/")
        storage_key = parts[-2] if len(parts) >= 2 else doc["name"]
        file_token = parts[-1].removesuffix(".pdf")
        # DocuSeal's internal storage key can exceed the model's 128-character
        # artifact-id bound, so keep the provider's file token (stable while the
        # stored file is unchanged) as the artifact identity.
        artifact_id = file_token if len(file_token) <= 128 else storage_key[:128]
        file_digest = file_token

        capture = LegacyArtifactCapture(
            source_namespace=NS,
            source_submission_id=str(submission_id),
            source_artifact_id=artifact_id,
            kind=kind,
            classification_basis=basis,
            captured_at=datetime.datetime.now(datetime.timezone.utc),
            size_bytes=len(data),
            sha256=digest,
            source=io.BytesIO(data),
        )
        result = import_legacy_artifact(
            capture, agreement_id=agreement_id, dry_run=True
        )
        manifest.append(
            {
                "submission_id": submission_id,
                "agreement_id": agreement_id,
                "kind": kind,
                "basis": basis,
                "document_name": doc.get("name"),
                "bytes": len(data),
                "sha256": digest,
                "provider_address_digest_matches": file_digest == digest,
                "pdf_magic": data[:5].decode("latin-1"),
                "outcome": result.outcome.value,
                "error_code": result.error_code,
            }
        )

print(json.dumps({"namespace": NS, "manifest": manifest}, indent=1))
