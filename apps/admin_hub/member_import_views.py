"""Staff preview and confirmation for onboarding existing members."""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.exceptions import RequestDataTooBig
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.admin_hub.statement_import_views import BoundedMemoryUploadHandler
from apps.billing.models import MembershipPlan
from apps.members.import_csv import COLUMNS, MAX_CSV_BYTES, CsvImportError, parse_import_csv
from apps.members.models import TrainingGroup

PREVIEW_SALT = "mms.external-member-import.preview.v1"
PREVIEW_SECONDS = 15 * 60


def can_import_members(user) -> bool:
    return bool(
        settings.LOCAL_BILLING_ENABLED
        and user
        and user.is_active
        and user.is_staff
        and user.has_perm("members.import_external_members")
    )


def _access_error(request: HttpRequest) -> HttpResponse | None:
    if not settings.LOCAL_BILLING_ENABLED:
        return HttpResponse(status=404)
    if not can_import_members(request.user):
        return HttpResponse(status=403)
    return None


class UploadForm(forms.Form):
    csv_file = forms.FileField(
        label="CSV fails",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
        error_messages={
            "required": "Izvēlieties CSV failu.",
            "empty": "CSV fails ir tukšs.",
            "invalid": "Izvēlieties derīgu CSV failu.",
        },
    )


class PlanChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj: MembershipPlan) -> str:
        return f"{obj.name} · {obj.season}"


class PreviewForm(UploadForm):
    plan = PlanChoiceField(
        label="Maksājumu plāns",
        error_messages={
            "required": "Izvēlieties maksājumu plānu.",
            "invalid_choice": "Izvēlieties aktīvu maksājumu plānu.",
        },
        queryset=MembershipPlan.objects.filter(is_active=True).order_by("-season", "name"),
    )
    first_month = forms.CharField(
        label="Pirmais rēķina mēnesis",
        widget=forms.TextInput(attrs={"type": "month"}),
        max_length=7,
        error_messages={
            "required": "Norādiet pirmo rēķina mēnesi.",
            "max_length": "Norādiet mēnesi formātā GGGG-MM.",
        },
    )
    group = forms.ModelChoiceField(
        label="Noklusējuma treniņu grupa",
        queryset=TrainingGroup.objects.filter(is_active=True).order_by("name"),
        required=False,
        error_messages={"invalid_choice": "Izvēlieties aktīvu treniņu grupu."},
        help_text="Tiek izmantota, ja CSV rindā grupa nav norādīta.",
    )

    def clean_first_month(self) -> str:
        value: str = self.cleaned_data["first_month"]
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) or value.startswith("0000"):
            raise forms.ValidationError("Norādiet mēnesi formātā GGGG-MM.")
        return value


class ConfirmForm(UploadForm):
    agreements_confirmed = forms.BooleanField(
        label="Dalībniekiem ir spēkā esoši parakstīti līgumi.",
        error_messages={"required": "Apstipriniet parakstītos līgumus."},
    )
    recipients_confirmed = forms.BooleanField(
        label="Esmu pārbaudījis norādītās rēķinu saņēmēju adreses.",
        error_messages={"required": "Apstipriniet pārbaudītās saņēmēju adreses."},
    )
    sibling_order_confirmed = forms.BooleanField(
        label="Esmu pārbaudījis ģimenes dalībnieku secību atlaižu aprēķinā.",
        error_messages={"required": "Apstipriniet ģimenes dalībnieku secību."},
    )
    preview_token = forms.CharField(
        widget=forms.HiddenInput,
        max_length=1024,
        error_messages={
            "required": "Izveidojiet jaunu priekšskatījumu.",
            "max_length": "Izveidojiet jaunu priekšskatījumu.",
        },
    )


def _render(request: HttpRequest, *, status: int = 200, **context: Any) -> HttpResponse:
    context.setdefault("form", PreviewForm())
    return render(
        request,
        "admin_hub/member_import.html",
        {"hub_section": "member_import", **context},
        status=status,
    )


@never_cache
@require_http_methods(["GET"])
def csv_template(request: HttpRequest) -> HttpResponse:
    denied = _access_error(request)
    if denied is not None:
        return denied
    return HttpResponse(
        "\ufeff" + ";".join(COLUMNS) + "\r\n",
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dalibnieku-imports.csv"'},
    )


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def member_import(request: HttpRequest) -> HttpResponse:
    denied = _access_error(request)
    if denied is not None:
        return denied
    if request.method == "GET":
        return _render(request)
    try:
        length = int(request.META.get("CONTENT_LENGTH") or "0")
    except (TypeError, ValueError):
        return _render(request, status=400, error="Nederīgs pieprasījums.")
    if not 0 < length <= MAX_CSV_BYTES + 32 * 1024:
        return _render(request, status=413, error="CSV faila lielums nedrīkst pārsniegt 512 KiB.")
    # Install the in-memory handler before CSRF triggers multipart parsing.
    request.upload_handlers = [BoundedMemoryUploadHandler(request)]
    try:
        return _post(request)
    except RequestDataTooBig:
        return _render(request, status=413, error="CSV faila lielums nedrīkst pārsniegt 512 KiB.")


@sensitive_post_parameters()
@csrf_protect
def _post(request: HttpRequest) -> HttpResponse:
    intent = request.POST.get("intent")
    if intent == "preview":
        return _preview(request)
    if intent == "confirm":
        return _confirm(request)
    return _render(request, status=400, error="Nederīga darbība.")


def _read(form: UploadForm) -> bytes:
    raw: bytes = form.cleaned_data["csv_file"].read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise CsvImportError("CSV faila lielums nedrīkst pārsniegt 512 KiB.")
    return raw


def _digest(raw: bytes) -> str:
    digest: str = salted_hmac(f"{PREVIEW_SALT}.upload", raw, algorithm="sha256").hexdigest()
    return digest


def _preview(request: HttpRequest) -> HttpResponse:
    from apps.members import external_import

    form = PreviewForm(request.POST, request.FILES)
    if not form.is_valid():
        return _render(request, form=form, status=400)
    plan = form.cleaned_data["plan"]
    group = form.cleaned_data["group"]
    first_month = form.cleaned_data["first_month"]
    try:
        raw = _read(form)
        preview = external_import.preview_import(
            parse_import_csv(raw), plan=plan, first_month=first_month, group=group
        )
    except ValueError as exc:
        return _render(request, form=form, status=400, error=str(exc))
    confirm_form = None
    if preview.valid:
        token = signing.dumps(
            {
                "actor": str(request.user.pk),
                "plan": plan.pk,
                "group": group.pk if group else None,
                "month": first_month,
                "upload": _digest(raw),
                "state": preview.fingerprint,
            },
            salt=PREVIEW_SALT,
        )
        confirm_form = ConfirmForm(auto_id="confirm_%s", initial={"preview_token": token})
    return _render(
        request,
        form=form,
        preview=preview,
        plan=plan,
        first_month=first_month,
        confirm_form=confirm_form,
    )


def _confirm(request: HttpRequest) -> HttpResponse:
    from apps.members import external_import

    form = ConfirmForm(request.POST, request.FILES, auto_id="confirm_%s")
    if not form.is_valid():
        return _render(request, confirm_form=form, status=400)
    try:
        state = signing.loads(
            form.cleaned_data["preview_token"], salt=PREVIEW_SALT, max_age=PREVIEW_SECONDS
        )
    except signing.BadSignature:
        return _stale(request)
    if state["actor"] != str(request.user.pk):
        return _stale(request)
    try:
        raw = _read(form)
        if not constant_time_compare(_digest(raw), state["upload"]):
            return _stale(request)
        rows = parse_import_csv(raw)
        plan = MembershipPlan.objects.filter(pk=state["plan"], is_active=True).first()
        group = TrainingGroup.objects.filter(pk=state["group"], is_active=True).first()
        if plan is None or (state["group"] is not None and group is None):
            return _stale(request)
        first_month = state["month"]
        preview = external_import.preview_import(rows, plan=plan, first_month=first_month, group=group)
        if not preview.valid or not constant_time_compare(
            preview.fingerprint, state["state"]
        ):
            return _stale(request)
        count = external_import.confirm_import(
            rows,
            plan=plan,
            first_month=first_month,
            group=group,
            actor=request.user,
            fingerprint=preview.fingerprint,
            agreements_confirmed=form.cleaned_data["agreements_confirmed"],
            recipients_confirmed=form.cleaned_data["recipients_confirmed"],
        )
    except ValueError as exc:
        return _render(request, status=409, error=str(exc))
    messages.success(request, f"Importēti dalībnieki: {count}.")
    return redirect("admin_hub:member-import")


def _stale(request: HttpRequest) -> HttpResponse:
    return _render(
        request,
        status=409,
        error="Priekšskatījums vairs nav derīgs vai fails atšķiras. Izveidojiet jaunu priekšskatījumu.",
    )
