#!/usr/bin/env bash
# Run from a trusted checkout after uv sync. Requires local Docker and Chromium.
# All financial writes use synthetic fixtures in a new PostgreSQL 18 container.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
work=$(mktemp -d)
container=
cleanup() {
    if [[ -n "$container" ]]; then docker stop "$container" >/dev/null; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

export PYTHON_DOTENV_DISABLED=1 Q_CLUSTER_SYNC=1 W2_STRICT_ACCEPTANCE=1
export DJANGO_SETTINGS_MODULE=fk_cesis_mms.settings
export INVOICE_PROVIDER_MODE=stub AGREEMENT_PROVIDER_MODE=stub OCR_PROVIDER_MODE=stub
export LOCAL_BILLING_ENABLED=false LOCAL_INVOICE_AUTO_ENABLED=false W2_DELIVERY_ENABLED=false
export EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend
export PRIVATE_DOCUMENTS_ROOT="$work/private" MEDIA_ROOT="$work/media"
unset PYTEST_ADDOPTS PYTEST_PLUGINS PGSERVICE PGOPTIONS

printf 'Annual billing acceptance at %s\n' "$(git rev-parse HEAD)"
uv run --no-sync python -c 'import playwright.sync_api'
password=$(openssl rand -hex 24)
container=$(POSTGRES_PASSWORD="$password" docker run -d --rm -e POSTGRES_PASSWORD \
    -p 127.0.0.1::5432 postgres:18-alpine)
port=$(docker port "$container" 5432/tcp)
export DATABASE_URL="postgres://postgres:$password@127.0.0.1:${port##*:}/postgres"
for attempt in {1..60}; do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
    sleep 1
done
docker exec "$container" pg_isready -h 127.0.0.1 -U postgres
uv run --no-sync python manage.py makemigrations --check --dry-run

# Pytest applies migrations to its fresh database. Include the monthly and TEST
# controls so an annual invoice cannot silently change either workflow.
uv run --no-sync pytest -q -rs --tb=short --junitxml="$work/report.xml" \
    tests/billing/test_local_upfront.py tests/billing/test_local_issuance.py \
    tests/billing/test_local_discounts.py tests/billing/test_local_corrections.py \
    tests/billing/test_native_preflight.py tests/billing/test_native_issuance_integrity.py \
    tests/billing/test_native_issuance.py::test_select_installment_rejects_draft_and_upfront_records \
    tests/acceptance/test_local_discounts_browser.py

uv run --no-sync python - "$work/report.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET

cases = ET.parse(sys.argv[1]).findall(".//testcase")
names = {case.get("name") for case in cases}
required = {
    "test_registration_choice_through_signed_agreement_and_staff_confirmation",
    "test_annual_issue_and_revoke_cannot_both_commit",
    "test_annual_payment_and_private_portal",
    "test_annual_discount_revision_and_batch_pdf[390]",
    "test_annual_discount_revision_and_batch_pdf[1440]",
}
if not required <= names or any(case.find("skipped") is not None for case in cases):
    raise SystemExit("Annual billing acceptance incomplete. Check skipped or missing tests.")
print(f"Annual billing acceptance passed. {len(cases)} checks, including phone and desktop.")
PY
