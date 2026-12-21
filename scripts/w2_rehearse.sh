#!/usr/bin/env bash
# Synthetic only. Never attach a host volume or use a pre-existing DB.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
out=$(mktemp -d)
echo "Private rehearsal directory $out"
image=$(docker image inspect -f '{{.Id}}' "${W2_LOCAL_IMAGE:-fk-cesis-mms:shadow-candidate}")
containers=()
cleanup() {
  for id in "${containers[@]}"; do docker rm -fv "$id" >/dev/null || true; done
}
trap cleanup EXIT
start() {
  if [[ ${2:-} == pitr ]]; then
    (cd "$out"; sha256sum -c physical.sha256)
    db=$(docker run --pull never -d --network none postgres:18-alpine sh -ec '
      until test -f /tmp/start; do sleep 0.2; done
      exec docker-entrypoint.sh postgres -c "restore_command=cp /tmp/archive/%f %p" \
        -c recovery_target_name=d9_boundary -c recovery_target_action=promote')
    containers+=("$db")
    docker exec -i "$db" sh -ec 'mkdir -p "$PGDATA"; tar xf - -C "$PGDATA"; touch "$PGDATA/recovery.signal"; chown -R postgres "$PGDATA"; chmod 700 "$PGDATA"' <"$out/base.tar"
    docker exec -i "$db" sh -ec 'tar xf - -C /tmp; touch /tmp/start' <"$out/archive.tar"
  else
    db=$(docker run --pull never -d --network none -e POSTGRES_PASSWORD=synthetic postgres:18-alpine \
      -c archive_mode=on -c 'archive_command=if test -f /tmp/archive/%f; then cmp %p /tmp/archive/%f; else cp %p /tmp/archive/%f.tmp && mv /tmp/archive/%f.tmp /tmp/archive/%f; fi')
    containers+=("$db")
    docker exec -u postgres "$db" mkdir -p /tmp/archive
  fi
  app=$(docker run --pull never -d --no-healthcheck --network "container:$db" -w /tmp/runtime -e HOME=/tmp \
    -e DJANGO_SETTINGS_MODULE=tests.acceptance.w2_d9.runtime_settings \
    -e DJANGO_SECRET_KEY=d9-synthetic-only -e PYTHON_DOTENV_DISABLED=1 \
    -e DJANGO_DEBUG=false -e SITE_URL=https://club.example.invalid \
    -e NATIVE_INVOICE_SERIES=TEST-W2 -e NATIVE_INVOICE_TEST_DELIVERY_ENABLED=true \
    -e W2_NATIVE_ONLY=true -e W2_OPERATIONS_READY=true -e W2_ISSUANCE_ENABLED=true \
    -e W2_DELIVERY_ENABLED=true -e W2_TEST_MAIL_DIRECTORY=/tmp/mail \
    -e W2_RECOVERY_REQUIRED="$1" -e DATABASE_URL=postgresql://postgres:synthetic@127.0.0.1/postgres \
    "$image" sleep infinity)
  containers+=("$app")
  tar --exclude=__pycache__ --exclude=.env -cf - apps fk_cesis_mms manage.py static style-guide templates tests |
    docker exec -i -u root "$app" tar xf -
  docker exec -u root "$app" chown app /tmp/runtime
  docker exec "$app" mkdir -m 700 /tmp/mail staticfiles
  for i in {1..60}; do
    if docker exec "$db" pg_isready -U postgres -h 127.0.0.1 >/dev/null &&
       docker exec "$db" psql -U postgres -Atc 'SELECT NOT pg_is_in_recovery()' | grep -qx t; then return; fi
    sleep 1
  done
  exit 1
}
manage() { docker exec "$app" python manage.py "$@"; }
shell() { manage shell --verbosity 0 -c "$1"; }
backup() {
  manage w2_recovery checkpoint /tmp/"$1".json
  docker cp "$app:/tmp/$1.json" "$out/"
  docker exec "$db" pg_dump -U postgres -Fc postgres >"$out/$1.dump"
  docker exec "$app" tar cf - private-uploads uploads >"$out/$1.tar"
  (cd "$out"; sha256sum "$1".{json,dump,tar} >"$1.sha256"; cat "$1.sha256")
}
restore() {
  (cd "$out"; sha256sum -c "$1.sha256")
  start true "${2:-}"
  if [[ ${2:-} != pitr ]]; then
    docker exec -i "$db" pg_restore -U postgres -d postgres --single-transaction --exit-on-error <"$out/$1.dump"
  fi
  manage w2_recovery hold
  docker exec -i "$app" tar xf - <"$out/$1.tar"
  docker cp "$out/$1.json" "$app:/tmp/check.json"
  docker exec -u root "$app" chown app /tmp/check.json
  manage w2_recovery verify /tmp/check.json
  docker exec -e W2_RECOVERY_REQUIRED=false "$app" python manage.py w2_recovery status | grep 'issuance=recovery_required'
}
start false
docker exec "$app" mkdir private-uploads uploads
manage migrate --noinput --verbosity 0
manage migrate billing 0033 --noinput --verbosity 0
shell 'from tests.acceptance.w2_d9.processes import upgrade_fixture; upgrade_fixture()'
manage migrate --noinput --verbosity 0
manage migrate --noinput --verbosity 0
shell 'from tests.acceptance.w2_d9.processes import check_upgrade; check_upgrade()'
manage w2_recovery status
shell 'from tests.acceptance.w2_d9.scenario import seed_cycle; from pathlib import Path; import json; data=seed_cycle(output_dir=Path("/tmp/samples")); Path("/tmp/seed").write_text(json.dumps(data)); print(data["totals"])'
docker cp "$app:/tmp/samples" "$out/"
backup before
docker exec -u postgres "$db" pg_basebackup -U postgres -D /tmp/base -X stream -c fast
docker exec -u postgres "$db" pg_verifybackup /tmp/base
docker exec "$db" tar cf - -C /tmp/base . >"$out/base.tar"
shell 'from tests.acceptance.w2_d9.scenario import post_backup; import json; data=json.load(open("/tmp/seed")); data["pdf_hashes"]={int(k):v for k,v in data["pdf_hashes"].items()}; post_backup(data)'
backup after
segment=$(docker exec "$db" psql -U postgres -Atc "select pg_walfile_name(pg_create_restore_point('d9_boundary'))")
docker exec "$db" psql -U postgres -Atc 'select pg_switch_wal()' >/dev/null
for i in {1..60}; do
  if docker exec "$db" test -f "/tmp/archive/$segment" 2>/dev/null; then break; fi
  sleep 1
done
docker exec "$db" test -f "/tmp/archive/$segment"
docker exec "$db" tar --exclude=*.tmp -cf - -C /tmp archive >"$out/archive.tar"
(cd "$out"; sha256sum base.tar archive.tar > physical.sha256)
docker cp "$app:/tmp/mail" "$out/"
restore before
docker cp "$out/after.json" "$app:/tmp/later.json"
docker exec -u root "$app" chown app /tmp/later.json
if manage w2_recovery verify /tmp/later.json >"$out/mismatch" 2>&1; then exit 1; fi
grep 'Evidence mismatch' "$out/mismatch"
docker exec -d -e W2_RECOVERY_REQUIRED=false "$app" gunicorn tests.acceptance.w2_d9.wsgi:application --bind 127.0.0.1:8000
docker exec -d -e W2_RECOVERY_REQUIRED=false "$app" python manage.py qcluster
docker exec -e W2_RECOVERY_REQUIRED=false "$app" python manage.py shell -v 0 -c 'from tests.acceptance.w2_d9.processes import held_restart; held_restart()'
# Deliberately recover later rows from the pre-event base and archived WAL.
restore after pitr
docker cp "$out/mail" "$app:/tmp/external"
docker exec -u root "$app" chown -R app /tmp/external
shell 'from tests.acceptance.w2_d9.processes import verify_later_activity; verify_later_activity(); verify_later_activity()'
start false
docker exec "$app" mkdir private-uploads uploads
manage migrate --noinput --verbosity 0
shell 'from tests.acceptance.w2_d9.scenario import seed_fin15; print(seed_fin15()["outstanding"])'
backup fin15
restore fin15
shell 'from apps.billing.models import NativeInvoiceDocument as D, NativePaymentAllocation as A; a=A.objects.get(); assert a.document==D.objects.get() and a.receipt.amount==a.amount==40 and a.document.amount-a.amount==60'
echo "Snapshot checks passed, holds retained"
start false
manage migrate --noinput --verbosity 0
docker exec -d "$app" gunicorn tests.acceptance.w2_d9.wsgi:application --bind 127.0.0.1:8000 --workers 2
docker exec -d "$app" python manage.py qcluster
shell 'from tests.acceptance.w2_d9.processes import probe; probe()'
