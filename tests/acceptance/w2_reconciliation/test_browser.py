"""Chromium submits the actual authenticated Hub forms served by Django."""

import json
import subprocess
import sys
import types
from decimal import Decimal

import pytest
from django.contrib.auth import login
from django.http import HttpResponse
from django.urls import include, path, reverse

from tests.acceptance.w2_corrections.test_corrections import snapshot
from tests.acceptance.w2_native.test_native_issuance import browser_path

from .conftest import REASON, REFERENCE, SOURCE, VALUE_DATE, endpoint, ledger
from .test_ledger import actor, balances

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db(transaction=True)

BROWSER_JOURNEY = r"""
(async () => {
  const iframe = document.querySelector("iframe");
  const check = (condition, label) => { if (!condition) throw Error(label); };
  const page = () => iframe.contentDocument;
  const query = selector => {
    const element = page().querySelector(selector);
    check(element, "missing " + selector + " at " + page().URL);
    return element;
  };
  const navigate = action => new Promise(resolve => {
    iframe.addEventListener("load", resolve, {once: true});
    action();
  });
  const click = selector => navigate(() => query(selector).click());
  const set = (form, name, value) => {
    const input = form.elements.namedItem(name);
    check(input && input.type !== "hidden" && !input.disabled, "unusable " + name);
    input.value = value;
    check(input.value === String(value), "could not set " + name);
  };
  const submit = (kind, fill = () => {}) => {
    const form = query('form[data-d5-form="' + kind + '"]');
    check(form.method === "post" && form.elements.csrfmiddlewaretoken.value, "POST/CSRF " + kind);
    check(new URL(form.action).pathname === CONFIG.endpoint, "wrong form action " + kind);
    check(form.getClientRects().length > 0, "hidden form " + kind);
    fill(form);
    check(form.checkValidity(), "invalid form " + kind);
    return navigate(() => form.requestSubmit());
  };
  const money = (element, amount, label) => {
    check(element.getClientRects().length > 0, "hidden " + label);
    check(element.textContent.replace(",", ".").includes(amount), "wrong " + label);
  };
  const amount = (selector, value) => money(query(selector), value, selector);
  const marker = document.querySelector("#result");
  let stage = "Hub";
  try {
    await navigate(() => { iframe.src = CONFIG.hub; });
    await click('a[href="' + CONFIG.endpoint + '"]');
    stage = "record";
    await submit("record", form => {
      set(form, "source", CONFIG.source);
      set(form, "reference", CONFIG.reference);
      set(form, "value_date", CONFIG.date);
      set(form, "amount", "120.00");
      check(form.elements.currency.value === "EUR", "expected EUR");
    });
    check(query("[data-d5-receipt]").textContent.includes(CONFIG.reference), "receipt result");
    amount("[data-d5-remainder]", "120.00");
    stage = "allocation";
    await submit("allocate", form => {
      const documents = [...form.querySelectorAll('[name="document"]')];
      const amounts = [...form.querySelectorAll('[name="amount"]')];
      check(documents.length === amounts.length, "unpaired allocation inputs");
      for (const id of CONFIG.documents) {
        const index = documents.findIndex(input => input.value === String(id));
        check(index >= 0, "missing selectable invoice " + id);
        check(documents[index].type === "checkbox" && !documents[index].disabled, "invoice checkbox");
        documents[index].click();
        amounts[index].value = "50.00";
      }
    });
    amount("[data-d5-remainder]", "20.00");
    for (const id of CONFIG.documents) {
      const row = '[data-d5-invoice="' + id + '"]';
      const history = query('[data-d5-history="allocation"][data-d5-document="' + id + '"]');
      money(history, "50.00", "saved allocation");
      amount(row + " [data-d5-outstanding]", "50.00");
    }
    const signed = kind => submit(kind, form => {
      check(form.elements.preview_token.value && form.elements.operation_id.value, "signed " + kind);
    });
    check(!page().querySelector('[data-d5-form="confirm_allocate"]'), "unexpected confirmation step");
    const allocation = query('[data-d5-history="allocation"][data-d5-document="' + CONFIG.documents[0] + '"]');
    const allocationID = allocation.getAttribute("data-d5-allocation");
    check(allocationID, "allocation identity in history");
    stage = "reversal preview";
    await submit("preview_reverse", form => {
      set(form, "allocation", allocationID);
      set(form, "reason", CONFIG.reason);
    });
    await signed("confirm_reverse");
    stage = "persisted history";
    await navigate(() => { iframe.src = page().URL; });
    amount("[data-d5-remainder]", "70.00");
    amount('[data-d5-invoice="' + CONFIG.documents[0] + '"] [data-d5-outstanding]', "100.00");
    amount('[data-d5-invoice="' + CONFIG.documents[1] + '"] [data-d5-outstanding]', "50.00");
    const reversal = query('[data-d5-history="reversal"][data-d5-allocation="' + allocationID + '"]');
    check(reversal.textContent.includes(CONFIG.reason) && reversal.textContent.includes(CONFIG.actor), "reversal evidence");
    check(page().querySelectorAll('[data-d5-history="allocation"]').length === 2, "allocation history");
    check(page().querySelectorAll('[data-d5-history="reversal"]').length === 1, "reversal history");
    marker.textContent = "D5_BROWSER_RECEIPT_SPLIT_REVERSAL_OK";
  } catch (error) {
    marker.textContent = "D5 browser failed at " + stage + ": " + error;
  }
})();
"""


def test_authenticated_hub_receipt_split_and_reversal(d5, live_server, settings):
    _, _, _, (one, two, *_) = d5
    originals = [snapshot(doc) for doc in (one, two)]
    staff = actor()
    config = json.dumps(
        {
            "hub": reverse("admin_hub:queue"),
            "endpoint": endpoint(),
            "source": SOURCE,
            "reference": REFERENCE,
            "reason": REASON,
            "date": VALUE_DATE.isoformat(),
            "documents": [one.pk, two.pk],
            "actor": staff.username,
        }
    )
    html = (
        '<!doctype html><meta charset="utf-8"><body><p id="result">D5 browser pending</p>'
        '<iframe title="Hub under test"></iframe><script>const CONFIG = '
        + config
        + ";\n"
        + BROWSER_JOURNEY
        + "</script></body>"
    )

    def bootstrap(request):
        login(request, staff, backend="django.contrib.auth.backends.ModelBackend")
        return HttpResponse(html)

    module = types.ModuleType("d5_acceptance_browser_urls")
    module.urlpatterns = [
        path("__d5_browser__/", bootstrap),
        path("", include("fk_cesis_mms.urls")),
    ]
    sys.modules[module.__name__] = module
    settings.ROOT_URLCONF = module.__name__
    settings.X_FRAME_OPTIONS = "SAMEORIGIN"
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    try:
        result = subprocess.run(
            [
                browser_path(),
                "--no-sandbox",
                "--disable-gpu",
                "--virtual-time-budget=20000",
                "--dump-dom",
                live_server.url + "/__d5_browser__/",
            ],
            capture_output=True,
            text=True,
            timeout=55,
            check=True,
        )
        assert (
            '<p id="result">D5_BROWSER_RECEIPT_SPLIT_REVERSAL_OK</p>' in result.stdout
        ), result.stdout.split("<script>")[0]
    finally:
        sys.modules.pop(module.__name__, None)
    Receipt, Allocation, Reversal = ledger()
    receipt = Receipt.objects.get()
    assert (receipt.reference, receipt.actor_id) == (REFERENCE, staff.pk)
    assert set(Allocation.objects.values_list("document_id", "amount", "actor_id")) == {
        (doc.pk, Decimal("50.00"), staff.pk) for doc in (one, two)
    }
    event = Reversal.objects.get()
    assert (event.allocation.document_id, event.reason, event.actor_id) == (
        one.pk,
        REASON,
        staff.pk,
    )
    assert balances(receipt, (one, two)) == (
        Decimal("70"),
        Decimal("100"),
        Decimal("50"),
    )
    for doc in (one, two):
        doc.refresh_from_db()
    assert [snapshot(doc) for doc in (one, two)] == originals
