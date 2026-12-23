"""Django admin for registrations app."""

import datetime
from urllib.parse import urlencode

from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme

from apps.agreements.document_proxy import (
    audit_local_document_access,
    build_agreement_document_response,
)
from apps.agreements.messages import (
    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
    get_local_lifecycle_message,
)
from apps.agreements.models import Agreement
from apps.agreements.signed_artifact_proxy import build_signed_artifact_response
from apps.integrations import agreement_platform
from apps.agreements.services import (
    discontinue_agreement,
    get_current_agreement,
    is_signing_path_frozen,
    mark_agreement_sent,
    mark_agreement_signed,
    record_minor_amendment,
    regenerate_agreement,
    set_billing_setup,
    set_signing_path,
    start_material_amendment,
    sync_application_signing_path_to_agreement,
    upload_signed_artifact,
    void_agreement,
)
from apps.billing.models import MembershipPlan
from apps.billing.services import (
    DiscontinuationInvoiceError,
    NativeInvoiceIssuedSelected,
    PaidInvoiceSelected,
    recreate_missing_billing_record,
    renew_member_billing,
)
from apps.core.admin_links import admin_link
from apps.core.audit import record_audit_event
from apps.core.export import csv_response
from apps.core.models import AuditEvent
from apps.documents.admin_filters import RegistrationMedicalPermitStatusFilter
from apps.documents.medical_permits import (
    clear_medical_permit_confirmation,
    confirm_medical_permit,
    upload_application_medical_permit,
)
from apps.integrations.tasks import (
    enqueue_create_agreement_submission,
    enqueue_sync_agreement_submission,
)
from apps.members.models import TrainingGroup
from apps.members.models import Member
from apps.members.services import assign_training_group
from apps.registrations.exports import application_columns, application_row
from apps.registrations.imported_members import (
    ImportedMemberMatchError,
    imported_member_candidate,
)
from apps.registrations.models import (
    RegistrationApplication,
    RegistrationSubmissionDigestSettings,
)
from apps.registrations.services import (
    update_reviewed_fields,
    approve_application,
    reject_application,
    request_application_fix,
    resolve_application_corrections,
)


class RegistrationApplicationAdminForm(forms.ModelForm):
    """Reject a frozen signing-path change on the ordinary change form.

    The race-safe re-check still happens under the agreement row lock in
    ``save_model``; this only gives staff a field-level message instead of a
    request error when no concurrent freeze is involved.
    """

    class Meta:
        model = RegistrationApplication
        fields = "__all__"

    def clean_preferred_agreement_signing(self):
        value = self.cleaned_data.get("preferred_agreement_signing")
        instance = self.instance
        member = None
        if instance is not None and instance.pk and instance.approved_member_id:
            member = instance.approved_member
        if member is not None and value:
            agreement = get_current_agreement(member)
            if (
                agreement is not None
                and value != agreement.signing_path
                and is_signing_path_frozen(agreement)
            ):
                raise forms.ValidationError(
                    "Parakstīšanas veids ir fiksēts pēc līguma PDF sagatavošanas."
                )
        return value


@admin.register(RegistrationApplication)
class RegistrationApplicationAdmin(admin.ModelAdmin):
    form = RegistrationApplicationAdminForm
    list_display = (
        "member_full_name",
        "guardian_contact_email",
        "status",
        "submitted_at",
        "member_link",
        "agreement_status",
        "quick_actions",
    )
    list_filter = (
        "status",
        "preferred_agreement_signing",
        RegistrationMedicalPermitStatusFilter,
    )
    date_hierarchy = "submitted_at"
    ordering = ("-submitted_at",)
    search_fields = (
        "member_full_name",
        "parent_account__email",
        "guardian__first_name",
        "guardian__family_name",
    )
    readonly_fields = (
        "status",
        "submitted_at",
        "review_message",
        "reviewed_by",
        "reviewed_at",
        "approved_member",
        # Consent stamps are gate-controlled (P4 Slice C). Never editable in admin.
        "personal_data_consent_at",
        "personal_data_consent_version",
        "created_at",
        "updated_at",
    )

    actions = ["export_csv", "export_csv_with_sensitive"]

    change_form_template = "admin/registrations/registrationapplication/change_form.html"

    class Media:
        css = {"all": ["admin/css/review.css"]}
        js = ["admin/js/doc_lightbox.js"]

    def change_view(self, request, object_id, form_url="", extra_context=None):
        from django.contrib.admin.utils import unquote

        from apps.registrations.admin_panels import build_review_context

        extra_context = extra_context or {}
        app = self.get_object(request, unquote(object_id))
        if app is not None:
            extra_context.update(build_review_context(app))
        return super().change_view(request, object_id, form_url, extra_context)

    def changeform_view(
        self, request, object_id=None, form_url="", extra_context=None
    ):
        """Turn a frozen-path race refusal into an admin message, not a 500.

        Ordinary frozen-path edits are caught by the form's field validation;
        this covers the narrow case where a generation freeze commits between
        that validation and ``save_model``.
        """
        try:
            return super().changeform_view(
                request, object_id, form_url, extra_context
            )
        except ValueError as exc:
            message = get_local_lifecycle_message(str(exc))
            if message is None:
                raise
            self.message_user(request, message, level=messages.ERROR)
            return redirect(request.get_full_path())

    def get_urls(self):
        from django.urls import path

        custom = [
            path(
                "<int:object_id>/review-action/",
                self.admin_site.admin_view(self.review_action_view),
                name="registrations_registrationapplication_review-action",
            ),
            path(
                "<int:object_id>/edit-fields/",
                self.admin_site.admin_view(self.edit_fields_view),
                name="registrations_registrationapplication_edit-fields",
            ),
            path(
                "<int:object_id>/approve/",
                self.admin_site.admin_view(self.approve_view),
                name="registrations_registrationapplication_approve",
            ),
            path(
                "<int:object_id>/agreement/<int:agreement_id>/docuseal-document/",
                self.admin_site.admin_view(self.docuseal_document_view),
                name="registrations_registrationapplication_docuseal_document",
            ),
            path(
                "<int:object_id>/agreement/<int:agreement_id>/signed-artifact/upload/",
                self.admin_site.admin_view(self.signed_artifact_upload_view),
                name="registrations_registrationapplication_signed_artifact_upload",
            ),
            path(
                "<int:object_id>/agreement/<int:agreement_id>/signed-artifact/",
                self.admin_site.admin_view(self.signed_artifact_view),
                name="registrations_registrationapplication_signed_artifact",
            ),
        ]
        return custom + super().get_urls()

    def _change_redirect(self, object_id):
        return redirect(
            "admin:registrations_registrationapplication_change", object_id
        )

    def _changelist_redirect(self):
        return redirect("admin:registrations_registrationapplication_changelist")

    def _validated_next(self, request) -> str:
        """Return a `next` that is safe to redirect to, else ""."""
        nxt: str = request.GET.get("next") or request.POST.get("next", "")
        if nxt and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return nxt
        return ""

    def _after_review_redirect(self, request, object_id):
        """Honor a validated `next` (set by the changelist quick-action buttons so
        a list-triggered action returns to the list), else the change page."""
        nxt = self._validated_next(request)
        if nxt:
            return redirect(nxt)
        return self._change_redirect(object_id)

    def docuseal_document_view(self, request, object_id, agreement_id):
        """Stream the generated agreement PDF through the shared proxy.

        Authorization chain: ``has_change_permission`` on the application,
        then ownership of the agreement is enforced by the
        ``member_id=application.approved_member_id`` filter — a request for
        a foreign agreement is a deterministic 404. Default disposition is
        ``attachment`` (matches the family-hub link contract); ``inline`` is
        supported for iframe embeds; anything else is a 404.

        Latvian admin messages cover two error paths:

        * blank ``external_id`` — submission still pending;
        * ``AgreementPlatformError`` — provider failure surfaced as a
          fixed Latvian copy (never the raw provider exception text).

        Both error paths honour a validated `next` and otherwise redirect
        to the application's change page (the staff
        surface where the agreement actions already live).
        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)
        # Ownership guard: the agreement must belong to the application's
        # approved member, otherwise a cross-application guess of the
        # agreement pk is a deterministic 404.
        agreement = get_object_or_404(
            Agreement,
            pk=agreement_id,
            member_id=application.approved_member_id,
        )
        disposition = request.GET.get("disposition", "attachment")
        if disposition not in {"inline", "attachment"}:
            raise Http404
        if agreement.document_backend == Agreement.DocumentBackend.LOCAL:
            # Local rows never touch the provider: a stray external_id must
            # not route a local PDF through DocuSeal.
            try:
                response = build_agreement_document_response(
                    agreement, disposition=disposition, request=request
                )
            except Http404:
                raise
            except ValueError:
                self.message_user(
                    request,
                    "Lokālais līguma PDF nav pieejams. Sagatavojiet to no jauna.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            audit_local_document_access(
                agreement, request=request, disposition=disposition
            )
            return response
        if not agreement.external_id:
            self.message_user(
                request,
                "DocuSeal sūtījums vēl nav izveidots.",
                level=messages.ERROR,
            )
            return self._after_review_redirect(request, object_id)
        try:
            return build_agreement_document_response(
                agreement, disposition=disposition, request=request
            )
        except Http404:
            raise
        except agreement_platform.AgreementPlatformError:
            self.message_user(
                request,
                "Radās kļūda saziņā ar DocuSeal.",
                level=messages.ERROR,
            )
            return self._after_review_redirect(request, object_id)

    def signed_artifact_upload_view(self, request, object_id, agreement_id):
        """Sole upload surface for a signed PDF/.edoc artifact (P16-A).

        Authorization chain: ``has_change_permission`` on the application,
        then the agreement must belong to the application's approved member
        (foreign -> deterministic 404). POST-only; non-POST redirects to the
        change page. Service ``ValueError`` maps to a Latvian admin message;
        success shows a Latvian confirmation. Every return honours a
        validated ``next`` (Task 6's Hub agreement page posts here and
        expects to land back on itself), falling back to the change page
        exactly as before when no ``next`` is supplied — same contract as
        ``_after_review_redirect``.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)
        if request.method != "POST":
            return self._after_review_redirect(request, object_id)
        agreement = get_object_or_404(
            Agreement,
            pk=agreement_id,
            member_id=application.approved_member_id,
        )
        file_upload = request.FILES.get("signed_artifact")
        if file_upload is None:
            self.message_user(
                request,
                "Lūdzu izvēlieties parakstītā līguma failu.",
                level=messages.ERROR,
            )
            return self._after_review_redirect(request, object_id)
        try:
            upload_signed_artifact(agreement, file_upload, request.user)
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return self._after_review_redirect(request, object_id)
        self.message_user(request, "Parakstītais līgums augšupielādēts.")
        return self._after_review_redirect(request, object_id)

    def signed_artifact_view(self, request, object_id, agreement_id):
        """Stream a source-member signed artifact through the shared proxy.

        Same ownership chain as the upload view. Default disposition is
        ``attachment``; ``inline`` is allowed for staff PDF previews; any
        other value (or blank/missing artifact) is a 404.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)
        agreement = get_object_or_404(
            Agreement,
            pk=agreement_id,
            member_id=application.approved_member_id,
        )
        disposition = request.GET.get("disposition", "attachment")
        if disposition not in {"inline", "attachment"}:
            raise Http404
        return build_signed_artifact_response(
            agreement, disposition=disposition
        )

    def review_action_view(self, request, object_id):
        """Port of admin_review_detail's POST dispatch (every action except approve)."""
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)
        if request.method != "POST":
            return self._change_redirect(object_id)

        agreement = None
        if application.approved_member_id is not None:
            agreement = get_current_agreement(application.approved_member)

        # The disclosure forms POST `action` in the body; the changelist quick
        # actions ride the changelist form and pass `action` via the formaction
        # query string (the body's own `action` select is empty there).
        action = request.POST.get("action") or request.GET.get("action", "")

        if action == "request_fix":
            message = request.POST.get("review_message", "").strip()
            try:
                request_application_fix(application, request.user, message)
            except ValueError:
                self.message_user(
                    request, "Labojuma ziņojums ir obligāts.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "reject":
            message = request.POST.get("review_message", "").strip()
            try:
                reject_application(application, request.user, message)
            except ValueError as exc:
                raw = str(exc)
                if raw == "can only reject submitted application":
                    latvian = "Noraidīt var tikai iesniegtu pieteikumu."
                elif raw == "reject message is required":
                    latvian = "Noraidīšanas ziņojums ir obligāts."
                else:
                    # Unexpected state errors stay observable, not disguised.
                    raise
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            nxt = self._validated_next(request)
            if nxt:
                return redirect(nxt)
            return self._changelist_redirect()

        elif action == "resolve_corrections":
            try:
                resolve_application_corrections(application, request.user)
            except ValueError as exc:
                raw = str(exc)
                if raw == "cannot resolve corrections in this application state":
                    latvian = (
                        "Labojumus var atzīmēt kā atrisinātus tikai "
                        "pieteikumam statusā Jālabo."
                    )
                elif raw == "submitted application has unresolved corrections":
                    latvian = (
                        "Iesniegtam pieteikumam ir neatrisināti labojumu "
                        "pieprasījumi. Pārbaudiet pieteikuma stāvokli."
                    )
                else:
                    # Unexpected state errors stay observable, not disguised.
                    raise
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "assign_training_group":
            if application.approved_member_id is None:
                self.message_user(
                    request,
                    "Var piešķirt grupu tikai apstiprinātam pieteikumam.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            raw_group = request.POST.get("training_group", "").strip()
            selected_group = None
            if raw_group:
                try:
                    selected_group = TrainingGroup.objects.get(pk=int(raw_group))
                except (TrainingGroup.DoesNotExist, ValueError):
                    self.message_user(
                        request, "Nezināma treniņu grupa.", level=messages.ERROR
                    )
                    return self._change_redirect(object_id)
            assign_training_group(
                application.approved_member, selected_group, request.user
            )
            return self._change_redirect(object_id)

        elif action in {"generate_pdf", "retry_pdf"}:
            from django.http import JsonResponse

            is_ajax = (
                request.headers.get("x-requested-with") == "XMLHttpRequest"
            )

            def ajax_error(message: str):
                return JsonResponse({"error": message}, status=400)

            provided_agreement_id = request.POST.get(
                "agreement_id", ""
            ).strip()
            if is_ajax and not provided_agreement_id:
                return ajax_error(
                    "Līgums nav norādīts. Pārlādējiet lapu un mēģiniet vēlreiz."
                )
            if provided_agreement_id:
                try:
                    agreement_pk = int(provided_agreement_id)
                except ValueError:
                    agreement_pk = 0
                # Bind the action to the current agreement rendered in the
                # form. A replaced/superseded row belongs to the same member,
                # so ownership alone would accept a stale ID.
                agreement = Agreement.objects.filter(
                    pk=agreement_pk,
                    member_id=application.approved_member_id,
                    is_current=True,
                ).first()
                if agreement is None:
                    message = "Līgums nav atrasts vai nav pieejams."
                    if is_ajax:
                        return ajax_error(message)
                    self.message_user(
                        request, message, level=messages.ERROR
                    )
                    return self._after_review_redirect(request, object_id)
            if (
                agreement is None
                or agreement.document_backend
                != Agreement.DocumentBackend.LOCAL
            ):
                message = (
                    "Lokālo PDF var sagatavot tikai lokāli ģenerētam līgumam."
                )
                if is_ajax:
                    return ajax_error(message)
                self.message_user(
                    request,
                    message,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            # Import at call time so tests/patches resolve the module-level
            # service and so the rendering stack is never imported eagerly.
            from apps.agreements.document_generation import (
                local_document_status,
                request_document_generation,
                retry_document_generation,
            )

            try:
                if action == "generate_pdf":
                    request_document_generation(agreement, request.user)
                else:
                    retry_document_generation(agreement, request.user)
            except ValueError as exc:
                message = (
                    get_local_lifecycle_message(str(exc))
                    or "Lokālo līguma PDF nevar sagatavot."
                )
                if is_ajax:
                    return ajax_error(message)
                self.message_user(
                    request,
                    message,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            if is_ajax:
                from apps.agreements.models import GeneratedAgreementDocument

                document = GeneratedAgreementDocument.objects.filter(
                    agreement=agreement
                ).first()
                payload = local_document_status(agreement, document)
                payload["agreement_id"] = agreement.pk
                return JsonResponse(
                    payload, json_dumps_params={"ensure_ascii": False}
                )
            self.message_user(
                request, "Lokālā līguma PDF sagatavošana ielikta rindā."
            )
            return self._after_review_redirect(request, object_id)

        elif action == "mark_agreement_sent":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                mark_agreement_sent(agreement, request.user)
            except agreement_platform.AgreementPlatformDisabledError:
                self.message_user(
                    request,
                    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            except ValueError as exc:
                self.message_user(
                    request,
                    get_local_lifecycle_message(str(exc)) or str(exc),
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "mark_agreement_signed":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                mark_agreement_signed(agreement, request.user)
            except agreement_platform.AgreementPlatformDisabledError:
                self.message_user(
                    request,
                    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            except ValueError as exc:
                raw = str(exc)
                local_message = get_local_lifecycle_message(raw)
                if local_message is not None:
                    latvian = local_message
                elif raw == "billing plan required":
                    latvian = "Pirms parakstīšanas jāizvēlas norēķinu plāns."
                elif raw == "next year plan required":
                    latvian = "Nākamajam gadam izvēlieties aktīvu norēķinu plānu."
                elif raw == "first billing month required":
                    latvian = "Pirmais rēķina mēnesis ir obligāts."
                elif raw == "billing plan inactive":
                    latvian = "Izvēlētais norēķinu plāns nav aktīvs."
                else:
                    latvian = raw
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "set_billing_setup":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            raw_plan = request.POST.get("billing_plan", "").strip()
            if not raw_plan:
                self.message_user(
                    request, "Lūdzu izvēlieties norēķinu plānu.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            first_billing_month = request.POST.get("first_billing_month", "").strip()
            try:
                plan = MembershipPlan.objects.filter(
                    pk=int(raw_plan), is_active=True
                ).first()
            except (ValueError, TypeError):
                plan = None
            if plan is None:
                self.message_user(
                    request, "Nezināms norēķinu plāns.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                set_billing_setup(
                    agreement,
                    plan,
                    first_billing_month=first_billing_month,
                    actor=request.user,
                )
            except ValueError as exc:
                raw = str(exc)
                if raw == "next year plan required":
                    latvian = "Nākamajam gadam izvēlieties aktīvu norēķinu plānu."
                elif raw == "first billing month required":
                    latvian = "Pirmais rēķina mēnesis ir obligāts."
                elif raw == "billing plan inactive":
                    latvian = "Izvēlētais norēķinu plāns nav aktīvs."
                elif "first billing month must use YYYY-MM" in raw:
                    latvian = "Pirmajam mēnesim jābūt formātā GGGG-MM."
                else:
                    latvian = raw
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "set_signing_path":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            new_path = request.POST.get("signing_path", "").strip()
            if new_path not in {value for value, _label in Agreement.SigningPath.choices}:
                self.message_user(
                    request, "Nezināms parakstīšanas veids.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                set_signing_path(agreement, new_path, request.user)
            except ValueError as exc:
                self.message_user(
                    request,
                    get_local_lifecycle_message(str(exc)) or str(exc),
                    level=messages.ERROR,
                )
            return self._after_review_redirect(request, object_id)

        elif action == "void_agreement":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            reason = request.POST.get("void_reason", "").strip()
            try:
                void_agreement(agreement, request.user, reason)
            except agreement_platform.AgreementPlatformDisabledError:
                self.message_user(
                    request,
                    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "regenerate_agreement":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                regenerate_agreement(
                    application.approved_member,
                    signing_path=agreement.signing_path,
                    actor=request.user,
                )
            except ValueError as exc:
                msg = str(exc)
                if "active agreement cannot be replaced" in msg:
                    latvian = "Aktīvo līgumu nedrīkst aizvietot."
                else:
                    latvian = msg
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "retry_docuseal":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._change_redirect(object_id)
            if agreement.external_state != "failed":
                self.message_user(
                    request,
                    "Atkārtot var tikai neizdevušos sūtījumu.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            if (
                agreement.document_backend == Agreement.DocumentBackend.LOCAL
                or not getattr(
                    settings, "AGREEMENT_DOCUSEAL_CREATE_ENABLED", True
                )
            ):
                self.message_user(
                    request,
                    "Jaunu DocuSeal sūtījumu izveide ir izslēgta.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            try:
                enqueue_create_agreement_submission(
                    agreement.id,
                    send_email=(
                        agreement.signing_path == Agreement.SigningPath.ELECTRONIC
                    ),
                )
            except agreement_platform.AgreementPlatformDisabledError:
                self.message_user(
                    request,
                    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            return self._change_redirect(object_id)

        elif action == "sync_docuseal":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._change_redirect(object_id)
            if agreement.document_backend == Agreement.DocumentBackend.LOCAL:
                # Local rows never enter DocuSeal sync, even with a stray
                # external_id left behind by a failed legacy attempt.
                self.message_user(
                    request,
                    "Lokāliem līgumiem DocuSeal sinhronizācija nav pieejama.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            try:
                enqueue_sync_agreement_submission(agreement.id)
            except agreement_platform.AgreementPlatformDisabledError:
                self.message_user(
                    request,
                    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            return self._change_redirect(object_id)

        elif action == "minor_amendment":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._change_redirect(object_id)
            note = request.POST.get("note", "").strip()
            try:
                record_minor_amendment(agreement, request.user, note)
            except ValueError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                return self._change_redirect(object_id)
            return self._change_redirect(object_id)

        elif action == "material_amendment":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._change_redirect(object_id)
            note = request.POST.get("note", "").strip()
            try:
                start_material_amendment(agreement, request.user, note)
            except ValueError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                return self._change_redirect(object_id)
            return self._change_redirect(object_id)

        elif action == "discontinue_member":
            if agreement is None:
                self.message_user(
                    request, "Līgums nav sagatavots.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            # get_current_agreement resolves the application's own current
            # agreement; the explicit flag keeps a stale/forged request from
            # acting through this endpoint even if that assumption changes.
            if not agreement.is_current:
                self.message_user(
                    request,
                    "Darbība pieejama tikai parakstītam līgumam ar aktīvu dalību.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            if not self._signed_active_agreement(request, application, agreement):
                return self._after_review_redirect(request, object_id)
            effective_date_raw = request.POST.get("effective_date", "").strip()
            reason = request.POST.get("reason", "").strip()
            selected_invoices = request.POST.getlist("selected_invoices")
            if not effective_date_raw or not reason:
                self.message_user(
                    request,
                    "Norādiet spēkā stāšanās datumu un iemeslu.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            try:
                effective_date = datetime.date.fromisoformat(effective_date_raw)
            except ValueError:
                self.message_user(
                    request,
                    "Nederīgs spēkā stāšanās datums.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            try:
                selected_invoice_ids = [
                    int(value) for value in selected_invoices if value
                ]
            except (TypeError, ValueError):
                self.message_user(
                    request, "Nederīga rēķinu atlase.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                discontinue_agreement(
                    agreement,
                    request.user,
                    effective_date=effective_date,
                    reason=reason,
                    selected_invoice_ids=selected_invoice_ids,
                )
            except PaidInvoiceSelected:
                self.message_user(
                    request,
                    "Apmaksāts vai daļēji apmaksāts rēķins jāapstrādā manuāli "
                    "Invoice Ninja.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            except NativeInvoiceIssuedSelected:
                self.message_user(
                    request,
                    NativeInvoiceIssuedSelected.staff_message,
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            except DiscontinuationInvoiceError as exc:
                from apps.billing.controls import SAFETY_LABELS
                from apps.integrations.invoice_platform import LEGACY_BILLING_DISABLED_MESSAGE

                if str(exc) in (*SAFETY_LABELS.values(), LEGACY_BILLING_DISABLED_MESSAGE):
                    self.message_user(request, str(exc), level=messages.ERROR)
                    return self._after_review_redirect(request, object_id)
                raw = str(exc)
                if raw == "one or more selected invoices are foreign to this member":
                    latvian = (
                        "Atlasē ir šim biedram nepiederīgi vai nezināmi rēķini."
                    )
                else:
                    latvian = (
                        "Atlasītā rēķina stāvoklis neļauj to apstrādāt. "
                        "Pārbaudiet to Invoice Ninja."
                    )
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            except ValueError as exc:
                raw = str(exc)
                if raw == "one or more selected invoices are foreign to this member":
                    latvian = (
                        "Atlasē ir šim biedram nepiederīgi vai nezināmi rēķini."
                    )
                elif raw == "discontinuation requires a signed agreement":
                    latvian = (
                        "Darbība pieejama tikai parakstītam līgumam ar aktīvu "
                        "dalību."
                    )
                else:
                    # Unexpected state errors stay observable, not disguised.
                    raise
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            return self._after_review_redirect(request, object_id)

        elif action == "create_next_season_billing":
            if not self._signed_active_agreement(request, application, agreement):
                return self._after_review_redirect(request, object_id)
            if agreement.billing_plan_id is None:
                self.message_user(
                    request, "Līgumam nav norēķinu plāna.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            raw_plan = request.POST.get("billing_plan", "").strip()
            if not raw_plan:
                self.message_user(
                    request, "Lūdzu izvēlieties norēķinu plānu.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                plan = MembershipPlan.objects.filter(
                    pk=int(raw_plan), is_active=True
                ).first()
            except (ValueError, TypeError):
                plan = None
            if plan is None:
                self.message_user(
                    request, "Nezināms norēķinu plāns.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            if plan.season == agreement.billing_plan.season:
                self.message_user(
                    request,
                    "Nākamās sezonas plānam jāatšķiras no līguma sezonas.",
                    level=messages.ERROR,
                )
                return self._after_review_redirect(request, object_id)
            first_billing_month = request.POST.get("first_billing_month", "").strip()
            if not first_billing_month:
                self.message_user(
                    request, "Pirmais rēķina mēnesis ir obligāts.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                record = renew_member_billing(
                    application.approved_member,
                    plan,
                    first_billing_month=first_billing_month,
                    actor=request.user,
                )
            except ValueError as exc:
                raw = str(exc)
                if "first billing month must use YYYY-MM" in raw:
                    latvian = "Pirmajam mēnesim jābūt formātā GGGG-MM."
                else:
                    latvian = raw
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            if record is None:
                self.message_user(
                    request,
                    "Norēķinu ieraksts šai sezonai jau eksistē.",
                    level=messages.INFO,
                )
                return self._after_review_redirect(request, object_id)
            self.message_user(request, "Izveidots nākamās sezonas norēķinu ieraksts.")
            return self._after_review_redirect(request, object_id)

        elif action == "recreate_current_billing":
            if not self._signed_active_agreement(request, application, agreement):
                return self._after_review_redirect(request, object_id)
            confirmed = bool(request.POST.get("external_invoice_confirmed_absent"))
            try:
                recreate_missing_billing_record(
                    application.approved_member,
                    agreement,
                    external_invoice_confirmed_absent=confirmed,
                    actor=request.user,
                )
            except ValueError as exc:
                raw = str(exc)
                if "confirmation" in raw:
                    latvian = (
                        "Jāapstiprina, ka Invoice Ninja nav atbilstoša rēķina."
                    )
                elif raw == "billing record already exists for season":
                    latvian = "Norēķinu ieraksts šai sezonai jau eksistē."
                elif raw == "billing plan required":
                    latvian = "Līgumam nav norēķinu plāna."
                else:
                    latvian = raw
                self.message_user(request, latvian, level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            self.message_user(request, "Atjaunots trūkstošais norēķinu ieraksts.")
            return self._after_review_redirect(request, object_id)

        elif action == "medical_permit_upload":
            upload = request.FILES.get("medical_permit_file")
            if upload is None:
                self.message_user(
                    request, "Lūdzu izvēlieties failu.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
            try:
                upload_application_medical_permit(
                    application,
                    upload,
                    actor_label=f"staff: {request.user}",
                    actor=request.user,
                )
            except ValueError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                return self._after_review_redirect(request, object_id)
            self.message_user(request, "Veselības apliecība augšupielādēta.")
            return self._after_review_redirect(request, object_id)

        elif action == "confirm_medical_permit":
            permit = getattr(application, "medical_permit", None)
            if permit is None:
                self.message_user(
                    request,
                    "Veselības apliecība vēl nav izveidota.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            confirm_medical_permit(permit, actor=request.user)
            self.message_user(request, "Apstiprinājums reģistrēts.")
            return self._change_redirect(object_id)

        elif action == "clear_medical_permit_confirmation":
            permit = getattr(application, "medical_permit", None)
            if permit is None:
                self.message_user(
                    request,
                    "Veselības apliecība vēl nav izveidota.",
                    level=messages.ERROR,
                )
                return self._change_redirect(object_id)
            clear_medical_permit_confirmation(permit, actor=request.user)
            self.message_user(request, "Apstiprinājums noņemts.")
            return self._change_redirect(object_id)

        return self._change_redirect(object_id)

    def _signed_active_agreement(self, request, application, agreement) -> bool:
        """Shared guard for the signed-only billing actions: an approved
        member with a current SIGNED agreement and an active (not
        discontinued) status. Messages + redirects on failure."""
        if (
            application.approved_member_id is None
            or agreement is None
            or agreement.state != Agreement.State.SIGNED
            or application.approved_member.status != Member.Status.ACTIVE
        ):
            self.message_user(
                request,
                "Darbība pieejama tikai parakstītam līgumam ar aktīvu dalību.",
                level=messages.ERROR,
            )
            return False
        return True

    def edit_fields_view(self, request, object_id):
        """Apply a reviewer's in-place corrections from the Admin Hub cockpit.

        Lives on the admin rather than in ``apps.admin_hub`` so it inherits
        ``has_change_permission`` like every other mutation the Hub drives —
        the Hub's own views only require ``is_staff``. POST-only, because
        Django does not CSRF-protect GET and this writes personal data.

        The whitelist, the validation, the Member mirroring and the audit
        event all live in ``update_reviewed_fields``; this view only
        translates the result into a message and a redirect.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)
        if request.method != "POST":
            return self._after_review_redirect(request, object_id)
        try:
            changed, phone_discard_reason = update_reviewed_fields(
                application, data=request.POST, actor=request.user
            )
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return self._after_review_redirect(request, object_id)
        # An attempted "phone" edit that update_reviewed_fields could not
        # write anywhere gets its own message — without it, this case reads
        # exactly like submitting an unchanged value.
        if phone_discard_reason:
            self.message_user(request, phone_discard_reason, level=messages.WARNING)
        if changed:
            self.message_user(
                request, f"Saglabāti {len(changed)} lauki."
            )
        elif not phone_discard_reason:
            self.message_user(request, "Izmaiņu nebija.", level=messages.INFO)
        return self._after_review_redirect(request, object_id)

    def approve_view(self, request, object_id):
        """Confirm-then-commit approval (port of the views.py approve branch)."""
        if not self.has_change_permission(request):
            raise PermissionDenied
        application = get_object_or_404(RegistrationApplication, pk=object_id)

        if request.method != "POST":
            imported_candidate = None
            imported_conflict = False
            try:
                imported_candidate = imported_member_candidate(application)
            except ImportedMemberMatchError:
                imported_conflict = True
            active_training_groups = list(
                TrainingGroup.objects.filter(is_active=True).order_by("name")
            )
            context = {
                "title": "Apstiprināt pieteikumu",
                "original": application,
                "active_training_groups": active_training_groups,
                "imported_candidate": imported_candidate,
                "imported_conflict": imported_conflict,
                "opts": self.model._meta,
                **self.admin_site.each_context(request),
            }
            return render(
                request,
                "admin/registrations/registrationapplication/approve_confirm.html",
                context,
            )

        raw_group = request.POST.get("training_group", "").strip()
        selected_group = None
        if raw_group:
            try:
                selected_group = TrainingGroup.objects.get(pk=int(raw_group))
            except (TrainingGroup.DoesNotExist, ValueError):
                self.message_user(
                    request, "Nezināma treniņu grupa.", level=messages.ERROR
                )
                return self._after_review_redirect(request, object_id)
        try:
            existing_member_id = request.POST.get("existing_member")
            approve_application(
                application,
                request.user,
                training_group=selected_group,
                existing_member_id=int(existing_member_id) if existing_member_id else None,
            )
        except ImportedMemberMatchError:
            self.message_user(
                request,
                "Pirms apstiprināšanas pārbaudiet esošā dalībnieka datus un aizbildņa saistību.",
                level=messages.ERROR,
            )
            return self._after_review_redirect(request, object_id)
        except ValueError as exc:
            message = str(exc)
            if "inactive" in message:
                latvian = "Nevar piešķirt neaktīvu treniņu grupu apstiprināšanas brīdī."
            elif "submitted" in message:
                latvian = "Var apstiprināt tikai iesniegtus pieteikumus."
            else:
                latvian = "Pieteikumu nevarēja apstiprināt."
            self.message_user(request, latvian, level=messages.ERROR)
            return self._after_review_redirect(request, object_id)
        self.message_user(request, "Pieteikums apstiprināts.")
        return self._after_review_redirect(request, object_id)

    def get_queryset(self, request):
        # guardian_contact_email (list_display) traverses parent_account, and
        # guardian__first_name/family_name is searched — select_related avoids a changelist N+1.
        # approved_member is select_related so the quick_actions agreement lookup
        # doesn't re-fetch the member per row; the per-row get_current_agreement
        # query itself is acceptable for the modest review-queue size.
        return (
            super()
            .get_queryset(request)
            .select_related("guardian", "parent_account", "approved_member")
        )

    def _export_applications(self, request, queryset, *, sensitive: bool):
        # Self-sufficient: the guardian accessors traverse guardian + parent_account,
        # so apply select_related here (don't rely on the admin's get_queryset — the
        # method may be called with a bare queryset).
        queryset = queryset.select_related("guardian", "parent_account")
        rows = [application_row(a, sensitive=sensitive) for a in queryset]
        record_audit_event(
            action=str(AuditEvent.Action.DATA_EXPORTED),
            actor=request.user, request=request,
            target_type="registrationapplication",
            target_repr=f"registration export ({len(rows)} rows)",
            metadata={"count": len(rows), "sensitive": sensitive, "format": "csv"},
        )
        ts = timezone.localtime().strftime("%Y%m%d-%H%M")
        return csv_response(
            filename=f"registrations-{ts}.csv",
            columns=application_columns(sensitive=sensitive),
            rows=rows,
        )

    @admin.action(description="Eksportēt CSV (bez sensitīviem datiem)")
    def export_csv(self, request, queryset):
        return self._export_applications(request, queryset, sensitive=False)

    @admin.action(description="Eksportēt CSV ar sensitīviem datiem")
    def export_csv_with_sensitive(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Nepieciešamas superlietotāja tiesības.", level=messages.ERROR)
            return None
        return self._export_applications(request, queryset, sensitive=True)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("export_csv_with_sensitive", None)
        return actions

    @admin.display(description="Biedrs")
    def member_link(self, obj):
        # Fixed label (not the name) — the name is already in the member_full_name column.
        if obj.approved_member_id is None:
            return "—"
        return admin_link(obj.approved_member, label="Atvērt →")

    @admin.display(description="Līguma statuss")
    def agreement_status(self, obj):
        if obj.approved_member_id:
            agreement = get_current_agreement(obj.approved_member)
            if agreement is not None:
                return agreement.get_state_display()
        return "—"

    def quick_actions(self, obj) -> str:  # type: ignore[override]
        """Status-aware per-row quick actions on the changelist.

        The safe agreement transitions are real one-click POSTs to the
        review-action endpoint via bare ``formaction`` buttons that ride the
        changelist's own form + CSRF (the action rides the query string), plus
        an always-present open link.
        """
        if not obj.pk:
            return "-"
        change_url = reverse(
            "admin:registrations_registrationapplication_change", args=[obj.pk]
        )
        changelist_url = reverse(
            "admin:registrations_registrationapplication_changelist"
        )
        agreement_action = ""
        if obj.approved_member_id:
            agreement = get_current_agreement(obj.approved_member)
            label = action = ""
            if agreement and agreement.state == Agreement.State.GENERATED:
                label, action = "Atzīmēt nosūtītu", "mark_agreement_sent"
            elif agreement and agreement.state == Agreement.State.SENT:
                label, action = "Atzīmēt parakstītu", "mark_agreement_signed"
            if label:
                action_url = reverse(
                    "admin:registrations_registrationapplication_review-action",
                    args=[obj.pk],
                )
                formaction = (
                    f"{action_url}?{urlencode({'action': action, 'next': changelist_url})}"
                )
                # Bare button (no nested <form>, which the browser would drop): it
                # rides the changelist's own POST form + CSRF. `action` rides the
                # formaction query string to avoid colliding with the changelist's
                # own bulk-`action` <select>; `next` returns staff to the list.
                agreement_action = format_html(
                    '<button type="submit" class="button" formaction="{}" '
                    'formmethod="post">{} →</button> ',
                    formaction,
                    label,
                )
        return format_html(  # type: ignore[return-value,no-any-return]
            '{}<a href="{}">Atvērt →</a>', agreement_action, change_url
        )

    quick_actions.short_description = "Darbības"  # type: ignore[assignment,attr-defined]
    quick_actions.admin_order_field = "pk"  # type: ignore[assignment,attr-defined]

    def _lock_applicable_agreement(self, obj):
        """Lock the current agreement (if any) before the application write.

        This matches ``set_signing_path``'s lock order (agreement, then
        application) so the two writers cannot deadlock or race the freeze.
        """
        if not obj.approved_member_id:
            return None
        agreement = get_current_agreement(obj.approved_member)
        if agreement is None:
            return None
        return Agreement.objects.select_for_update(of=("self",)).get(
            pk=agreement.pk
        )

    def save_model(self, request, obj, form, change):
        """Persist the application and sync the agreement signing path.

        The agreement row is locked before the application is saved, and a
        frozen-path refusal rolls back both sides; unchanged values remain a
        no-op.
        """
        with transaction.atomic():
            locked_agreement = self._lock_applicable_agreement(obj)
            desired = obj.preferred_agreement_signing
            if (
                locked_agreement is not None
                and desired
                and desired != locked_agreement.signing_path
            ):
                if is_signing_path_frozen(locked_agreement):
                    raise ValueError("signing path is frozen")
                locked_agreement.signing_path = desired
                locked_agreement.save(
                    update_fields=["signing_path", "updated_at"]
                )
            super().save_model(request, obj, form, change)
            sync_application_signing_path_to_agreement(obj)


@admin.register(RegistrationSubmissionDigestSettings)
class RegistrationSubmissionDigestSettingsAdmin(admin.ModelAdmin):
    """Singleton digest settings — superuser-only, last success is readonly."""

    readonly_fields = ("last_successful_at",)
    filter_horizontal = ("recipients",)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        User = get_user_model()

        if db_field.name == "recipients":
            field = super().formfield_for_manytomany(db_field, request, **kwargs)
            field.queryset = User.objects.filter(is_active=True, is_staff=True)
            field.label_from_instance = lambda user: user.email
            return field
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
