"""Django admin for the billing app — plan config + draft-record review."""

from urllib.parse import urlencode

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils.http import url_has_allowed_host_and_scheme

from apps.billing.messages import get_invoice_error_message
from apps.billing.models import (
    BillingAdjustment,
    BillingInvoice,
    BillingRecord,
    LocalDiscount,
    MembershipPlan,
)
from apps.billing.controls import safety_blocked_reason, staff_message
from apps.billing.services import (
    RecomputeRefusal,
    parse_first_billing_month,
    reassign_draft_billing_record,
    recompute_billing_record,
)
from apps.core.admin_badges import status_badge
from apps.core.admin_links import admin_link
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.integrations.invoice_platform import (
    LEGACY_BILLING_DISABLED_MESSAGE,
    legacy_billing_blocked,
)


class GuardedDeletionAdmin(admin.ModelAdmin):
    """Keep the bulk delete permission check, log and mutation together."""

    def response_action(self, request, queryset):
        if "delete_selected" in request.POST.getlist("action"):
            with transaction.atomic():
                return super().response_action(request, queryset)
        return super().response_action(request, queryset)

    def delete_queryset(self, request, queryset):
        if safety_blocked_reason():
            raise PermissionDenied
        super().delete_queryset(request, queryset)


class MembershipPlanAdminForm(forms.ModelForm):
    class Meta:
        model = MembershipPlan
        exclude = ("external_product_id",)

    def clean(self):
        cleaned = super().clean()
        if not self.instance.pk:
            return cleaned
        # The admin change transaction holds these locks through save. Match
        # default handover order and serialize with discount confirmation.
        plans = MembershipPlan.objects.select_for_update(no_key=True).order_by("pk")
        if cleaned.get("is_default"):
            list(plans.values_list("pk", flat=True))
        current = plans.get(pk=self.instance.pk)
        if LocalDiscount.objects.filter(billing_record__plan=current, revoked_at__isnull=True).exists():
            for field in ("currency", "season", "skip_months", "first_installment_month",
                          "installment_count"):
                if field in cleaned and cleaned[field] != getattr(current, field):
                    self.add_error(
                        field,
                        "Šim plānam ir individuālās atlaides. Izmaiņām izveidojiet jaunu plānu.",
                    )
        return cleaned


@admin.register(MembershipPlan)
class MembershipPlanAdmin(GuardedDeletionAdmin):
    form = MembershipPlanAdminForm

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not safety_blocked_reason()

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and not safety_blocked_reason()

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and not safety_blocked_reason()

    # external_product_id is an integration cache consumed by the Invoice
    # Ninja push job — never staff-editable in the admin form.
    exclude = ("external_product_id",)
    list_display = (
        "name", "season", "annual_amount",
        "installment_count", "first_installment_month", "payment_due_day",
        "is_default", "billing_start_cutoff_day", "is_active",
    )
    list_filter = ("season", "is_active", "is_default")
    search_fields = ("name", "season")


class BillingRecordAdminForm(forms.ModelForm):
    """P14 — draft-only staff override on a BillingRecord.

    Only three fields are editable in the admin: ``manual_amount_override``,
    ``manual_override_reason``, and ``status``. A non-null override (including
    zero) requires a trimmed reason. Non-DRAFT records refuse any change to
    the override / reason (preserves the existing override on confirmation).
    On save, ``final_amount`` is set to the override when one is supplied;
    clearing the override restores the natural snapshot total.
    """

    class Meta:
        model = BillingRecord
        fields = ("manual_amount_override", "manual_override_reason", "status")

    def clean(self):
        cleaned = super().clean()
        override = cleaned.get("manual_amount_override")
        reason = (cleaned.get("manual_override_reason") or "").strip()
        original = (
            BillingRecord.objects.only(
                "status", "manual_amount_override", "manual_override_reason", "external_membership"
            ).get(pk=self.instance.pk)
            if self.instance.pk
            else None
        )

        if override is not None and not reason:
            self.add_error("manual_override_reason", "Ievadiet iemeslu.")
        if original is not None and (
            original.status != BillingRecord.Status.DRAFT or original.external_membership_id is not None
        ):
            if (
                original.manual_amount_override != override
                or original.manual_override_reason != reason
            ):
                self.add_error(
                    "manual_amount_override",
                    (
                        "Importēta dalībnieka norēķinu summu nevar mainīt."
                        if original.external_membership_id is not None
                        else "Apstiprinātiem ierakstiem pārrēķins nav pieejams."
                    ),
                )

        self.instance.manual_override_reason = reason
        self.instance.final_amount = (
            override
            if override is not None
            else self.instance.base_amount - self.instance.discount_amount
        )
        return cleaned


class BillingInvoiceInline(admin.TabularInline):
    model = BillingInvoice
    extra = 0
    can_delete = False
    fields = (
        "sequence", "due_date", "amount", "external_invoice_id", "external_status",
        "payment_status", "paid_to_date", "balance", "last_payment_date", "last_synced_at",
        "cancelled_at", "cancellation_reason",
        "external_cancellation_action", "external_cancellation_status", "external_cancellation_error_code",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class SyncHealthFilter(admin.SimpleListFilter):
    title = "Sinhronizācijas stāvoklis"
    parameter_name = "sync_health"

    def lookups(self, request, model_admin):
        return [
            ("ok", "OK"),
            ("failed", "Neizdevās"),
            ("pending", "Procesā"),
            ("none", "Nav sinhronizēts"),
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if value == "ok":
            return queryset.filter(external_status="synced", external_error_code="")
        if value == "failed":
            return queryset.exclude(external_error_code="")
        if value == "pending":
            return queryset.exclude(external_status="").exclude(external_status="synced").filter(external_error_code="")
        if value == "none":
            return queryset.filter(external_status="", external_error_code="")
        return queryset


@admin.register(BillingRecord)
class BillingRecordAdmin(admin.ModelAdmin):
    list_display = (
        "member", "guardian_link", "agreement_link", "season", "final_amount",
        "is_full_price", "payment_mode", "status", "confirm_action",
        "external_status_badge", "payment_status_badge", "payment_synced_at",
    )
    change_form_template = "admin/billing/billingrecord/change_form.html"
    list_filter = (
        "season", "status", "payment_mode", "is_full_price",
        SyncHealthFilter, "payment_status", "plan",
    )
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    search_fields = (
        "member__full_name",
        "member__guardian__first_name",
        "member__guardian__family_name",
    )

    class Media:
        css = {"all": ["admin/fk_badges.css"]}
    readonly_fields = (
        "related_records",
        "reassign_link",
        "native_issuance",
        "member", "plan", "agreement", "season",
        "first_billing_month",
        "scheduled_installment_count",
        "base_amount", "is_full_price",
        "sibling_discount_percent_applied", "discount_amount", "final_amount",
        "payment_mode", "full_price_opt_out", "external_status", "external_error_code",
        "payment_status", "payment_synced_at", "payment_error_code",
        "created_at", "updated_at",
    )
    fields = readonly_fields + (
        "manual_amount_override", "manual_override_reason", "status",
    )
    inlines = (BillingInvoiceInline,)
    actions = ("recompute_from_plan", "push_to_invoice_ninja", "sync_payments")
    form = BillingRecordAdminForm

    def get_actions(self, request):
        actions = super().get_actions(request)
        if legacy_billing_blocked():
            actions.pop("push_to_invoice_ninja", None)
            actions.pop("sync_payments", None)
        return actions

    def has_add_permission(self, request):
        # Billing records are created by the billing service, never hand-added in
        # admin (all fields are readonly; the add form would crash on obj.member).
        return False

    def has_delete_permission(self, request, obj=None):
        # Billing records are immutable billing history: direct deletion is
        # unavailable (object delete URL 403s, changelist bulk-delete action
        # disappears) for every user, superuser included.
        return False

    def get_queryset(self, request):
        # select_related: the guardian_link/agreement_link columns touch these per row.
        return super().get_queryset(request).select_related(
            "member", "member__guardian", "agreement"
        )

    def get_fields(self, request, obj=None):
        """Omit the native issuance block for viewers without the capability.

        A view-only admin user receives every fieldset field as read-only, so
        the field must be absent from the fieldset itself — not merely from
        ``readonly_fields`` — otherwise a non-issuer (including a recovery-only
        staff member) would still be shown issuance preview/download links.
        """
        from apps.billing.native_issuance import user_can_issue

        fields = list(super().get_fields(request, obj))
        if not user_can_issue(request.user):
            fields = [field for field in fields if field != "native_issuance"]
        return fields

    def get_readonly_fields(self, request, obj=None):
        """Show the native issuance shortcuts only to authorized staff.

        Admin visibility mirrors the direct endpoint gate: an authenticated,
        active staff user with ``billing.issue_native_invoice``. The links
        would 404 for anyone else, so hiding them keeps the two surfaces
        equivalent.
        """
        from apps.billing.native_issuance import user_can_issue

        fields = list(super().get_readonly_fields(request, obj))
        if not user_can_issue(request.user):
            fields = [field for field in fields if field != "native_issuance"]
        return fields

    def change_view(self, request, object_id, form_url="", extra_context=None):
        """Expose delivery and recovery links to staff with the relevant capability."""
        from apps.billing import native_delivery
        from apps.billing.native_issuance import local_series_scope

        extra_context = dict(extra_context or {})
        extra_context["native_delivery_allowed"] = bool(
            native_delivery.delivery_enabled()
            and native_delivery.user_can_deliver(request.user)
        )
        extra_context["native_delivery_series"] = local_series_scope()
        extra_context["native_recovery_documents"] = self._native_recovery_documents(
            request, object_id
        )
        return super().change_view(request, object_id, form_url, extra_context)

    def _native_recovery_documents(self, request, object_id):
        """In-scope invoices with an attempt, for a recovery-only viewer.

        Only reached from the (permission-checked) billing-record change page;
        the viewer must still hold the recovery capability, lack the delivery
        capability and the local gate must be on.
        """
        from apps.billing import native_delivery
        from apps.billing.models import NativeInvoiceDocument

        if not (
            native_delivery.delivery_enabled()
            and native_delivery.user_can_recover(request.user)
            and not native_delivery.user_can_deliver(request.user)
            and self.has_view_or_change_permission(request)
        ):
            return []
        try:
            record_id = int(object_id)
        except (TypeError, ValueError):
            return []
        documents = (
            NativeInvoiceDocument.objects.filter(
                billing_record_id=record_id, delivery_attempt__isnull=False
            )
            .select_related("delivery_attempt")
            .order_by("-covered_month")
        )
        return [
            document
            for document in documents
            if native_delivery.delivery_allowed_for(document)
        ]

    def save_model(self, request, obj, form, change):
        # A BillingRecord change form edits exactly three fields, but the
        # default admin save writes the WHOLE in-memory row. That can undo a
        # concurrent draft reassignment (plan/season/month/amounts) or resurrect
        # a stale ``external_status`` over a committed push claim. Save only the
        # fields the form owns, on a freshly locked row.
        if not change or not obj.pk:
            super().save_model(request, obj, form, change)
            return

        # Per-request flag: a locked re-check can refuse an edit the form
        # accepted. The admin must then not report success or write a
        # LogEntry (see log_change/response_change below).
        request._billing_record_save_refused = False

        with transaction.atomic():
            locked = BillingRecord.objects.select_for_update().get(pk=obj.pk)
            if reason := safety_blocked_reason():
                self.message_user(request, staff_message(reason), level=messages.ERROR)
                request._billing_record_save_refused = True
                return
            old_status = locked.status
            old_override = locked.manual_amount_override
            old_reason = locked.manual_override_reason
            new_override = obj.manual_amount_override
            new_reason = (obj.manual_override_reason or "").strip()
            new_status = obj.status

            update_fields: list[str] = []
            override_changed = (
                new_override != old_override or new_reason != old_reason
            )
            override_applied = False
            if override_changed:
                if locked.external_membership_id is not None:
                    self.message_user(
                        request,
                        "Importēta dalībnieka norēķinu summu nevar mainīt.",
                        level=messages.ERROR,
                    )
                    request._billing_record_save_refused = True
                    return
                # Re-check under the lock: the form's own check read a possibly
                # stale status, and a confirmation may have committed since.
                if old_status != BillingRecord.Status.DRAFT:
                    self.message_user(
                        request,
                        "Apstiprinātiem ierakstiem pārēķins nav pieejams.",
                        level=messages.ERROR,
                    )
                    request._billing_record_save_refused = True
                else:
                    locked.manual_amount_override = new_override
                    locked.manual_override_reason = new_reason
                    locked.final_amount = (
                        new_override
                        if new_override is not None
                        else locked.base_amount - locked.discount_amount
                    )
                    update_fields += [
                        "manual_amount_override",
                        "manual_override_reason",
                        "final_amount",
                    ]
                    override_applied = True
            if new_status != old_status:
                if old_status != BillingRecord.Status.DRAFT and new_status == BillingRecord.Status.DRAFT:
                    # Never let a stale form (loaded before a concurrent
                    # confirmation) reopen a confirmed record for reassignment.
                    self.message_user(
                        request,
                        "Apstiprinātu ierakstu nevar pārvērst melnrakstā.",
                        level=messages.ERROR,
                    )
                    request._billing_record_save_refused = True
                else:
                    locked.status = new_status
                    update_fields.append("status")
            if update_fields:
                update_fields.append("updated_at")
                locked.save(update_fields=update_fields)

            # Keep the admin's instance consistent with the persisted row.
            obj.status = locked.status
            obj.manual_amount_override = locked.manual_amount_override
            obj.manual_override_reason = locked.manual_override_reason
            obj.final_amount = locked.final_amount
            obj.updated_at = locked.updated_at

        if old_status == BillingRecord.Status.DRAFT and obj.status == BillingRecord.Status.CONFIRMED:
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
                actor=request.user, request=request, target=obj,
            )
        if override_applied:
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_RECORD_AMOUNT_OVERRIDDEN),
                actor=request.user, request=request, target=obj,
                metadata={
                    "old_override": (
                        str(old_override) if old_override is not None else None
                    ),
                    "new_override": (
                        str(new_override) if new_override is not None else None
                    ),
                },
            )

    def log_change(self, request, obj, message):
        """Suppress the admin ChangeLog for a save that was refused under the
        lock — nothing changed, so the history must not claim otherwise."""
        if getattr(request, "_billing_record_save_refused", False):
            return None
        return super().log_change(request, obj, message)

    def response_change(self, request, obj):
        """Return the normal saved redirect without the success banner when the
        change was refused; the refusal message queued in ``save_model`` is the
        only feedback staff should see."""
        if getattr(request, "_billing_record_save_refused", False):
            return self.response_post_save_change(request, obj)
        return super().response_change(request, obj)

    def get_urls(self):
        custom = [
            path(
                "<int:object_id>/confirm/",
                self.admin_site.admin_view(self.confirm_view),
                name="billing_billingrecord_confirm",
            ),
            path(
                "<int:object_id>/push/",
                self.admin_site.admin_view(self.push_view),
                name="billing_billingrecord_push",
            ),
            path(
                "<int:object_id>/reassign/",
                self.admin_site.admin_view(self.reassign_view),
                name="billing_billingrecord_reassign",
            ),
        ]
        return custom + super().get_urls()

    def confirm_view(self, request, object_id):
        if not self.has_change_permission(request):
            raise PermissionDenied
        get_object_or_404(BillingRecord, pk=object_id)
        if request.method != "POST":
            return self._safe_redirect(request, object_id)
        # Same row-lock discipline as push_view: re-read and flip inside one
        # transaction so a concurrent draft reassignment either commits first
        # (this then confirms its new amounts) or is ordered after — it can
        # never rewrite a record this call has already confirmed.
        with transaction.atomic():
            record = BillingRecord.objects.select_for_update().get(pk=object_id)
            if record.status == BillingRecord.Status.DRAFT:
                if reason := safety_blocked_reason():
                    self.message_user(request, staff_message(reason), level=messages.ERROR)
                    return self._safe_redirect(request, object_id)
                record.status = BillingRecord.Status.CONFIRMED
                record.save(update_fields=["status", "updated_at"])
                record_audit_event(
                    action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
                    actor=request.user, request=request, target=record,
                )
                self.message_user(request, "Ieraksts apstiprināts.")
            else:
                self.message_user(
                    request, "Ieraksts jau ir apstiprināts.", level=messages.INFO
                )
        return self._safe_redirect(request, object_id)

    def push_view(self, request, object_id):
        """Issue one record's invoices. Same work as the bulk action, but
        addressable per record so the Admin Hub can offer it inline and come
        back via `next`. No new domain logic: it enqueues the same job and
        records the same audit event.

        The Hub's one-click action adds one explicit opt-in: a POST carrying
        the literal value ``confirm_and_push=1`` also confirms a DRAFT record
        (audited as BILLING_RECORD_CONFIRMED) before enqueueing. Ordinary
        direct requests keep the confirmed-only refusal below."""
        from apps.integrations.tasks import enqueue_push_billing_record

        if not self.has_change_permission(request):
            raise PermissionDenied
        get_object_or_404(BillingRecord, pk=object_id)
        # Mirrors confirm_view: GET is not CSRF-protected by Django, so
        # without this guard a bare GET (an <img> tag, a link prefetch) could
        # trigger a real invoice push for any staff session with no token
        # and no confirmation click.
        if request.method != "POST":
            return self._safe_redirect(request, object_id)
        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return self._safe_redirect(request, object_id)
        confirm_and_push = request.POST.get("confirm_and_push") == "1"
        # Re-read under a row lock so a concurrent confirm/push cannot slip
        # between the status check and the enqueue. The confirmation (and its
        # audit) commits before the worker can observe the job.
        with transaction.atomic():
            record = BillingRecord.objects.select_for_update().get(pk=object_id)
            if record.external_membership_id is not None:
                self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
                return self._safe_redirect(request, object_id)
            if record.status == BillingRecord.Status.DRAFT:
                if not confirm_and_push:
                    self.message_user(
                        request,
                        "Vispirms apstipriniet maksājumu ierakstu.",
                        level=messages.ERROR,
                    )
                    return self._safe_redirect(request, object_id)
                record.status = BillingRecord.Status.CONFIRMED
                record.save(update_fields=["status", "updated_at"])
                record_audit_event(
                    action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
                    actor=request.user, request=request, target=record,
                )
            if record.external_status == "synced":
                self.message_user(request, "Rēķini jau ir izrakstīti.")
                return self._safe_redirect(request, object_id)
            if record.external_status == "pending":
                # The worker already committed its claim. Re-enqueuing is a
                # no-op that used to report "started" — a dead end for staff.
                # No automated retry is added: a genuinely abandoned claim is
                # an operator decision (see docs/admin-hub.md).
                self.message_user(
                    request,
                    "Rēķinu izrakstīšana jau notiek. Uzgaidiet tās pabeigšanu.",
                    level=messages.INFO,
                )
                return self._safe_redirect(request, object_id)
            enqueue_push_billing_record(record.pk)
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_PUSH_TRIGGERED),
                actor=request.user,
                request=request,
                target=record,
            )
        self.message_user(request, "Rēķinu izrakstīšana sākta.")
        return self._safe_redirect(request, object_id)

    def reassign_view(self, request, object_id):
        """Two-step reassignment of a draft BillingRecord to a new plan + first
        billing month. GET renders a confirmation form; POST commits through
        the service. The service is the source of truth for guards (DRAFT
        only, no pushed/sent invoices). On success, returns via
        ``_safe_redirect`` (same open-redirect-safe ``next`` handling as
        ``confirm_view``/``push_view``) rather than a hardcoded destination,
        so the Admin Hub's plan-form post — which carries a hidden ``next``
        back to the Hub page it came from — actually returns there."""
        if not self.has_change_permission(request):
            raise PermissionDenied
        record = get_object_or_404(BillingRecord, pk=object_id)
        plans = MembershipPlan.objects.filter(is_active=True).order_by(
            "season", "name"
        )
        if request.method == "POST":
            raw_plan = request.POST.get("billing_plan", "").strip()
            if not raw_plan:
                self.message_user(
                    request, "Lūdzu izvēlieties norēķinu plānu.", level=messages.ERROR
                )
            else:
                plan = MembershipPlan.objects.filter(
                    pk=raw_plan, is_active=True
                ).first()
                if plan is None:
                    self.message_user(
                        request, "Nezināms norēķinu plāns.", level=messages.ERROR
                    )
                else:
                    first_billing_month = request.POST.get("first_billing_month", "").strip()
                    try:
                        if first_billing_month:
                            parse_first_billing_month(first_billing_month)
                        reassign_draft_billing_record(
                            record,
                            plan,
                            first_billing_month=first_billing_month,
                            actor=request.user,
                        )
                        self.message_user(request, "Norēķinu ieraksts pārpiešķirts.")
                        return self._safe_redirect(request, object_id)
                    except ValueError as exc:
                        raw = str(exc)
                        if raw == "next year plan required":
                            latvian = "Nākamajam gadam izvēlieties aktīvu norēķinu plānu."
                        elif raw == "first billing month required":
                            latvian = "Pirmais rēħina mēnesis ir obligāts."
                        elif raw == "billing plan inactive":
                            latvian = "Izvēlētais norēķinu plāns nav aktīvs."
                        elif raw == "externally agreed billing terms cannot be reassigned":
                            latvian = "Importēta dalībnieka norēķinu plānu nevar pārpiešķirt."
                        elif "first billing month must use YYYY-MM" in raw:
                            latvian = "Pirmajam mēnesim jābūt formātā GGGG-MM."
                        elif "invoice push is in flight" in raw:
                            latvian = (
                                "Nevar pārpiešķirt ierakstu, kam notiek rēķinu "
                                "izrakstīšana. Uzgaidiet, līdz tā beidzas."
                            )
                        else:
                            latvian = raw
                        self.message_user(request, latvian, level=messages.ERROR)
        context = {
            **self.admin_site.each_context(request),
            "title": "Pārpiešķirt norēķinu ierakstu",
            "record": record,
            "plans": plans,
            "opts": self.model._meta,
            # Cancelling must undo the navigation that got staff here (the Hub
            # step-5 card), using the same validated `next` the POST honours.
            "cancel_url": self._redirect_target(request, object_id),
        }
        return TemplateResponse(
            request,
            "admin/billing/billingrecord/reassign_confirm.html",
            context,
        )

    def _redirect_target(self, request, object_id):
        """The validated ``next`` or the record's own change page.

        One definition of the open-redirect rule, shared by every action that
        redirects and by the reassignment form's cancel link.
        """
        # The one-click buttons pass `next` in the formaction query string (GET);
        # keep POST support for any direct callers.
        nxt = request.POST.get("next") or request.GET.get("next", "")
        if nxt and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return nxt
        return reverse("admin:billing_billingrecord_change", args=[object_id])

    def _safe_redirect(self, request, object_id):
        return redirect(self._redirect_target(request, object_id))

    @admin.display(description="Vecāks")
    def guardian_link(self, obj):
        return admin_link(obj.member.guardian)

    @admin.display(description="Līgums")
    def agreement_link(self, obj):
        return admin_link(obj.agreement)

    @admin.display(description="Pārpiešķiršana")
    def reassign_link(self, obj):
        """Surface a one-click button to the reassignment form for draft
        records with no pushed or sent invoices. Confirmed/locked records
        show '—' because the service refuses the reassign anyway."""
        if obj.status != BillingRecord.Status.DRAFT or obj.external_membership_id is not None:
            return "—"
        if obj.invoices.exclude(external_invoice_id="").exists():
            return "—"
        if obj.invoices.filter(sent_at__isnull=False).exists():
            return "—"
        url = reverse("admin:billing_billingrecord_reassign", args=[obj.pk])
        return format_html(  # type: ignore[return-value,no-any-return]
            '<a class="button" href="{}">Pārpiešķirt melnrakstu</a>', url
        )

    @admin.display(description="Native rēķini")
    def native_issuance(self, obj):
        """Read-only entry point into the native issuance workflow.

        Lists the record's covered monthly installments: a pending month links
        to the read-only preview, an issued month links to its immutable,
        audited private PDF. Every issued document stays listed even when its
        stored obligation is later cancelled or updated externally (and even if
        the series is currently disabled): issued evidence must remain
        reachable from the billing record. Pending previews only appear while a
        TEST series is configured and the record is a confirmed monthly record.
        """
        from apps.billing.native_batch import reason_label
        from apps.billing.native_issuance import configured_series, pending_installments, series_allowed

        issued = {
            doc.covered_month: doc for doc in obj.native_invoices.all()
            if series_allowed(doc.series)
        }
        selections, exclusions = pending_installments(obj) if configured_series() else ([], [])
        months = sorted(issued.keys() | {selection.month for selection in selections})
        pieces = []
        for month in months:
            document = issued.get(month)
            if document is not None:
                pieces.append(
                    format_html(
                        '<a href="{}">{}</a> — {}',
                        reverse("billing:native-download", args=[document.pk]),
                        month,
                        document.number_display,
                    )
                )
            else:
                preview_url = "{}?{}".format(
                    reverse("billing:native-preview", args=[obj.pk]),
                    urlencode({"month": month}),
                )
                pieces.append(
                    format_html('<a href="{}">{}</a>', preview_url, month)
                )
        pieces.extend(
            format_html("{}{}", f"{month} — " if month else "", reason_label(reason))
            for month, reason in exclusions
        )
        if not pieces:
            return "—"
        return format_html_join("<br>", "{}", ((piece,) for piece in pieces))

    @admin.display(description="Saistītie ieraksti")
    def related_records(self, obj):
        source_application = getattr(obj.member, "source_application", None)
        return format_html(
            "<strong>Biedrs:</strong> {}<br>"
            "<strong>Vecāks:</strong> {}<br>"
            "<strong>Pieteikums:</strong> {}<br>"
            "<strong>Līgums:</strong> {}",
            admin_link(obj.member),
            admin_link(obj.member.guardian),
            admin_link(source_application),
            admin_link(obj.agreement),
        )  # type: ignore[return-value,no-any-return]

    @admin.display(description="Apstiprināt")
    def confirm_action(self, obj):
        if obj.status != BillingRecord.Status.DRAFT:
            return format_html("<span>✓ {}</span>", obj.get_status_display())
        confirm_url = reverse("admin:billing_billingrecord_confirm", args=[obj.pk])
        changelist_url = reverse("admin:billing_billingrecord_changelist")
        formaction = f"{confirm_url}?{urlencode({'next': changelist_url})}"
        # A bare button (NOT a nested <form>): it rides the changelist's own POST
        # form + CSRF via formaction/formmethod. A nested <form> is invalid HTML —
        # the browser drops it and the button would submit the outer form instead.
        return format_html(  # type: ignore[return-value,no-any-return]
            '<button type="submit" class="button" formaction="{}" formmethod="post">'
            "Apstiprināt</button>",
            formaction,
        )

    @admin.display(description="IN statuss")
    def external_status_badge(self, obj):
        if obj.external_error_code:
            return status_badge("Neizdevās", "fail", tooltip=get_invoice_error_message(obj.external_error_code))
        if obj.external_status == "synced":
            return status_badge("Sinhronizēts", "ok")
        if obj.external_status:
            return status_badge(obj.external_status, "pending")
        return status_badge("—", "muted")

    @admin.display(description="Maksājums")
    def payment_status_badge(self, obj):
        if obj.payment_error_code:
            return status_badge("Kļūda", "fail", tooltip=get_invoice_error_message(obj.payment_error_code))
        if obj.payment_status == "paid":
            return status_badge(obj.get_payment_status_display(), "ok")
        if obj.payment_status == "partial":
            return status_badge(obj.get_payment_status_display(), "pending")
        if obj.payment_status:
            return status_badge(obj.get_payment_status_display(), "muted")
        return status_badge("—", "muted")

    @admin.action(description="Pārrēķināt no plāna")
    def recompute_from_plan(self, request, queryset):
        # No status pre-check on the (possibly stale) selected rows: the
        # service re-reads each record under its row lock and refuses a record
        # that was confirmed, assigned, pushed, emailed or claimed since the
        # changelist rendered, so the counts below reflect real writes and the
        # message names the actual reason instead of assuming "confirmed".
        recomputed = 0
        refusals: dict[RecomputeRefusal, int] = {}
        for record in queryset:
            refusal = recompute_billing_record(record)
            if refusal is None:
                recomputed += 1
            else:
                refusals[refusal] = refusals.get(refusal, 0) + 1
        parts = [f"Pārrēķināti {recomputed} ieraksti."]
        for refusal, reason in (
            (
                RecomputeRefusal.NOT_DRAFT,
                "apstiprināti ieraksti netiek pārrēķināti",
            ),
            (RecomputeRefusal.SYNCED, "rēķini jau izrakstīti Invoice Ninja"),
            (RecomputeRefusal.IMPORTED_SNAPSHOT, "importēta dalībnieka norēķinu summa ir fiksēta"),
            (RecomputeRefusal.PUSH_IN_FLIGHT, "notiek rēķinu izrakstīšana"),
            (
                RecomputeRefusal.PUSHED_OR_SENT,
                "rēķini jau izrakstīti vai nosūtīti",
            ),
            (RecomputeRefusal.MISSING, "ieraksts vairs neeksistē"),
            (RecomputeRefusal.FINANCIAL_PAUSED, staff_message("financial_paused")),
            (RecomputeRefusal.RECOVERY_REQUIRED, staff_message("recovery_required")),
            (RecomputeRefusal.ALLOCATION_SCOPE_CONFLICT, staff_message("allocation_scope_conflict")),
        ):
            skipped = refusals.get(refusal, 0)
            if skipped:
                parts.append(f"Izlaisti {skipped} ({reason}).")
        level = messages.WARNING if refusals else messages.INFO
        self.message_user(request, " ".join(parts), level=level)

    @admin.action(description="Izrakstīt rēķinus (Invoice Ninja)")
    def push_to_invoice_ninja(self, request, queryset):
        from apps.integrations.tasks import enqueue_push_billing_record

        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return

        pushed = 0
        unconfirmed = 0
        already = 0
        pending = 0
        imported = 0
        for record in queryset:
            if record.external_membership_id is not None:
                imported += 1
                continue
            if record.status != BillingRecord.Status.CONFIRMED:
                unconfirmed += 1
                continue
            if record.external_status == "synced":
                already += 1
                continue
            if record.external_status == "pending":
                # A claim is already committed; enqueue would no-op, so do not
                # count it as pushed or write a push-triggered audit row.
                pending += 1
                continue
            enqueue_push_billing_record(record.pk)
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_PUSH_TRIGGERED),
                actor=request.user, request=request, target=record,
            )
            pushed += 1
        parts = [f"Izrakstīti {pushed} rēķini."]
        if already:
            parts.append(f"Jau izrakstīti: {already}.")
        if pending:
            parts.append(f"Jau notiek: {pending}.")
        if unconfirmed:
            parts.append(f"Izlaisti {unconfirmed} (vispirms apstipriniet).")
        if imported:
            parts.append(f"Izlaisti {imported} (importēti dalībnieki).")
        level = messages.WARNING if unconfirmed or imported else messages.INFO
        self.message_user(request, " ".join(parts), level=level)

    @admin.action(description="Pārbaudīt maksājumus (Invoice Ninja)")
    def sync_payments(self, request, queryset):
        from apps.integrations.tasks import enqueue_sync_billing_record_payments

        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return

        synced = 0
        unconfirmed = 0
        imported = 0
        for record in queryset:
            if record.external_membership_id is not None:
                imported += 1
                continue
            if record.status != BillingRecord.Status.CONFIRMED:
                unconfirmed += 1
                continue
            enqueue_sync_billing_record_payments(record.pk)
            record_audit_event(
                action=str(AuditEvent.Action.PAYMENT_SYNC_TRIGGERED),
                actor=request.user, request=request, target=record,
            )
            synced += 1
        parts = [f"Pieprasīta maksājumu pārbaude: {synced}."]
        if unconfirmed:
            parts.append(f"Izlaisti {unconfirmed} (vispirms apstipriniet).")
        if imported:
            parts.append(f"Izlaisti {imported} (importēti dalībnieki).")
        level = messages.WARNING if unconfirmed or imported else messages.INFO
        self.message_user(request, " ".join(parts), level=level)


@admin.register(BillingAdjustment)
class BillingAdjustmentAdmin(GuardedDeletionAdmin):
    list_display = (
        "member_link",
        "invoice_link",
        "amount",
        "external_status_badge",
        "requires_staff_apply",
        "created_at",
    )
    list_filter = ("kind", "external_status", "requires_staff_apply")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    readonly_fields = (
        "billing_record", "invoice", "agreement_event", "kind", "amount", "reason",
        "external_credit_id", "external_status", "external_error_code",
        "applied_to_external_invoice_id", "requires_staff_apply", "created_by",
        "created_at", "updated_at",
    )
    actions = ["retry_credit_note"]

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and not safety_blocked_reason()

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and not safety_blocked_reason()

    class Media:
        css = {"all": ["admin/fk_badges.css"]}

    def get_actions(self, request):
        actions = super().get_actions(request)
        if legacy_billing_blocked():
            actions.pop("retry_credit_note", None)
        return actions

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "billing_record__member__guardian",
            "invoice__billing_record",
        )

    @admin.display(description="Biedrs")
    def member_link(self, obj):
        return admin_link(obj.billing_record.member)

    @admin.display(description="Rēķins")
    def invoice_link(self, obj):
        return admin_link(obj.invoice)

    @admin.display(description="Statuss")
    def external_status_badge(self, obj):
        if obj.external_error_code:
            return status_badge(
                "Neizdevās",
                "fail",
                tooltip=get_invoice_error_message(obj.external_error_code),
            )
        if obj.external_status == "applied":
            return status_badge("Piemērots", "ok")
        if obj.external_status:
            return status_badge(obj.external_status, "pending")
        return status_badge("—", "muted")

    @admin.action(description="Mēģināt vēlreiz izveidot kredītrēķini")
    def retry_credit_note(self, request, queryset):
        from apps.integrations.tasks import enqueue_create_credit_note

        if legacy_billing_blocked():
            self.message_user(request, LEGACY_BILLING_DISABLED_MESSAGE, level=messages.ERROR)
            return

        enqueued = 0
        skipped = 0
        for adjustment in queryset:
            if adjustment.external_status != "failed":
                skipped += 1
                continue
            enqueue_create_credit_note(adjustment.pk)
            enqueued += 1
        parts = [f"Ielikti rindā {enqueued} kredītrēķini."]
        if skipped:
            parts.append(f"Izlaisti {skipped} (neizdevušies tikai).")
        self.message_user(request, " ".join(parts))
