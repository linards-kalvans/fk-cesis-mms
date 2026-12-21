#!/usr/bin/env bash
# Disposable, network-disabled check of the working tree with installed image dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."
image=$(docker image inspect -f '{{.Id}}' "${W2_LOCAL_IMAGE:-fk-cesis-mms:shadow-candidate}")
ids=()
volume=$(docker volume create)
cleanup() {
  for id in "${ids[@]}"; do docker rm -fv "$id" >/dev/null; done
  docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT
db=$(docker run --pull never --rm -d --network none -e POSTGRES_PASSWORD=synthetic postgres:18-alpine)
ids+=("$db")
docker run --rm --network none --user root -v "$volume:/run/secrets" "$image" python -c '
import os, json, secrets
path = "/run/secrets/w2.json"
with open(path, "x") as output:
    json.dump({
        "NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES": {"bank":"Bank", "desk":"Desk"},
        "NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS": {"bank":"TEST-ACCOUNT"},
        "NATIVE_INVOICE_TEST_FIDAVISTA_KEYS": {"bank":secrets.token_hex()},
        "NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES": {},
        "NATIVE_INVOICE_TEST_TERMINATION_FIXTURES": {}
    }, output)
os.chown(path, 0, 10001)
os.chmod(path, 0o440)'
export DJANGO_SECRET_KEY=$(openssl rand -hex 32)
export W2_PAYER_KEY=$(openssl rand -hex 32)
export OCR_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
gates=()
for gate in DELIVERY CORRECTIONS RECONCILIATION PARENT_BALANCES REGISTER STATEMENT_IMPORT; do
  gates+=(-e "NATIVE_INVOICE_TEST_${gate}_ENABLED=true")
done
app=$(docker run --rm -d --no-healthcheck --network "container:$db" \
  -v "$volume:/run/secrets:ro" -w /tmp/runtime -e XDG_CACHE_HOME=/tmp/cache -e PYTHON_DOTENV_DISABLED=1 \
  -e DJANGO_DEBUG=false -e SITE_URL=https://club.example.invalid -e DJANGO_SECRET_KEY \
  -e W2_NATIVE_ONLY=true -e W2_TEST_CONFIG_FILE=/run/secrets/w2.json \
  -e W2_TEST_MAIL_DIRECTORY=/tmp/runtime/private-uploads/w2-mail \
  -e W2_FINANCIAL_PAUSED=true -e W2_RECOVERY_REQUIRED=true -e W2_PAYER_KEY \
  -e OCR_ENCRYPTION_KEY -e NATIVE_INVOICE_SERIES=TEST-DEV "${gates[@]}" \
  -e DATABASE_URL=postgresql://postgres:synthetic@127.0.0.1/postgres "$image" sleep infinity)
ids=("$app" "$db")
tar --exclude=__pycache__ -cf - apps fk_cesis_mms manage.py static templates style-guide |
  docker exec -i -u root "$app" tar xf -
docker exec -u root "$app" chown app /tmp/runtime
docker exec "$app" mkdir -m700 private-uploads uploads staticfiles
held() { docker exec "$app" python manage.py "$@"; }
enabled() {
  docker exec -e W2_FINANCIAL_PAUSED=false -e W2_RECOVERY_REQUIRED=false \
    -e W2_OPERATIONS_READY=true -e W2_DELIVERY_ENABLED=true -e W2_ISSUANCE_ENABLED=true \
    "$app" python manage.py "$@"
}
held check_w2_dev --expected-mode held --pre-migrate
held migrate billing 0035 --noinput --verbosity 0
if held check_w2_dev --expected-mode held; then exit 1; fi
held migrate --noinput --verbosity 0
held check_w2_dev --expected-mode held
enabled check_w2_dev --expected-mode test
held w2_recovery checkpoint /tmp/checkpoint >/dev/null
held w2_recovery hold >/dev/null
if enabled check_w2_dev --expected-mode test; then exit 1; fi
held check_w2_dev --expected-mode held
held w2_recovery verify /tmp/checkpoint
docker exec "$app" python -c 'from fk_cesis_mms.wsgi import application; assert application'
docker exec -d "$app" python manage.py qcluster
held shell -v0 -c '
from django_q.tasks import async_task, fetch
for path, expected in (
    ("apps.billing.controls.blocked_reason", "financial_paused"),
    ("apps.integrations.tasks.sync_billing_payments", None),
    ("apps.integrations.tasks.send_due_invoices", None),
):
    task = fetch(async_task(path), wait=30000)
    assert task and task.success and task.result == expected
'
held check_w2_dev --expected-mode held
