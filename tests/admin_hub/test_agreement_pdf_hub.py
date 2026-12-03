"""Admin Hub local agreement PDF red-phase contract.

The Hub must expose a permissioned, private status GET for the current local
agreement and keep every mutation on the existing registration-admin review
action. Generation and retry are enhanced for XMLHttpRequest callers but the
normal form fallback stays intact; neither action may mail the guardian or move
the agreement out of ``generated``.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement, GeneratedAgreementDocument

pytestmark = [pytest.mark.django_db, pytest.mark.admin_view]

LOCAL = Agreement.DocumentBackend.LOCAL
DOCUSEAL = Agreement.DocumentBackend.DOCUSEAL
READY_FILE = "agreements/generated/2026/12/ready.pdf"
LATVIAN_MARKERS = frozenset("āēīūļņķģšžč")


@pytest.fixture
def application_with_agreement(approved_application):
    return approved_application


@pytest.fixture
def local_agreement(application_with_agreement):
    agreement = _current_agreement(application_with_agreement)
    Agreement.objects.filter(pk=agreement.pk).update(document_backend=LOCAL)
    agreement.refresh_from_db()
    return agreement


def _current_agreement(application):
    return application.approved_member.agreements.get(is_current=True)


def _status_url(application, agreement):
    return reverse(
        "admin_hub:agreement_pdf_status",
        args=[application.pk, agreement.pk],
    )


def _action_url(application):
    return reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[application.pk],
    )


def _ajax_post(client, application, data):
    return client.post(
        _action_url(application),
        data,
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )


def _document(
    agreement,
    *,
    status,
    snapshot=None,
    error_code="",
    file_name="",
):
    document = GeneratedAgreementDocument.objects.create(
        agreement=agreement,
        status=status,
        template_version="v1-2026-11",
        signing_path=agreement.signing_path,
        snapshot={} if snapshot is None else snapshot,
        provenance={"template_version": "v1-2026-11"},
        error_code=error_code,
        file=file_name,
    )
    return document


def _pending_document(agreement):
    return _document(
        agreement,
        status=GeneratedAgreementDocument.Status.PENDING,
        snapshot={"frozen": True},
    )


def _failed_document(agreement):
    return _document(
        agreement,
        status=GeneratedAgreementDocument.Status.FAILED,
        snapshot={"frozen": True},
        error_code=GeneratedAgreementDocument.ErrorCode.RENDER_FAILED,
    )


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _assert_safe_localized_error(response):
    assert response.status_code == 400
    assert response.headers["Content-Type"].startswith("application/json")
    text = " ".join(_strings(response.json()))
    assert text, "an AJAX error must explain itself"
    assert "not_retryable" not in text
    assert "document_generation_unavailable" not in text
    assert "Traceback" not in text
    assert any(marker in text for marker in LATVIAN_MARKERS), text


def _assert_json_success(response):
    assert response.status_code in (200, 202)
    assert response.headers["Content-Type"].startswith("application/json")
    assert isinstance(response.json(), dict)


# ---------------------------------------------------------------------------
# Hub no longer offers a send action
# ---------------------------------------------------------------------------


def test_hub_local_agreement_page_has_no_send_action(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert 'value="mark_agreement_sent"' not in body
    assert "Atzīmēt kā nosūtītu" not in body


def test_hub_docuseal_agreement_page_has_no_send_action(
    client, acting_reviewer, application_with_agreement
):
    agreement = _current_agreement(application_with_agreement)
    Agreement.objects.filter(pk=agreement.pk).update(document_backend=DOCUSEAL)
    agreement.refresh_from_db()

    client.force_login(acting_reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert 'value="mark_agreement_sent"' not in body
    assert "Atzīmēt kā nosūtītu" not in body


# ---------------------------------------------------------------------------
# Status GET
# ---------------------------------------------------------------------------


def test_status_reports_unrequested_for_a_local_agreement(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    client.force_login(acting_reviewer)
    response = client.get(
        _status_url(application_with_agreement, local_agreement)
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "unrequested"
    assert payload["can_retry"] is False


def test_status_moves_from_pending_to_ready(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    document = _pending_document(local_agreement)
    client.force_login(acting_reviewer)
    url = _status_url(application_with_agreement, local_agreement)

    pending = client.get(url).json()
    assert pending["status"] == "pending"
    assert pending["can_retry"] is False

    document.status = GeneratedAgreementDocument.Status.READY
    document.file = READY_FILE
    document.ready_at = timezone.now()
    document.save(update_fields=["status", "file", "ready_at", "updated_at"])

    ready = client.get(url).json()
    assert ready["status"] == "ready"
    assert ready["can_retry"] is False
    download = urlparse(ready["download_url"])
    assert download.path == reverse(
        "admin:registrations_registrationapplication_docuseal_document",
        args=[application_with_agreement.pk, local_agreement.pk],
    )
    # The poll replaces the page's own link, so it must keep the Hub's
    # server-derived return path instead of dropping the reviewer on the
    # admin change page after a download error.
    assert parse_qs(download.query)["next"] == [
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ]


def test_status_reports_failed_with_retry_available(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    _failed_document(local_agreement)
    client.force_login(acting_reviewer)

    payload = client.get(
        _status_url(application_with_agreement, local_agreement)
    ).json()

    assert payload["status"] == "failed"
    assert payload["can_retry"] is True


def test_status_treats_a_stale_pending_job_as_retryable(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    document = _pending_document(local_agreement)
    GeneratedAgreementDocument.objects.filter(pk=document.pk).update(
        updated_at=timezone.now() - timedelta(minutes=6)
    )
    client.force_login(acting_reviewer)

    payload = client.get(
        _status_url(application_with_agreement, local_agreement)
    ).json()

    # A separate ``stale_pending`` status is allowed by the contract; what
    # matters is that the stale row no longer masquerades as a fresh job.
    assert payload["status"] in {"pending", "stale_pending", "stale"}
    assert payload["can_retry"] is True


def test_status_response_is_private_and_not_stored(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    client.force_login(acting_reviewer)
    response = client.get(
        _status_url(application_with_agreement, local_agreement)
    )

    cache_control = response.headers.get("Cache-Control", "").lower()
    assert "private" in cache_control
    assert "no-store" in cache_control


def test_status_payload_excludes_snapshot_and_file_metadata(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    _document(
        local_agreement,
        status=GeneratedAgreementDocument.Status.PENDING,
        snapshot={"guardian_email": "secret-parent@example.test"},
        file_name="agreements/generated/secret-parent.pdf",
    )
    client.force_login(acting_reviewer)

    body = client.get(
        _status_url(application_with_agreement, local_agreement)
    ).content.decode()

    assert "secret-parent@example.test" not in body
    assert "secret-parent.pdf" not in body
    assert "snapshot" not in body
    assert "sha256" not in body


def test_status_404s_for_an_agreement_owned_by_another_member(
    client, acting_reviewer, application_with_agreement
):
    from apps.members.models import Member

    other_member = Member.objects.create(
        full_name="Cits Bērns",
        guardian=application_with_agreement.approved_member.guardian,
    )
    other_agreement = Agreement.objects.create(
        member=other_member,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-OTHER-001",
    )
    client.force_login(acting_reviewer)

    response = client.get(
        _status_url(application_with_agreement, other_agreement)
    )

    assert response.status_code == 404


def test_status_404s_for_a_replaced_agreement(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    replaced = Agreement.objects.create(
        member=application_with_agreement.approved_member,
        state=Agreement.State.SUPERSEDED,
        is_current=False,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-REPLACED-001",
    )
    client.force_login(acting_reviewer)

    response = client.get(_status_url(application_with_agreement, replaced))

    assert response.status_code == 404


def test_status_404s_for_a_nonlocal_agreement(
    client, acting_reviewer, application_with_agreement
):
    agreement = _current_agreement(application_with_agreement)
    Agreement.objects.filter(pk=agreement.pk).update(document_backend=DOCUSEAL)
    agreement.refresh_from_db()
    client.force_login(acting_reviewer)

    response = client.get(_status_url(application_with_agreement, agreement))

    assert response.status_code == 404


def test_status_requires_registration_admin_change_permission(
    client, reviewer, application_with_agreement, local_agreement
):
    client.force_login(reviewer)

    response = client.get(
        _status_url(application_with_agreement, local_agreement)
    )

    assert response.status_code == 403


def test_status_allows_staff_with_registration_change_permission(
    client, db, application_with_agreement, local_agreement
):
    from django.contrib.auth.models import Permission, User

    user = User.objects.create_user(username="hub_perm_staff", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="change_registrationapplication")
    )
    client.force_login(user)

    response = client.get(
        _status_url(application_with_agreement, local_agreement)
    )

    assert response.status_code == 200


def test_status_is_get_only(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    client.force_login(acting_reviewer)

    response = client.post(
        _status_url(application_with_agreement, local_agreement)
    )

    assert response.status_code == 405


# ---------------------------------------------------------------------------
# AJAX generation/retry on the existing review-action endpoint
# ---------------------------------------------------------------------------


def test_ajax_generate_returns_pending_json_without_mail_or_state_change(
    client,
    acting_reviewer,
    application_with_agreement,
    local_agreement,
    django_capture_on_commit_callbacks,
):
    client.force_login(acting_reviewer)
    mail.outbox.clear()

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        response = _ajax_post(
            client,
            application_with_agreement,
            {"action": "generate_pdf", "agreement_id": local_agreement.pk},
        )

    _assert_json_success(response)
    assert callbacks, "generation must queue the worker after commit"
    assert mail.outbox == []

    local_agreement.refresh_from_db()
    assert local_agreement.state == Agreement.State.GENERATED
    document = GeneratedAgreementDocument.objects.get(agreement=local_agreement)
    assert document.status == GeneratedAgreementDocument.Status.PENDING


def test_ajax_retry_returns_pending_json_without_mail_or_state_change(
    client,
    acting_reviewer,
    application_with_agreement,
    local_agreement,
    django_capture_on_commit_callbacks,
):
    failed = _failed_document(local_agreement)
    client.force_login(acting_reviewer)
    mail.outbox.clear()

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        response = _ajax_post(
            client,
            application_with_agreement,
            {"action": "retry_pdf", "agreement_id": local_agreement.pk},
        )

    _assert_json_success(response)
    assert callbacks, "retry must queue the worker after commit"
    assert mail.outbox == []

    local_agreement.refresh_from_db()
    assert local_agreement.state == Agreement.State.GENERATED
    failed.refresh_from_db()
    assert failed.status == GeneratedAgreementDocument.Status.PENDING
    assert failed.error_code == ""


def test_ajax_generate_requires_the_agreement_id_from_the_form(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    client.force_login(acting_reviewer)

    response = _ajax_post(
        client, application_with_agreement, {"action": "generate_pdf"}
    )

    _assert_safe_localized_error(response)
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=local_agreement
    ).exists()


def test_ajax_generate_rejects_an_unrelated_agreement_id(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    from apps.members.models import Member

    other_member = Member.objects.create(
        full_name="Cits Bērns",
        guardian=application_with_agreement.approved_member.guardian,
    )
    other_agreement = Agreement.objects.create(
        member=other_member,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-OTHER-002",
    )
    client.force_login(acting_reviewer)

    response = _ajax_post(
        client,
        application_with_agreement,
        {"action": "generate_pdf", "agreement_id": other_agreement.pk},
    )

    _assert_safe_localized_error(response)
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=local_agreement
    ).exists()
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=other_agreement
    ).exists()


def test_ajax_retry_maps_a_service_refusal_to_a_safe_localized_error(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    # There is no document row, so the real retry service raises its generic
    # ``not_retryable`` code. The AJAX caller must receive localized copy, not
    # that internal code or a traceback.
    client.force_login(acting_reviewer)

    response = _ajax_post(
        client,
        application_with_agreement,
        {"action": "retry_pdf", "agreement_id": local_agreement.pk},
    )

    _assert_safe_localized_error(response)
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=local_agreement
    ).exists()


def test_non_ajax_generate_keeps_the_existing_redirect_and_queue(
    client,
    acting_reviewer,
    application_with_agreement,
    local_agreement,
    django_capture_on_commit_callbacks,
):
    hub_url = reverse(
        "admin_hub:agreement", args=[application_with_agreement.pk]
    )
    client.force_login(acting_reviewer)
    mail.outbox.clear()

    with django_capture_on_commit_callbacks(execute=False):
        response = client.post(
            _action_url(application_with_agreement),
            {
                "action": "generate_pdf",
                "agreement_id": local_agreement.pk,
                "next": hub_url,
            },
        )

    assert response.status_code == 302
    assert response["Location"] == hub_url
    assert mail.outbox == []
    document = GeneratedAgreementDocument.objects.get(agreement=local_agreement)
    assert document.status == GeneratedAgreementDocument.Status.PENDING


def test_ajax_generate_rejects_a_replaced_agreement_id(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """A stale/replaced row must never be accepted by its old ID.

    The form is bound to the agreement rendered on the page. A superseded row
    belongs to the same member, so the ownership check alone would let it
    through; the current-row lookup and the service's own guard must both
    refuse it without writing a document.
    """
    replaced = Agreement.objects.create(
        member=application_with_agreement.approved_member,
        state=Agreement.State.SUPERSEDED,
        is_current=False,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-REPLACED-POST-001",
    )
    client.force_login(acting_reviewer)

    response = _ajax_post(
        client,
        application_with_agreement,
        {"action": "generate_pdf", "agreement_id": replaced.pk},
    )

    _assert_safe_localized_error(response)
    assert not GeneratedAgreementDocument.objects.filter(
        agreement=replaced
    ).exists()


def test_local_pdf_controls_require_registration_change_permission(
    client, reviewer, application_with_agreement, local_agreement
):
    """View-only staff may read the page but never receive a mutation form."""
    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert 'value="generate_pdf"' not in body
    assert 'value="retry_pdf"' not in body
    assert "Sagatavot PDF" not in body
    assert "Mēģināt vēlreiz" not in body
    # A view-only staff account must not get a JS-unlockable signing panel
    # either: the attribute feeds the client-side enablement path.
    assert 'data-pdf-signing-allowed="false"' in body


def test_approval_creates_a_local_agreement_under_the_configured_default(
    settings, submitted_application, reviewer
):
    """The real default reaches new rows through the approval path.

    Ordinary fixtures are pinned to the legacy backend (see the conftest
    note); this test applies the shipped default explicitly, approves an
    application and asserts the created row is local.
    """
    from apps.agreements.services import get_current_agreement
    from apps.registrations.services import approve_application

    settings.AGREEMENT_DOCUMENT_MODE = "local"

    approve_application(submitted_application, reviewer)

    agreement = get_current_agreement(submitted_application.approved_member)
    assert agreement is not None
    assert agreement.document_backend == LOCAL
