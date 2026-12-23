"""Views for parent registration workflow."""

from smtplib import SMTPException
from typing import cast

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.db.models import Q
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from urllib.parse import urlparse

from apps.accounts.models import ParentAccount
from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY
from apps.accounts.services import issue_one_time_code, send_one_time_code_email
from apps.agreements.models import Agreement
from apps.agreements.presentation import (
    agreement_status_copy,
    lifecycle_history_items,
    lifecycle_status_copy,
)
from apps.agreements.services import (
    get_current_agreement,
)
from apps.agreements.signed_artifact_proxy import build_signed_artifact_response
from apps.analytics import services as analytics_services
from apps.analytics.consent import consent_dependent_page
from apps.analytics.sanitize import sanitize_referral_code
from apps.billing.models import BillingInvoice
from apps.billing.parent_portal import (
    family_summary,
    parent_invoice_groups,
    parent_native_deliveries,
)
from apps.documents.models import Document, MedicalPermit
from apps.documents.medical_permits import (
    can_parent_upload_application_medical_permit,
    medical_permit_status,
    medical_permit_status_label,
)
from apps.documents.ocr import decrypt_json
from apps.integrations.name_normalization import normalize_latvian_name
from apps.integrations.ocr import OCR_SUPPORTED_KINDS
from apps.integrations.ocr_messages import get_ocr_error_message
from apps.integrations.tasks import (
    enqueue_ocr_job,
)
from apps.members.models import Guardian, Member
from apps.registrations.forms import RegistrationApplicationForm
from apps.registrations.imported_members import (
    portal_imported_members,
    start_imported_member_application,
)
from apps.registrations.messages import (
    CONSENT_REQUIRED,
    SAVE_INDICATOR_ERROR,
    SAVE_INDICATOR_SAVED,
    SAVE_INDICATOR_SAVING,
    STEP_FIELD_FORMAT,
    STEP_FIELD_REQUIRED,
)
from apps.registrations.models import (
    PERSONAL_DATA_CONSENT_VERSION,
    RegistrationApplication,
)
from apps.registrations.presentation import (
    DOCUMENT_FIELD_ID_MAP,
    DOCUMENT_KIND_LABELS,
    FIELD_KIND_LABELS,
    FIELD_NAME_BY_KIND,
    active_documents_by_kind,
    documents_by_field_name,
    parse_ocr_summary,
    source_label,
    workspace_mode,
)
from apps.registrations.services import (
    can_edit_application,
    create_or_update_draft,
    get_application_prefill,
    submit_application,
)


REFERRAL_SESSION_KEY = "registration_referral_code"


def _has_reusable_guardian_document(account: ParentAccount) -> bool:
    """Return True when the account has a prior non-rejected application
    with an active guardian identity document."""
    has = RegistrationApplication.objects.filter(
        parent_account=account,
    ).exclude(
        status=RegistrationApplication.Status.REJECTED,
    ).exclude(
        status__isnull=True,
    ).filter(
        documents__kind=Document.Kind.GUARDIAN_IDENTITY,
        documents__deleted_at__isnull=True,
    ).exists()
    return bool(has)


def _get_reusable_guardian_document(account: ParentAccount) -> Document | None:
    """Return the active guardian identity document from the most recent
    prior non-rejected application, or None."""
    prior_app = (
        RegistrationApplication.objects.filter(
            parent_account=account,
        )
        .exclude(status=RegistrationApplication.Status.REJECTED)
        .exclude(status__isnull=True)
        .filter(
            documents__kind=Document.Kind.GUARDIAN_IDENTITY,
            documents__deleted_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )
    if prior_app is None:
        return None
    doc = prior_app.documents.filter(
        kind=Document.Kind.GUARDIAN_IDENTITY,
        deleted_at__isnull=True,
    ).select_related("extraction").first()
    return doc if isinstance(doc, Document) else None


def _current_parent_account(request: HttpRequest) -> ParentAccount | None:
    account_id = request.session.get(PARENT_ACCOUNT_SESSION_KEY)
    if not account_id:
        return None
    result: ParentAccount | None = ParentAccount.objects.filter(pk=account_id).first()
    return result


def _active_guardian_identity_exists(application: RegistrationApplication) -> bool:
    result: bool = application.documents.filter(
        kind=Document.Kind.GUARDIAN_IDENTITY,
        deleted_at__isnull=True,
    ).exists()
    return result


def _parent_can_view_application(
    application: RegistrationApplication,
    parent_account: ParentAccount | None,
) -> bool:
    result: bool = bool(
        parent_account and application.parent_account_id == parent_account.id
    )
    return result


@consent_dependent_page
def new_application(request: HttpRequest) -> HttpResponse:
    """GET /applications/new/ — bootstrap a fresh draft + redirect to workspace.

    P3.5: file uploads need an application_id (async endpoint scope), so
    /applications/new/ no longer renders its own form. On GET we always
    create a new blank draft (with guardian prefill from prior apps +
    reusable guardian doc copy) and redirect to /applications/<id>/, where
    async uploads work. Continuing an existing draft is the parent portal's
    job — this route is the explicit "start fresh" action.

    The synchronous POST path is retained as a no-JS fallback for clients
    that POST directly to this route (legacy bookmarks etc.).
    """
    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")

    reusable_doc = _get_reusable_guardian_document(account)
    has_existing = reusable_doc is not None

    if request.method == "POST":
        form = RegistrationApplicationForm(
            request.POST,
            request.FILES,
            is_submit=False,
            has_existing_document=has_existing,
        )
        if form.is_valid():
            # Defence in depth: re-sanitize at the persistence boundary so a
            # polluted session value (some other code path wrote it, or it
            # predates the /register/?ref= sanitizer) cannot land on
            # RegistrationApplication.referral_code.
            referral = sanitize_referral_code(
                request.session.get(REFERRAL_SESSION_KEY, "")
            )
            application = create_or_update_draft(
                data=form.cleaned_data,
                files=request.FILES,
                verified_account=account,
                reusable_guardian_document=reusable_doc if has_existing else None,
                referral_code=referral,
            )
            # Session referral is single-use: consume it so a later "start new
            # registration" in the same browser does not inherit stale attribution.
            request.session.pop(REFERRAL_SESSION_KEY, None)
            analytics_services.track_registration_start(
                request,
                referral_code=application.referral_code,
            )
            return redirect("registrations:application-workspace", application_id=application.id)
        return render(
            request,
            "registrations/new_registration.html",
            {
                "form": form,
                "field_source_labels": {},
                "has_reusable_guardian_document": has_existing,
            },
        )

    # GET: always create a fresh blank draft and redirect to its workspace.
    # "New registration" must be unconditional — continuing an existing draft
    # is the parent portal's job, not this route's.
    prefill = get_application_prefill(account)
    # Defence in depth: re-sanitize at the persistence boundary (see POST).
    referral = sanitize_referral_code(
        request.session.get(REFERRAL_SESSION_KEY, "")
    )
    application = create_or_update_draft(
        data=prefill,
        files={},
        verified_account=account,
        reusable_guardian_document=reusable_doc if has_existing else None,
        referral_code=referral,
    )
    # Session referral is single-use: consume it so a later "start new
    # registration" in the same browser does not inherit stale attribution.
    request.session.pop(REFERRAL_SESSION_KEY, None)
    analytics_services.track_registration_start(
        request,
        referral_code=application.referral_code,
    )
    return redirect(
        "registrations:application-workspace", application_id=application.id
    )


# ---------------------------------------------------------------------------
# Canonical application workspace
# ---------------------------------------------------------------------------


@consent_dependent_page
def application_workspace(request: HttpRequest, application_id: int) -> HttpResponse:
    """Unified application workspace — editable for draft/fix, read-only otherwise."""
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if not _parent_can_view_application(application, account):
        raise Http404

    editable = application.is_editable_by(account)
    guardian_profile_locked = editable and application.guardian_profile_populated
    response_status = 200

    if request.method == "POST":
        if not editable:
            raise Http404
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        # AJAX auto-save must never submit, even if the payload includes
        # submit_action=submit. Submission is a deliberate user click.
        submit_requested = (
            request.POST.get("submit_action") == "submit" and not is_ajax
        )
        form = RegistrationApplicationForm(
            request.POST,
            request.FILES,
            is_submit=submit_requested,
            has_existing_document=_active_guardian_identity_exists(application),
            has_existing_portrait=application.documents.filter(
                kind=Document.Kind.MEMBER_PORTRAIT, deleted_at__isnull=True,
            ).exists(),
            guardian_profile_locked=guardian_profile_locked,
        )
        if form.is_valid():
            try:
                application = create_or_update_draft(
                    data=form.cleaned_data,
                    files=request.FILES,
                    application=application,
                    verified_account=account,
                )
            except ValueError as exc:
                if is_ajax:
                    return JsonResponse(
                        {"errors": [{"field": "__all__", "label": "", "message": str(exc)}]},
                        status=400,
                    )
                raise
            if is_ajax:
                saved_at = timezone.now().replace(microsecond=0).isoformat()
                return JsonResponse(
                    {
                        "saved_at": saved_at,
                        "consent_recorded": bool(application.personal_data_consent_at),
                    },
                    status=200,
                )
            if submit_requested:
                try:
                    submit_application(application, account)
                except ValueError as exc:
                    form.add_error(None, str(exc))
                    response_status = 400
                else:
                    analytics_services.track_application_submitted(
                        request,
                        referral_code=application.referral_code,
                        application_status=application.status,
                    )
                    return redirect("registrations:parent-portal")
            else:
                return redirect("registrations:application-workspace", application_id=application.id)
        elif is_ajax:
            return JsonResponse(
                {"errors": form.error_summary_items()},
                status=400,
            )
        elif submit_requested:
            response_status = 400
    else:
        form = RegistrationApplicationForm(
            initial={
                "guardian_first_name": application.guardian_first_name,
                "guardian_family_name": application.guardian_family_name,
                "guardian_personal_id": application.guardian_pid,
                "guardian_email": application.guardian_contact_email,
                "guardian_phone": application.guardian_contact_phone,
                "guardian_declared_address": application.guardian_address,
                "member_full_name": application.member_full_name,
                "member_personal_id": application.member_personal_id,
                "member_birth_date": application.member_birth_date,
                "member_actual_address": application.member_actual_address,
                "member_same_address_as_guardian": application.member_same_address_as_guardian,
                "member_kit_size_shirt": application.member_kit_size_shirt_id,
                "preferred_agreement_signing": application.preferred_agreement_signing,
                "support_club_instead_of_multi_child_discount": application.support_club_instead_of_multi_child_discount,
                "preferred_payment_mode": application.preferred_payment_mode,
            },
            guardian_profile_locked=guardian_profile_locked,
        )

    ocr_decrypted_summaries: dict[str, list[tuple[str, str]] | None] = {}
    for doc in application.documents.filter(deleted_at__isnull=True).select_related("extraction"):
        extraction = getattr(doc, "extraction", None)
        if extraction is None or not extraction.encrypted_summary:
            continue
        try:
            summary = decrypt_json(extraction.encrypted_summary)
            ocr_decrypted_summaries[doc.kind] = parse_ocr_summary(str(summary))
        except Exception:
            ocr_decrypted_summaries[doc.kind] = None

    import json as _json

    pending_docs_qs = application.documents.filter(
        deleted_at__isnull=True,
        ocr_status=Document.OcrStatus.PENDING,
    )
    pending_by_kind = {doc.kind: doc.id for doc in pending_docs_qs}
    pending_document_ids_csv = ",".join(str(i) for i in pending_by_kind.values())
    pending_by_kind_json = _json.dumps(pending_by_kind)

    document_bound_fields = {
        kind: form[field_name]
        for kind, field_name in FIELD_NAME_BY_KIND.items()
    }

    agreement_status = None
    if application.approved_member_id is not None:
        agreement_status = agreement_status_copy(
            get_current_agreement(application.approved_member)
        )

    # P23 — medical-permit surface context (status, URLs, file availability).
    # After approval the form targets the member endpoint (the application
    # status stays "approved" while agreements move on — a signed agreement
    # must never block replacement uploads).
    _permit = getattr(application, "medical_permit", None)
    _permit_status = medical_permit_status(_permit)
    if application.approved_member_id is not None:
        _permit_upload_url = reverse(
            "registrations:member-medical-permit-upload",
            args=[application.approved_member_id],
        )
    else:
        _permit_upload_url = reverse(
            "registrations:application-medical-permit-upload",
            args=[application.pk],
        )
    medical_permit_context = {
        "status": _permit_status,
        "status_label": medical_permit_status_label(_permit_status),
        "warning": _permit_status in ("expiring", "expired"),
        "has_file": bool(_permit is not None and _permit.file),
        "filename": (
            _permit.original_filename if _permit is not None and _permit.file else ""
        ),
        "can_upload": can_parent_upload_application_medical_permit(application),
        "input_id": f"medical_permit_file_{application.pk}",
        "upload_url": _permit_upload_url,
        "preview_url": (
            reverse("registrations:medical-permit-preview", args=[_permit.pk])
            if _permit is not None and _permit.file
            else ""
        ),
        "download_url": (
            reverse("registrations:medical-permit-download", args=[_permit.pk])
            if _permit is not None and _permit.file
            else ""
        ),
    }

    return render(
        request,
        "registrations/application_workspace.html",
        {
            "application": application,
            "form": form,
            "guardian_profile_locked": guardian_profile_locked,
            "workspace_mode": workspace_mode(application, account),
            "agreement_status": agreement_status,
            "medical_permit": medical_permit_context,
            "document_state": active_documents_by_kind(application),
            "document_by_field": documents_by_field_name(application),
            "field_kind_labels": FIELD_KIND_LABELS,
            "document_field_id_map": DOCUMENT_FIELD_ID_MAP,
            "document_kind_labels": DOCUMENT_KIND_LABELS,
            "document_bound_fields": document_bound_fields,
            "field_source_labels": {
                name: source_label(value)
                for name, value in (application.field_sources or {}).items()
            },
            "ocr_decrypted_summaries": ocr_decrypted_summaries,
            "pending_document_ids_csv": pending_document_ids_csv,
            "pending_by_kind_json": pending_by_kind_json,
            # P4 Slice C — Latvian copy + version constant for the consent
            # gate, step-gating inline errors, and the auto-save indicator.
            # Centralised in `apps.registrations.messages` so no inline
            # English fallback can leak into parent-facing markup.
            "step_field_required_msg": STEP_FIELD_REQUIRED,
            "step_field_format_msg": STEP_FIELD_FORMAT,
            "consent_required_msg": CONSENT_REQUIRED,
            "save_indicator_saving_msg": SAVE_INDICATOR_SAVING,
            "save_indicator_saved_msg": SAVE_INDICATOR_SAVED,
            "save_indicator_error_msg": SAVE_INDICATOR_ERROR,
            "personal_data_consent_version": PERSONAL_DATA_CONSENT_VERSION,
        },
        status=response_status,
    )


def redirect_to_workspace(request: HttpRequest, application_id: int) -> HttpResponse:
    """Redirect legacy routes to canonical workspace.

    Non-owners get 404. All authorised owners are redirected to the
    canonical workspace regardless of application editability.
    """
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if not _parent_can_view_application(application, account):
        raise Http404
    return redirect("registrations:application-workspace", application_id=application.id)


@consent_dependent_page
def start_registration(request: HttpRequest) -> HttpResponse:
    """Guardian email entry route.

    GET: shows email entry page.
    POST: issues 6-digit one-time code, stores pending_verification_email
    in session, redirects to /register/verify/.
    """
    account = _current_parent_account(request)

    # Capture referral code from `?ref=` for analytics attribution (P10).
    # A valid code is stored in the session; an explicit invalid ref
    # clears any previously-stored code so stale attribution does not
    # leak forward.
    if request.method == "GET":
        ref = sanitize_referral_code(request.GET.get("ref", ""))
        if ref:
            request.session[REFERRAL_SESSION_KEY] = ref
        elif "ref" in request.GET:
            request.session.pop(REFERRAL_SESSION_KEY, None)

    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        if not email:
            return render(
                request,
                "registrations/start_registration.html",
                {"form": None, "error": "Ievadiet e-pasta adresi."},
            )

        try:
            validate_email(email)
        except ValidationError:
            return render(
                request,
                "registrations/start_registration.html",
                {"form": None, "error": "Ievadiet derīgu e-pasta adresi."},
                status=400,
            )

        # Bind the OTP to this browser session (OTP duplicate-submit fix):
        # make sure a persisted session key exists BEFORE issuing so the
        # idempotent-reuse / cross-session rejection rules have an anchor.
        if not request.session.session_key:
            request.session.save()
        origin_session_key = request.session.session_key

        try:
            raw_code = issue_one_time_code(
                email, origin_session_key=origin_session_key
            )
        except ValueError:
            return render(
                request,
                "registrations/start_registration.html",
                {"form": None, "error": "Pārāk daudz pieprasījumu. Mēģiniet vēlāk."},
            )
        try:
            send_one_time_code_email(email, raw_code)
        except SMTPException:
            return render(
                request,
                "registrations/start_registration.html",
                {"form": None, "error": "Neizdevās nosūtīt kodu. Lūdzu, mēģiniet vēlreiz."},
                status=400,
            )

        # Store pending email in session
        request.session["pending_verification_email"] = email

        return redirect("accounts:verify-one-time-code")

    return render(request, "registrations/start_registration.html", {"form": None})


def edit_registration(request: HttpRequest, application_id: int) -> HttpResponse:
    """Redirect legacy edit route to canonical workspace."""
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if not _parent_can_view_application(application, account):
        raise Http404
    return redirect("registrations:application-workspace", application_id=application.id)


@consent_dependent_page
def submit_registration(request: HttpRequest, application_id: int) -> HttpResponse:
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if request.method != "POST":
        raise Http404

    allowed = can_edit_application(application, account)
    if not allowed:
        raise Http404

    guardian_profile_locked = allowed and application.guardian_profile_populated

    form = RegistrationApplicationForm(
        request.POST,
        request.FILES,
        is_submit=True,
        has_existing_document=_active_guardian_identity_exists(application),
        has_existing_portrait=application.documents.filter(
            kind=Document.Kind.MEMBER_PORTRAIT, deleted_at__isnull=True,
        ).exists(),
        guardian_profile_locked=guardian_profile_locked,
    )
    if form.is_valid():
        application = create_or_update_draft(
            data=form.cleaned_data,
            files=request.FILES,
            application=application,
            verified_account=account,
        )
        try:
            submit_application(application, account)
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            analytics_services.track_application_submitted(
                request,
                referral_code=application.referral_code,
                application_status=application.status,
            )
            return redirect("registrations:parent-portal")

    return render(
        request,
        "registrations/application_workspace.html",
        {
            "form": form,
            "application": application,
            "guardian_profile_locked": guardian_profile_locked,
            "workspace_mode": workspace_mode(application, account),
            "document_state": active_documents_by_kind(application),
            "document_by_field": documents_by_field_name(application),
            "field_kind_labels": FIELD_KIND_LABELS,
            "document_field_id_map": DOCUMENT_FIELD_ID_MAP,
            "document_kind_labels": DOCUMENT_KIND_LABELS,
            "document_bound_fields": {
                kind: form[field_name]
                for kind, field_name in FIELD_NAME_BY_KIND.items()
            },
            "field_source_labels": {
                name: source_label(value)
                for name, value in (application.field_sources or {}).items()
            },
        },
        status=400,
    )


def _portal_primary_application(account: ParentAccount) -> RegistrationApplication | None:
    application = (
        account.applications.filter(
            status__in=(
                RegistrationApplication.Status.DRAFT,
                RegistrationApplication.Status.FIX_REQUESTED,
            )
        )
        .order_by("-updated_at", "-created_at")
        .first()
    )
    return cast(RegistrationApplication | None, application)


@consent_dependent_page
def parent_portal(request: HttpRequest) -> HttpResponse:
    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")

    # Handle continue-draft POST action
    if request.method == "POST" and request.POST.get("action") == "continue_draft":
        draft = _portal_primary_application(account)
        if draft:
            return redirect("registrations:application-workspace", application_id=draft.id)
    if request.method == "POST" and request.POST.get("action") == "complete_imported_member":
        try:
            member_id = int(request.POST.get("member", ""))
            if not 0 < member_id < 2**63:
                raise ValueError
            draft = start_imported_member_application(
                account, member_id, _get_reusable_guardian_document(account)
            )
        except (ValueError, Member.DoesNotExist) as exc:
            raise Http404 from exc
        return redirect("registrations:application-workspace", application_id=draft.pk)

    # Show all applications linked to this verified parent
    # select_related("guardian", "parent_account") avoids N+1 from the guardian-read accessors
    # (Slice B1) and from guardian_contact_email which traverses parent_account (Slice B2).
    # approved_member is selected so the P23 medical-permit portal block does not
    # re-fetch the member per approved card.
    applications = account.applications.select_related(
        "guardian", "parent_account", "approved_member"
    ).order_by("-created_at")
    has_draft = applications.filter(
        status__in=(
            RegistrationApplication.Status.DRAFT,
            RegistrationApplication.Status.FIX_REQUESTED,
        )
    ).exists()
    # P23 — one permit query for the whole portal, keyed by application and
    # member, so the per-card status/warning/URL computation never N+1s.
    _permit_rows = list(
        MedicalPermit.objects.filter(application__parent_account=account)
    )
    _permit_by_app = {p.application_id: p for p in _permit_rows}
    _permit_by_member = {p.member_id: p for p in _permit_rows if p.member_id}
    # Annotate each application with an is_editable flag for the template.
    for app in applications:
        app.can_edit = app.is_editable_by(account)
        agreement = None
        if app.approved_member_id is not None:
            agreement = get_current_agreement(app.approved_member)
        app.agreement_status = agreement_status_copy(agreement)
        app.lifecycle_status = (
            lifecycle_status_copy(agreement, app.approved_member)
            if app.approved_member_id is not None
            else ""
        )
        app.lifecycle_history_items = lifecycle_history_items(agreement)
        permit = _permit_by_app.get(app.pk)
        if permit is None and app.approved_member_id is not None:
            permit = _permit_by_member.get(app.approved_member_id)
        app.medical_permit = permit
        app.medical_permit_status = medical_permit_status(permit)
        app.medical_permit_status_label = medical_permit_status_label(
            app.medical_permit_status
        )
        app.medical_permit_warning = app.medical_permit_status in (
            "expiring",
            "expired",
        )
        app.medical_permit_has_file = bool(permit is not None and permit.file)
        app.medical_permit_filename = (
            permit.original_filename if permit is not None and permit.file else ""
        )
        app.medical_permit_preview_url = (
            reverse("registrations:medical-permit-preview", args=[permit.pk])
            if permit is not None and permit.file
            else ""
        )
        app.medical_permit_download_url = (
            reverse("registrations:medical-permit-download", args=[permit.pk])
            if permit is not None and permit.file
            else ""
        )
        app.can_upload_medical_permit = can_parent_upload_application_medical_permit(
            app
        )
        # Post-approval the card's form targets the member endpoint so a
        # signed agreement never blocks replacement uploads.
        if app.approved_member_id is not None:
            app.medical_permit_upload_url = reverse(
                "registrations:member-medical-permit-upload",
                args=[app.approved_member_id],
            )
        else:
            app.medical_permit_upload_url = reverse(
                "registrations:application-medical-permit-upload",
                args=[app.pk],
            )
        app.medical_permit_input_id = f"medical_permit_file_{app.pk}"
    # Personalized hero greeting — the account's canonical Guardian name, if on
    # file. Empty (fresh parent without a name yet) falls back to a plain greeting.
    guardian = Guardian.objects.filter(parent_account=account).first()
    greeting_name = guardian.display_name if guardian is not None else ""

    # P16-A: every owned artifact across all member agreements (current,
    # superseded, voided, discontinued), newest first per member. Rows carry
    # only same-origin proxy URLs — never storage/provider paths or filenames.
    artifact_groups = _parent_artifact_groups(account)
    deliveries = parent_native_deliveries(account)
    imported_members = list(portal_imported_members(account).order_by("full_name", "pk"))
    response = render(
        request,
        "registrations/parent_portal.html",
        {
            "account": account,
            "applications": applications,
            "has_draft": has_draft,
            "primary_application": _portal_primary_application(account),
            "greeting_name": greeting_name,
            "invoice_groups": parent_invoice_groups(account),
            "native_deliveries": deliveries,
            "native_summary": family_summary(deliveries),
            "artifact_groups": artifact_groups,
            "imported_members": imported_members,
        },
    )
    if deliveries or imported_members:
        response["Cache-Control"] = "private, no-store"
    return response


def _parent_artifact_groups(account: ParentAccount) -> list[dict[str, object]]:
    """Group the account's signed artifacts per member, newest first."""
    from django.urls import reverse as url_reverse

    agreements = (
        Agreement.objects.filter(member__guardian__parent_account=account)
        .exclude(signed_artifact="")
        .select_related("member")
        .order_by("member_id", "-signed_artifact_updated_at", "-pk")
    )
    groups: list[dict[str, object]] = []
    last_member_id: int | None = None
    for agreement in agreements:
        if agreement.member_id != last_member_id:
            last_member_id = agreement.member_id
            groups.append(
                {
                    "member_name": agreement.member.full_name,
                    "artifacts": [],
                }
            )
        artifacts = groups[-1]["artifacts"]
        assert isinstance(artifacts, list)
        artifacts.append(
            {
                "agreement": agreement,
                "state_label": str(agreement.get_state_display()),
                "download_url": str(
                    url_reverse(
                        "registrations:parent-signed-artifact",
                        args=[agreement.pk],
                    )
                ),
            }
        )
    return groups


def open_parent_invoice(request: HttpRequest, invoice_id: int) -> HttpResponse:
    """GET /portal/invoices/<id>/open/ — ownership-scoped proxy redirect.

    The parent must own the invoice through ParentAccount -> Guardian ->
    Member -> BillingRecord -> BillingInvoice, the invoice must be issued,
    and it must have a stored safe external URL with an http(s) scheme. All
    other cases return 404 so the existence of cross-family invoices is
    never revealed, and a non-http(s) URL (defense-in-depth against a future
    provider bug) is also refused.
    """
    from apps.integrations.invoice_platform import native_only

    if native_only():
        raise Http404

    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")

    invoice = (
        BillingInvoice.objects.filter(
            Q(sent_at__isnull=False) | Q(external_status="sent"),
            pk=invoice_id,
            billing_record__member__guardian__parent_account=account,
            cancelled_at__isnull=True,
        )
        .exclude(external_url="")
        .first()
    )
    if invoice is None:
        raise Http404
    # Defense-in-depth: refuse non-http(s) URLs in case a future provider
    # returns something exotic (e.g. javascript:, data:, file:).
    if urlparse(invoice.external_url).scheme not in ("http", "https"):
        raise Http404
    return redirect(invoice.external_url)


def open_parent_signed_artifact(
    request: HttpRequest, agreement_id: int
) -> HttpResponse:
    """GET /portal/agreements/<id>/signed-artifact/ — ownership-scoped proxy.

    The parent must own the Agreement through ParentAccount → Guardian →
    Member → Agreement, and the artifact must exist. No parent session
    redirects to the registration start; foreign/missing/blank artifacts and
    inline-disposition attempts are 404 (never 403) so artifact existence is
    never leaked. The response is always ``attachment``.
    """
    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")
    if request.GET.get("disposition", "attachment") != "attachment":
        raise Http404
    agreement = (
        Agreement.objects.filter(
            pk=agreement_id,
            member__guardian__parent_account=account,
        )
        .exclude(signed_artifact="")
        .first()
    )
    if agreement is None:
        raise Http404
    return build_signed_artifact_response(agreement, disposition="attachment")


def _staff_may_change_application(request: HttpRequest, application) -> bool:
    """Whether this request may change *application* in the Django admin.

    Delegates to the registered ``RegistrationApplicationAdmin`` so the
    permit proxy and the staff endpoints share one permission rule. Inactive
    or non-staff users are refused by the admin class itself.
    """
    from django.contrib import admin

    model_admin = admin.site._registry.get(RegistrationApplication)
    if model_admin is None:
        return False
    return bool(model_admin.has_change_permission(request, application))


def _is_trusted_permit_pdf(permit: MedicalPermit) -> bool:
    """True only when both the filename extension and declared MIME are PDF.

    Same narrow precedent as ``apps.documents.services._is_trusted_pdf``:
    only a genuinely labelled PDF may be framed same-origin. Anything else
    keeps the project default ``X-Frame-Options: DENY``.
    """
    filename = permit.original_filename or permit.file.name or ""
    extension_is_pdf = (
        "." in filename and filename.rsplit(".", 1)[1].lower() == "pdf"
    )
    content_type = (permit.content_type or "").split(";", 1)[0].strip().lower()
    return extension_is_pdf and content_type == "application/pdf"


def _medical_permit_response(
    request: HttpRequest, permit_id: int, *, disposition: str
) -> HttpResponse:
    """Stream a parent-owned or staff-authorized MedicalPermit stored file.

    Ownership runs through the permit's source application or (post-approval)
    its member — both keyed to the verified parent account. In addition, an
    authenticated active staff user may preview/download it when the
    registered ``RegistrationApplicationAdmin`` grants change permission for
    the source application; that is the same capability the Hub's upload
    control exposes. Anonymous visitors are redirected to the registration
    start; foreign permits, missing files and confirmation-only records are
    deterministic 404s so permit existence is never leaked. Accesses are
    audited with redacted metadata.

    Only an inline, genuinely PDF-labelled file opts into same-origin framing
    so the Hub can embed it; downloads and everything else stay ``DENY``.
    """
    from django.http import FileResponse

    from apps.core.audit import record_audit_event
    from apps.core.models import AuditEvent
    from apps.documents.models import MedicalPermit

    account = _current_parent_account(request)
    # A staff candidate must still pass the admin's object permission below;
    # this only avoids fetching a permit for visitors who can never qualify.
    staff_candidate = bool(
        request.user.is_authenticated
        and request.user.is_active
        and request.user.is_staff
    )
    if account is None and not staff_candidate:
        return redirect("registrations:start-registration")
    permit = (
        MedicalPermit.objects.filter(pk=permit_id)
        .select_related("application__parent_account", "member__guardian__parent_account")
        .first()
    )
    if permit is None:
        raise Http404
    owns = (
        account is not None
        and permit.application.parent_account_id == account.pk
    )
    if not owns and permit.member_id is not None and account is not None:
        owns = permit.member.guardian.parent_account_id == account.pk
    staff_allowed = staff_candidate and _staff_may_change_application(
        request, permit.application
    )
    if not owns and not staff_allowed:
        raise Http404
    if not permit.file:
        raise Http404
    record_audit_event(
        action=str(
            AuditEvent.Action.MEDICAL_PERMIT_PREVIEWED
            if disposition == "inline"
            else AuditEvent.Action.MEDICAL_PERMIT_DOWNLOADED
        ),
        target=permit,
        request=request,
        metadata={"source": permit.source},
    )
    try:
        permit.file.open("rb")
    except FileNotFoundError:
        raise Http404
    response = FileResponse(
        permit.file,
        as_attachment=disposition == "attachment",
        filename=permit.original_filename or "veselibas-aplieciba",
        content_type=permit.content_type or "application/octet-stream",
    )
    if disposition == "inline" and _is_trusted_permit_pdf(permit):
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


def medical_permit_preview(request: HttpRequest, permit_id: int) -> HttpResponse:
    return _medical_permit_response(request, permit_id, disposition="inline")


def medical_permit_download(request: HttpRequest, permit_id: int) -> HttpResponse:
    return _medical_permit_response(request, permit_id, disposition="attachment")


def _medical_permit_upload_payload(permit: MedicalPermit) -> dict[str, object]:
    """Card-update payload for a successful (201) parent permit upload.

    Carries exactly the safe fields the medical_permit_card needs to refresh
    itself in place after an async upload — filename, status, and the private
    preview/download URLs of the just-stored permit. Never file bytes, MIME
    sniffing data, or anything beyond the parent's own document references.
    """
    status = medical_permit_status(permit)
    return {
        "filename": permit.original_filename,
        "status": status,
        "status_label": medical_permit_status_label(status),
        "preview_url": reverse(
            "registrations:medical-permit-preview", args=[permit.pk]
        ),
        "download_url": reverse(
            "registrations:medical-permit-download", args=[permit.pk]
        ),
    }


def application_medical_permit_upload(
    request: HttpRequest, application_id: int
) -> HttpResponse:
    """POST — parent-owned application medical-permit upload (201 on success).

    Allowed only on the policy-allowed statuses (draft, fix_requested,
    submitted, approved); a rejected application is 404 even for the owner —
    the permit stays optional intake data. Foreign applications are 404;
    anonymous visitors follow the protected-parent redirect. Validation
    failures return 400. Success returns the card-update JSON payload.
    """
    from apps.documents.medical_permits import (
        can_parent_upload_application_medical_permit,
        upload_application_medical_permit,
    )

    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")
    if request.method != "POST":
        raise Http404
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    if application.parent_account_id != account.pk:
        raise Http404
    if not can_parent_upload_application_medical_permit(application):
        raise Http404
    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": "Fails nav izvēlēts."}, status=400)
    try:
        permit = upload_application_medical_permit(
            application,
            upload,
            actor_label=f"parent: {account.email}",
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(_medical_permit_upload_payload(permit), status=201)


def member_medical_permit_upload(request: HttpRequest, member_id: int) -> HttpResponse:
    """POST — guardian-owned member medical-permit upload (201 on success).

    Covers both the first permit for an approved child (creates a record
    linked to the member and its source application) and later replacements.
    Success returns the card-update JSON payload.
    """
    from apps.documents.medical_permits import upload_member_medical_permit
    from apps.members.models import Member

    account = _current_parent_account(request)
    if account is None:
        return redirect("registrations:start-registration")
    if request.method != "POST":
        raise Http404
    member = get_object_or_404(
        Member, pk=member_id, guardian__parent_account=account
    )
    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": "Fails nav izvēlēts."}, status=400)
    try:
        permit = upload_member_medical_permit(
            member, upload, actor_label=f"parent: {account.email}"
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(_medical_permit_upload_payload(permit), status=201)


def view_registration_summary(request: HttpRequest, application_id: int) -> HttpResponse:
    """Redirect legacy summary route to canonical workspace."""
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if not _parent_can_view_application(application, account):
        raise Http404
    return redirect("registrations:application-workspace", application_id=application.id)


def view_registration_detail(request: HttpRequest, application_id: int) -> HttpResponse:
    """Redirect legacy detail route to canonical workspace."""
    application = get_object_or_404(RegistrationApplication, pk=application_id)
    account = _current_parent_account(request)
    if not _parent_can_view_application(application, account):
        raise Http404
    return redirect("registrations:application-workspace", application_id=application.id)


# ---------------------------------------------------------------------------
# Async document upload + status polling (P3.5)
# ---------------------------------------------------------------------------


_VALID_DOCUMENT_KINDS = frozenset(value for value, _label in Document.Kind.choices)


def _ocr_extracted_fields(document: Document) -> dict[str, str]:
    """Map a completed Document's extraction to form-field-keyed values."""
    extraction = getattr(document, "extraction", None)
    if extraction is None:
        return {}
    try:
        payload = decrypt_json(extraction.encrypted_payload)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    person_fields = payload.get("person_fields") or {}
    if not isinstance(person_fields, dict):
        return {}

    first = normalize_latvian_name(person_fields.get("first_name", ""))
    last = normalize_latvian_name(person_fields.get("last_name", ""))
    pid = str(person_fields.get("personal_id", "")).strip()
    full_name = " ".join(part for part in (first, last) if part)

    fields: dict[str, str] = {}
    if document.kind == Document.Kind.GUARDIAN_IDENTITY:
        if first:
            fields["guardian_first_name"] = first
        if last:
            fields["guardian_family_name"] = last
        if pid:
            fields["guardian_personal_id"] = pid
    elif document.kind == Document.Kind.MEMBER_IDENTITY:
        if full_name:
            fields["member_full_name"] = full_name
        if pid:
            fields["member_personal_id"] = pid
        dob = str(person_fields.get("date_of_birth", "")).strip()
        if dob:
            fields["member_birth_date"] = dob
    return fields


def _json_error(code: str, status: int, **extra: object) -> JsonResponse:
    payload: dict[str, object] = {"error": code, **extra}
    return JsonResponse(payload, status=status)


@require_POST
def async_document_upload(
    request: HttpRequest, application_id: int
) -> HttpResponse:
    """POST /applications/<id>/documents/ — async upload + enqueue OCR.

    Returns 201 with JSON {document_id, kind, ocr_status} on success.
    """
    account = _current_parent_account(request)
    if account is None:
        return _json_error("not_authenticated", status=401)

    application = RegistrationApplication.objects.filter(pk=application_id).first()
    if application is None or application.parent_account_id != account.id:
        return _json_error("not_found", status=404)

    kind = request.POST.get("kind", "").strip()
    if kind not in _VALID_DOCUMENT_KINDS:
        return _json_error("invalid_kind", status=400)

    upload = request.FILES.get("file")
    if upload is None:
        return _json_error("missing_file", status=400)

    max_bytes = getattr(settings, "DOCUMENT_UPLOAD_MAX_BYTES", 8 * 1024 * 1024)
    if upload.size > max_bytes:
        return _json_error("file_too_large", status=413, max_bytes=max_bytes)

    allowed_types = getattr(
        settings,
        "DOCUMENT_UPLOAD_ALLOWED_CONTENT_TYPES",
        ("image/jpeg", "image/png", "image/webp", "application/pdf"),
    )
    content_type = getattr(upload, "content_type", "") or ""
    if content_type not in allowed_types:
        return _json_error("invalid_content_type", status=400)

    # Soft-delete prior active doc of the same kind.
    prior = application.documents.filter(
        kind=kind, deleted_at__isnull=True
    ).first()
    if prior is not None:
        prior.deleted_at = timezone.now()
        prior.save(update_fields=["deleted_at", "updated_at"])

    initial_status = (
        Document.OcrStatus.PENDING
        if kind in OCR_SUPPORTED_KINDS
        else Document.OcrStatus.NOT_REQUESTED
    )
    upload_bytes = upload.read()
    document = Document.objects.create(
        application=application,
        kind=kind,
        file=ContentFile(upload_bytes, name=upload.name),
        original_filename=upload.name,
        content_type=content_type,
        file_size=upload.size,
        ocr_status=initial_status,
    )

    if kind in OCR_SUPPORTED_KINDS:
        enqueue_ocr_job(document.id)

    return JsonResponse(
        {
            "document_id": document.id,
            "kind": document.kind,
            "ocr_status": document.ocr_status,
        },
        status=201,
    )


def document_ocr_status(
    request: HttpRequest, application_id: int, document_id: int
) -> HttpResponse:
    """GET /applications/<id>/documents/<doc_id>/status/ — polling endpoint."""
    account = _current_parent_account(request)
    if account is None:
        return _json_error("not_authenticated", status=401)

    document = (
        Document.objects.select_related("application", "extraction")
        .filter(pk=document_id, application_id=application_id)
        .first()
    )
    if document is None or document.application.parent_account_id != account.id:
        return _json_error("not_found", status=404)

    payload: dict[str, object] = {
        "ocr_status": document.ocr_status,
        "extracted_fields": _ocr_extracted_fields(document)
        if document.ocr_status == Document.OcrStatus.COMPLETED
        else {},
    }
    if document.ocr_status == Document.OcrStatus.FAILED:
        if document.ocr_error_code:
            payload["ocr_error_code"] = document.ocr_error_code
        payload["ocr_error_message"] = get_ocr_error_message(document.ocr_error_code)
    return JsonResponse(payload)
