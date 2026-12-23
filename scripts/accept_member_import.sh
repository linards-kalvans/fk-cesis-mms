#!/usr/bin/env bash
# Run from a trusted checkout. All application data lives in disposable storage.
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
export PRIVATE_DOCUMENTS_ROOT="$work/private" MEDIA_ROOT="$work/media"
export INVOICE_PROVIDER_MODE=stub AGREEMENT_PROVIDER_MODE=stub OCR_PROVIDER_MODE=stub
export LOCAL_BILLING_ENABLED=false LOCAL_INVOICE_AUTO_ENABLED=false
export EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend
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
uv run --no-sync python -c 'import playwright.sync_api'
uv run --no-sync python manage.py makemigrations --check --dry-run
uv run --no-sync pytest -q -rs --tb=short --junitxml="$work/report.xml" \
    tests/members/test_import_csv.py tests/members/test_external_import.py \
    tests/admin_hub/test_member_import.py tests/billing/test_external_members.py \
    tests/billing/test_imported_member_delivery.py \
    tests/registrations/test_imported_member_registration.py \
    tests/acceptance/test_external_member_portal.py tests/acceptance/test_member_import_browser.py
uv run --no-sync python - "$work/report.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET

cases = ET.parse(sys.argv[1]).findall(".//testcase")
if not cases or any(case.find("skipped") is not None for case in cases):
    raise SystemExit("Incomplete acceptance coverage")
PY
