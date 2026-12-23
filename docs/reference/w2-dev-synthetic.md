# Persistent TEST-DEV synthetic billing exercise

Run this procedure on the designated synthetic TEST database and its private volume. Follow the [recovery procedure](../w2-recovery.md) for restored data and the TEST startup checks before opening operations. Provision synthetic staff using the [role matrix](w2-dev-roles.md). Keep the payment evidence and termination maps as empty objects at first. The register quarantine list stays empty. Create an operator-owned private manifest of the setup run and store it with the synthetic backup. Restrict its file to mode 0600. Keep database identifiers, tokens, account values and outputs in private storage.

## Prepare the families

This shell recipe creates two verified families and a dedicated confirmed installment record for each. Run it once in the designated environment using `python manage.py shell` and paste it into the private session. Use a first billing month eligible for issuance in the test window. The example uses May 2026 and a 2026/2027 plan. Keep the three installment months, signed agreement and confirmed record aligned if adapting the window. The fixture has a local signed record for billing coverage. Use the usual agreement signing workflow when testing signed PDF artifacts.

```python
from decimal import Decimal
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from apps.accounts.models import ParentAccount
from apps.accounts.services import issue_one_time_code, verify_one_time_code
from apps.agreements.models import Agreement
from apps.billing.models import BillingRecord, MembershipPlan
from apps.members.models import Guardian, Member
from apps.registrations.models import RegistrationApplication

assert settings.W2_NATIVE_ONLY and settings.NATIVE_INVOICE_SERIES == "TEST-DEV"
assert settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES == {}
assert settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES == {}
plan_name = "TEST-DEV example plan"
families = {
    "w2-dev-family-a@example.invalid": ("TEST Child A", Decimal("60"), "240"),
    "w2-dev-family-b@example.invalid": ("TEST Child B", Decimal("300"), "0"),
}
records = {}
with transaction.atomic():
    if ParentAccount.objects.filter(email__in=families).exists() or (
        MembershipPlan.objects.filter(name=plan_name).exists()
    ):
        raise RuntimeError("Fixture already exists. Review the private setup manifest.")
    plan = MembershipPlan.objects.create(
        name=plan_name, season="2026/2027", annual_amount=Decimal("300"),
        installment_count=3, first_installment_month=5, skip_months="7,12",
    )
    for email, (child, discount, total) in families.items():
        account = verify_one_time_code(email, issue_one_time_code(email))
        guardian = Guardian.objects.create(
            parent_account=account, first_name="TEST Guardian", family_name=child[-1],
        )
        member = Member.objects.create(full_name=child, guardian=guardian)
        agreement = Agreement.objects.create(
            member=member, state=Agreement.State.SIGNED,
            document_backend=Agreement.DocumentBackend.LOCAL,
            generated_at=timezone.now(), signed_at=timezone.now(),
            billing_plan=plan, first_billing_month="2026-05",
        )
        RegistrationApplication.objects.create(
            parent_account=account, guardian=guardian, approved_member=member,
        )
        records[email] = BillingRecord.objects.create(
            member=member, agreement=agreement, plan=plan, season=plan.season,
            base_amount=plan.annual_amount, discount_amount=discount,
            final_amount=Decimal(total), payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
            status=BillingRecord.Status.CONFIRMED, first_billing_month="2026-05",
            scheduled_installment_count=3,
        )
```

Record each resulting billing record, member, agreement and parent account ID in the private manifest. Preserve it for ownership checks when adding fixture bindings. The script consumes codes through the normal verification service without sending messages. For a real browser login with verification routes excluded from access logs, issue a separate short-lived magic link from the private shell using `apps.accounts.services.issue_magic_link(account)` and open its `/accounts/verify/<token>/` path once in the designated browser context. Inspect it only in the private operator session and keep it out of shared links and captured logs. Use the second account in its own browser context. This tests household isolation independently of staff access.

## Issue, deliver and import

1. On the confirmed May obligations, issue A for €80 and B for €0. The calculation uses three €100 installments before discounts. Repeat an already confirmed request and verify the same row, invoice number and original PDF. Download through the staff route.
2. Deliver A once through **Testa rēķinu piegāde**. The private sink should gain one mode 0600 MIME file containing the original PDF and a single protected link. Reload and retry the same confirmation, including after a process restart. Verify the count and attachment are unchanged. Keep MIME in the private backup and apply an operator-managed retention policy. The sink has no automatic cleanup task.
3. Save a private FiDAViSta XML sample as UTF-8. Replace `SYNTHETIC_ACCOUNT` with the exact synthetic account configured for the keyed statement source. Replace the three dates with an elapsed value date in the reporting window. Use a unique numeric synthetic bank reference per independent payment. Keep the reference identical when replaying the sample.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<FIDAVISTA xmlns="http://www.bankasoc.lv/fidavista/fidavista0101.xsd">
  <Header><From>HABALV22</From></Header>
  <Statement>
    <BankSet><LegalId>40003074764</LegalId></BankSet>
    <AccountSet>
      <AccNo>SYNTHETIC_ACCOUNT</AccNo>
      <CcyStmt><Ccy>EUR</Ccy>
        <TrxSet>
          <TypeCode>INP</TypeCode><TypeName>Maksājums</TypeName>
          <RegDate>2026-05-08</RegDate><BookDate>2026-05-08</BookDate>
          <ValueDate>2026-05-08</ValueDate><BankRef>1200000000000001</BankRef>
          <CorD>C</CorD><AccAmt>40.00</AccAmt><PmtInfo>TEST fixture payment</PmtInfo>
        </TrxSet>
      </CcyStmt>
    </AccountSet>
  </Statement>
</FIDAVISTA>
```

4. Preview in **Izraksts** as an authorized synthetic importer and verify that preview creates no receipt. Confirm once, then import the same sample again. The replay should recognize the existing import and there should be one €40 receipt and no automatic allocation. Check that the retained original matches the sample through the protected route. Test that a parent and a staff user without the grant cannot download it.
5. Allocate €40 explicitly to A in **Saskaņošana**. Repeat confirmation and verify only one allocation. Reload both parent sessions. A shows €40 paid and €40 outstanding, with its issued PDF available. B cannot load A's PDF even with the direct URL.
6. In **Reģistrs**, export a range and cutoff containing all the events. Verify the fixed CSV movement types and amounts below, with no statement account, original bank reference, email or statement memo in the export. For this comparison use a clean ledger or independently account for its earlier movements. Issuance appears on the actual issue date, which can differ from the covered month.

| CSV type | Amounts in EUR |
| --- | ---: |
| `invoice` | 80.00, 0.00 |
| `receipt` | 40.00 |
| `allocation` | 40.00 |
| `closing_balance`, receipts | 40.00 |
| `closing_balance`, allocations | 40.00 |
| `closing_balance`, unallocated | 0.00 |
| `closing_balance`, outstanding | 40.00 |

## Bind correction fixtures after bootstrap

Create a separate unallocated invoice for payment evidence, for example A's second installment. Use a separate future unissued obligation for a termination case. Keep correction movements outside the CSV comparison above. Before adding any document or billing record ID to the maps, independently compare the database row with the private fixture manifest. Verify the current canonical owner and consumed verification, exact TEST series and original digest for documents, current agreement linkage, the confirmed record and absence of legacy provider evidence. Repeat the ownership check for each restore and when changing a binding.

With both processes held and stopped, bind the verified native document ID to a dedicated key such as `fixture:w2-dev-zero` with state `verified_zero`. Bind the verified billing record ID in the termination map to a distinct value such as `fixture:w2-dev-termination`. Re-run held verification in both services using identical configuration. Follow the controlled TEST reopening procedure before creating evidence.

In the private management shell, load the selected document and record by their verified IDs and the explicitly authorized correction actor. Use `apps.billing.native_corrections.record_synthetic_zero_evidence(document=document, actor=actor, source_id="fixture:w2-dev-zero")` and `record_synthetic_termination_evidence(record=record, actor=actor, source_id="fixture:w2-dev-termination")`. The latter requires a later eligible discontinuation to exercise a cancellation. On the synthetic member, follow the normal staff discontinuation workflow and verify that the effective date is reached, the member and current agreement are discontinued and the linked lifecycle event carries the same date. Select a covered month strictly after the effective month with an unissued obligation. Preview and confirm cancellation for that month. For payment evidence, use the authorized correction route to preview and confirm a credit against the separate unpaid document. Verify that the original bytes and number are unchanged, replay fails and the credit shows as a separate movement.

## Automated checks

Run the following on an isolated PostgreSQL 18 database with the locked dependencies, synthetic settings and Chromium installed. The lifecycle test uses a fixed clock, protected responses, a disk MIME directory and a fresh database connection. The explicit DEC-6 browser suite covers both phone and desktop. The D9 rehearsal covers the separate worker and restore boundaries.

```sh
uv run pytest -q tests/acceptance/w2_dev/test_lifecycle.py
uv run pytest -q tests/acceptance/dec6_browser.py
```

See [D9 synthetic rehearsal](../archive/evidence/w2-d9-rehearsal.md) for the network-isolated backup and restore checks and their settings.
