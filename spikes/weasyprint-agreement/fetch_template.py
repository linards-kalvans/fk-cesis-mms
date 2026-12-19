#!/usr/bin/env python
"""Read-only acquisition of the configured blank agreement template.

Spike helper only — never used by application code.

Calls the existing, unmodified strict-origin implementation
``apps.integrations.docuseal.fetch_template_documents`` (via the
``agreement_platform`` boundary). That code only issues ``GET`` requests:
it never creates a submission, never sends mail, and never forwards the API
key to the blob origin.

Scope notes:
* Imports project settings solely to read provider configuration. No DB
  access, no migrations, no writes outside the output directory.
* Refuses to run in ``stub`` mode: a stub PDF is not a real agreement
  template and must not be presented as one.
* Never prints credentials, URLs, or response bodies.

Usage:
    uv run python spikes/weasyprint-agreement/fetch_template.py /tmp/opencode/weasyprint-agreement/source
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)

    project_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project_root))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fk_cesis_mms.settings")
    import django

    django.setup()

    from django.conf import settings

    from apps.integrations import agreement_platform

    mode = getattr(settings, "AGREEMENT_PROVIDER_MODE", "stub")
    print(f"provider mode: {mode}")
    if mode != "docuseal":
        print("REFUSED: provider mode is not 'docuseal'; no genuine template available.")
        return 3

    documents = agreement_platform.fetch_template_documents()
    for index, pdf in enumerate(documents, start=1):
        path = out_dir / f"blank-template-{index}.pdf"
        path.write_bytes(pdf)
        digest = hashlib.sha256(pdf).hexdigest()
        print(f"wrote {path.name}: {len(pdf)} bytes sha256={digest}")
    print(f"documents fetched: {len(documents)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
