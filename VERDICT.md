# W2 D3 repaired candidate — final local acceptance, 2026-12-13

Candidate **`17f4e2a11e62d23a62dc1cefa9b6ad775d0343f4`**, base `621d848801961524e8ccde48d317b5fa489ff882`, worktree `/data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery`. This replaces the earlier FAIL against `f19297a`, which is stale for this repaired candidate. All current executable criteria and the supplemental criterion 4 inspection pass for local synthetic delivery only. Sink acceptance does not mean delivery to a person.

## Environment and scope

Commands ran at the worktree root on the supplied disposable loopback PostgreSQL, exported through the existing `DATABASE_URL`; connection details are deliberately omitted. `uv run --no-sync` used the supplied `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`, as allowed by ACCEPTANCE.md. `W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell` was the supplied executable. Strict mode was enabled in every pytest command. The database identity check returned `database vendor: postgresql` and `PostgreSQL version: 180006`; no SQLite fallback was used.

`git diff --exit-code HEAD -- BRIEF.md ACCEPTANCE.md tests/acceptance` exited 0. SHA-256 of `tests/acceptance/w2_delivery/test_delivery.py` was `1ba16152dcd01fe2bc2da3296492b287076b7f640092b76cebc8de5c3b9f1f9f`, matching current ACCEPTANCE.md. The diff from base has no changes under `apps/accounts/migrations`, `apps/integrations`, `tests/acceptance/w2_native`, or `tests/acceptance/w2_example`. `makemigrations --check --dry-run` returned “No changes detected”. The sole worktree edit for this acceptance is this verdict.

## Per-criterion evidence

1. **PASS — journey and evidence.** Strict individual journey: 1 passed. It checks canonical PDF and digest, a single synthetic recipient/link, owner download and no-store, staff download, foreign/anonymous access, accepted outcome, redacted audits and unchanged billing snapshot.
2. **PASS — ordinary UI and permissions.** Strict individual browser/CSRF case: 1 passed. It renders the confirmation with pinned headless Chromium and verifies CSRF enforcement and denial without delivery permission.
3. **PASS — current ownership and integrity.** Strict individual case: 1 passed; undelivered access, reassignment, and hash tampering are covered.
4. **PASS — synthetic egress and repair.** Strict individual case: 1 passed; it blocks SMTP, socket connect and HTTP and checks gate, series, live/unverified recipient, invalid ports, forged input and synthetic destination. The focused delivery suite also checks invalid blank, zero and out-of-range ports, illegal host characters, inactive recipient, unconsumed proofs, changed address, accepted claimed-email proof and no attempt/outbox on invalid input. Independent account-binding probe below rejects a consumed claimed-email proof for a different account before intent/sink and accepts it once bound to the current account. Static inspection confirms `recipient_for` first requires an active current `.invalid` address and `recipient_verified` requires an existing consumed OTP matching that address or a consumed claimed-email token matching both address and account. `site_origin` uses Django HTTPS `URLValidator` and parsed-port restrictions. `prepare` validates both inside the durable reservation before creating an attempt. The gate defaults false; `send_test_message` has one product call site, directly creates the locmem backend, and existing attempts suppress repeat sends; no network fallback or automatic retry was found. Direct origin probe results appear below.
5. **PASS — failure and uncertainty.** Strict individual case: 2 passed. The sink sees committed intent; exception and uncertain return are distinct redacted outcomes and cannot be retried by repeated confirmation.
6. **PASS — concurrency.** Strict individual case: 1 passed, zero skips; it uses separate PostgreSQL connections and verifies one attempt and one synthetic message.
7. **PASS — W2 regression.** Strict combined W2 acceptance gate: 43 passed, zero skips. The visible new portal block says “Maksājuma statuss nav pārbaudīts” and contains no payment or overdue inference. Inspection of the candidate diff finds no provider integration changes or payment-record writes in the delivery path; criterion 1 also verifies the billing snapshot. This is a scoped acceptance inspection.

## Complete observed test output

Every command in this clean sequential run exited 0:

```text

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_journey_attachment_portal_and_audit
.                                                                        [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_journey_attachment_portal_and_audit
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_journey_attachment_portal_and_audit
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 5.53s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_admin_form_browser_csrf_and_permission
.                                                                        [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_admin_form_browser_csrf_and_permission
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_admin_form_browser_csrf_and_permission
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 5.29s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_owner_checked_on_every_request_and_hash
.                                                                        [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_owner_checked_on_every_request_and_hash
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_owner_checked_on_every_request_and_hash
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 5.37s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_gate_series_recipient_origin_and_egress
.                                                                        [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_gate_series_recipient_origin_and_egress
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_gate_series_recipient_origin_and_egress
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 5.57s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_failure_and_unknown_are_durable_and_not_retried
..                                                                       [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_failure_and_unknown_are_durable_and_not_retried[result0-failed]
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_failure_and_unknown_are_durable_and_not_retried[result0-failed]
tests/acceptance/w2_delivery/test_delivery.py::test_failure_and_unknown_are_durable_and_not_retried[0-unknown]
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
2 passed, 3 warnings in 6.31s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery/test_delivery.py::test_repeated_and_concurrent_confirmation_postgresql
.                                                                        [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_delivery/test_delivery.py::test_repeated_and_concurrent_confirmation_postgresql
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_delivery/test_delivery.py::test_repeated_and_concurrent_confirmation_postgresql
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 5.19s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_example tests/acceptance/w2_delivery
...........................................                              [100%]
=============================== warnings summary ===============================
tests/acceptance/w2_native/test_native_issuance.py::test_coverage_due_dates_and_snapshot[2026-05-09T12:00:00-2026-05-10.05.2026]
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/acceptance/w2_native/test_native_issuance.py: 14 warnings
tests/acceptance/w2_delivery/test_delivery.py: 7 warnings
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
43 passed, 22 warnings in 48.30s
exit=0

$ W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/billing/test_native_delivery.py
..............................................                           [100%]
=============================== warnings summary ===============================
../../../fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

tests/billing/test_native_delivery.py: 40 warnings
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
46 passed, 41 warnings in 27.81s
exit=0

$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
exit=0
```

The first exploratory run briefly overlapped another pytest invocation using the same disposable test database and the browser case reported a database teardown warning. That run was stopped; all evidence above comes from the subsequent clean sequential run. The separate independent probe's first collection attempt outside `tests/` lacked `DJANGO_SETTINGS_MODULE` and failed before executing tests; setting it explicitly produced the passing result below. Neither preliminary attempt is counted as acceptance evidence.

## Independent repair probes

The following direct invocation made no database change or sink call:

```text
$ uv run --no-sync python manage.py shell -c 'from django.test import override_settings; from apps.billing.native_delivery import site_origin, DeliveryRejected; urls=["https://club.example.invalid:abc", "https://club.example.invalid:", "https://club.example.invalid:0", "https://club.example.invalid:65536", "https://bad|host", "https://club.example.invalid:8443"]; exec("for url in urls:\n with override_settings(SITE_URL=url):\n  try: print(url, site_origin())\n  except DeliveryRejected as e: print(url, e.code)")'
49 objects imported automatically (use -v 2 for details).

https://club.example.invalid:abc site_url_invalid
https://club.example.invalid: site_url_invalid
https://club.example.invalid:0 site_url_invalid
https://club.example.invalid:65536 site_url_invalid
https://bad|host site_url_invalid
https://club.example.invalid:8443 https://club.example.invalid:8443
```

The account-binding probe used the existing synthetic scenario in the disposable pytest database and mocked the sink; its complete test and output are:

```python
from datetime import timedelta
from unittest.mock import patch
import pytest
from django.utils import timezone
from apps.accounts.models import EmailVerificationCode, MagicLinkToken, ParentAccount
from apps.billing.models import NativeInvoiceDeliveryAttempt
from tests.billing.test_native_delivery import make_document, confirm

pytest_plugins = ('tests.billing.test_native_delivery',)
pytestmark = pytest.mark.django_db(transaction=True)

def test_claimed_proof_must_bind_current_account(scenario, staff_client):
    doc = make_document(scenario)
    account = scenario.member.guardian.parent_account
    EmailVerificationCode.objects.filter(email__iexact=account.email).delete()
    other = ParentAccount.objects.create(email='other-independent@example.invalid', phone='')
    token = MagicLinkToken.objects.create(account=other, claimed_email=account.email, token_hash='independent-proof', expires_at=timezone.now()+timedelta(minutes=5), used_at=timezone.now())
    with patch('apps.billing.native_delivery.send_test_message') as sink:
        assert confirm(staff_client, doc).status_code == 422
        assert not NativeInvoiceDeliveryAttempt.objects.filter(document=doc).exists()
        sink.assert_not_called()
    token.account = account
    token.save(update_fields=['account'])
    with patch('apps.billing.native_delivery.send_test_message', return_value=1) as sink:
        assert confirm(staff_client, doc).status_code == 302
        assert NativeInvoiceDeliveryAttempt.objects.filter(document=doc, status='accepted').count() == 1
        sink.assert_called_once()
```

```text
$ DJANGO_SETTINGS_MODULE=fk_cesis_mms.settings W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q -c pyproject.toml /tmp/test_w2_independent_reaccept.py
.                                                                        [100%]
=============================== warnings summary ===============================
../../../fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/weasyprint/text/ffi.py:528: DeprecationWarning: HarfBuzz-Subset will be required by future versions of WeasyPrint. Please install this library with your package manager.
    warnings.warn(

::test_claimed_proof_must_bind_current_account
  /data/applications/home/linards/projects/fk-cesis-mms/.venv/lib/python3.14/site-packages/django/core/handlers/base.py:62: UserWarning: No directory at: /data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery/staticfiles/
    mw_instance = middleware(adapted_handler)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 2 warnings in 4.36s
exit=0
```

## Review and limits

The user supplied security clearance and DeepSeek static approval for the earlier `f19297a` local-test candidate; no new independent security or static review of repaired `17f4e2a` was supplied, so none is claimed here. The lead reported a prior 4072-pass full combined run before the narrow fix and is separately running the exact final combined suite; neither is represented as an independently observed completed gate here. This verdict covers the requested W2 acceptance and scope checks only. No account migration, provider invocation, live message, production change, primary checkout edit, merge or deployment was performed. Verdict is saved for the lead to commit.

OVERALL: PASS
