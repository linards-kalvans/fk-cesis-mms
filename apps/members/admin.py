"""Django admin for members app."""

import datetime
import re

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.accounts.models import ParentAccount
from apps.accounts.services import change_parent_email
from apps.agreements.models import Agreement
from apps.agreements.document_proxy import (
    audit_local_document_access,
    build_agreement_document_response,
)
from apps.agreements.messages import (
    AGREEMENT_PROVIDER_DISABLED_MESSAGE,
    get_local_lifecycle_message,
)
from apps.agreements.signed_artifact_proxy import build_signed_artifact_response
from apps.agreements.services import (
    get_current_agreement,
    mark_agreement_sent,
    mark_agreement_signed,
    record_minor_amendment,
    regenerate_agreement,
    set_billing_setup,
    start_material_amendment,
    void_agreement,
)
from apps.billing.models import BillingRecord, MembershipPlan
from apps.billing.controls import BillingPlanningBlocked, safety_blocked_reason, staff_message
from apps.billing.services import (
    DiscontinuationInvoiceError,
    NativeInvoiceIssuedSelected,
    PaidInvoiceSelected,
    parse_first_billing_month,
    renew_member_billing,
)
from django.core.exceptions import ValidationError
from apps.core.admin_links import admin_link, admin_links
from apps.core.audit import record_audit_event
from apps.core.export import csv_response
from apps.core.models import AuditEvent
from apps.documents.admin_filters import MemberMedicalPermitStatusFilter
from apps.documents.medical_permits import (
    clear_medical_permit_confirmation,
    confirm_medical_permit,
    upload_member_medical_permit,
)
from apps.integrations import agreement_platform
from apps.integrations.invoice_platform import (
    LEGACY_BILLING_DISABLED_MESSAGE,
    legacy_billing_blocked,
)
from apps.integrations.tasks import (
    enqueue_create_agreement_submission,
    enqueue_push_billing_record,
    enqueue_sync_agreement_submission,
    enqueue_sync_billing_record_payments,
)
from apps.members.exports import member_columns, member_row
from apps.members.export_templates import render_member_export
from apps.members.family_hub import (
    _row_for_guardian,
    build_family_hub_context,
    build_family_queue_rows,
)
from apps.members.forms import MemberExportRunForm, MemberExportTemplateAdminForm
from apps.members.models import (
    Guardian,
    KitSizeOption,
    Member,
    MemberExportTemplate,
    TrainingGroup,
)
from apps.members.services import assign_training_group
from apps.registrations.imported_members import (
    ImportedMemberMatchError,
    imported_member_candidate,
)
from apps.registrations.models import RegistrationApplication
from apps.registrations.services import (
    approve_application,
    reject_application,
    request_application_fix,
)


# Only local-fragment anchors are accepted as a return-target. Anything else
# (full URL, javascript:, empty, …) is dropped so user input never controls
# a non-local redirect.
_HUB_ANCHOR_RE = re.compile(r"\Achild-(?:application|member)-\d+\Z")


class GuardianAdminForm(forms.ModelForm):
    email = forms.EmailField(label="E-pasts (pieslēgšanās)", required=True)
    phone = forms.CharField(label="Tālrunis", max_length=20, required=False)
    is_active = forms.BooleanField(label="Konts aktīvs", required=False)

    class Meta:
        model = Guardian
        fields = ("first_name", "family_name", "personal_id", "address")
        labels = {
            "first_name": "Vārds",
            "family_name": "Uzvārds",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        account = getattr(self.instance, "parent_account", None)
        if account is not None:
            self.fields["email"].initial = account.email
            self.fields["phone"].initial = account.phone
            self.fields["is_active"].initial = account.is_active

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        account = getattr(self.instance, "parent_account", None)
        clash = ParentAccount.objects.filter(email__iexact=email)
        if account is not None:
            clash = clash.exclude(pk=account.pk)
        if clash.exists():
            raise forms.ValidationError("E-pasts jau pieder citam kontam.")
        return email


@admin.register(Guardian)
class GuardianAdmin(admin.ModelAdmin):
    form = GuardianAdminForm
    list_display = (
        "display_name",
        "email",
        "phone",
        "next_family_action",
        "family_hub_link",
    )
    search_fields = (
        "first_name",
        "family_name",
        "parent_account__email",
        "personal_id",
    )
    readonly_fields = ("related_records", "display_name")
    fields = ("related_records", "first_name", "family_name", "display_name",
              "personal_id", "address",
              "email", "phone", "is_active")

    class Media:
        css = {"all": ["admin/fk_badges.css", "admin/family_hub.css"]}

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # Prefetch relations so next_family_action and related_records do not
        # issue per-guardian queries on the changelist.
        qs = qs.prefetch_related(
            "applications",
            "members__training_group",
            "members__billing_records",
            "members__agreements",
        )
        # Action-needed families first; the rest fall back to name + pk.
        needs_review_app = RegistrationApplication.objects.filter(
            guardian=OuterRef("pk"),
            status__in=(
                RegistrationApplication.Status.SUBMITTED,
                RegistrationApplication.Status.FIX_REQUESTED,
            ),
        )
        needs_review_agreement = Agreement.objects.filter(
            member__guardian=OuterRef("pk"),
            is_current=True,
        ).filter(
            Q(state__in=(Agreement.State.GENERATED, Agreement.State.SENT))
            | Q(external_state="failed")
            | (~Q(external_error_code="") & Q(external_error_code__isnull=False))
        )
        needs_review_billing = BillingRecord.objects.filter(
            member__guardian=OuterRef("pk"),
        ).filter(
            Q(status=BillingRecord.Status.DRAFT)
            | Q(
                status=BillingRecord.Status.CONFIRMED,
                external_status__in=("", "failed"),
            )
            | (~Q(external_error_code="") & Q(external_error_code__isnull=False))
        )
        action_priority = Case(
            When(Exists(needs_review_app), then=Value(3)),
            When(Exists(needs_review_agreement), then=Value(2)),
            When(Exists(needs_review_billing), then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        )
        return qs.annotate(action_priority=action_priority).order_by(
            "-action_priority", "first_name", "family_name", "pk"
        )

    def get_urls(self):
        custom = [
            path(
                "family-hub/",
                self.admin_site.admin_view(self.family_queue_view),
                name="members_guardian_family_queue",
            ),
            path(
                "<int:guardian_id>/family-hub/",
                self.admin_site.admin_view(self.family_hub_view),
                name="members_guardian_family_hub",
            ),
            path(
                "<int:guardian_id>/family-hub/action/",
                self.admin_site.admin_view(self.family_hub_action_view),
                name="members_guardian_family_hub_action",
            ),
            path(
                "<int:guardian_id>/family-hub/agreement/<int:agreement_id>/docuseal-document/",
                self.admin_site.admin_view(self.family_hub_docuseal_document_view),
                name="members_guardian_docuseal_document",
            ),
            path(
                "<int:guardian_id>/family-hub/agreement/<int:agreement_id>/signed-artifact/",
                self.admin_site.admin_view(self.family_hub_signed_artifact_view),
                name="members_guardian_signed_artifact",
            ),
        ]
        return custom + super().get_urls()

    @admin.display(description="Nākamā darbība")
    def next_family_action(self, obj):
        """Next action the staff user must take for this family.

        Reuses the same lane logic as the family hub / queue. Returns a link
        to the family hub when an action is needed, "—" otherwise. Reads
        prefetched relations populated by ``get_queryset`` — no per-row
        queries.
        """
        if obj.pk is None:
            return "—"
        row = _row_for_guardian(obj)
        next_action = row["next_action"] if row is not None else "—"
        if not next_action or next_action == "—":
            return "—"
        url = reverse("admin:members_guardian_family_hub", args=[obj.pk])
        return format_html(
            '<a href="{}">{}</a>', url, next_action
        )  # type: ignore[return-value,no-any-return]

    @admin.display(description="Ģimenes centrs")
    def family_hub_link(self, obj):
        if obj.pk is None:
            return "—"
        url = reverse("admin:members_guardian_family_hub", args=[obj.pk])
        return format_html(
            '<a href="{}">Atvērt centru →</a>', url
        )  # type: ignore[return-value,no-any-return]

    @admin.display(description="Pilns vārds")
    def display_name(self, obj):
        return obj.display_name or "—"

    @admin.display(description="Saistītie ieraksti")
    def related_records(self, obj):
        members = list(obj.members.prefetch_related("billing_records")) if obj.pk else []
        applications = list(obj.applications.all()) if obj.pk else []
        billing_records = [br for m in members for br in m.billing_records.all()]
        return format_html(
            "<strong>Biedri:</strong> {}<br>"
            "<strong>Pieteikumi:</strong> {}<br>"
            "<strong>Rēķini:</strong> {}",
            admin_links(members),
            admin_links(applications),
            admin_links(billing_records),
        )  # type: ignore[return-value,no-any-return]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        account = obj.parent_account
        new_phone = form.cleaned_data.get("phone", "")
        new_active = form.cleaned_data.get("is_active", False)
        if account.phone != new_phone or account.is_active != new_active:
            account.phone = new_phone
            account.is_active = new_active
            account.save(update_fields=["phone", "is_active", "updated_at"])
        new_email = form.cleaned_data.get("email", "")
        if new_email and new_email != account.email.lower():
            change_parent_email(account, new_email)

    # ------------------------------------------------------------------
    # Family hub views
    # ------------------------------------------------------------------

    def family_queue_view(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        context = {
            **self.admin_site.each_context(request),
            "title": "Ģimenes darbību centrs",
            "rows": build_family_queue_rows(),
            "opts": self.model._meta,
        }
        return TemplateResponse(
            request, "admin/members/guardian/family_queue.html", context
        )

    def family_hub_view(self, request, guardian_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        guardian = get_object_or_404(
            Guardian.objects.select_related("parent_account"), pk=guardian_id
        )
        from apps.billing import native_corrections, native_issuance

        family_corrections = (
            settings.LOCAL_BILLING_ENABLED and native_corrections.corrections_enabled()
            and native_corrections.user_can_correct(request.user)
        )
        # Pop the one-shot inline billing-setup error flash so a subsequent
        # GET (or a successful POST) does not re-render the same error.
        raw_errors = request.session.pop("hub_billing_setup_errors", {}) or {}
        billing_setup_errors = {
            int(pk): msg for pk, msg in raw_errors.items() if str(pk).isdigit()
        }
        imported_review_ids = set()
        for application in guardian.applications.filter(
            status=RegistrationApplication.Status.SUBMITTED
        ):
            try:
                if imported_member_candidate(application) is not None:
                    imported_review_ids.add(application.pk)
            except ImportedMemberMatchError:
                imported_review_ids.add(application.pk)
        context = {
            **self.admin_site.each_context(request),
            "title": f"Ģimenes centrs — {guardian.display_name or guardian.pk}",
            "guardian": guardian,
            "imported_review_ids": imported_review_ids,
            "legacy_billing_blocked": legacy_billing_blocked(),
            "action_url": reverse(
                "admin:members_guardian_family_hub_action", args=[guardian.pk]
            ),
            "hub": build_family_hub_context(
                guardian, billing_setup_errors=billing_setup_errors,
                correction_series=native_issuance.local_series_scope() if family_corrections else (),
            ),
            "opts": self.model._meta,
        }
        return TemplateResponse(
            request, "admin/members/guardian/family_hub.html", context
        )

    def family_hub_docuseal_document_view(self, request, guardian_id, agreement_id):
        """Stream the agreement PDF through the shared proxy.

        Refactored from a DocuSeal-URL redirect to a server-side stream so
        the same path serves both the inline preview (``?disposition=...``)
        and the forced download. Guardian ownership is enforced here; the
        proxy itself is a pure adapter. ``?disposition=attachment`` is the
        default (mirrors the hub download link); ``?disposition=inline``
        is supported for the iframe embed; any other value is a 404.
        """
        from django.http import Http404

        if not self.has_change_permission(request):
            raise PermissionDenied
        guardian = get_object_or_404(
            Guardian.objects.select_related("parent_account"), pk=guardian_id
        )
        agreement = self._get_guardian_agreement(guardian, agreement_id)
        return_anchor = request.GET.get("return_anchor", "")
        disposition = request.GET.get("disposition", "attachment")
        if disposition not in {"inline", "attachment"}:
            raise Http404
        if agreement.document_backend == Agreement.DocumentBackend.LOCAL:
            # Local rows never reach the provider, even with a stray
            # external_id from a failed legacy attempt.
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
                return self._family_hub_redirect(
                    guardian.pk, return_anchor=return_anchor
                )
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
            return self._family_hub_redirect(guardian.pk, return_anchor=return_anchor)
        try:
            return build_agreement_document_response(
                agreement, disposition=disposition, request=request
            )
        except Http404:
            raise
        except agreement_platform.AgreementPlatformError:
            # Latvian generic error — never the raw provider exception text.
            self.message_user(
                request,
                "Radās kļūda saziņā ar DocuSeal.",
                level=messages.ERROR,
            )
            return self._family_hub_redirect(guardian.pk, return_anchor=return_anchor)

    def family_hub_signed_artifact_view(self, request, guardian_id, agreement_id):
        """Stream a signed PDF/.edoc artifact through the shared proxy (P16-A).

        Guardian ownership is enforced via the guardian→member→Agreement chain
        (``_get_guardian_agreement``); foreign/missing agreements and blank
        artifacts are deterministic 404s. Always ``attachment``.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied
        guardian = get_object_or_404(
            Guardian.objects.select_related("parent_account"), pk=guardian_id
        )
        agreement = self._get_guardian_agreement(guardian, agreement_id)
        return build_signed_artifact_response(
            agreement, disposition="attachment"
        )

    def family_hub_action_view(self, request, guardian_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        if request.method != "POST":
            return self._family_hub_redirect(guardian_id)
        guardian = get_object_or_404(
            Guardian.objects.select_related("parent_account"), pk=guardian_id
        )
        return_anchor = request.POST.get("return_anchor", "")
        action = request.POST.get("action", "").strip()
        handler = getattr(self, f"_family_hub_handle_{action}", None)
        if handler is None:
            self.message_user(
                request, f"Nezināma darbība: {action or '—'}.",
                level=messages.ERROR,
            )
            return self._family_hub_redirect(
                guardian.pk, return_anchor=return_anchor
            )
        try:
            handler(request, guardian)
        except PermissionDenied:
            raise
        except Http404:
            raise
        except Exception as exc:  # surface unexpected as admin error message
            self.message_user(request, str(exc), level=messages.ERROR)
        return self._family_hub_redirect(guardian.pk, return_anchor=return_anchor)

    def _family_hub_redirect(self, guardian_id, return_anchor=""):
        response = redirect("admin:members_guardian_family_hub", guardian_id)
        if return_anchor and _HUB_ANCHOR_RE.fullmatch(return_anchor):
            response["Location"] = f"{response["Location"]}#{return_anchor}"
        return response

    def _get_guardian_application(self, guardian, application_id):
        return get_object_or_404(
            RegistrationApplication.objects.select_related("guardian"),
            pk=application_id,
            guardian=guardian,
        )

    def _get_guardian_agreement(self, guardian, agreement_id):
        from apps.agreements.models import Agreement

        return get_object_or_404(
            Agreement.objects.select_related("member__guardian"),
            pk=agreement_id,
            member__guardian=guardian,
        )

    def _get_guardian_member(self, guardian, member_id):
        return get_object_or_404(Member, pk=member_id, guardian=guardian)

    def _get_guardian_billing_record(self, guardian, billing_record_id):
        return get_object_or_404(
            BillingRecord.objects.select_related("member__guardian"),
            pk=billing_record_id,
            member__guardian=guardian,
        )

    def _resolve_training_group(self, request, raw):
        if not raw:
            return None
        try:
            return TrainingGroup.objects.get(pk=int(raw))
        except (TrainingGroup.DoesNotExist, ValueError, TypeError):
            self.message_user(
                request, "Nezināma treniņu grupa.", level=messages.ERROR
            )
            return None

    # ------------------------------------------------------------------
    # Action handlers (one per `action` value)
    # ------------------------------------------------------------------

    def _family_hub_handle_approve_application(self, request, guardian):
        application = self._get_guardian_application(
            guardian, request.POST.get("application_id", "")
        )
        selected_group = self._resolve_training_group(
            request, request.POST.get("training_group", "")
        )
        try:
            approve_application(
                application, request.user, training_group=selected_group
            )
        except ImportedMemberMatchError:
            self.message_user(
                request,
                "Atveriet pieteikuma apstiprināšanu, lai pārbaudītu esošo dalībnieku.",
                level=messages.ERROR,
            )
            return
        except ValueError as exc:
            raw = str(exc)
            if "inactive" in raw:
                latvian = "Nevar piešķirt neaktīvu treniņu grupu apstiprināšanas brīdī."
            elif "submitted" in raw:
                latvian = "Var apstiprināt tikai iesniegtus pieteikumus."
            else:
                latvian = raw
            self.message_user(request, latvian, level=messages.ERROR)
            return
        self.message_user(request, "Pieteikums apstiprināts.")

    def _family_hub_handle_request_fix(self, request, guardian):
        application = self._get_guardian_application(
            guardian, request.POST.get("application_id", "")
        )
        message = request.POST.get("review_message", "").strip()
        try:
            request_application_fix(application, request.user, message)
        except ValueError:
            self.message_user(
                request, "Labojuma ziņojums ir obligāts.", level=messages.ERROR
            )
            return
        self.message_user(request, "Pieprasīts labojums.")

    def _family_hub_handle_reject(self, request, guardian):
        application = self._get_guardian_application(
            guardian, request.POST.get("application_id", "")
        )
        message = request.POST.get("review_message", "").strip()
        try:
            reject_application(application, request.user, message)
        except ValueError:
            self.message_user(
                request, "Noraidīšanas ziņojums ir obligāts.", level=messages.ERROR
            )
            return
        self.message_user(request, "Pieteikums noraidīts.")

    def _family_hub_handle_assign_training_group(self, request, guardian):
        member = self._get_guardian_member(
            guardian, request.POST.get("member_id", "")
        )
        group = self._resolve_training_group(
            request, request.POST.get("training_group", "")
        )
        if group is None:
            self.message_user(
                request, "Lūdzu izvēlieties treniņu grupu.", level=messages.ERROR
            )
            return
        assign_training_group(member, group, request.user)
        self.message_user(request, "Treniņu grupa piešķirta.")

    def _family_hub_handle_mark_agreement_sent(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        try:
            mark_agreement_sent(agreement, request.user)
        except agreement_platform.AgreementPlatformDisabledError:
            self.message_user(
                request,
                AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                level=messages.ERROR,
            )
            return
        except ValueError as exc:
            raw = str(exc)
            local_message = get_local_lifecycle_message(raw)
            if local_message is not None:
                latvian = local_message
            elif "cannot mark sent from state" in raw:
                latvian = "Līgumu nevar atzīmēt kā nosūtītu šajā stāvoklī."
            else:
                latvian = raw
            self.message_user(request, latvian, level=messages.ERROR)
            return
        self.message_user(request, "Līgums atzīmēts kā nosūtīts.")

    def _family_hub_handle_mark_agreement_signed(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        try:
            mark_agreement_signed(agreement, request.user)
        except agreement_platform.AgreementPlatformDisabledError:
            self.message_user(
                request,
                AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                level=messages.ERROR,
            )
            return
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
            return
        self.message_user(request, "Līgums atzīmēts kā parakstīts.")

    def _family_hub_handle_set_billing_setup(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        raw_plan = request.POST.get("billing_plan", "").strip()
        if not raw_plan:
            self.message_user(
                request, "Lūdzu izvēlieties norēķinu plānu.", level=messages.ERROR
            )
            return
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
            return
        first_billing_month = request.POST.get("first_billing_month", "").strip()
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
                # Unmapped errors keep the existing top-level admin message
                # behavior (out of scope for the inline-error spec).
                self.message_user(request, raw, level=messages.ERROR)
                return
            # Mapped errors are surfaced as a one-shot inline error beside the
            # matching agreement's billing-plan form on the next hub GET —
            # never as a global admin message.
            self._flash_billing_setup_error(request, agreement.pk, latvian)
            return
        self.message_user(request, "Norēķinu plāns saglabāts.")

    def _flash_billing_setup_error(self, request, agreement_id, message):
        """Persist a one-shot inline billing-setup error keyed by agreement id.

        Consumed (and cleared) by ``family_hub_view`` on the next GET. Stays
        local to this handler — only the mapped errors from
        ``_family_hub_handle_set_billing_setup`` take this path; everything
        else keeps the existing top-level admin-message behavior.
        """
        bucket = dict(request.session.get("hub_billing_setup_errors") or {})
        bucket[str(agreement_id)] = message
        request.session["hub_billing_setup_errors"] = bucket

    def _family_hub_handle_generate_pdf(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        self._request_local_document(request, agreement, retry=False)

    def _family_hub_handle_retry_pdf(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        self._request_local_document(request, agreement, retry=True)

    def _request_local_document(self, request, agreement, *, retry: bool):
        """Delegate explicit local generation to the agreement domain.

        The family hub never renders or publishes a PDF itself; it only asks
        the documented service to freeze/queue the job. Non-local rows are
        refused without touching a provider.
        """
        if agreement.document_backend != Agreement.DocumentBackend.LOCAL:
            self.message_user(
                request,
                "Lokālo PDF var sagatavot tikai lokāli ģenerētam līgumam.",
                level=messages.ERROR,
            )
            return
        from apps.agreements.document_generation import (
            request_document_generation,
            retry_document_generation,
        )

        try:
            if retry:
                retry_document_generation(agreement, request.user)
            else:
                request_document_generation(agreement, request.user)
        except ValueError as exc:
            self.message_user(
                request,
                get_local_lifecycle_message(str(exc))
                or "Lokālo līguma PDF nevar sagatavot.",
                level=messages.ERROR,
            )
            return
        self.message_user(
            request, "Lokālā līguma PDF sagatavošana ielikta rindā."
        )

    def _family_hub_handle_retry_docuseal(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        if agreement.external_state != "failed":
            self.message_user(
                request,
                "Atkārtot var tikai neizdevušos sūtījumu.",
                level=messages.ERROR,
            )
            return
        if (
            agreement.document_backend == Agreement.DocumentBackend.LOCAL
            or not getattr(settings, "AGREEMENT_DOCUSEAL_CREATE_ENABLED", True)
        ):
            self.message_user(
                request,
                "Jaunu DocuSeal sūtījumu izveide ir izslēgta.",
                level=messages.ERROR,
            )
            return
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
            return
        self.message_user(request, "DocuSeal izsūtīšana ielikta rindā.")

    def _family_hub_handle_sync_docuseal(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        if agreement.document_backend == Agreement.DocumentBackend.LOCAL:
            self.message_user(
                request,
                "Lokāliem līgumiem DocuSeal sinhronizācija nav pieejama.",
                level=messages.ERROR,
            )
            return
        try:
            enqueue_sync_agreement_submission(agreement.id)
        except agreement_platform.AgreementPlatformDisabledError:
            self.message_user(
                request,
                AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                level=messages.ERROR,
            )
            return
        self.message_user(request, "DocuSeal statusa pārbaude ielikta rindā.")

    def _family_hub_handle_void_agreement(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        reason = request.POST.get("void_reason", "").strip()
        try:
            void_agreement(agreement, request.user, reason)
        except agreement_platform.AgreementPlatformDisabledError:
            self.message_user(
                request,
                AGREEMENT_PROVIDER_DISABLED_MESSAGE,
                level=messages.ERROR,
            )
            return
        self.message_user(request, "Līgums atcelts.")

    def _family_hub_handle_regenerate_agreement(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        try:
            regenerate_agreement(
                agreement.member,
                signing_path=agreement.signing_path,
                actor=request.user,
            )
        except ValueError as exc:
            raw = str(exc)
            if "active agreement cannot be replaced" in raw:
                latvian = "Aktīvo līgumu nedrīkst aizvietot."
            else:
                latvian = raw
            self.message_user(request, latvian, level=messages.ERROR)
            return
        self.message_user(request, "Līgums sagatavots no jauna.")

    def _family_hub_handle_minor_amendment(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        note = request.POST.get("note", "").strip()
        try:
            record_minor_amendment(agreement, request.user, note)
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return
        self.message_user(request, "Neliels labojums pievienots.")

    def _family_hub_handle_material_amendment(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        note = request.POST.get("note", "").strip()
        try:
            start_material_amendment(agreement, request.user, note)
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return
        self.message_user(request, "Sākta būtisku izmaiņu procedūra.")

    def _family_hub_handle_discontinue_member(self, request, guardian):
        agreement = self._get_guardian_agreement(
            guardian, request.POST.get("agreement_id", "")
        )
        effective_date_raw = request.POST.get("effective_date", "").strip()
        reason = request.POST.get("reason", "").strip()
        selected_invoices = request.POST.getlist("selected_invoices")
        if not effective_date_raw or not reason:
            self.message_user(
                request,
                "Norādiet spēkā stāšanās datumu un iemeslu.",
                level=messages.ERROR,
            )
            return
        try:
            effective_date = datetime.date.fromisoformat(effective_date_raw)
        except ValueError:
            self.message_user(
                request,
                "Nederīgs spēkā stāšanās datums.",
                level=messages.ERROR,
            )
            return
        try:
            from apps.agreements.services import discontinue_agreement

            discontinue_agreement(
                agreement,
                request.user,
                effective_date=effective_date,
                reason=reason,
                selected_invoice_ids=[int(i) for i in selected_invoices if i],
            )
        except PaidInvoiceSelected:
            self.message_user(
                request,
                "Atlasīts apmaksāts rēķins. Pirms turpināt, atmaksājiet to Invoice Ninja.",
                level=messages.ERROR,
            )
            return
        except NativeInvoiceIssuedSelected:
            self.message_user(
                request,
                NativeInvoiceIssuedSelected.staff_message,
                level=messages.ERROR,
            )
            return
        except DiscontinuationInvoiceError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return
        self.message_user(request, "Dalība pārtraukta.")

    def _family_hub_handle_confirm_billing(self, request, guardian):
        record = self._get_guardian_billing_record(
            guardian, request.POST.get("billing_record_id", "")
        )
        # Same row-lock discipline as the billing admin confirm view: a
        # concurrent draft reassignment either commits first (this confirms its
        # new amounts) or waits. The status re-read under the lock is what
        # makes the ordering safe.
        with transaction.atomic():
            locked = BillingRecord.objects.select_for_update().get(pk=record.pk)
            if locked.status == BillingRecord.Status.DRAFT:
                if reason := safety_blocked_reason():
                    self.message_user(request, staff_message(reason), level=messages.ERROR)
                    return
                locked.status = BillingRecord.Status.CONFIRMED
                locked.save(update_fields=["status", "updated_at"])
                record_audit_event(
                    action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
                    actor=request.user, request=request, target=locked,
                )
                self.message_user(request, "Norēķinu ieraksts apstiprināts.")
            else:
                self.message_user(
                    request, "Ieraksts jau ir apstiprināts.", level=messages.INFO
                )

    def _family_hub_handle_push_billing(self, request, guardian):
        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return
        record = self._get_guardian_billing_record(
            guardian, request.POST.get("billing_record_id", "")
        )
        if record.status != BillingRecord.Status.CONFIRMED:
            self.message_user(
                request,
                "Vispirms apstipriniet ierakstu.",
                level=messages.ERROR,
            )
            return
        if record.external_status == "pending":
            # The enqueue is a no-op while a claim is committed; do not tell
            # staff a new push was queued.
            self.message_user(
                request,
                "Rēķinu izrakstīšana jau notiek. Uzgaidiet tās pabeigšanu.",
                level=messages.INFO,
            )
            return
        enqueue_push_billing_record(record.pk)
        self.message_user(request, "Rēķinu izsūtīšana ielikta rindā.")

    def _family_hub_handle_sync_billing_payments(self, request, guardian):
        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return
        record = self._get_guardian_billing_record(
            guardian, request.POST.get("billing_record_id", "")
        )
        enqueue_sync_billing_record_payments(record.pk)
        self.message_user(request, "Maksājumu pārbaude ielikta rindā.")

    # ------------------------------------------------------------------
    # P23 — medical-permit handlers (member_id-scoped)
    # ------------------------------------------------------------------

    def _family_hub_handle_medical_permit_upload(self, request, guardian):
        member = self._get_guardian_member(
            guardian, request.POST.get("member_id", "")
        )
        upload = request.FILES.get("medical_permit_file")
        if upload is None:
            self.message_user(
                request, "Lūdzu izvēlieties failu.", level=messages.ERROR
            )
            return
        try:
            upload_member_medical_permit(
                member,
                upload,
                actor_label=f"staff: {request.user}",
                actor=request.user,
            )
        except ValueError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return
        self.message_user(request, "Veselības apliecība augšupielādēta.")

    def _family_hub_handle_confirm_medical_permit(self, request, guardian):
        member = self._get_guardian_member(
            guardian, request.POST.get("member_id", "")
        )
        permit = getattr(member, "medical_permit", None)
        if permit is None:
            self.message_user(
                request,
                "Veselības apliecība vēl nav izveidota.",
                level=messages.ERROR,
            )
            return
        confirm_medical_permit(permit, actor=request.user)
        self.message_user(request, "Apstiprinājums reģistrēts.")

    def _family_hub_handle_clear_medical_permit_confirmation(
        self, request, guardian
    ):
        member = self._get_guardian_member(
            guardian, request.POST.get("member_id", "")
        )
        permit = getattr(member, "medical_permit", None)
        if permit is None:
            self.message_user(
                request,
                "Veselības apliecība vēl nav izveidota.",
                level=messages.ERROR,
            )
            return
        clear_medical_permit_confirmation(permit, actor=request.user)
        self.message_user(request, "Apstiprinājums noņemts.")


@admin.register(TrainingGroup)
class TrainingGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)
    actions = ["merge_training_groups"]

    @admin.action(description="Apvienot atlasītās grupas")
    def merge_training_groups(self, request, queryset):
        # Destructive (deletes groups) — gate on delete permission, not just change.
        if not self.has_delete_permission(request):
            self.message_user(
                request, "Nav tiesību dzēst grupas.", level=messages.ERROR
            )
            return None
        groups = list(queryset.order_by("name"))
        if len(groups) < 2:
            self.message_user(
                request,
                "Apvienošanai atlasiet vismaz divas grupas.",
                level=messages.WARNING,
            )
            return None
        if request.POST.get("apply") == "1":
            # The target must be one of the selected groups (the POST param is
            # otherwise attacker-controlled and could reparent to an arbitrary group).
            group_ids = {str(g.pk) for g in groups}
            if request.POST.get("target") not in group_ids:
                self.message_user(
                    request, "Atlasiet derīgu mērķa grupu.", level=messages.ERROR
                )
                return None
            target = get_object_or_404(TrainingGroup, pk=request.POST.get("target"))
            others = [g for g in groups if g.pk != target.pk]
            other_count = len(others)
            merged_ids = [g.pk for g in others]
            merged_names = [g.name for g in others]
            with transaction.atomic():
                reparented = Member.objects.filter(
                    training_group__in=others
                ).update(training_group=target)
                TrainingGroup.objects.filter(pk__in=merged_ids).delete()
            record_audit_event(
                action=str(AuditEvent.Action.TRAINING_GROUPS_MERGED),
                actor=request.user, request=request, target=target,
                metadata={
                    "merged_group_ids": merged_ids,
                    "merged_names": merged_names,
                    "members_reparented": reparented,
                },
            )
            self.message_user(
                request,
                f"Apvienotas {other_count} grupas grupā “{target.name}”; "
                f"pārvietoti {reparented} biedri.",
            )
            return None
        context = {
            **self.admin_site.each_context(request),
            "title": "Apvienot treniņu grupas",
            "groups": groups,
            "opts": self.model._meta,
        }
        return TemplateResponse(
            request, "admin/members/traininggroup/merge_confirm.html", context
        )


class ExternalAgreementFilter(admin.SimpleListFilter):
    title = "Dalībnieka imports"
    parameter_name = "external_agreement"

    def lookups(self, request, model_admin):
        return [("active", "Spēkā ārējais līgums"), ("replaced", "Aizstāts ar MMS līgumu")]

    def queryset(self, request, queryset):
        if self.value() in {"active", "replaced"}:
            return queryset.filter(
                external_membership__isnull=False,
                external_membership__replaced_at__isnull=self.value() == "active",
            )
        return queryset


@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_display = ("full_name", "guardian", "birth_date", "training_group", "import_status")
    list_select_related = ("guardian", "training_group", "external_membership", "source_application")

    @admin.display(description="Dalībnieka imports")
    def import_status(self, obj):
        evidence = getattr(obj, "external_membership", None)
        if evidence is None:
            return "—"
        if evidence.replaced_at:
            return "Parakstīts MMS līgums"
        if hasattr(obj, "source_application"):
            return "Ārējais līgums · gaida MMS līguma parakstu"
        return "Importēts · ārējais līgums"

    list_filter = ("training_group", MemberMedicalPermitStatusFilter, ExternalAgreementFilter)
    search_fields = ("full_name", "personal_id")
    actions = ["export_csv", "export_csv_with_sensitive", "renew_billing"]
    readonly_fields = ("related_records",)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj and hasattr(obj, "external_membership"):
            return (*fields, "guardian")
        return fields

    @admin.display(description="Saistītie ieraksti")
    def related_records(self, obj):
        source_application = getattr(obj, "source_application", None)
        agreement = get_current_agreement(obj) if obj.pk else None
        billing_records = list(obj.billing_records.order_by("-created_at")) if obj.pk else []
        return format_html(
            "<strong>Vecāks:</strong> {}<br>"
            "<strong>Pieteikums:</strong> {}<br>"
            "<strong>Līgums:</strong> {}<br>"
            "<strong>Rēķini:</strong> {}",
            admin_link(obj.guardian),
            admin_link(source_application),
            admin_link(agreement),
            admin_links(billing_records),
        )  # type: ignore[return-value,no-any-return]

    def _export_members(self, request, queryset, *, sensitive: bool):
        qs = queryset.select_related("guardian__parent_account", "training_group")
        rows = [member_row(m, sensitive=sensitive) for m in qs]
        record_audit_event(
            action=str(AuditEvent.Action.DATA_EXPORTED),
            actor=request.user, request=request,
            target_type="member", target_repr=f"member export ({len(rows)} rows)",
            metadata={"count": len(rows), "sensitive": sensitive, "format": "csv"},
        )
        ts = timezone.localtime().strftime("%Y%m%d-%H%M")
        return csv_response(filename=f"members-{ts}.csv", columns=member_columns(sensitive=sensitive), rows=rows)

    @admin.action(description="Eksportēt CSV (bez sensitīviem datiem)")
    def export_csv(self, request, queryset):
        return self._export_members(request, queryset, sensitive=False)

    @admin.action(description="Eksportēt CSV ar sensitīviem datiem")
    def export_csv_with_sensitive(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Nepieciešamas superlietotāja tiesības.", level=messages.ERROR)
            return None
        return self._export_members(request, queryset, sensitive=True)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("export_csv_with_sensitive", None)
        return actions

    @admin.action(description="Atjaunot norēķinus atlasītajiem biedriem")
    def renew_billing(self, request, queryset):
        """Two-step renewal: first POST shows a confirmation page (plan + first
        billing month picker); the second POST (``apply=1``) creates missing
        draft BillingRecord rows through the service, skipping discontinued
        members and any member that already has a record for the plan's season.

        Auditing is delegated to the service; this action only reports counts.
        """
        members = list(queryset.select_related("guardian", "source_application"))
        if request.POST.get("apply") == "1":
            raw_plan = request.POST.get("billing_plan", "").strip()
            plan = None
            if raw_plan:
                plan = MembershipPlan.objects.filter(
                    pk=raw_plan, is_active=True
                ).first()
            if plan is None:
                self.message_user(
                    request, "Nezināms norēķinu plāns.", level=messages.ERROR
                )
                return None
            first_billing_month = request.POST.get("first_billing_month", "").strip()
            try:
                if first_billing_month:
                    parse_first_billing_month(first_billing_month)
            except ValueError:
                self.message_user(
                    request,
                    "Pirmajam mēnesim jābūt formātā GGGG-MM.",
                    level=messages.ERROR,
                )
                return None
            created = skipped_existing = skipped_discontinued = 0
            for member in members:
                if member.status == Member.Status.DISCONTINUED:
                    skipped_discontinued += 1
                    continue
                if BillingRecord.objects.filter(
                    member=member, season=plan.season
                ).exists():
                    skipped_existing += 1
                    continue
                try:
                    record = renew_member_billing(
                        member,
                        plan,
                        first_billing_month=first_billing_month,
                        actor=request.user,
                    )
                except BillingPlanningBlocked as exc:
                    self.message_user(request, str(exc), level=messages.ERROR)
                    break
                except ValueError:
                    self.message_user(
                        request,
                        "Pārbaudiet, vai norēķinu plāns un pirmais mēnesis atbilst atjaunošanas gadam.",
                        level=messages.ERROR,
                    )
                    break
                if record is not None:
                    created += 1
            self.message_user(
                request,
                (
                    f"Izveidoti {created} norēķinu ieraksti. "
                    f"Esoši: {skipped_existing}. "
                    f"Pārtraukti: {skipped_discontinued}."
                ),
            )
            return None
        context = {
            **self.admin_site.each_context(request),
            "title": "Atjaunot norēķinus",
            "members": members,
            "plans": MembershipPlan.objects.filter(is_active=True).order_by(
                "season", "name"
            ),
            "opts": self.model._meta,
            "action_name": "renew_billing",
        }
        return TemplateResponse(
            request, "admin/members/member/renew_billing_confirm.html", context
        )


@admin.register(KitSizeOption)
class KitSizeOptionAdmin(admin.ModelAdmin):
    list_display = ("kind", "label", "is_active")
    list_filter = ("kind", "is_active")
    search_fields = ("label",)


# ---------------------------------------------------------------------------
# P17 — configurable member export templates
# ---------------------------------------------------------------------------


def _member_export_audit_payload(
    *, template: MemberExportTemplate, operation: str
) -> dict:
    return {"template_id": template.pk, "operation": operation}


def _member_export_audit_kwargs(
    request, template: MemberExportTemplate, *, operation: str
) -> dict:
    return dict(
        action=str(AuditEvent.Action.MEMBER_EXPORT_TEMPLATE_MUTATED),
        actor=request.user,
        request=request,
        target_type="member_export_template",
        target_id=str(template.pk),
        target_repr="Member export template",
        metadata=_member_export_audit_payload(
            template=template, operation=operation
        ),
    )


@admin.register(MemberExportTemplate)
class MemberExportTemplateAdmin(admin.ModelAdmin):
    form = MemberExportTemplateAdminForm
    list_display = ("name", "column_summary", "created_by", "updated_at")
    search_fields = ("name",)
    readonly_fields = ("created_by", "created_at", "updated_at")
    fields = (
        "name",
        "column_keys",
        "agreement_status_filters",
        "training_groups",
        "created_by",
        "created_at",
        "updated_at",
    )
    change_form_template = (
        "admin/members/memberexporttemplate/change_form.html"
    )

    class Media:
        js = ("admin/js/member_export_columns.js",)

    def has_module_permission(self, request):
        return bool(request.user and request.user.is_active and request.user.is_staff)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)

    @admin.display(description="Kolonnas")
    def column_summary(self, obj):
        from apps.members.exports import COLUMN_REGISTRY

        if not obj.column_keys:
            return "—"
        labels = [
            COLUMN_REGISTRY[k].label
            for k in obj.column_keys
            if k in COLUMN_REGISTRY
        ]
        return ", ".join(labels) if labels else "—"

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        if change:
            # No-op edits (``form.changed_data`` empty) emit no audit event.
            # M2M changes are included in ``changed_data`` so re-saving with
            # the same scalar values still correctly suppresses the audit.
            if not form.changed_data:
                return
        record_audit_event(
            **_member_export_audit_kwargs(
                request,
                obj,
                operation="create" if not change else "edit",
            )
        )

    def get_urls(self):
        from django.urls import path

        custom = [
            path(
                "<int:object_id>/run/",
                self.admin_site.admin_view(self.run_view),
                name="members_memberexporttemplate_run",
            ),
        ]
        return custom + super().get_urls()

    def run_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        template = get_object_or_404(MemberExportTemplate, pk=object_id)
        run_form = MemberExportRunForm(request.POST or None)
        if request.method == "POST":
            if not run_form.is_valid():
                context = {
                    **self.admin_site.each_context(request),
                    "title": f"Eksportēt — {template.name}",
                    "opts": self.model._meta,
                    "template": template,
                    "run_form": run_form,
                }
                return TemplateResponse(
                    request,
                    "admin/members/memberexporttemplate/run.html",
                    context,
                    status=200,
                )
            fmt = run_form.cleaned_data["fmt"]
            try:
                template.full_clean()
            except ValidationError:
                # Persisted invalid template (validation bypass). Surface a
                # nonfield error and refuse to render / audit a run.
                context = {
                    **self.admin_site.each_context(request),
                    "title": f"Eksportēt — {template.name}",
                    "opts": self.model._meta,
                    "template": template,
                    "run_form": run_form,
                    "non_field_error": "Šablons ir nederīgs — labojiet kolonnas un statusus.",
                }
                return TemplateResponse(
                    request,
                    "admin/members/memberexporttemplate/run.html",
                    context,
                    status=200,
                )
            rendered = render_member_export(template, fmt)
            training_group_ids = sorted(
                template.training_groups.values_list("pk", flat=True)
            )
            record_audit_event(
                action=str(AuditEvent.Action.MEMBER_EXPORT_RUN),
                actor=request.user,
                request=request,
                target_type="member_export_template",
                target_id=str(template.pk),
                target_repr="Member export template",
                metadata={
                    "template_id": template.pk,
                    "column_keys": list(template.column_keys or []),
                    "agreement_status_filters": list(
                        template.agreement_status_filters or []
                    ),
                    "training_group_ids": training_group_ids,
                    "row_count": rendered.row_count,
                    "format": fmt,
                    "sensitive": rendered.sensitive,
                },
            )
            return rendered.response
        context = {
            **self.admin_site.each_context(request),
            "title": f"Eksportēt — {template.name}",
            "opts": self.model._meta,
            "template": template,
            "run_form": run_form,
        }
        return TemplateResponse(
            request,
            "admin/members/memberexporttemplate/run.html",
            context,
        )

    def delete_model(self, request, obj):
        record_audit_event(
            **_member_export_audit_kwargs(request, obj, operation="delete")
        )
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit_event(
                **_member_export_audit_kwargs(request, obj, operation="delete")
            )
        super().delete_queryset(request, queryset)

    def changeform_view(self, request, object_id, form_url, extra_context):
        extra_context = extra_context or {}
        if object_id is not None:
            extra_context["run_url"] = reverse(
                "admin:members_memberexporttemplate_run", args=[object_id]
            )
        return super().changeform_view(request, object_id, form_url, extra_context)


