"""Staff preview, confirmation and history for local installment discounts."""

from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.billing import discounts, native_issuance
from apps.billing.models import BillingRecord, LocalDiscount


class BillingRecordChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj: BillingRecord) -> str:
        group = obj.member.training_group
        group_label = f" · {group.name}" if group else ""
        return f"{obj.member.full_name}{group_label} · {obj.plan.name} · {obj.season}"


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
        label="Atlaide mēnesī (%)",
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


def _render(request, *, form=None, preview=None, error="", status=200):
    if form is None and preview is None:
        month = timezone.localdate().strftime("%Y-%m")
        form = DiscountForm(
            initial={"start": month, "end": month, "record_ids": [request.GET.get("record", "")]}
        )
    history = (
        LocalDiscount.objects.filter(series=native_issuance.configured_series())
        .select_related("billing_record__member", "billing_record__plan", "actor")
        .order_by("-created_at", "-pk")
    )
    return render(
        request,
        "admin_hub/local_discounts.html",
        {
            "hub_section": "local_discounts",
            "form": form,
            "preview": preview,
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
        return _render(request)

    intent = request.POST.get("intent")
    if intent == "confirm":
        try:
            discounts.confirm(actor=request.user, token=request.POST.get("token", ""), request=request)
        except discounts.DiscountError as exc:
            return _render(request, status=409, error=str(exc))
        messages.success(request, "Atlaides saglabātas.")
        return redirect("admin_hub:local-discounts")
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
