"""Developer tests for staff-confirmed native TEST batches in the Admin Hub.

The batch is a *selection and revalidation* surface over the existing single
writer: the TEST series fence, the preview-state fingerprint, the row lock, the
number counter, the immutable evidence row and the issuance audit all belong to
``apps.billing.native_issuance`` and are covered by its own suite. What is owned
here is the Hub contract: the selection form, the read-only preview, the signed
selection token, per-row outcomes (issued / already issued / stale / skipped /
failed), and the gates.

``transaction=True`` mirrors a real autocommit request so a failed row rolls
back its own number allocation instead of poisoning an enclosing test
transaction.
"""

from __future__ import annotations

import datetime
import hashlib
import re
from decimal import Decimal
from html.parser import HTMLParser
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)

RIGA = ZoneInfo("Europe/Riga")
NOW = "2027-01-05T12:00:00"
MONTH = "2027-01"


def frozen(value: str = NOW):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.datetime.fromisoformat(value).replace(tzinfo=RIGA),
    )


class _Page(HTMLParser):
    """Inputs (last wins) plus checkbox value -> disabled."""

    def __init__(self):
        super().__init__()
        self.inputs: dict[str, str] = {}
        self.checkboxes: dict[str, bool] = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        name = attributes.get("name")
        if tag == "option" and "selected" in attributes:
            self.inputs["month"] = attributes.get("value", "")
        if tag != "input" or not name:
            return
        self.inputs[name] = attributes.get("value", "")
        if attributes.get("type") == "checkbox":
            self.checkboxes[attributes.get("value", "")] = "disabled" in attributes


def page(response) -> _Page:
    parsed = _Page()
    parsed.feed(response.content.decode())
    return parsed


def row(html: str, name: str) -> str:
    rows = re.findall(r"<tr\b[^>]*>.*?</tr>", html, re.I | re.S)
    return next((candidate for candidate in rows if name in candidate), "")


def preview_url() -> str:
    return str(reverse("admin_hub:native-batch-preview"))


def confirm_url() -> str:
    return str(reverse("admin_hub:native-batch-confirm"))


def preview(client, records, month: str = MONTH):
    response = client.get(
        preview_url(),
        {"month": month, "records": [str(record.pk) for record in records]},
    )
    assert response.status_code == 200
    parsed = page(response)
    assert parsed.inputs.get("preview_token")
    assert parsed.inputs.get("csrfmiddlewaretoken")
    return response, parsed.inputs


def confirm(client, data):
    return client.post(confirm_url(), data, follow=True)


def documents():
    from apps.billing.models import NativeInvoiceDocument

    return NativeInvoiceDocument.objects.order_by("billing_record_id")


@pytest.fixture(autouse=True)
def configured(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    return settings


@pytest.fixture
def staff_client(db):
    user = get_user_model().objects.create_superuser(username="batch_staff")
    client = Client(enforce_csrf_checks=True)
    # Session expiry is computed on login, so login uses the test clock too.
    with frozen():
        client.force_login(user)
    return client


@pytest.fixture
def plan(db):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name="Synthetic",
        season="2026/2027",
        annual_amount=Decimal("500"),
        installment_count=10,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )


@pytest.fixture
def records(plan):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    first = BillingRecord.objects.create(
        member=Member.objects.create(
            full_name="Rūdis Paraugs",
            guardian=make_guardian(
                full_name="Līga Parauga", email="synthetic@example.invalid"
            ),
        ),
        plan=plan,
        season=plan.season,
        base_amount=Decimal("1000"),
        discount_amount=Decimal("0"),
        final_amount=Decimal("1000"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month=MONTH,
        scheduled_installment_count=10,
    )
    made = [first]
    for index, status in ((2, "confirmed"), (3, "confirmed"), (4, "draft")):
        guardian = make_guardian(
            full_name=f"Guardian {index}", email=f"batch{index}@example.invalid"
        )
        member = Member.objects.create(
            full_name=f"Synthetic Child {index}", guardian=guardian
        )
        made.append(
            BillingRecord.objects.create(
                member=member,
                plan=plan,
                season=plan.season,
                base_amount=Decimal("500"),
                discount_amount=Decimal("0"),
                final_amount=Decimal("500"),
                payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
                status=status,
                first_billing_month=MONTH,
                scheduled_installment_count=10,
            )
        )
    return made


def test_selection_page_lists_records_and_month_control(staff_client, records):
    with frozen():
        response = staff_client.get(preview_url())
    assert response.status_code == 200
    parsed = page(response)
    assert parsed.inputs.get("month") == MONTH
    assert b'<select id="batch-month"' in response.content
    assert b'id="batch-all"' in response.content
    assert b'<option value="2027-02"' in response.content
    assert b'<option value="2027-03"' not in response.content
    assert b'<form method="post"' in response.content
    assert parsed.inputs["csrfmiddlewaretoken"]
    assert parsed.checkboxes[str(records[0].pk)] is False
    assert parsed.checkboxes[str(records[1].pk)] is False
    assert parsed.checkboxes[str(records[3].pk)] is True
    html = response.content.decode()
    for name in ("Rūdis Paraugs", "Synthetic Child 2", "Synthetic Child 4"):
        assert name in html


@pytest.mark.parametrize("local_billing_enabled", [False, True])
def test_batch_page_labels_match_billing_mode(
    configured, staff_client, records, local_billing_enabled
):
    configured.LOCAL_BILLING_ENABLED = local_billing_enabled
    configured.NATIVE_INVOICE_SERIES = "MMS-2027" if local_billing_enabled else "TEST-W2"
    configured.LOCAL_BILLING_IBAN = "LV80BANK0000000000000"
    with frozen():
        response = staff_client.get(preview_url())
    assert response.status_code == 200
    html = response.content.decode()
    if local_billing_enabled:
        assert '<h1 class="page-title">Rēķinu partija</h1>' in html
        assert 'Vietējā sērija <strong>MMS-2027</strong>' in html
        assert "nav nodokļu dokuments" not in html
    else:
        assert '<h1 class="page-title">Testa rēķinu partija</h1>' in html
        assert 'Vietējā TEST sērija <strong>TEST-W2</strong>' in html
        assert "nav nodokļu dokuments" in html


def test_selection_post_requires_csrf_and_exact_ids(staff_client, records):
    with frozen():
        selection = page(staff_client.get(preview_url()))
        data = {"month": MONTH, "selection": f"{records[0].pk},{records[1].pk}"}
        assert staff_client.post(preview_url(), data).status_code == 403
        data["csrfmiddlewaretoken"] = selection.inputs["csrfmiddlewaretoken"]
        data["selection_limit"] = selection.inputs["selection_limit"]
        response = staff_client.post(preview_url(), data)
        assert response.status_code == 200
        assert response.context["preview"].selected_count == 2
        for invalid in (
            dict(records=records[2].pk), dict(selection="3,,4"),
            dict(selection_limit="invalid"), dict(selection="1,2,3,4,5"),
        ):
            assert staff_client.post(preview_url(), {**data, **invalid}).status_code == 400
        assert not documents().exists()


def test_all_selected_before_deleted_row(staff_client, records):
    with frozen():
        records[3].delete()
        selection = page(staff_client.get(preview_url()))
        ids = ",".join(str(record.pk) for record in records[:3])
        records[2].delete()
        response = staff_client.post(
            preview_url(),
            {
                "month": MONTH,
                "selection": ids,
                "selection_limit": selection.inputs["selection_limit"],
                "csrfmiddlewaretoken": selection.inputs["csrfmiddlewaretoken"],
            },
        )
        assert response.status_code == 200
        batch = response.context["preview"]
        assert batch.issuable_count == 2
        assert batch.rows[-1].reason == "record_missing"
        assert not documents().exists()


def test_preview_shows_facts_and_writes_nothing(staff_client, records):
    from apps.billing.models import BillingRecord
    from apps.core.models import AuditEvent

    before = list(BillingRecord.objects.order_by("pk").values())
    audits = AuditEvent.objects.count()
    with frozen():
        response, _ = preview(staff_client, [records[0], records[1], records[3]])
    html = response.content.decode()
    for value in (
        "Rūdis Paraugs",
        "Synthetic Child 2",
        "Synthetic Child 4",
        MONTH,
        "10.01.2027",
        "preview_token",
        "csrfmiddlewaretoken",
    ):
        assert value in html
    assert re.search(r"(?<!\d)100[,.]00(?!\d)", row(html, "Rūdis Paraugs"))
    assert re.search(r"(?<!\d)50[,.]00(?!\d)", row(html, "Synthetic Child 2"))
    assert re.search(r"(?<!\d)150[,.]00(?!\d)", html)
    assert re.search(r"sagatav|neapstiprin|draft", row(html, "Synthetic Child 4"), re.I)
    assert not documents().exists()
    assert AuditEvent.objects.count() == audits
    assert list(BillingRecord.objects.order_by("pk").values()) == before


def test_confirmation_issues_each_selected_row_once(staff_client, records):
    from apps.billing.models import (
        BillingRecord,
        NativeInvoiceDeliveryAttempt,
    )
    from apps.core.models import AuditEvent

    before = list(BillingRecord.objects.order_by("pk").values())
    with frozen():
        _, data = preview(staff_client, [records[0], records[1], records[3]])
        response = confirm(staff_client, data)
    assert response.status_code == 200
    html = response.content.decode()
    for name in ("Rūdis Paraugs", "Synthetic Child 2", "Synthetic Child 4"):
        assert name in html
    for name in ("Rūdis Paraugs", "Synthetic Child 2"):
        assert re.search(r"izsnieg", row(html, name), re.I)
    assert re.search(r"izlaist|sagatav|neizsnieg", row(html, "Synthetic Child 4"), re.I)

    issued = list(documents())
    assert len(issued) == 2
    assert {document.billing_record_id for document in issued} == {
        records[0].pk,
        records[1].pk,
    }
    assert all(document.covered_month == MONTH for document in issued)
    assert all(document.series == "TEST-W2" for document in issued)
    assert len({document.number_display for document in issued}) == 2
    assert sum(document.amount for document in issued) == Decimal("150")
    assert not documents().filter(billing_record=records[2]).exists()
    assert not NativeInvoiceDeliveryAttempt.objects.exists()

    events = AuditEvent.objects.filter(action="native_invoice_issued")
    assert events.count() == 2
    for document in issued:
        assert (
            events.filter(
                target_type="nativeinvoicedocument", target_id=str(document.pk)
            ).count()
            == 1
        )
    assert list(BillingRecord.objects.order_by("pk").values()) == before


def test_replay_reports_already_issued_and_preserves_bytes(staff_client, records):
    from apps.core.models import AuditEvent

    with frozen():
        _, data = preview(staff_client, [records[0], records[1]])
        confirm(staff_client, data)
        originals = [
            (document.number_display, bytes(document.pdf_bytes), document.sha256)
            for document in documents()
        ]
        replay = confirm(staff_client, data)
    assert replay.status_code == 200
    html = replay.content.decode()
    for name in ("Rūdis Paraugs", "Synthetic Child 2"):
        assert re.search(r"jau|already", row(html, name), re.I)
    assert [
        (document.number_display, bytes(document.pdf_bytes), document.sha256)
        for document in documents()
    ] == originals
    assert AuditEvent.objects.filter(action="native_invoice_issued").count() == 2


def test_changed_record_is_stale_and_not_issued(staff_client, records):
    with frozen():
        _, data = preview(staff_client, [records[0], records[1]])
        records[0].final_amount = Decimal("900")
        records[0].save(update_fields=["final_amount"])
        response = confirm(staff_client, data)
    assert response.status_code in (200, 409, 422)
    html = response.content.decode()
    assert re.search(r"mainīj|stale|changed", row(html, "Rūdis Paraugs"), re.I)
    assert not documents().filter(billing_record=records[0]).exists()
    assert documents().filter(billing_record=records[1]).exists()


def test_render_failure_leaves_no_document_and_retry_succeeds(staff_client, records):
    from apps.billing.models import NativeInvoiceSequence

    with frozen():
        _, data = preview(staff_client, [records[0]])
        with patch(
            "apps.billing.native_issuance.render_pdf",
            side_effect=RuntimeError("synthetic failure"),
        ):
            failed = confirm(staff_client, data)
        assert failed.status_code == 200
        assert re.search(
            r"neizdev|failed|kļūd", row(failed.content.decode(), "Rūdis Paraugs"), re.I
        )
        assert not documents().filter(billing_record=records[0]).exists()
        assert not NativeInvoiceSequence.objects.filter(series="TEST-W2").exists()
        retry = confirm(staff_client, data)
    assert retry.status_code == 200
    assert documents().filter(billing_record=records[0], covered_month=MONTH).count() == 1


def test_confirmation_requires_permission_csrf_and_enabled_series(
    staff_client, records, settings
):
    with frozen():
        _, data = preview(staff_client, records[:2])
        assert staff_client.post(confirm_url(), {}).status_code == 403

        denied_user = get_user_model().objects.create_user(
            username="batch-no-issue", is_staff=True
        )
        denied = Client(enforce_csrf_checks=True)
        denied.force_login(denied_user)
        denied.cookies["csrftoken"] = staff_client.cookies["csrftoken"].value
        assert denied.post(confirm_url(), data).status_code in (403, 404)
        assert denied.get(preview_url()).status_code in (403, 404)

        settings.NATIVE_INVOICE_SERIES = ""
        assert staff_client.post(confirm_url(), data).status_code in (
            400,
            403,
            404,
            409,
            422,
        )
        assert staff_client.get(
            preview_url(), {"month": MONTH, "records": [records[0].pk]}
        ).status_code in (403, 404)
    assert not documents().exists()


def test_tampered_token_and_invalid_month_are_rejected(staff_client, records):
    with frozen():
        _, data = preview(staff_client, [records[0]])
        tampered = dict(data)
        tampered["preview_token"] = data["preview_token"][:-2] + "AA"
        assert staff_client.post(confirm_url(), tampered).status_code == 400
        invalid = staff_client.get(
            preview_url(), {"month": "2027-13", "records": [records[0].pk]}
        )
        assert invalid.status_code == 400
        partial = staff_client.get(preview_url(), {"month": MONTH})
        assert partial.status_code == 200
        assert page(partial).inputs.get("month") == MONTH
    assert not documents().exists()


def test_confirmation_uses_only_the_signed_selection(staff_client, records):
    with frozen():
        _, data = preview(staff_client, [records[0]])
        tampered = dict(data)
        tampered["records"] = [str(records[1].pk)]
        tampered["month"] = "2027-02"
        response = confirm(staff_client, tampered)
    assert response.status_code == 200
    assert [document.billing_record_id for document in documents()] == [records[0].pk]
    assert documents().get().covered_month == MONTH


def test_catch_up_previews_and_issues_each_eligible_month_once(staff_client, records):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    from apps.core.models import AuditEvent

    record = records[0]
    record.first_billing_month = "2026-11"
    record.save(update_fields=["first_billing_month"])

    with frozen():
        _, issued_before = preview(staff_client, [record], "2026-11")
        assert confirm(staff_client, issued_before).status_code == 200
        original = documents().get()
        selection = page(staff_client.get(preview_url()))
        response = staff_client.post(
            preview_url(),
            {
                "csrfmiddlewaretoken": selection.inputs["csrfmiddlewaretoken"],
                "month": "2026-11",
                "through_month": "2027-02",
                "records": [str(record.pk)],
            },
        )
        assert response.status_code == 200
        assert response.context["preview"].issuable_count == 2
        assert sum(total.amount for total in response.context["preview"].totals) == Decimal("200")
        assert list(documents()) == [original]
        assert AuditEvent.objects.filter(action="native_invoice_issued").count() == 1
        data = page(response).inputs
        assert data.get("preview_token")
        result = confirm(
            staff_client,
            {
                **data,
                "month": "2026-10",
                "through_month": "2027-03",
                "records": [str(records[1].pk)],
            },
        )
        replay = confirm(staff_client, data)

    assert result.status_code == replay.status_code == 200
    assert result.context["issued_count"] == 2
    assert result.context["already_count"] == 1
    assert result.context["skipped_count"] == 1
    assert replay.context["issued_count"] == 0
    assert replay.context["already_count"] == 3
    assert replay.context["skipped_count"] == 1
    issued = list(documents().order_by("covered_month"))
    assert [(document.billing_record_id, document.covered_month) for document in issued] == [
        (record.pk, "2026-11"),
        (record.pk, "2027-01"),
        (record.pk, "2027-02"),
    ]
    assert issued[0].number_display == original.number_display
    assert bytes(issued[0].pdf_bytes) == bytes(original.pdf_bytes)
    assert all(hashlib.sha256(document.pdf_bytes).hexdigest() == document.sha256 for document in issued)
    assert AuditEvent.objects.filter(action="native_invoice_issued").count() == 3
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_catch_up_stale_record_does_not_block_unchanged_record(staff_client, records):
    with frozen():
        response = staff_client.get(
            preview_url(),
            {
                "month": MONTH,
                "through_month": "2027-02",
                "records": [records[0].pk, records[1].pk],
            },
        )
        assert response.status_code == 200
        assert response.context["preview"].issuable_count == 4
        records[0].final_amount = Decimal("900")
        records[0].save(update_fields=["final_amount"])
        result = confirm(staff_client, page(response).inputs)

    assert result.status_code == 200
    assert result.context["stale_count"] == 2
    assert result.context["issued_count"] == 2
    assert list(documents().order_by("covered_month").values_list("billing_record_id", "covered_month")) == [
        (records[1].pk, MONTH),
        (records[1].pk, "2027-02"),
    ]


@pytest.mark.parametrize(
    ("month", "through_month"),
    [
        ("2027-01", "2026-12"),
        ("2027-01", "2027-13"),
        ("201６-12", "2027-01"),
        ("2026-12", "202６-12"),
        ("2027-01", "2027-03"),
        ("2026-02", "2027-02"),
    ],
)
def test_catch_up_rejects_invalid_range(staff_client, records, month, through_month):
    with frozen():
        response = staff_client.get(
            preview_url(),
            {"month": month, "through_month": through_month, "records": [records[0].pk]},
        )
    assert response.status_code == 400
    assert "preview_token" not in page(response).inputs
    assert not documents().exists()


def test_catch_up_accepts_twelve_months_at_riga_month_boundary(staff_client, records):
    with patch(
        "django.utils.timezone.now",
        return_value=datetime.datetime(2026, 12, 31, 22, 30, tzinfo=datetime.UTC),
    ):
        response = staff_client.get(
            preview_url(),
            {"month": "2026-03", "through_month": "2027-02", "records": [records[0].pk]},
        )
    assert response.status_code == 200
    assert response.context["preview"].issuable_count == 2
    assert page(response).inputs.get("preview_token")
    assert not documents().exists()


def test_preview_and_replay_describe_the_immutable_document(staff_client, records):
    """Issued evidence wins over live rows, in the preview and on replay."""
    from apps.billing.models import NativeInvoiceDocument

    with frozen():
        _, data = preview(staff_client, [records[0]])
        confirm(staff_client, data)
        original = NativeInvoiceDocument.objects.get()
        # The live record and member change after issuance; the evidence must
        # not follow them.
        records[0].final_amount = Decimal("900")
        records[0].status = "draft"
        records[0].save(update_fields=["final_amount", "status"])
        records[0].member.full_name = "Changed Child"
        records[0].member.save(update_fields=["full_name"])

        again, replay_data = preview(staff_client, [records[0]])
        replay = confirm(staff_client, replay_data)

    preview_html = again.content.decode()
    assert "Jau izsniegts" in row(preview_html, "Rūdis Paraugs")
    assert "Changed Child" not in row(preview_html, "Rūdis Paraugs")
    assert original.number_display in preview_html
    assert re.search(r"(?<!\d)100[,.]00(?!\d)", row(preview_html, "Rūdis Paraugs"))

    replay_html = replay.content.decode()
    assert re.search(r"jau|already", row(replay_html, "Rūdis Paraugs"), re.I)
    assert "Changed Child" not in row(replay_html, "Rūdis Paraugs")
    assert original.number_display in replay_html
    assert re.search(r"(?<!\d)100[,.]00(?!\d)", row(replay_html, "Rūdis Paraugs"))
    stored = NativeInvoiceDocument.objects.get()
    assert stored.pk == original.pk
    assert stored.amount == Decimal("100")
    assert stored.member_name == "Rūdis Paraugs"


def test_unsupported_currency_is_excluded_from_batch_totals(staff_client, records):
    """The register and reconciliation support EUR for ordinary TEST charges."""
    from apps.billing import native_batch
    from apps.billing.models import BillingRecord, MembershipPlan
    from apps.members.models import Member

    plan = MembershipPlan.objects.create(
        name="Synthetic USD",
        season="2026/2027",
        currency="USD",
        annual_amount=Decimal("500"),
        installment_count=10,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )
    usd = BillingRecord.objects.create(
        member=Member.objects.create(
            full_name="Synthetic Child 9",
            guardian=make_guardian(
                full_name="Guardian 9", email="batch9@example.invalid"
            ),
        ),
        plan=plan,
        season=plan.season,
        base_amount=Decimal("500"),
        discount_amount=Decimal("0"),
        final_amount=Decimal("500"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month=MONTH,
        scheduled_installment_count=10,
    )
    with frozen():
        built = native_batch.build_preview(
            month=MONTH,
            record_ids=[records[0].pk, usd.pk],
            series="TEST-W2",
        )
        response, _ = preview(staff_client, [records[0], usd])
    assert [(total.currency, total.amount) for total in built.totals] == [
        ("EUR", Decimal("100.00")),
    ]
    assert built.rows[1].reason == "invalid_record_amount_or_currency"
    html = response.content.decode()
    assert "100,00 €" in html
    assert "50,00 USD" not in html
    assert "Ieraksta summa vai valūta nav derīga." in html


def test_malformed_selection_is_rejected_without_a_crash(staff_client, records):
    with frozen():
        for raw in ("٢٠٢٧", "9" * 30, "abc", "-1", "0"):
            response = staff_client.get(
                preview_url(), {"month": MONTH, "records": [raw]}
            )
            assert response.status_code == 400, raw
    assert not documents().exists()


def test_unexpected_failure_log_carries_no_details(
    staff_client, records, caplog
):
    with frozen():
        _, data = preview(staff_client, [records[0]])
        with caplog.at_level("DEBUG"):
            with patch(
                "apps.billing.native_issuance.render_pdf",
                side_effect=RuntimeError("Rūdis Paraugs render input"),
            ):
                failed = confirm(staff_client, data)
    assert failed.status_code == 200
    assert re.search(r"neizdev", row(failed.content.decode(), "Rūdis Paraugs"), re.I)
    assert "Rūdis Paraugs render input" not in caplog.text
    assert "Rūdis Paraugs" not in caplog.text
    assert not documents().exists()


def test_previewed_issuable_row_becomes_stale_when_ineligible(staff_client, records):
    """A row previewed as issuable is stale, not skipped, once it is ineligible."""
    with frozen():
        _, data = preview(staff_client, [records[0], records[1]])
        records[1].status = "draft"
        records[1].save(update_fields=["status"])
        response = confirm(staff_client, data)
    assert response.status_code == 200
    html = response.content.decode()
    changed = row(html, "Synthetic Child 2")
    assert re.search(r"mainīj", changed, re.I)
    assert re.search(r"neapstiprināt|sagatav", changed, re.I)
    assert not re.search(r"izlaist", changed, re.I)
    assert documents().filter(billing_record=records[0]).exists()
    assert not documents().filter(billing_record=records[1]).exists()


def test_previewed_issuable_row_that_disappears_is_stale(staff_client, records):
    """A selected record missing at confirmation is stale, with its reason."""
    with frozen():
        _, data = preview(staff_client, [records[0], records[1]])
        missing_id = records[1].pk
        records[1].delete()
        response = confirm(staff_client, data)
    assert response.status_code == 200
    html = response.content.decode()
    missing = row(html, f"#{missing_id}")
    assert re.search(r"mainīj", missing, re.I)
    assert re.search(r"nav atrasts", missing, re.I)
    assert not re.search(r"izlaist", missing, re.I)
    assert documents().filter(billing_record=records[0]).exists()
    assert not documents().filter(billing_record_id=missing_id).exists()


def test_excluded_row_stays_skipped_while_became_ineligible_row_is_stale(
    staff_client, records
):
    """Skipped means 'still excluded'; stale means 'changed after preview'."""
    with frozen():
        _, data = preview(staff_client, [records[0], records[3]])
        records[0].status = "draft"
        records[0].save(update_fields=["status"])
        response = confirm(staff_client, data)
    assert response.status_code == 200
    html = response.content.decode()
    changed = row(html, "Rūdis Paraugs")
    excluded = row(html, "Synthetic Child 4")
    assert re.search(r"mainīj", changed, re.I)
    assert not re.search(r"izlaist", changed, re.I)
    assert re.search(r"izlaist", excluded, re.I)
    assert not re.search(r"mainīj", excluded, re.I)
    assert not documents().exists()


def test_writer_ineligibility_race_is_reported_stale_and_retryable(
    staff_client, records
):
    from apps.billing import native_issuance

    with frozen():
        _, data = preview(staff_client, [records[0]])
        with patch(
            "apps.billing.native_issuance.issue_native_invoice",
            side_effect=native_issuance.IneligibleInstallment("month_not_billable"),
        ):
            raced = confirm(staff_client, data)
        assert raced.status_code == 200
        race_row = row(raced.content.decode(), "Rūdis Paraugs")
        assert re.search(r"mainīj", race_row, re.I)
        assert re.search(r"grafik", race_row, re.I)
        assert not documents().exists()
        retry = confirm(staff_client, data)
    assert retry.status_code == 200
    assert documents().filter(billing_record=records[0], covered_month=MONTH).count() == 1


def test_result_download_link_serves_the_issued_pdf(staff_client, records):
    with frozen():
        _, data = preview(staff_client, [records[0]])
        result = confirm(staff_client, data)
        document = documents().get()
        download_url = str(
            reverse("billing:native-download", args=[document.pk])
        )
        assert download_url in result.content.decode()
        assert "Lejupielādēt PDF" in result.content.decode()
        repeat, _ = preview(staff_client, [records[0]])
        assert download_url in repeat.content.decode()
        assert "Lejupielādēt PDF" in repeat.content.decode()
        assert documents().count() == 1
        download = staff_client.get(download_url)
        replay = confirm(staff_client, data)
        assert download_url in replay.content.decode()
        replay_download = staff_client.get(download_url)
    assert download.status_code == 200
    assert download["Content-Type"] == "application/pdf"
    assert "no-store" in download.get("Cache-Control", "")
    assert download.content.startswith(b"%PDF-")
    assert hashlib.sha256(download.content).hexdigest() == document.sha256
    assert replay_download.content == download.content


def test_batch_touches_no_delivery_provider_or_queue_boundary(
    staff_client, records, monkeypatch
):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    from apps.integrations import invoice_platform

    def forbidden(*args, **kwargs):
        pytest.fail("batch issuance reached a delivery or provider boundary")

    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setattr("django.core.mail.get_connection", forbidden)
    monkeypatch.setattr("django_q.tasks.async_task", forbidden)
    for name in (
        "ensure_product",
        "ensure_client",
        "create_invoice",
        "email_invoice",
        "fetch_invoice_payment",
        "cancel_invoice",
        "archive_invoice",
    ):
        monkeypatch.setattr(invoice_platform, name, forbidden)
    with frozen():
        _, data = preview(staff_client, [records[0]])
        assert confirm(staff_client, data).status_code == 200
    assert documents().count() == 1
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_monthly_batch_replay_and_resume_after_interruption(configured, staff_client, records, monkeypatch):
    configured.LOCAL_BILLING_ENABLED = True
    configured.NATIVE_INVOICE_SERIES = "MMS-2027"
    configured.LOCAL_BILLING_IBAN = "LV80BANK0000000000000"
    monkeypatch.setattr("apps.billing.native_batch.BATCH_PDF_LIMIT", 2)
    for index, record in enumerate(records, start=1):
        record.member.personal_id = f"010100-{index:05d}"
        record.member.save(update_fields=["personal_id"])
    with frozen():
        # A skipped draft between eligible rows must not consume a PDF slot.
        selected = [records[0], records[3], records[1], records[2]]
        response, data = preview(staff_client, selected)
        assert response.context["preview"].issuable_count == 3
        assert "Apstiprināt un izsniegt 2 rēķinus" in response.content.decode()
        first = confirm(staff_client, data)
        assert first.context["issued_count"] == 2
        assert first.context["skipped_count"] == 1
        assert page(first).inputs["part"] == "2"
        assert confirm(staff_client, data).context["already_count"] == 2
        assert list(documents().values_list("billing_record_id", flat=True)) == [
            records[0].pk, records[1].pk,
        ]

        # A fresh preview after losing the response should offer only the remainder.
        resumed, remaining = preview(staff_client, selected)
        assert resumed.context["preview"].issuable_count == 1
        result = confirm(staff_client, remaining)
        assert result.context["issued_count"] == 1
        assert result.context["already_count"] == 2
        assert "preview_token" not in page(result).inputs
        assert list(documents().values_list("number", flat=True)) == [1, 2, 3]


def test_catch_up_large_selection_continues_without_reissuing(staff_client, records):
    for record in records[:3]:
        record.first_billing_month = "2026-03"
        record.save(update_fields=["first_billing_month"])
    with frozen():
        response = staff_client.get(
            preview_url(),
            {
                "month": "2026-03",
                "through_month": "2027-02",
                "records": [record.pk for record in records[:3]],
            },
        )
        assert response.context["preview"].issuable_count == 30
        data = page(response).inputs
        assert confirm(staff_client, dict(data, part="3")).status_code == 400
        assert not documents().exists()
        first = confirm(staff_client, data)
        assert first.context["issued_count"] == 20
        assert confirm(staff_client, data).context["already_count"] == 20
        continuation = page(first).inputs
        assert continuation["part"] == "2"
        assert continuation["preview_token"] == data["preview_token"]
        last = confirm(staff_client, continuation)
        assert last.context["issued_count"] == 10
        assert "preview_token" not in page(last).inputs
        assert documents().count() == 30


def test_catch_up_individual_issue_during_revalidation(staff_client, records):
    from itertools import chain, repeat
    from unittest.mock import DEFAULT

    from apps.billing import native_issuance

    with frozen():
        response = staff_client.get(
            preview_url(),
            {"month": MONTH, "through_month": "2027-02", "records": [records[0].pk]},
        )
        _, single = preview(staff_client, [records[0]])
        confirm(staff_client, single)
        original = documents().get()
        # The first evidence read preceded the other commit. Revalidation sees it.
        with patch.object(
            native_issuance,
            "issued_document",
            wraps=native_issuance.issued_document,
            side_effect=chain([None], repeat(DEFAULT)),
        ):
            result = confirm(staff_client, page(response).inputs)
        assert result.context["already_count"] == 1
        assert result.context["rows"][0].document_id == original.pk
        assert result.context["issued_count"] == 1
        assert documents().count() == 2
