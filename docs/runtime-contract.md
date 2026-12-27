# Runtime Contract — fk-cesis-mms

This repository builds the application image. The `fk-cesis` infrastructure repository owns deployed runtime configuration.

## Image

- Registry image: `ghcr.io/linards-kalvans/fk-cesis-mms`
- Dev tag: `dev`
- Production tag: `main`
- Immutable release tags: `<major>.<minor>`, for example `0.42`

The [Dockerfile](../Dockerfile#L14) uses the mutable `python:3.14-slim-trixie` tag
for both builder and runtime by default. CI pulls the base image on each build,
so rebuilding the same commit can pick up a different base image. CI scans the built final image before registry login/promotion and gates
fixable HIGH/CRITICAL vulnerabilities; unfixed findings remain in its reports.
Runtime has no pip/ensurepip, uv, mypy or ruff: dependency changes require a new
image. See [security evidence and handoff](archive/evidence/runtime-image-security-2026-11-03.md)
for the locally verified candidate, remaining risks and publication limitations.
Both web and qcluster must use the same accepted image digest for the reviewed native and local profiles. The [infrastructure template](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/ansible/roles/football_club_stack/templates/docker-compose.yml.j2#L290-L435) pins both processes. Check [release evidence](acceptance/m0-architecture-review.md#release-evidence-and-correction-to-finding-5) before assuming a published tag identifies the deployed image.

## Processes

The application needs two processes, the same PostgreSQL database through `DATABASE_URL`, matching keys and configuration, and shared access to the required storage within each instance.

| Service | Main command after preflight | Purpose |
| --- | --- | --- |
| `web` | `gunicorn fk_cesis_mms.wsgi:application --bind 0.0.0.0:8000 --workers 3 --access-logfile - --error-logfile -` | Serve Django. |
| `qcluster` | `python manage.py qcluster` | Run asynchronous django-q2 jobs through the database broker. |

For local and native billing the deployed template uses `python manage.py migrate --check` at startup. The controlled release handles actual migration with writers stopped. The worker depends on web health. Other profiles and local smoke can have different startup commands. Follow the [deployment owner](deployment.md) for profile-specific preflight and migration.

## Ports and health

- Container port: `8000`
- Healthcheck endpoint: `GET /healthz`
- Healthy response: HTTP 200 JSON body with `status=ok`

[Health](../apps/core/views.py) checks database reachability. Verify expected database identity, worker execution, storage, release and recovery state separately.

## Required mounted paths

| Container path | Purpose |
| --- | --- |
| `/app/uploads` | Public/media uploads managed by Django storage |
| `/app/private-uploads` | Private identity-document storage |

## Required environment variables

### Django

- `DJANGO_SECRET_KEY`
- `DJANGO_DEBUG=false`
- `SITE_URL`
- `DJANGO_ALLOWED_HOSTS`
- `DATABASE_URL`
- `TIME_ZONE` optional, defaults to `Europe/Riga`
- `DOCUMENT_UPLOAD_MAX_BYTES` optional, defaults to `8388608` (8 MiB); upper bound on identity-document upload size

### Database

- `POSTGRES_DB`
- `POSTGRES_USER`
- `POSTGRES_PASSWORD`

### OCR

- `OCR_PROVIDER_MODE=stub|tiny_idp`
- `TINY_IDP_API_URL`
- `TINY_IDP_API_KEY`
- `OCR_ENCRYPTION_KEY`

### Agreement platform

New agreements use `AGREEMENT_DOCUMENT_MODE=local` by default. Existing records keep their selected backend. Follow the [local PDF guide](local-agreement-pdfs.md). The following provider settings apply to the DocuSeal integration.

- `AGREEMENT_PROVIDER_MODE=disabled|stub|docuseal`
- `DOCUSEAL_API_URL`
- `DOCUSEAL_API_KEY`
- `DOCUSEAL_TEMPLATE_ID`
- `DOCUSEAL_WEBHOOK_SECRET`

### Native billing

Follow the [local deployment and activation procedure](local-billing.md) before selecting `LOCAL_BILLING_ENABLED=true`. This implies `W2_NATIVE_ONLY=true`. Explicitly disable operations, issuance, delivery and scheduled email for initial deployment. Native-only startup requires `INVOICE_PROVIDER_MODE=stub`, empty Invoice Ninja URL and API key, and `BILLING_AUTOSEND_ENABLED=false`. Keep the [TEST profile](w2-dev-integration.md) separate.

The [settings](../fk_cesis_mms/settings.py) default `W2_OPERATIONS_READY` and `W2_ISSUANCE_ENABLED` to the local billing flag. Omitting these overrides in a staged profile would enable both switches. Verify explicit values on web and worker. The [reviewed production profiles](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/native-billing-cutover.md#L20-L29) have these settings.

| Profile | `W2_OPERATIONS_READY` | `W2_ISSUANCE_ENABLED` | `W2_DELIVERY_ENABLED` | `LOCAL_INVOICE_AUTO_ENABLED` |
| --- | --- | --- | --- | --- |
| Staged | false | false | false | false |
| Staff issuance | true | true | false | false |
| Manual delivery | true | true | true | false |
| Scheduled delivery | true | true | true | true |

Scheduled delivery requires an authorised `LOCAL_INVOICE_AUTO_USER_ID` and applies to existing invoices only. Check `W2_FINANCIAL_PAUSED`, `W2_RECOVERY_REQUIRED` and database recovery holds independently. A profile change grants no authority to clear a recovery hold. Preserve the stable Django key, account binding and approved series. Follow [readiness](w2-readiness.md#first-live-cycle-gates) for activation decisions.

### Billing / Invoice Ninja

The following settings describe the legacy integration. Supply provider credentials only for authorised legacy use.

- `INVOICE_PROVIDER_MODE=stub|invoiceninja`
- `INVOICE_NINJA_API_URL`
- `INVOICE_NINJA_API_KEY`
- `INVOICE_NINJA_NUMBER_PREFIX`
- `BILLING_AUTOSEND_ENABLED`
- `BILLING_SEND_DUE_HOUR`
- `BILLING_PAYMENT_SYNC_HOUR`

### Email

- `EMAIL_BACKEND`
- `EMAIL_HOST`
- `EMAIL_PORT`
- `EMAIL_USE_TLS`
- `EMAIL_USE_SSL` optional, defaults to `false`; enables implicit-TLS (port 465) when set
- `EMAIL_TIMEOUT` optional, defaults to `30` (seconds)
- `EMAIL_HOST_USER`
- `EMAIL_HOST_PASSWORD`
- `DEFAULT_FROM_EMAIL`

Check the [sign-in preview behaviour](acceptance/m0-architecture-review.md#application-findings-to-carry-forward) before using any alternate backend. Keep debug and preview configurations isolated from public access.

### Admin bootstrap

- `DJANGO_SUPERUSER_EMAIL`
- `DJANGO_SUPERUSER_USERNAME`
- `DJANGO_SUPERUSER_PASSWORD`

### Audit

- `AUDIT_RETENTION_DAYS`
- `AUDIT_PRUNE_HOUR`

## Rollback contract

Where a tag-based configuration accepts `IMAGE_TAG=<major>.<minor>`, the pin selects an image only. For the reviewed native profiles use the recorded release digest. Check compatibility of schema, data, files, keys and queued work before selecting a previous image. Keep an interrupted deployment closed until verified. A migration or later write can require forward recovery or a coordinated restore and reconciliation. Never resume by switching to a floating tag. See [W2 recovery](w2-recovery.md) and [deployment ownership](deployment.md).

## Ownership

MMS owns the image and application checks. Infrastructure owns deployed configuration and release procedures. The backup operator supplies independent recovery evidence. See [the proposed second-club interfaces](superpowers/specs/2026-12-27-second-club-architecture.md#who-owns-what) for planned changes.
