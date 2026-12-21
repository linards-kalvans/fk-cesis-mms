"""Network-disabled D9 container probes. No production task or scheduler registration."""

import os
from concurrent.futures import ThreadPoolExecutor
import time
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django_q.tasks import async_task, fetch

from apps.billing import native_delivery as delivery
from apps.billing.models import NativeInvoiceDocument, NativeInvoiceSequence, RecoveryHold
from tests.acceptance.w2_native.test_native_issuance import Form, url, frozen
from .scenario import (
    NOW,
    SYNTHETIC_SETTINGS,
    _allocate,
    _seed_records,
    ledger,
    corrections,
)


def crash_after_acceptance(pk):
    # This is an injected TEST failure, not a new native queue entry point.
    assert settings.SETTINGS_MODULE == "tests.acceptance.w2_d9.runtime_settings"
    actor = get_user_model().objects.get(username="w2-d9-staff")

    def crash(*args, **kwargs):
        Path("/tmp/interrupted").write_text(str(os.getpid()))
        os._exit(79)

    with patch.object(delivery, "_settle", crash), frozen(NOW):
        delivery.deliver(NativeInvoiceDocument.objects.get(pk=pk), actor=actor)
    return os.getpid()


def mail():
    return list(Path(settings.W2_TEST_MAIL_DIRECTORY).glob("*.eml"))


def probe():
    assert not settings.INVOICE_NINJA_API_KEY and not settings.INVOICE_NINJA_API_URL
    assert settings.W2_NATIVE_ONLY and not settings.Q_CLUSTER["sync"]
    origin = "http://127.0.0.1:8000"
    assert requests.get(origin + "/healthz", timeout=10).ok
    with frozen(NOW):
        actor, client, records, *_ = _seed_records()
    session = requests.Session()
    session.cookies.set("sessionid", client.cookies["sessionid"].value)

    def form(path, **params):
        page = session.get(origin + path, params=params, timeout=15)
        assert page.status_code == 200
        parsed = Form()
        parsed.feed(page.text)
        assert parsed.inputs["csrfmiddlewaretoken"]
        return parsed.inputs

    def post(path, fields, status=302):
        response = session.post(
            origin + path, data=fields, allow_redirects=False, timeout=20
        )
        assert response.status_code == status, (path, response.status_code)
        return response

    record = records[0]
    fields = form(url("preview", record.pk), month="2026-05")

    def confirm():
        return requests.post(
            origin + url("confirm", record.pk),
            cookies=session.cookies.get_dict(),
            data=fields,
            headers={"X-D9-Race": "confirm"},
            allow_redirects=False,
            timeout=30,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(confirm) for _ in range(2)]
        confirmed = [future.result() for future in results]
    assert all(result.status_code == 302 for result in confirmed)
    assert len({result.headers["Location"] for result in confirmed}) == 1
    response = post(url("confirm", record.pk), fields)
    assert response.headers["Location"] == confirmed[0].headers["Location"]
    doc = NativeInvoiceDocument.objects.get()
    assert NativeInvoiceSequence.objects.get(series=doc.series).last_number == doc.number == 1
    assert session.get(
        origin + response.headers["Location"], timeout=10
    ).content == bytes(doc.pdf_bytes)
    path = url("delivery", doc.pk)
    fields = form(path)
    for _ in range(2):
        post(path, fields)
    assert len(mail()) == 1 and doc.delivery_attempt.status == "accepted"
    message = BytesParser(policy=policy.default).parsebytes(mail()[0].read_bytes())
    (attachment,) = message.iter_attachments()
    assert attachment.get_payload(decode=True) == bytes(doc.pdf_bytes)
    with (
        override_settings(**SYNTHETIC_SETTINGS),
        override_settings(
            NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES={"fixture:cash": "Synthetic"}
        ),
        frozen(NOW),
    ):
        payment = ledger.record_receipt(
            actor=actor,
            source="fixture:cash",
            reference="fixture:fin11",
            amount="100.00",
            currency="EUR",
            value_date="2026-05-09",
        )
        _allocate(actor, payment, [doc], ["100.00"])
        assert doc.amount == payment.amount == 100 and corrections.outstanding(doc) == 0
    for task, args in [
        ("push_billing_record", (record.pk,)),
        ("send_due_invoices", ()),
        ("sync_billing_payments", ()),
        ("cancel_invoice_job", (1,)),
        ("create_credit_note_job", (1,)),
        ("archive_invoice_job", (1,)),
        ("sync_billing_record_payments", (record.pk,)),
    ]:
        result = fetch(async_task("apps.integrations.tasks." + task, *args), wait=30000)
        assert result and result.success
    record.refresh_from_db()
    assert not record.external_status and len(mail()) == 1
    print("FIN-11 web, worker, PDF, single MIME, EUR 100 paid and zero outstanding")
    fields = form(url("preview", record.pk), month="2026-04")
    post(url("confirm", record.pk), fields)
    other = NativeInvoiceDocument.objects.exclude(pk=doc.pk).get()
    async_task(crash_after_acceptance, other.pk)
    for _ in range(200):
        if len(mail()) == 2:
            break
        time.sleep(0.1)
    assert len(mail()) == 2
    # The replacement worker replays the operation. The committed reservation wins.
    replay = fetch(async_task(crash_after_acceptance, other.pk), wait=30000)
    assert replay and replay.success and replay.result != os.getpid()
    assert int(Path("/tmp/interrupted").read_text()) != replay.result
    assert other.delivery_attempt.status == "pending" and len(mail()) == 2
    fields = form(url("preview", records[1].pk), month="2026-05")
    RecoveryHold.objects.create()
    post(url("confirm", records[1].pk), fields, 409)
    assert NativeInvoiceDocument.objects.count() == 2
    assert (
        fetch(
            async_task("apps.billing.controls.blocked_reason", "delivery"), wait=30000
        ).result
        == "recovery_required"
    )
    print(
        "Worker interrupted after sink acceptance, pending retained, no resend. Web and worker observed hold."
    )


def verify_later_activity():
    """Compare the independent sink copy and restored financial rows."""
    import hashlib

    from apps.billing.models import (
        NativeInvoiceDeliveryAttempt,
        NativePaymentAllocation,
    )
    from apps.billing.controls import blocked_reason

    assert RecoveryHold.objects.exists() and blocked_reason() == "recovery_required"
    late = NativeInvoiceDocument.objects.filter(covered_month="2026-06").order_by(
        "number"
    )
    paid, uncertain = late
    assert (paid.number, uncertain.number) == (5, 6)
    allocation = NativePaymentAllocation.objects.get(document=paid)
    assert allocation.receipt.amount == allocation.amount == 40
    assert corrections.outstanding(paid) == 40
    assert (
        NativeInvoiceDeliveryAttempt.objects.get(document=uncertain).status == "unknown"
    )
    assert paid.delivery_attempt.status == "accepted"
    (captured,) = Path("/tmp/external").glob("*.eml")
    message = BytesParser(policy=policy.default).parsebytes(captured.read_bytes())
    (attachment,) = message.iter_attachments()
    assert (
        hashlib.sha256(attachment.get_payload(decode=True)).hexdigest() == paid.sha256
    )
    assert not mail()
    print(
        "Later numbers, allocation and sink attachment match. Unknown send requires review."
    )


def held_restart():
    from django.test import Client
    from django.core.management import call_command

    assert RecoveryHold.objects.exists() and not settings.W2_RECOVERY_REQUIRED
    assert not mail()
    actor = get_user_model().objects.get(username="w2-d9-staff")
    client = Client()
    client.force_login(actor)
    session = requests.Session()
    session.cookies.set("sessionid", client.cookies["sessionid"].value)
    origin = "http://127.0.0.1:8000"
    record_id = NativeInvoiceDocument.objects.get(number=3).billing_record_id
    page = session.get(
        origin + url("preview", record_id), params={"month": "2026-06"}, timeout=15
    )
    assert page.status_code == 200
    parsed = Form()
    parsed.feed(page.text)
    result = session.post(
        origin + url("confirm", record_id), data=parsed.inputs, timeout=15
    )
    assert result.status_code == 409 and "Pēc atjaunošanas" in result.content.decode()
    assert (
        fetch(
            async_task("apps.billing.controls.blocked_reason", "delivery"), wait=30000
        ).result
        == "recovery_required"
    )
    assert not mail() and NativeInvoiceDocument.objects.count() == 4
    call_command("w2_recovery", "status")
    print(
        "Restored HTTP confirmation and running worker both observed the database hold"
    )


def upgrade_fixture():
    from apps.billing.models import BillingInvoice, BillingRecord, MembershipPlan
    from apps.members.models import Member
    from tests.support import make_guardian
    from django.utils.timezone import now
    import pymupdf
    import hashlib

    plan = MembershipPlan.objects.create(name="Prior", season="2025", annual_amount=100)
    owner = make_guardian(full_name="Prior synthetic", email="prior@example.invalid")
    with frozen(NOW):
        for sequence, state in enumerate(["synced", "pending", ""]):
            member = Member.objects.create(
                full_name=f"Prior {sequence}", guardian=owner
            )
            record = BillingRecord.objects.create(
                member=member,
                plan=plan,
                season=plan.season,
                base_amount=100,
                final_amount=100,
                status="confirmed",
                external_status=state,
            )
            BillingInvoice.objects.create(
                billing_record=record,
                sequence=1,
                due_date="2025-03-20",
                amount=100,
                external_status=state,
                external_invoice_id="fixture-sent" if sequence == 0 else "",
                sent_at=now() if sequence == 0 else None,
                balance=100 if sequence == 0 else None,
            )
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 100), "Synthetic legacy evidence EUR 100")
        original = pdf.tobytes()
    Path("private-uploads/prior.pdf").write_bytes(original)
    Path("/tmp/prior.sha256").write_text(hashlib.sha256(original).hexdigest())


def check_upgrade():
    from apps.billing.models import BillingRecord
    from apps.billing.native_issuance import installment_obligations
    import hashlib

    sent, unknown, local = BillingRecord.objects.filter(plan__name="Prior").order_by(
        "pk"
    )
    assert sent.invoices.get().balance == 100 and sent.invoices.get().sent_at
    assert not installment_obligations(sent) and not installment_obligations(unknown)
    assert installment_obligations(local) == {"2025-03": 100}
    assert (
        hashlib.sha256(Path("private-uploads/prior.pdf").read_bytes()).hexdigest()
        == Path("/tmp/prior.sha256").read_text()
    )
    assert not NativeInvoiceDocument.objects.exists()
