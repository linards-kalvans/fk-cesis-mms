"""POST scope must not disclose whether a hidden reconciliation target exists."""

import pytest

from apps.billing.models import NativeInvoiceDocument

from .conftest import (
    PERMISSIONS,
    REFERENCE,
    SECOND_SOURCE,
    SOURCE,
    SUCCESS,
    allocate,
    allocation_payload,
    endpoint,
    ledger,
    new_staff,
    record,
    reversal_payload,
    signed,
    state,
)
from .test_ledger import mark_ineligible

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db

MISSING_PK = 1_000_000_000
DOCUMENT_SCOPE_CASES = (
    "non-test",
    "different-series",
    "provider_installment",
    "ambiguous-provider",
)


def submit(client, data):
    # A GET of a hidden receipt can fail first. Always send the actual POST,
    # with a valid CSRF cookie and token and no redirect following.
    return client.post(
        endpoint(), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, **data}
    )


def reject_without_write(client, requests):
    before = state()
    responses = {label: submit(client, data) for label, data in requests.items()}
    assert state() == before
    return responses


def assert_generic_404(responses):
    # Include the bytes in the failure report so differences in error codes
    # are visible even when both responses already have status 404.
    actual = {
        label: (response.status_code, response.content)
        for label, response in responses.items()
    }
    assert {status for status, _ in actual.values()} == {404}, actual
    assert len({body for _, body in actual.values()}) == 1, actual


def prepare(admin, receipt, document, operation):
    if operation == "allocate":
        return allocation_payload(receipt, (document, "10.00")), None
    allocation = allocate(admin, receipt, (document, "10.00")).get()
    return reversal_payload(receipt, allocation), allocation


@pytest.mark.parametrize("operation", ["allocate", "reverse"])
def test_removed_source_matches_missing_receipt_on_preview_and_confirm(
    d5_scope_documents, settings, operation
):
    _, admin, _, (doc,) = d5_scope_documents(1)
    _, client = new_staff(
        "d5-source-writer", PERMISSIONS[1 if operation == "allocate" else 2]
    )
    removed = record(admin, source=SECOND_SOURCE)
    preview, allocation = prepare(admin, removed, doc, operation)
    _, confirmation = signed(client, preview, removed)

    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic account"}
    responses = reject_without_write(
        client, {"removed preview": preview, "removed confirm": confirmation}
    )

    # Remove only the synthetic fixtures to compare the same valid, signed
    # request against an absent target. The Hub never deletes ledger evidence.
    if allocation is not None:
        allocation.delete()
    removed.delete()
    responses.update(
        reject_without_write(
            client, {"missing preview": preview, "missing confirm": confirmation}
        )
    )
    assert_generic_404(responses)


@pytest.mark.parametrize("already_reversed", [False, True], ids=["active", "reversed"])
def test_foreign_allocation_matches_missing_for_preview_and_confirm(
    d5_scope_documents, already_reversed
):
    _, admin, _, (doc,) = d5_scope_documents(1)
    _, client = new_staff("d5-foreign-reverser", PERMISSIONS[2])
    local = record(admin)
    foreign = record(admin, reference=REFERENCE + "-foreign")
    control = record(admin, reference=REFERENCE + "-missing-allocation-control")
    preview, allocation = prepare(admin, local, doc, "reverse")
    _, confirmation = signed(client, preview, local)
    missing_preview, missing = prepare(admin, control, doc, "reverse")
    _, missing_confirmation = signed(client, missing_preview, control)
    missing.delete()

    if already_reversed:
        assert submit(client, confirmation).status_code in SUCCESS
    # Simulate ownership changing after preview without altering the token.
    ledger()[1].objects.filter(pk=allocation.pk).update(receipt=foreign)
    assert_generic_404(
        reject_without_write(
            client,
            {
                "missing allocation preview": missing_preview,
                "missing allocation confirm": missing_confirmation,
                "foreign allocation preview": preview,
                "foreign allocation confirm": confirmation,
            },
        )
    )


def move_document_out_of_scope(doc, case):
    if case in ("non-test", "different-series"):
        series = "LIVE-POST-SENTINEL" if case == "non-test" else "TEST-OTHER-SERIES"
        NativeInvoiceDocument.objects.filter(pk=doc.pk).update(series=series)
    elif case == "provider_installment":
        mark_ineligible(doc, case)
    else:
        billing_record = doc.billing_record
        billing_record.payment_error_code = "d5_synthetic_provider_status_unavailable"
        billing_record.save(update_fields=["payment_error_code"])


@pytest.mark.parametrize("case", DOCUMENT_SCOPE_CASES)
def test_allocation_post_excludes_hidden_documents_before_business_errors(d5_scope_documents, case):
    _, admin, _, (allowed, hidden, missing) = d5_scope_documents(3)
    _, client = new_staff("d5-document-allocator", PERMISSIONS[1])
    receipt = record(admin)
    missing_preview = allocation_payload(receipt, (missing, "10.00"))
    hidden_preview = allocation_payload(receipt, (hidden, "10.00"))
    _, missing_confirmation = signed(client, missing_preview, receipt)
    _, hidden_confirmation = signed(client, hidden_preview, receipt)
    missing.delete()
    move_document_out_of_scope(hidden, case)

    assert_generic_404(
        reject_without_write(
            client,
            {
                "missing invoice preview": missing_preview,
                "missing invoice confirm": missing_confirmation,
                "hidden invoice preview": hidden_preview,
                "hidden invoice confirm": hidden_confirmation,
                "mixed split preview": allocation_payload(
                    receipt, (allowed, "101.00"), (hidden, "1.00")
                ),
            },
        )
    )


@pytest.mark.parametrize("case", DOCUMENT_SCOPE_CASES)
def test_reversal_post_checks_document_scope_before_allocation_state(d5_scope_documents, case):
    _, admin, _, (allowed, hidden) = d5_scope_documents(2)
    _, client = new_staff("d5-document-reverser", PERMISSIONS[2])
    active = record(admin)
    reversed_receipt = record(admin, reference=REFERENCE + "-already-reversed")
    control = record(admin, reference=REFERENCE + "-missing-invoice-control")
    active_preview, _ = prepare(admin, active, hidden, "reverse")
    reversed_preview, _ = prepare(admin, reversed_receipt, hidden, "reverse")
    missing_preview, missing = prepare(admin, control, allowed, "reverse")
    _, active_confirmation = signed(client, active_preview, active)
    _, reversed_confirmation = signed(client, reversed_preview, reversed_receipt)
    _, missing_confirmation = signed(client, missing_preview, control)
    missing.delete()

    assert submit(client, reversed_confirmation).status_code in SUCCESS
    move_document_out_of_scope(hidden, case)

    assert_generic_404(
        reject_without_write(
            client,
            {
                "missing allocation preview": missing_preview,
                "missing allocation confirm": missing_confirmation,
                "hidden active allocation preview": active_preview,
                "hidden active allocation confirm": active_confirmation,
                "hidden reversed allocation preview": reversed_preview,
                "hidden reversed allocation confirm": reversed_confirmation,
            },
        )
    )


def test_one_generic_404_across_post_scope_lookups(d5_scope_documents):
    _, admin, _, (doc,) = d5_scope_documents(1)
    _, allocator = new_staff("d5-404-allocator", PERMISSIONS[1])
    _, reverser = new_staff("d5-404-reverser", PERMISSIONS[2])
    receipt = record(admin)
    allocation = allocate(admin, receipt, (doc, "10.00")).get()
    alloc = allocation_payload(receipt, (doc, "10.00"))
    rev = reversal_payload(receipt, allocation)
    assert_generic_404(
        {
            **reject_without_write(
                allocator,
                {
                    "allocation receipt missing": {**alloc, "receipt": MISSING_PK},
                    "allocation invoice missing": {**alloc, "document": [MISSING_PK]},
                },
            ),
            **reject_without_write(
                reverser,
                {
                    "reversal receipt missing": {**rev, "receipt": MISSING_PK},
                    "reversal allocation missing": {**rev, "allocation": MISSING_PK},
                },
            ),
        }
    )


def test_in_scope_writers_keep_business_refusals_and_successful_confirms(d5_scope_documents):
    _, admin, _, (doc,) = d5_scope_documents(1)
    _, allocator = new_staff("d5-business-allocator", PERMISSIONS[1])
    _, reverser = new_staff("d5-business-reverser", PERMISSIONS[2])
    receipt = record(admin)
    too_much = reject_without_write(
        allocator, {"in-scope overage": allocation_payload(receipt, (doc, "101.00"))}
    )["in-scope overage"]
    assert (too_much.status_code, too_much.content) == (
        409,
        b"insufficient_outstanding",
    )

    allocation = allocate(allocator, receipt, (doc, "10.00")).get()
    preview = reversal_payload(receipt, allocation)
    _, confirmation = signed(reverser, preview, receipt)
    assert submit(reverser, confirmation).status_code in SUCCESS
    assert ledger()[2].objects.filter(allocation=allocation).count() == 1

    repeated = reject_without_write(reverser, {"in-scope reversed": preview})[
        "in-scope reversed"
    ]
    assert (repeated.status_code, repeated.content) == (
        409,
        b"allocation_already_reversed",
    )

    # Write permissions stay distinct even though both actors can read.
    assert reject_without_write(
        reverser, {"reverser allocation": allocation_payload(receipt, (doc, "1.00"))}
    )["reverser allocation"].status_code in (403, 404)
    assert reject_without_write(allocator, {"allocator reversal": preview})[
        "allocator reversal"
    ].status_code in (403, 404)
