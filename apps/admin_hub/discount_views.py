"""Staff preview, confirmation and history for local invoice discounts."""

from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.billing import discounts, native_issuance
from apps.billing.models import BillingRecord, LocalDiscount, NativeInvoiceDocument


class BillingRecordChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj: BillingRecord) -> str:
        group = obj.member.training_group
        group_label = f" · {group.name}" if group else ""
        return f"{obj.member.full_name}{group_label} · {obj.plan.name} · {obj.season} · {obj.get_payment_mode_display()}"


class DiscountForm(forms.Form):
    record_ids = BillingRecordChoices(
        queryset=BillingRecord.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        label="Dalībnieki un maksājumu plāni",
        error_messages={
            "required": "Izvēlieties vismaz vienu dalībnieku.",
            "invalid_choice": "Viens no izvēlētajiem maksājumu plāniem vairs nav pieejams.",
            "invalid_pk_value": "Pārbaudiet izvēlētos maksājumu plānus.",
        },
    )
    start = forms.RegexField(
        r"^[0-9]{4}-(0[1-9]|1[0-2])\Z",
        label="No mēneša",
        widget=forms.TextInput(attrs={"type": "month"}),
        error_messages={
            "required": "Norādiet perioda pirmo mēnesi.",
            "invalid": "Norādiet mēnesi formātā GGGG-MM.",
        },
    )
    end = forms.RegexField(
        r"^[0-9]{4}-(0[1-9]|1[0-2])\Z",
        label="Līdz mēnesim (ieskaitot)",
        widget=forms.TextInput(attrs={"type": "month"}),
        error_messages={
            "required": "Norādiet perioda pēdējo mēnesi.",
            "invalid": "Norādiet mēnesi formātā GGGG-MM.",
        },
    )
    value = forms.DecimalField(
        label="Atlaide (%)",
        max_value=Decimal("100"),
        min_value=Decimal("0.01"),
        max_digits=8,
        decimal_places=2,
        error_messages={
            "required": "Norādiet atlaides vērtību.",
            "invalid": "Norādiet skaitli.",
            "max_value": "Atlaide nedrīkst pārsniegt 100%.",
            "min_value": "Atlaides vērtībai jābūt lielākai par nulli.",
            "max_digits": "Pārbaudiet ievadīto vērtību.",
            "max_whole_digits": "Pārbaudiet ievadīto vērtību.",
            "max_decimal_places": "Ievadiet ne vairāk kā divas zīmes aiz komata.",
        },
    )
    reason = forms.CharField(
        label="Pamatojums",
        max_length=240,
        widget=forms.Textarea(attrs={"rows": 2, "aria-describedby": "discount-reason-hint"}),
        error_messages={
            "required": "Norādiet atlaides pamatojumu.",
            "max_length": "Pamatojumā var būt līdz 240 rakstzīmēm.",
        },
        help_text="Neiekļaujiet sensitīvus datus, piemēram, veselības informāciju vai personas kodu.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = self.fields["record_ids"]
        assert isinstance(choices, BillingRecordChoices)
        choices.queryset = (
            discounts.selectable_records()
            .select_related("member", "member__training_group", "plan")
            .order_by("member__full_name", "-season", "pk")
        )


class RevisionForm(forms.Form):
    value = forms.DecimalField(
        required=False,
        label="Jaunā atlaide (%)",
        max_value=Decimal("100"),
        min_value=Decimal("0.01"),
        max_digits=8,
        decimal_places=2,
    )
    reason = DiscountForm.base_fields["reason"]


def _render(
    request, *, form=None, preview=None, revision=None, revision_form=None,
    revision_preview=None, error="", status=200,
):
    if form is None and preview is None and revision is None and revision_preview is None:
        month = timezone.localdate().strftime("%Y-%m")
        form = DiscountForm(
            initial={"start": month, "end": month, "record_ids": [request.GET.get("record", "")]}
        )
    history = (
        LocalDiscount.objects.filter(series__in=native_issuance.local_series_scope())
        .select_related("billing_record__member", "billing_record__plan", "actor", "revoked_by", "replacement")
        .annotate(issued=Exists(NativeInvoiceDocument.objects.filter(
            billing_record_id=OuterRef("billing_record_id"),
            covered_month=OuterRef("month"),
        )))
        .order_by("-created_at", "-pk")
    )
    return render(
        request,
        "admin_hub/local_discounts.html",
        {
            "hub_section": "local_discounts",
            "form": form,
            "preview": preview,
            "revision": revision,
            "revision_form": revision_form,
            "revision_preview": revision_preview,
            "error": error,
            "history": Paginator(history, 30).get_page(request.GET.get("page")),
        },
        status=status,
    )


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
@csrf_protect
def local_discounts(request: HttpRequest) -> HttpResponse:
    if not discounts.can_manage(request.user):
        raise Http404
    if request.method == "GET":
        discount_id = request.GET.get("revise")
        if discount_id is None:
            return _render(request)
        return _revision_form(request, discount_id)

    intent = request.POST.get("intent")
    if intent == "confirm":
        try:
            discounts.confirm(actor=request.user, token=request.POST.get("token", ""), request=request)
        except discounts.DiscountError as exc:
            return _render(request, status=409, error=str(exc))
        messages.success(request, "Atlaides saglabātas.")
        return redirect("admin_hub:local-discounts")
    if intent == "confirm_revision":
        try:
            discounts.confirm_revision(actor=request.user, token=request.POST.get("token", ""), request=request)
        except discounts.DiscountError as exc:
            return _render(request, status=409, error=str(exc))
        messages.success(request, "Atlaides izmaiņas saglabātas.")
        return redirect("admin_hub:local-discounts")
    if intent in {"preview_change", "preview_revoke"}:
        return _revision_form(request, request.POST.get("discount_id", ""), intent=intent)
    if intent != "preview":
        return _render(request, status=400, error="Nederīga darbība.")

    form = DiscountForm(request.POST)
    if not form.is_valid():
        return _render(request, form=form, status=400)
    values = form.cleaned_data
    try:
        preview = discounts.preview(
            actor=request.user,
            record_ids=[record.pk for record in values["record_ids"]],
            start=values["start"],
            end=values["end"],
            kind=request.POST.get("kind", LocalDiscount.Kind.PERCENT),
            value=values["value"],
            reason=values["reason"],
        )
    except discounts.DiscountError as exc:
        return _render(request, form=form, status=400, error=str(exc))
    return _render(request, preview=preview)


def _revision_form(request, discount_id: str, *, intent: str = "") -> HttpResponse:
    # Validate the identifier before it reaches the database integer field.
    try:
        pk = int(discount_id)
    except ValueError:
        return _render(request, status=400, error="Nederīga atlaide.")
    if not 0 < pk < 2**63:
        return _render(request, status=400, error="Nederīga atlaide.")
    try:
        target = discounts.revision_target(actor=request.user, discount_id=pk)
    except discounts.DiscountError as exc:
        return _render(request, status=409, error=str(exc))
    if not intent:
        value = target.value if target.kind == LocalDiscount.Kind.PERCENT else None
        return _render(request, revision=target, revision_form=RevisionForm(initial={"value": value}))

    data = request.POST.copy()
    if intent == "preview_revoke":
        data["value"] = ""
    form = RevisionForm(data)
    if not form.is_valid():
        return _render(request, revision=target, revision_form=form, status=400)
    value = form.cleaned_data["value"]
    if intent == "preview_change" and value is None:
        form.add_error("value", "Norādiet jauno atlaides procentu.")
        return _render(request, revision=target, revision_form=form, status=400)
    try:
        proposal = discounts.preview_revision(
            actor=request.user, discount_id=pk, value=value, reason=form.cleaned_data["reason"],
        )
    except discounts.DiscountError as exc:
        return _render(request, revision=target, revision_form=form, status=400, error=str(exc))
    return _render(request, revision_preview=proposal)
