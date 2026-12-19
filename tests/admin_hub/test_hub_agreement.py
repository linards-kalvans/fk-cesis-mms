"""Agreement page — steps 3 to 5."""

from __future__ import annotations

import re

import pytest
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone

pytestmark = [pytest.mark.django_db, pytest.mark.admin_view]


def _signed_button_tags(body: str) -> list[str]:
    """Return EVERY ``<button ...>`` opening tag for ``mark_agreement_signed``.

    The page renders two — one in the step-5 card foot, one in the sticky
    action bar — each carrying its own copy of the disable condition. An
    earlier version of this helper returned the first match only, so the
    action-bar copy was asserted by nothing at all: re-adding a stale clause
    to it alone kept the whole file green. Returning both and asserting over
    all of them is what keeps the two in sync.

    A fixed-size substring window keyed off the position of the ``value``
    attribute is fragile: in the template, ``disabled`` renders *after*
    ``value="mark_agreement_signed"`` inside the same tag, so scanning
    backward from that marker (as ``marker[-300:]`` did) can never see it.
    Isolating the actual opening tag with a regex checks the real element
    instead of an arbitrary character window that happens to overlap by
    coincidence.
    """
    tags = re.findall(
        r'<button[^>]*value="mark_agreement_signed"[^>]*>', body, re.DOTALL
    )
    assert len(tags) == 2, (
        f"expected the card-foot and action-bar buttons, found {len(tags)}"
    )
    return tags


@pytest.fixture
def application_with_agreement(approved_application):
    return approved_application


def test_agreement_page_requires_staff(client, application_with_agreement):
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    response = client.get(url)
    assert response.status_code == 302
    assert "/admin/login/" in response["Location"]


def test_agreement_page_renders_all_three_step_cards(
    client, reviewer, application_with_agreement
):
    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    assert "Līguma sagatavošana" in body
    assert "Lejupielāde un izsniegšana" in body
    assert "Parakstītais līgums" in body


def test_local_row_with_stray_external_id_and_no_ready_pdf_hides_download(
    client, reviewer, application_with_agreement
):
    """A local row trusts only its own ready file, never a stray provider id.

    ``external_id`` belongs to legacy DocuSeal rows. A local row that carries
    one by accident (manual data fix, a provider-era migration, a failed
    backfill) still has no locally prepared PDF, so the Hub must not render an
    enabled download — the download view would refuse it anyway. The href is
    still pre-rendered on a hidden anchor so an AJAX "ready" response that
    omits the URL can reveal it without a reload.
    """
    from apps.agreements.models import Agreement, GeneratedAgreementDocument

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    # The backend is write-once in the model, so reproduce the stray legacy
    # values directly at the row level instead of pretending staff can edit it.
    Agreement.objects.filter(pk=agreement.pk).update(
        document_backend=Agreement.DocumentBackend.LOCAL,
        external_id="stray-provider-id",
        external_state="completed",
    )
    agreement.refresh_from_db()
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=agreement
    ).exists()

    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()

    download_url = reverse(
        "admin:registrations_registrationapplication_docuseal_document",
        args=[application_with_agreement.pk, agreement.pk],
    )
    hidden_download = re.search(
        r'<a[^>]*data-pdf-download[^>]*href="[^"]+"[^>]*hidden[^>]*>',
        body,
        re.DOTALL,
    )
    assert hidden_download is not None
    assert download_url in hidden_download.group(0)
    assert "Dokuments vēl nav pieejams" in body


def test_agreement_page_offers_no_hub_send_action(
    client, reviewer, application_with_agreement
):
    """Staff email the PDF themselves; the Hub no longer sends it."""
    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    assert 'value="mark_agreement_sent"' not in body
    assert "Atzīmēt kā nosūtītu" not in body


def test_legacy_mark_signed_is_enabled_without_an_uploaded_artifact(
    client, acting_reviewer, application_with_agreement
):
    """Legacy (DocuSeal) uploads stay optional.

    The local backend requires a ready PDF plus an uploaded artifact (see the
    ``test_local_mark_signed_*`` cases); legacy rows keep their existing
    contract, where the club signs on paper and files the scan afterwards.
    The fixture is pinned to the legacy backend by the suite's conftest.
    """
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at"])
    assert not agreement.signed_artifact, "fixture must have no artifact"
    assert agreement.billing_plan_id and agreement.first_billing_month, (
        "the approved_application fixture's default plan must already be set"
    )

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    tags = _signed_button_tags(body)
    assert all("disabled" not in tag for tag in tags)
    # The upload is still offered — demoted, not removed.
    assert 'name="signed_artifact"' in body
    assert "neobligāti" in body


def test_signed_record_confirmed_shows_locked_reason_not_reopen_hint(
    client, acting_reviewer, application_with_agreement, default_plan
):
    """A confirmed BillingRecord is locked: the Hub must state that and must
    not point staff at a route that cannot change it (or imply reopening)."""
    from apps.billing.models import BillingRecord

    member = application_with_agreement.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.billing_plan = default_plan
    agreement.first_billing_month = "2026-09"
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(
        update_fields=[
            "billing_plan",
            "first_billing_month",
            "state",
            "signed_at",
        ]
    )
    BillingRecord.objects.create(
        member=member,
        plan=default_plan,
        season=default_plan.season,
        base_amount=default_plan.annual_amount,
        final_amount=default_plan.annual_amount,
        first_billing_month="2026-09",
        scheduled_installment_count=3,
        status=BillingRecord.Status.CONFIRMED,
    )

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()

    assert "Maksājumu ieraksts ir apstiprināts un bloķēts" in body
    assert "Mainīt 6. solī" not in body
    assert "atsauciet ierakstu" not in body.lower()


def test_mark_signed_is_disabled_without_a_billing_plan(    client, acting_reviewer, application_with_agreement
):
    """The signed transition materialises the BillingRecord from the
    agreement's plan, so step 6 must be done before step 5 can complete."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.billing_plan = None
    agreement.first_billing_month = ""
    agreement.save(
        update_fields=["state", "sent_at", "billing_plan", "first_billing_month"]
    )

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    assert "Vispirms norādiet maksas plānu" in body
    tags = _signed_button_tags(body)
    assert all("disabled" in tag for tag in tags)


def test_mark_signed_is_disabled_with_artifact_but_no_billing_plan(
    client, acting_reviewer, application_with_agreement
):
    """The artifact is present and only the billing plan is missing, so the
    disabled state cannot be explained by the artifact.

    This mattered more when the artifact was also a gate; it is kept because
    it still pins the direction of the remaining rule — a template that
    stopped reading ``has_billing_plan`` would pass the sibling tests, which
    all leave the artifact absent too."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.signed_artifact.save(
        "signed.pdf", ContentFile(b"%PDF-1.7"), save=False
    )
    agreement.billing_plan = None
    agreement.first_billing_month = ""
    agreement.save(
        update_fields=[
            "state",
            "sent_at",
            "signed_artifact",
            "billing_plan",
            "first_billing_month",
        ]
    )

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    tags = _signed_button_tags(body)
    assert all("disabled" in tag for tag in tags)


def test_mark_signed_is_enabled_with_a_plan_and_an_artifact(
    client, acting_reviewer, application_with_agreement
):
    """Complements the disabled-state tests above: without an enabled case, a
    bug that always renders `disabled` would pass all of them silently."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.signed_artifact.save(
        "signed.pdf", ContentFile(b"%PDF-1.7"), save=False
    )
    agreement.save(update_fields=["state", "sent_at", "signed_artifact"])
    assert agreement.billing_plan_id and agreement.first_billing_month, (
        "the approved_application fixture's default plan must already be set"
    )

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    tags = _signed_button_tags(body)
    assert all("disabled" not in tag for tag in tags)


def _local_agreement(agreement, *, ready_pdf, artifact):
    """Turn the fixture's agreement into a local row with optional artifacts."""
    from apps.agreements.models import Agreement, GeneratedAgreementDocument

    Agreement.objects.filter(pk=agreement.pk).update(
        document_backend=Agreement.DocumentBackend.LOCAL
    )
    agreement.refresh_from_db()
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    if ready_pdf:
        GeneratedAgreementDocument.objects.create(
            agreement=agreement,
            status=GeneratedAgreementDocument.Status.READY,
            template_version="v1-2026-11",
            signing_path=agreement.signing_path,
            snapshot={},
            provenance={"template_version": "v1-2026-11"},
            file="agreements/generated/2026/12/ready.pdf",
            ready_at=timezone.now(),
        )
    if artifact:
        agreement.signed_artifact.save(
            "signed.pdf", ContentFile(b"%PDF-1.7"), save=False
        )
    agreement.save(
        update_fields=["state", "sent_at", "signed_artifact", "updated_at"]
    )
    return agreement


def test_local_mark_signed_is_disabled_without_a_ready_pdf(
    client, acting_reviewer, application_with_agreement
):
    """Local signing also needs the prepared PDF, even with an upload."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    _local_agreement(agreement, ready_pdf=False, artifact=True)

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert all("disabled" in tag for tag in _signed_button_tags(body))
    assert "obligāti" in body
    assert "sagatavots PDF" in body
    assert "augšupielādēts parakstītais fails" in body


def test_local_mark_signed_is_disabled_without_an_uploaded_artifact(
    client, acting_reviewer, application_with_agreement
):
    """A ready PDF alone does not satisfy the local signing contract."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    _local_agreement(agreement, ready_pdf=True, artifact=False)

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert all("disabled" in tag for tag in _signed_button_tags(body))


def test_local_mark_signed_is_enabled_with_a_ready_pdf_and_artifact(
    client, acting_reviewer, application_with_agreement
):
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    _local_agreement(agreement, ready_pdf=True, artifact=True)

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert all("disabled" not in tag for tag in _signed_button_tags(body))
    # The client-side unlock uses these panel flags when the PDF becomes
    # ready without a reload while an artifact is already on file.
    assert 'data-pdf-signing-allowed="true"' in body
    assert 'data-pdf-has-artifact="true"' in body


def test_view_only_staff_never_receives_a_js_unlockable_signing_panel(
    client, reviewer, application_with_agreement
):
    """The polling script may only unlock buttons the account could POST.

    A view-only staff account sees the page, but every review-action endpoint
    would refuse it. Both the server-rendered disabled state and the panel
    flag that drives the in-place unlock must therefore honour ``can_change``.
    """
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    _local_agreement(agreement, ready_pdf=True, artifact=True)

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert all("disabled" in tag for tag in _signed_button_tags(body))
    assert 'data-pdf-signing-allowed="false"' in body
    assert 'data-pdf-has-artifact="true"' in body


def test_signed_upload_copy_matches_the_backend_formats(
    client, reviewer, application_with_agreement
):
    """The help text must not promise formats the upload service rejects."""
    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert "PDF vai .edoc" in body
    assert "PDF, JPG" not in body
    assert 'accept=".pdf,.edoc"' in body


@pytest.mark.parametrize(
    ("document_status", "expected_visible"),
    [
        (None, False),
        ("pending", True),
        ("failed", False),
        ("ready", False),
    ],
)
def test_local_pending_callout_only_shows_for_a_real_pending_job(
    client,
    reviewer,
    application_with_agreement,
    document_status,
    expected_visible,
):
    from apps.agreements.models import Agreement, GeneratedAgreementDocument

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    Agreement.objects.filter(pk=agreement.pk).update(
        document_backend=Agreement.DocumentBackend.LOCAL
    )
    agreement.refresh_from_db()
    if document_status is not None:
        GeneratedAgreementDocument.objects.create(
            agreement=agreement,
            status=document_status,
            template_version="v1-2026-11",
            signing_path=agreement.signing_path,
            snapshot={},
            provenance={"template_version": "v1-2026-11"},
            file=(
                "agreements/generated/2026/12/ready.pdf"
                if document_status == "ready"
                else ""
            ),
        )

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    callout = re.search(
        r"<div[^>]*data-pdf-pending-callout[^>]*>", body, re.DOTALL
    )
    assert callout is not None, "the local panel needs a callout JS can toggle"
    assert ("hidden" in callout.group(0)) is (not expected_visible)


def test_page_shows_the_lifecycle_timeline(
    client, reviewer, application_with_agreement
):
    """Render a real event's label — asserting only the static "Vēsture"
    heading would pass even with an empty history (the template's `{% empty
    %}` branch renders "Nav notikumu" under that same heading), so it would
    not catch a view that forgot to query `lifecycle_events` at all."""
    from apps.agreements.models import AgreementLifecycleEvent

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    AgreementLifecycleEvent.objects.create(
        agreement=agreement,
        event_type=AgreementLifecycleEvent.EventType.DISCONTINUED,
        actor_label="hub_reviewer",
    )

    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()
    assert "Vēsture" in body
    assert "Dalība pārtraukta" in body
    assert "Nav notikumu" not in body


def test_page_404s_when_the_application_has_no_member(
    client, reviewer, submitted_application
):
    """A submitted application has no agreement to show."""
    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[submitted_application.pk])
    response = client.get(url)
    assert response.status_code == 404


def test_agreement_page_offers_the_plan_form_before_signing(
    client, reviewer, application_with_agreement
):
    """Step 6's plan is a *precondition* of step 5, so the reviewer must be
    able to set it without leaving the agreement page.

    P9 and P15 in ``mark_agreement_signed`` require the plan and the first
    billing month before the state will move, while invoices (step 7) require
    the signing that produces the record — which forced a round trip to step 6
    and back for every agreement. The form posts the same ``set_billing_setup``
    action the billing page uses, so there is one endpoint and one set of
    validations."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at"])

    client.force_login(reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()

    assert 'name="billing_plan"' in body
    assert 'name="first_billing_month"' in body
    assert 'value="set_billing_setup"' in body
    # Posting to the existing admin endpoint, not to a Hub-owned route.
    # Read off THIS form: the agreement page has five other forms already
    # posting to that URL, so a whole-body substring check would hold even
    # if the plan form posted somewhere else entirely.
    action, _payload = _plan_form(body)
    assert action == reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[application_with_agreement.pk],
    )
    # The consequence of the current selection is visible before signing.
    assert "Aprēķinātais grafiks" in body


def test_agreement_page_shows_the_plan_read_only_once_signed(
    client, acting_reviewer, application_with_agreement
):
    """After signing the plan stops being an intent on the agreement and
    becomes the BillingRecord's own data — ``set_billing_setup`` refuses it.

    An editable-looking select whose submit is refused is worse than no
    control, so the value renders read-only. The plan must still be *shown*:
    asserting only the select's absence would pass on a card that rendered
    nothing at all.

    This state has no BillingRecord at all (nothing materialised the plan), so
    there is nothing to reassign: the card must not offer a pointer to step 6
    — invoices-only since 2026-09-10 — and instead routes an account that may
    run review actions to the page that owns the recreate remedy. The draft-
    record case is covered in ``test_hub_agreement_plan_change_route.py``, as
    is the staff account that lacks the application permission."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    plan_name = agreement.billing_plan.name
    agreement.state = agreement.State.SIGNED
    agreement.sent_at = timezone.now()
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at", "signed_at"])

    client.force_login(acting_reviewer)
    url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    body = client.get(url).content.decode()

    assert 'name="billing_plan"' not in body
    assert 'value="set_billing_setup"' not in body
    # ...but the plan itself is still on the page, as a value.
    assert plan_name in body
    # No stale pointer at a page that no longer has a plan control.
    assert "Mainīt 6. solī" not in body
    # The remedy that can actually work here is on the review page.
    assert reverse(
        "admin:registrations_registrationapplication_change",
        args=[application_with_agreement.pk],
    ) in body


def _plan_form(body: str) -> tuple[str, dict[str, str]]:
    """Extract the step-5 plan form's action and a ready-to-POST payload.

    Deliberately driven from the rendered HTML rather than from field names
    written out again in the test: a payload typed into the test passes even
    if the template posts entirely different names to an entirely different
    endpoint, which is the failure mode that matters here — the whole point of
    the change is that *this form* reaches the existing action."""
    match = re.search(
        r"<form[^>]*>(?:(?!</form>).)*?set_billing_setup(?:(?!</form>).)*?</form>",
        body,
        re.DOTALL,
    )
    assert match is not None, "step-5 plan form must be present"
    form = match.group(0)
    action = re.search(r'action="([^"]+)"', form)
    assert action is not None, "plan form must post somewhere"

    select = re.search(r'<select[^>]*name="([^"]+)"', form)
    assert select is not None, "plan form must offer a plan select"
    option = re.search(r'<option value="(\d+)"', form)
    assert option is not None, "plan select must list at least one active plan"
    month = re.search(r'<input[^>]*type="month"[^>]*name="([^"]+)"', form)
    assert month is not None, "plan form must offer a first-billing-month input"
    submit = re.search(r'<button[^>]*name="([^"]+)"[^>]*value="set_billing_setup"', form)
    assert submit is not None, "plan form must submit the action by name"

    return action.group(1), {
        submit.group(1): "set_billing_setup",
        select.group(1): option.group(1),
        month.group(1): "",
    }


def test_plan_then_sign_completes_without_leaving_the_agreement_page(
    client, acting_reviewer, application_with_agreement, monkeypatch
):
    """End-to-end proof that the round trip is gone.

    Previously: signing needed a plan that only step 6 could set, and step 7's
    invoices needed the record that only signing creates — so the reviewer went
    agreement page -> billing page -> agreement page -> billing page for every
    application. Both POSTs now originate from the agreement page and land back
    on it, so step 6 is reached once, already signed.

    The plan POST is built from the page's own markup, so this fails if the
    form stops reaching the real endpoint — not merely if the endpoint itself
    regresses."""
    from apps.agreements.models import Agreement
    from apps.billing.services import derive_first_billing_month
    from apps.billing.models import BillingRecord, MembershipPlan
    import apps.billing.services as billing_services
    from datetime import date

    # Pin the billing date inside the shared 2026/2027 season. The derived
    # month is date-sensitive: after the November cutoff it normalizes into
    # 2027-01, which the P15 year guard correctly refuses for this plan. This
    # test is about the form/endpoint round trip, so give it a valid date
    # rather than the current calendar's boundary result.
    monkeypatch.setattr(
        billing_services.timezone, "localdate", lambda: date(2026, 9, 1)
    )

    member = application_with_agreement.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.billing_plan = None
    agreement.first_billing_month = ""
    agreement.save(
        update_fields=["state", "sent_at", "billing_plan", "first_billing_month"]
    )
    assert not agreement.signed_artifact, "no artifact is uploaded anywhere below"

    hub_url = reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    client.force_login(acting_reviewer)

    action_url, payload = _plan_form(client.get(hub_url).content.decode())
    plan = MembershipPlan.objects.get(pk=int(payload[
        next(k for k, v in payload.items() if v.isdigit())
    ]))
    # Derived, never a literal: set_billing_setup refuses a month below
    # derive_first_billing_month(plan), which moves with today's date and the
    # plan's cutoff day. A hardcoded "2026-09" passes today and starts failing
    # on 2026-09-21.
    payload[next(k for k, v in payload.items() if v == "")] = (
        derive_first_billing_month(plan)
    )
    payload["next"] = hub_url

    set_plan = client.post(action_url, payload)
    assert set_plan.status_code == 302
    assert set_plan["Location"] == hub_url
    agreement.refresh_from_db()
    assert agreement.billing_plan_id == plan.pk, (
        "the rendered form must actually set the plan"
    )

    sign = client.post(
        action_url,
        {"action": "mark_agreement_signed", "next": hub_url},
    )
    assert sign.status_code == 302

    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SIGNED, (
        "signing must succeed with no artifact uploaded and no visit to step 6"
    )
    # Signing materialised the record, so step 7 is now reachable.
    assert BillingRecord.objects.filter(member=member).exists()


@pytest.mark.parametrize(
    ("state", "plan_editable", "sign_offered"),
    [
        ("generated", True, True),
        ("sent", True, True),
        ("signed", False, False),
        ("superseded", False, False),
        ("discontinued", False, False),
        ("void", False, False),
    ],
)
def test_step_five_controls_match_the_services_own_state_guards(
    client, acting_reviewer, application_with_agreement, state, plan_editable, sign_offered
):
    """Every agreement state, against both endpoints' real guards.

    Two separate state sets meet on this card and neither is the other:

    * ``set_billing_setup`` refuses SIGNED / SUPERSEDED / DISCONTINUED, so the
      domain permits the plan for GENERATED, SENT and VOID. The Hub's
      lifecycle panel deliberately withholds that mutation control in every
      terminal state (VOID included), so this page renders the plan read-only
      there while the global service keeps its permissive rule for
      native/family callers.
    * ``mark_agreement_signed`` accepts only GENERATED and SENT, so the sign
      button is offered in two states, not four.

    Both were previously covered for SIGNED alone. That let a real regression
    through: with the signed-artifact clause dropped from the disable
    condition, the sign button rendered enabled on an already-signed
    agreement, and pressing it surfaced the raw English "cannot mark signed
    from state signed" in a Latvian UI. It also left ``_billing_is_locked``'s
    three-state tuple unpinned — narrowing it to ``(SIGNED,)`` broke nothing.
    """
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = state
    agreement.sent_at = timezone.now()
    if state == "signed":
        agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at", "signed_at"])
    assert agreement.billing_plan_id and agreement.first_billing_month, (
        "the plan must be set, so the plan is never what disables the button"
    )

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert ('name="billing_plan"' in body) is plan_editable
    # The read-only rendering is the alternative, not an empty card.
    if not plan_editable:
        assert agreement.billing_plan.name in body
    for tag in _signed_button_tags(body):
        assert ("disabled" in tag) is not sign_offered


def test_no_schedule_is_shown_while_the_first_billing_month_is_blank(
    client, reviewer, application_with_agreement
):
    """A plan without a month must not render a grid of concrete deadlines.

    ``derive_installment_schedule`` falls back to the plan's own
    ``first_installment_month`` and the season start year when the month is
    blank, so the card would otherwise show real-looking dates immediately
    above the warning saying the month is still required — for a signing that
    P15 refuses outright. Neither page tested this branch: only the
    no-plan-at-all case was covered."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.first_billing_month = ""
    agreement.save(update_fields=["state", "sent_at", "first_billing_month"])
    assert agreement.billing_plan_id, "the plan stays set; only the month is blank"

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert "Aprēķinātais grafiks" not in body
    assert "schedrow" not in body
    # The hint takes its place, so this is not an empty card.
    assert "Izvēlieties plānu un pirmo mēnesi" in body
    # ...and signing is still refused, for the month rather than the plan.
    for tag in _signed_button_tags(body):
        assert "disabled" in tag


# ---------------------------------------------------------------------------
# Unit 3 Task 6: independent document void and membership discontinuation
# ---------------------------------------------------------------------------


def _detail_block(body: str, marker: str) -> str:
    start = body.index(marker)
    end = body.index("</details>", start)
    return body[start:end]


@pytest.mark.parametrize(
    (
        "state",
        "void_offered",
        "discontinue_offered",
        "regenerate_offered",
        "signing_path_editable",
    ),
    [
        ("generated", True, False, False, True),
        ("sent", True, False, False, True),
        ("signed", True, True, False, True),
        ("void", False, False, True, False),
        ("superseded", False, False, False, False),
        ("discontinued", False, False, False, False),
    ],
)
def test_agreement_lifecycle_panel_matches_state_and_permission_gates(
    client,
    acting_reviewer,
    application_with_agreement,
    state,
    void_offered,
    discontinue_offered,
    regenerate_offered,
    signing_path_editable,
):
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = state
    if state in ("sent", "signed"):
        agreement.sent_at = timezone.now()
    if state == "signed":
        agreement.signed_at = timezone.now()
    if state == "void":
        agreement.voided_at = timezone.now()
    agreement.save()

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert ("data-void-agreement" in body) is void_offered
    assert ("data-discontinue-membership" in body) is discontinue_offered
    assert ('value="regenerate_agreement"' in body) is regenerate_offered
    assert ('name="signing_path"' in body) is signing_path_editable
    assert 'value="mark_agreement_sent"' not in body
    assert "Atzīmēt kā nosūtītu" not in body


def test_terminal_agreement_states_hide_misleading_mutation_controls(
    client, acting_reviewer, application_with_agreement
):
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    for state in ("void", "superseded", "discontinued"):
        agreement.state = state
        agreement.save(update_fields=["state"])

        client.force_login(acting_reviewer)
        body = client.get(
            reverse("admin_hub:agreement", args=[application_with_agreement.pk])
        ).content.decode()

        assert 'name="billing_plan"' not in body
        assert 'name="signing_path"' not in body
        assert "Līguma stāvoklis vairs neļauj mainīt parakstīšanas veidu." in body
        # Artifact/history access stays available.
        assert "Augšupielādē parakstīto līgumu" in body


def test_void_and_discontinuation_are_independent_native_forms(
    client, acting_reviewer, application_with_agreement, billing_record_factory
):
    from apps.billing.models import BillingInvoice

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.sent_at = timezone.now()
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at", "signed_at"])
    record = billing_record_factory(application_with_agreement.approved_member)
    BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date="2026-10-20",
        amount="30.00",
    )

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    void_block = _detail_block(body, "data-void-agreement")
    discontinue_block = _detail_block(body, "data-discontinue-membership")

    assert "data-void-agreement>" in void_block
    assert "<summary>Anulēt līguma dokumentu</summary>" in void_block
    assert "data-discontinue-membership>" in discontinue_block
    assert "<summary>Pārtraukt dalību un norēķinus</summary>" in discontinue_block
    assert "<form" in void_block and "<form" in discontinue_block
    assert "onclick" not in void_block and "onclick" not in discontinue_block

    assert 'name="void_reason"' in void_block
    assert "required" in void_block
    assert "selected_invoices" not in void_block
    assert "Anulēšana saglabā līguma vēsturi" in void_block
    assert "Šis līgums ir parakstīts" in void_block
    assert "neatceļ rēķinus" in void_block

    assert 'name="selected_invoices"' in discontinue_block
    assert 'name="effective_date"' in discontinue_block
    assert 'name="reason"' in discontinue_block
    assert "void_reason" not in discontinue_block
    assert "neatlasīsit nevienu rēķinu" in discontinue_block
    assert "checked" not in discontinue_block


def test_discontinuation_invoice_rows_state_their_proposed_outcome(
    client,
    acting_reviewer,
    application_with_agreement,
    billing_record_factory,
):
    from apps.billing.models import BillingInvoice

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])
    record = billing_record_factory(application_with_agreement.approved_member)

    def _invoice(sequence, **overrides):
        values = {
            "billing_record": record,
            "sequence": sequence,
            "due_date": "2026-10-20",
            "amount": "30.00",
        }
        values.update(overrides)
        return BillingInvoice.objects.create(**values)

    _invoice(1)
    _invoice(2, external_invoice_id="IN-DRAFT", external_status="created")
    _invoice(
        3,
        external_invoice_id="IN-SENT",
        external_status="sent",
        payment_status="unpaid",
    )
    _invoice(
        4,
        external_invoice_id="IN-PAID",
        external_status="sent",
        payment_status="paid",
    )
    _invoice(
        5,
        external_invoice_id="IN-PARTIAL",
        external_status="sent",
        payment_status="partial",
    )
    _invoice(6, cancelled_at=timezone.now())
    _invoice(7, external_invoice_id="IN-UNKNOWN", external_status="failed")
    _invoice(8, sent_at=timezone.now())

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()
    block = _detail_block(body, "data-discontinue-membership")

    assert "Atcelt lokāli" in block
    assert "Arhivēt Invoice Ninja" in block
    assert "Atcelt Invoice Ninja" in block
    assert "Jāapstrādā manuāli Invoice Ninja" in block
    assert "Jau atcelts" in block
    assert "Nezināms Invoice Ninja statuss" in block
    assert "Nav derīga Invoice Ninja identifikatora" in block
    assert block.count('type="checkbox" disabled') >= 5
    enabled_checkboxes = re.findall(
        r'<input type="checkbox" name="selected_invoices"', block
    )
    assert len(enabled_checkboxes) == 3

    # The eight-column selection table must never size the page: it lives in
    # a keyboard-focusable, labelled horizontal scroll region.
    assert 'class="tablewrap tablewrap--lifecycle"' in block
    assert 'role="region"' in block
    assert 'aria-label="Dalības pārtraukšanai atlasāmo rēķinu tabula"' in block
    assert 'tabindex="0"' in block
    assert block.index('class="tablewrap tablewrap--lifecycle"') < block.index(
        '<table class="table lifecycle-table"'
    )


def test_discontinuation_is_hidden_when_the_member_is_not_active(
    client, acting_reviewer, application_with_agreement
):
    from apps.members.models import Member

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])
    application_with_agreement.approved_member.status = Member.Status.DISCONTINUED
    application_with_agreement.approved_member.save(update_fields=["status"])

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert "data-discontinue-membership" not in body
    assert "data-void-agreement" in body


def test_no_change_staff_still_loads_the_page_without_mutation_forms(
    client, reviewer, application_with_agreement
):
    """Staff-only accounts may view the agreement, but every writer endpoint
    refuses them. The page must load and withhold the destructive controls
    rather than showing forms that can only 403."""
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])

    client.force_login(reviewer)
    response = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    )
    body = response.content.decode()

    assert response.status_code == 200
    assert "Līguma darbības" in body
    assert "data-void-agreement" not in body
    assert "data-discontinue-membership" not in body
    assert 'value="regenerate_agreement"' not in body
    assert 'name="void_reason"' not in body
    assert 'name="selected_invoices"' not in body


def test_discontinued_agreement_keeps_read_only_invoice_outcomes(
    client,
    acting_reviewer,
    application_with_agreement,
    billing_record_factory,
    django_capture_on_commit_callbacks,
):
    """After a successful discontinuation the selectable form is gone, but the
    page must still show what happened to each selected invoice. Queued and
    completed external work are labelled distinctly."""
    from datetime import date

    from apps.agreements.services import discontinue_agreement
    from apps.billing.models import BillingInvoice

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])
    member = application_with_agreement.approved_member
    record = billing_record_factory(member)

    local = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date="2026-10-20",
        amount="30.00",
    )
    archived = BillingInvoice.objects.create(
        billing_record=record,
        sequence=2,
        due_date="2026-11-20",
        amount="30.00",
        external_invoice_id="IN-OUTCOME-ARCHIVE",
        external_status="created",
    )
    failed = BillingInvoice.objects.create(
        billing_record=record,
        sequence=3,
        due_date="2026-12-20",
        amount="30.00",
        external_invoice_id="IN-OUTCOME-FAILED",
        external_status="sent",
    )
    pending = BillingInvoice.objects.create(
        billing_record=record,
        sequence=4,
        due_date="2027-01-20",
        amount="30.00",
        external_invoice_id="IN-OUTCOME-PENDING",
        external_status="sent",
    )

    with django_capture_on_commit_callbacks(execute=False):
        discontinue_agreement(
            agreement,
            acting_reviewer,
            effective_date=date(2026, 10, 1),
            reason="Pārcelšanās",
            selected_invoice_ids=[local.pk, archived.pk, failed.pk, pending.pk],
        )

    archived.external_cancellation_status = "done"
    archived.save(update_fields=["external_cancellation_status"])
    failed.external_cancellation_status = "failed"
    failed.save(update_fields=["external_cancellation_status"])

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()
    start = body.index("data-discontinuation-outcomes")
    outcomes = body[start : body.index("</table>", start)]

    assert "Rēķinu iznākums" in body
    assert "data-discontinue-membership" not in body
    assert 'name="selected_invoices"' not in body
    assert 'name="void_reason"' not in body
    assert "IN-OUTCOME-ARCHIVE" in outcomes
    assert "IN-OUTCOME-FAILED" in outcomes
    assert "IN-OUTCOME-PENDING" in outcomes
    assert "Pabeigts lokāli" in outcomes
    assert "Ierindots — gaida Invoice Ninja" in outcomes
    assert "Pabeigts Invoice Ninja" in outcomes
    assert "Neizdevās — pārbaudiet Invoice Ninja" in outcomes
    assert "Arhivēt Invoice Ninja" in outcomes
    assert "Atcelt Invoice Ninja" in outcomes
    assert "Ierindots" in outcomes
    local.refresh_from_db()
    assert local.cancelled_at is not None
    assert local.cancelled_at.strftime("%d.%m.%Y") in outcomes
    assert '<input type="checkbox"' not in outcomes

    # The read-only seven-column outcome table gets the same bounded region.
    wrapper = (
        '<div class="tablewrap tablewrap--lifecycle" role="region" '
        'aria-label="Atlasīto rēķinu iznākuma tabula" tabindex="0">'
    )
    assert wrapper in outcomes
    assert outcomes.index(wrapper) < outcomes.index(
        '<table class="table lifecycle-table"'
    )


def test_cancelled_invoice_proposed_action_matches_the_ui_reason(
    client,
    acting_reviewer,
    application_with_agreement,
    billing_record_factory,
):
    from apps.billing.models import BillingInvoice
    from apps.registrations.admin_panels import proposed_action_for_invoice

    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])
    record = billing_record_factory(application_with_agreement.approved_member)
    cancelled = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date="2026-10-20",
        amount="30.00",
        external_invoice_id="IN-ALREADY-CANCELLED",
        external_status="sent",
        cancelled_at=timezone.now(),
    )

    assert proposed_action_for_invoice(cancelled) == "Jau atcelts"

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()
    block = _detail_block(body, "data-discontinue-membership")
    assert "Jau atcelts" in block
