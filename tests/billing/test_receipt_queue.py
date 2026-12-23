import pytest
from django.test import Client
from django.urls import reverse
from apps.billing import (
    native_reconciliation as ledger,
    receipt_classification as service,
)
from tests.billing.test_native_reconciliation import (
    SOURCE,
    configured as configured,
    scenario as scenario,
    staff as staff,
)

pytestmark = pytest.mark.django_db


def test_worklist_and_other_history(configured, scenario):
    _, _, actor = scenario

    def make(ref):
        return ledger.record_receipt(
            actor=actor,
            source=SOURCE,
            reference="fixture:" + ref,
            amount="10.00",
            currency="EUR",
            value_date="2026-05-12",
        )

    open_receipt, other = make("queue"), make("other")
    service.change(actor, {other.pk: 0}, "other")
    client = Client()
    client.force_login(actor)
    url = reverse("admin_hub:native-reconciliation")
    default = client.get(url).content.decode()
    assert f"?receipt={open_receipt.pk}" in default
    assert f"?receipt={other.pk}" not in default
    other_page = client.get(url, {"tab": "other"}).content.decode()
    assert f"?receipt={other.pk}" in other_page
    all_page = client.get(url, {"tab": "all"}).content.decode()
    assert f"?receipt={other.pk}" in all_page
    assert f"?receipt={open_receipt.pk}" in all_page
