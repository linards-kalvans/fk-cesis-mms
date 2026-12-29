"""Staff preview and confirmation for local season renewals and unsigned billing."""

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.admin_hub.member_import_views import PlanChoiceField
from apps.billing import native_issuance, renewal, unsigned
from apps.billing.controls import BillingPlanningBlocked
from apps.billing.models import BillingRecord, MembershipPlan
from apps.members.models import TrainingGroup


def season_renewal_visible(user) -> bool:
    return bool(
        user
        and (renewal.user_can_renew(user) or unsigned.user_can_approve_unsigned(user))
    )


class SeasonRenewalForm(forms.Form):
    plan = PlanChoiceField(
        label="Maksājumu plāns",
        queryset=MembershipPlan.objects.filter(is_active=True).order_by(
            "-season", "name"
        ),
        error_messages={
            "required": "Izvēlieties maksājumu plānu.",
            "invalid_choice": "Izvēlieties aktīvu maksājumu plānu.",
        },
    )
    first_month = forms.RegexField(
        label="Pirmais rēķina mēnesis",
        regex=r"\A[0-9]{4}-(0[1-9]|1[0-2])\Z",
        max_length=7,
        widget=forms.TextInput(attrs={"type": "month"}),
        error_messages={
            "required": "Norādiet pirmo rēķina mēnesi.",
            "invalid": "Norādiet mēnesi formātā GGGG-MM.",
            "max_length": "Norādiet mēnesi formātā GGGG-MM.",
        },
    )
    groups = forms.ModelMultipleChoiceField(
        label="Treniņu grupas",
        queryset=TrainingGroup.objects.filter(is_active=True).order_by("name"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Ja neviena grupa nav atzīmēta, atlasē iekļauj visus aktīvos dalībniekus.",
        error_messages={
            "invalid_list": "Izvēlieties treniņu grupas no saraksta.",
            "invalid_choice": "Izvēlieties aktīvas treniņu grupas.",
            "invalid_pk_value": "Izvēlieties treniņu grupas no saraksta.",
        },
    )


class ApprovalForm(forms.Form):
    record = forms.IntegerField(min_value=1, max_value=2**63 - 1)
    reason = forms.CharField(max_length=240)
    token = forms.CharField(max_length=4096)


def _render(request, *, form=None, preview=None, error="", status=200) -> HttpResponse:
    can_renew = renewal.user_can_renew(request.user)
    can_approve = unsigned.user_can_approve_unsigned(request.user)
    approvals_page = None
    approved: list[BillingRecord] = []
    if can_approve:
        try:
            pending, approved = unsigned.approval_lists(request.user)
            approvals_page = Paginator(pending, 20).get_page(request.GET.get("lapa"))
        except BillingPlanningBlocked as exc:
            error = error or str(exc)

    return render(
        request,
        "admin_hub/season_renewal.html",
        {
            "hub_section": "season_renewal",
            "can_renew": can_renew,
            "can_approve": can_approve,
            "can_issue": (
                native_issuance.user_can_issue(request.user)
                and bool(native_issuance.configured_series())
            ),
            "approvals_page": approvals_page,
            "approved": approved,
            "form": form if form is not None else SeasonRenewalForm(),
            "preview": preview,
            "error": error,
        },
        status=status,
    )


@never_cache
@require_http_methods(["GET", "POST"])
@csrf_protect
@sensitive_post_parameters("token", "reason")
def season_renewal(request: HttpRequest) -> HttpResponse:
    if not settings.LOCAL_BILLING_ENABLED:
        raise Http404
    if not season_renewal_visible(request.user):
        raise PermissionDenied
    if request.method == "GET":
        return _render(request)

    action = request.POST.get("action")
    if action == "approve_unsigned":
        if not unsigned.user_can_approve_unsigned(request.user):
            raise PermissionDenied
        approval = ApprovalForm(request.POST)
        if not approval.is_valid():
            return _render(
                request, status=400, error="Norādiet pamatojumu līdz 240 rakstzīmēm."
            )
        values = approval.cleaned_data
        try:
            unsigned.approve_unsigned(
                request.user, values["record"], values["reason"], values["token"]
            )
        except BillingPlanningBlocked as exc:
            return _render(request, status=409, error=str(exc))
        except ValueError:
            return _render(
                request,
                status=409,
                error="Atļauju nevar saglabāt. Pārbaudiet aktuālos norēķinu datus.",
            )
        messages.success(request, "Rēķinu izrakstīšana atļauta.")
        return redirect("admin_hub:season-renewal")

    if action not in {"preview", "confirm"}:
        return _render(request, status=400, error="Nederīga darbība.")
    if not renewal.user_can_renew(request.user):
        raise PermissionDenied

    form = SeasonRenewalForm(request.POST)
    if not form.is_valid():
        return _render(request, status=400, form=form)
    values = form.cleaned_data
    args = (request.user, values["plan"], values["first_month"], values["groups"])
    if not native_issuance.configured_series():
        return _render(
            request, status=409, form=form, error="Nav iestatīta vietējo rēķinu sērija."
        )

    try:
        if action == "preview":
            preview = renewal.preview_renewal(*args)
            return _render(request, form=form, preview=preview)
        count = renewal.confirm_renewal(*args, request.POST.get("token", ""))
    except BillingPlanningBlocked as exc:
        return _render(request, status=409, form=form, error=str(exc))
    except ValueError:
        message = (
            "Norēķinus nevar apstiprināt. Izveidojiet jaunu priekšskatījumu."
            if action == "confirm"
            else "Pārbaudiet izvēlēto plānu un pirmo rēķina mēnesi."
        )
        return _render(request, status=409, form=form, error=message)
    messages.success(request, f"Apstiprināti norēķinu ieraksti: {count}.")
    return redirect("admin_hub:season-renewal")
