import pytest

from apps.billing.receipt_matching import classify
from tests.billing.test_fidavista_statement_import import context as context


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("purpose", "kind"),
    [
        ("Ziedojums klubam", "other"),
        ("Sponsora maksājums", "other"),
        ("Treniņu maksa", "invoice"),
        ("Turnīra dalības maksa", "unknown"),
        ("Pārskaitījums", "unknown"),
        ("Ziedojums un treniņu maksa", "unknown"),
    ],
)
def test_purpose_rules(purpose, kind):
    assert classify("", purpose)["kind"] == kind


@pytest.mark.django_db
def test_family_statement(context):
    from apps.billing import native_statement_import as importer
    from apps.billing.models import NativePaymentReceipt
    from apps.billing.receipt_classification import describe, change
    from apps.members.models import Member
    from tests.support import make_guardian
    from tests.billing.test_fidavista_statement_import import (
        statement,
        transaction,
        preview,
    )

    guardian = make_guardian(full_name="Anna Kalna", email="anna@example.invalid")
    children = [
        Member.objects.create(guardian=guardian, full_name=name)
        for name in ("Jānis Kalns", "Ieva Kalna")
    ]

    def payment(index, purpose):
        return (
            transaction(f"120000000000000{index}")
            .replace("TEST-W2-001", purpose)
            .replace(
                "</TrxSet>",
                "<CPartySet><AccHolder><Name>ANNA KALNA</Name></AccHolder></CPartySet></TrxSet>",
            )
        )

    raw = statement(
        payment(1, "Pārskaitījums"),
        payment(2, "Treniņi Ieva Kalna"),
        payment(3, "Turnīrs"),
        payment(4, "Ziedojums"),
        payment(5, "Pašvaldības finansējums"),
        transaction("missing id"),
    )
    result = preview(context, raw)
    assert len(result.quarantines) == 1
    assert [r.match["kind"] for r in result.receipts] == [
        "unknown",
        "invoice",
        "unknown",
        "other",
        "other",
    ]
    assert result.receipts[0].match["members"] == [m.pk for m in children]
    assert result.receipts[1].match["members"] == [children[1].pk]
    assert not result.receipts[2].match["members"]
    importer.confirm_statement(actor=context, data=raw, token=result.token)
    receipt = NativePaymentReceipt.objects.first()
    assert "KALNA" not in repr(receipt.classifications.values())
    change(context, {receipt.pk: describe(receipt)["version"]}, "other")
    importer.confirm_statement(
        actor=context, data=raw, token=preview(context, raw).token
    )
    assert describe(receipt)["kind"] == "other"
    assert receipt.classifications.count() == 2
    assert (
        len(
            preview(
                context, statement(payment(6, "Turnīrs"), payment(6, "Ziedojums"))
            ).receipts
        )
        == 0
    )


@pytest.mark.django_db
def test_same_name_and_cross_family_never_suggest():
    from apps.members.models import Member
    from tests.support import make_guardian

    for index, name in enumerate(["Anna Kalna", "Anna Kalna", "Ieva Krūma"]):
        guardian = make_guardian(
            full_name=name, email=f"contact{index}@example.invalid"
        )
        Member.objects.create(full_name=f"Player Junior{index}", guardian=guardian)
    for payer, purpose in [
        ("Anna Kalna", "Treniņi"),
        ("Ieva Krūma", "Treniņi Player Junior1"),
    ]:
        result = classify(payer, purpose)
        assert not result["members"]
        assert result["kind"] == "unknown"
