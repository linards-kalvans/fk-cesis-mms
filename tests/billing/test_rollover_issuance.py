"""Calendar-year selection and the first concurrent allocations in a new series."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection, connections
from django.utils import timezone

from apps.billing import native_batch, native_issuance
from apps.billing.models import NativeInvoiceDocument, NativeInvoiceSequence
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
    state_hash,
)


@pytest.fixture
def annual(native_settings):
    native_settings.LOCAL_BILLING_ENABLED = True
    native_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    native_settings.NATIVE_INVOICE_SERIES = "FKC-2027"
    native_settings.NATIVE_INVOICE_ANNUAL_ROLLOVER = True
    return native_settings


def test_local_year_scope_and_fixed_compatibility(annual):
    with frozen("2026-12-31T23:59:59"):
        assert not native_issuance.configured_series()
    with frozen("2029-01-01T00:00:01"), timezone.override("UTC"):
        assert native_issuance.configured_series() == "FKC-2029"
        for year in (2027, 2028, 2029):
            assert native_issuance.series_allowed(f"FKC-{year}")
        for foreign in ("FKC-2026", "FKC-2030", "FKC-027", "FKC-X-2028", "TEST-DEV"):
            assert not native_issuance.series_allowed(foreign)
        annual.NATIVE_INVOICE_SERIES = "ABC-CLUB-2028"
        assert native_issuance.configured_series() == "ABC-CLUB-2029"
        annual.NATIVE_INVOICE_SERIES = "ABC"
        assert not native_issuance.configured_series()
        annual.NATIVE_INVOICE_ANNUAL_ROLLOVER = False
        assert native_issuance.configured_series() == "ABC"


def test_midnight_requires_new_preview_then_batch_keeps_coverage(annual, scenario, admin_user):
    scenario.member.personal_id = "010100-00000"
    scenario.member.save(update_fields=["personal_id"])
    scenario.first_billing_month = "2027-01"
    scenario.season = scenario.plan.season = "2027/2028"
    scenario.plan.save()
    scenario.save()
    month = "2027-11"
    with frozen("2027-12-31T23:59:59"):
        old, _ = issue(scenario, month="2027-10", series="FKC-2027", actor=admin_user)
        digest = state_hash(scenario, month, "FKC-2027")
    with frozen("2028-01-01T00:00:01"), timezone.override("UTC"):
        series = native_issuance.configured_series()
        with pytest.raises(native_issuance.StalePreview):
            issue(scenario, month=month, series=series, actor=admin_user, digest=digest)
        assert NativeInvoiceSequence.objects.get().last_number == 1
        assert NativeInvoiceDocument.objects.count() == 1
        batch = native_batch.build_preview(month=month, series=series, record_ids=[scenario.pk])
        selection = native_batch.load_preview(native_batch.sign_preview(batch))
        row, = native_batch.confirm_batch(selection=selection, actor=admin_user, series=series)
        document = NativeInvoiceDocument.objects.get(pk=row.document_id)
        assert document.number_display == "FKC-2028-0001"
        assert document.issue_date.isoformat() == "2028-01-01"
        assert document.covered_month == month
        replay, created = issue(scenario, month="2027-10", series=series, actor=admin_user, digest=digest)
        assert not created and replay.pk == old.pk and bytes(replay.pdf_bytes) == bytes(old.pdf_bytes)
        assert dict(NativeInvoiceSequence.objects.values_list("series", "last_number")) == {
            "FKC-2027": 1, "FKC-2028": 1,
        }


@pytest.mark.django_db(transaction=True)
def test_first_number_race_in_new_year(annual, scenario, admin_user):
    if connection.vendor != "postgresql":
        pytest.skip("requires independent PostgreSQL row locks")
    scenario.member.personal_id = "010100-00000"
    scenario.member.save(update_fields=["personal_id"])
    other = type(scenario).objects.get(pk=scenario.pk)
    from apps.members.models import Member

    other.member = Member.objects.create(
        guardian=scenario.member.guardian, full_name="Otrais Paraugs", personal_id="020200-00000"
    )
    other.pk = None
    other.save()
    barrier = Barrier(2, timeout=15)

    def allocate(record):
        try:
            series = native_issuance.configured_series()
            digest = state_hash(record, series=series)
            barrier.wait()
            doc, created = issue(record, digest=digest, series=series, actor=admin_user)
            assert created
            return doc.number_display
        finally:
            connections.close_all()

    with frozen("2028-01-01T00:00:01"), ThreadPoolExecutor(2) as pool:
        assert set(pool.map(allocate, [scenario, other])) == {"FKC-2028-0001", "FKC-2028-0002"}
    assert NativeInvoiceSequence.objects.get().last_number == 2


def test_rollover_rejects_counter_behind_existing_documents(annual, scenario, admin_user):
    with frozen("2028-01-03T10:00:00"):
        series = native_issuance.configured_series()
        NativeInvoiceSequence.objects.create(series=series, last_number=10)
        issued, _ = issue(scenario, series=series, actor=admin_user)
        assert issued.number_display == "FKC-2028-0011"
        NativeInvoiceSequence.objects.filter(series=series).update(last_number=1)
        with pytest.raises(native_issuance.IssuanceDisabled, match="invoice_sequence_conflict"):
            issue(scenario, month="2026-06", series=series, actor=admin_user)
        assert NativeInvoiceSequence.objects.get().last_number == 1
        assert NativeInvoiceDocument.objects.count() == 1


def test_year_changes_while_issuance_audit_is_written(annual, scenario, admin_user, monkeypatch):
    from datetime import date

    audit = native_issuance.record_audit_event

    def audit_at_midnight(**kwargs):
        event = audit(**kwargs)
        monkeypatch.setattr(native_issuance, "issuance_date", lambda: date(2028, 1, 1))
        return event

    monkeypatch.setattr(native_issuance, "record_audit_event", audit_at_midnight)
    with frozen("2027-12-31T23:59:59"), pytest.raises(native_issuance.StalePreview):
        issue(scenario, series="FKC-2027", actor=admin_user)
    assert not NativeInvoiceDocument.objects.exists()
    assert not NativeInvoiceSequence.objects.exists()
