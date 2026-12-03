"""Runnable regression for the Admin Hub local agreement PDF JavaScript.

The real agreement page is rendered from Django data, parsed into a small DOM
tree, and the shipped ``agreement_pdf.js`` runs in Node's built-in ``vm``
sandbox. No npm dependency is required. If Node is unavailable the module
skips; the server-side status contract stays covered by
``test_agreement_pdf_hub.py``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from django.urls import reverse

from apps.agreements.models import Agreement, GeneratedAgreementDocument

_NODE = shutil.which("node")
_HARNESS = Path(__file__).with_name("agreement_pdf_dom_harness.js")
_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "static"
    / "admin_hub"
    / "agreement_pdf.js"
)
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.admin_view,
    pytest.mark.skipif(
        _NODE is None,
        reason="Node.js is not installed; the agreement PDF JS harness cannot run.",
    ),
]

LOCAL = Agreement.DocumentBackend.LOCAL


class _TreeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root: dict[str, Any] = {"tag": "#root", "attrs": {}, "children": []}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = {
            "tag": tag,
            "attrs": {name: value or "" for name, value in attrs},
            "children": [],
        }
        self.stack[-1]["children"].append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if data:
            self.stack[-1]["children"].append({"text": data})


def _tree(body: str) -> dict[str, Any]:
    parser = _TreeParser()
    parser.feed(body)
    return {"children": parser.root["children"]}


def _run(body: str, actions: list[dict[str, Any]], responses: list[dict[str, Any]]):
    assert _NODE is not None
    process = subprocess.run(
        [_NODE, str(_HARNESS), str(_SCRIPT)],
        input=json.dumps(
            {"tree": _tree(body), "actions": actions, "responses": responses}
        ),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert process.returncode == 0, (
        "agreement_pdf.js harness failed:\n"
        f"stdout={process.stdout}\nstderr={process.stderr}"
    )
    return cast(dict[str, Any], json.loads(process.stdout))


@pytest.fixture
def application_with_agreement(approved_application):
    return approved_application


@pytest.fixture
def local_agreement(application_with_agreement):
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    Agreement.objects.filter(pk=agreement.pk).update(document_backend=LOCAL)
    agreement.refresh_from_db()
    return agreement


def _document(agreement, *, status, file_name=""):
    return GeneratedAgreementDocument.objects.create(
        agreement=agreement,
        status=status,
        template_version="v1-2026-11",
        signing_path=agreement.signing_path,
        snapshot={"frozen": True},
        provenance={"template_version": "v1-2026-11"},
        file=file_name,
    )


def _page(client, reviewer, application):
    client.force_login(reviewer)
    return client.get(
        reverse("admin_hub:agreement", args=[application.pk])
    ).content.decode()


def _review_action_path(application) -> str:
    return str(
        reverse(
            "admin:registrations_registrationapplication_review-action",
            args=[application.pk],
        )
    )


def _posted_body(result, index: int = 0):
    """The serialized body of the POST the script performed."""
    posts = [call for call in result["fetchCalls"] if call["method"] == "POST"]
    assert len(posts) == 1 + index, f"expected {1 + index} POST(s), got {len(posts)}"
    return posts[index]["url"], dict(posts[index]["body"])


def _replay(authed_client, url, fields):
    """POST the browser-serialized body at the real review-action endpoint.

    The harness never contacts Django; replaying its exact body against the
    live endpoint is what exposes a payload the server cannot dispatch.
    """
    return authed_client.post(
        url,
        data=urlencode(fields),
        content_type="application/x-www-form-urlencoded",
        headers={"x-requested-with": "XMLHttpRequest"},
    )


def _ready_payload(application, agreement):
    return {
        "status": "ready",
        "can_generate": False,
        "can_retry": False,
        "ready": True,
        "download_url": reverse(
            "admin:registrations_registrationapplication_docuseal_document",
            args=[application.pk, agreement.pk],
        ),
    }


def test_existing_pending_job_polls_to_ready_and_enables_download(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    _document(
        local_agreement,
        status=GeneratedAgreementDocument.Status.PENDING,
    )
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"pending\"",
        "data-pdf-initial-status=\"pending\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [{"type": "tick"}],
        [_ready_payload(application_with_agreement, local_agreement)],
    )

    assert result["getCount"] == 1
    assert result["postCount"] == 0
    assert result["spinnerHidden"] is True
    assert result["downloadHidden"] is False
    assert result["downloadHref"].endswith(
        reverse(
            "admin:registrations_registrationapplication_docuseal_document",
            args=[application_with_agreement.pk, local_agreement.pk],
        )
    )
    assert result["disabledDownloadHidden"] is True
    assert result["statusText"] == "Sagatavots"
    # The status line is the live region, so "ready" is announced without
    # moving focus or reloading the page.
    assert result["statusRole"] == "status"
    assert result["statusAriaLive"] == "polite"


def test_ready_poll_unlocks_signing_for_an_already_uploaded_artifact(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """No reload is needed when the artifact is already on file.

    The server renders both signing buttons disabled while the local PDF is
    pending; the poll result unlocks them once it becomes ready.
    """
    from django.core.files.base import ContentFile
    from django.utils import timezone

    local_agreement.state = local_agreement.State.SENT
    local_agreement.sent_at = timezone.now()
    local_agreement.signed_artifact.save(
        "signed.pdf", ContentFile(b"%PDF-1.7"), save=False
    )
    local_agreement.save(
        update_fields=["state", "sent_at", "signed_artifact"]
    )
    _document(
        local_agreement,
        status=GeneratedAgreementDocument.Status.PENDING,
    )
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"pending\"",
        "data-pdf-initial-status=\"pending\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [{"type": "tick"}],
        [_ready_payload(application_with_agreement, local_agreement)],
    )

    assert result["signingDisabled"] == [False, False]


def test_ready_post_response_without_download_url_reveals_prerendered_link(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """A generate POST may observe an already-ready document.

    The review-action JSON is built from the shared status payload, which only
    adds ``download_url`` in the Hub's polling GET. The page therefore
    pre-renders the authorized href on the hidden anchor; the script must
    reveal that link even when the POST body omits the URL.
    """
    body = _page(client, acting_reviewer, application_with_agreement)

    result = _run(
        body,
        [{"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'}],
        [{"status": "ready", "can_generate": False, "can_retry": False, "ready": True}],
    )

    assert result["postCount"] == 1
    assert result["downloadHidden"] is False
    assert result["disabledDownloadHidden"] is True
    href = urlparse(result["downloadHref"])
    assert href.path == reverse(
        "admin:registrations_registrationapplication_docuseal_document",
        args=[application_with_agreement.pk, local_agreement.pk],
    )
    assert parse_qs(href.query)["next"] == [
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ]


def test_failed_generation_stops_polling_and_offers_retry_without_replay(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"unrequested\"",
        "data-pdf-initial-status=\"unrequested\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [{"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
         {"type": "tick"}],
        [
            {"status": "pending", "can_retry": False, "ready": False},
            {"status": "failed", "can_retry": True, "ready": False},
        ],
    )

    assert result["postCount"] == 1, "generation must POST exactly once"
    assert result["getCount"] == 1
    assert result["retryHidden"] is False
    assert result["generateHidden"] is None, (
        "the generate control becomes the retry control"
    )
    assert result["spinnerHidden"] is True
    assert result["errorHidden"] is False
    assert result["pendingTimers"] == 0, "failure must stop polling"

    after = _run(
        body,
        [
            {"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
            {"type": "tick"},
            {"type": "flush"},
        ],
        [
            {"status": "pending", "can_retry": False, "ready": False},
            {"status": "failed", "can_retry": True, "ready": False},
        ],
    )
    assert after["postCount"] == 1


def test_request_error_stops_with_recovery_guidance_and_no_blind_replay(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    body = _page(client, acting_reviewer, application_with_agreement)

    result = _run(
        body,
        [{"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'}],
        [{"ok": False, "status": 500, "json": {"error": "Kļūda"}}],
    )

    assert result["postCount"] == 1
    assert result["getCount"] == 0
    assert result["spinnerHidden"] is True
    assert result["errorHidden"] is False
    assert result["errorText"] == "Kļūda"
    assert result["lastSubmitDefaultPrevented"] is True
    assert result["pendingTimers"] == 0
    # An uncertain request must not leave a blind retry button in place.
    assert result["generateHidden"] is True
    assert result["retryHidden"] in (None, True)


def test_pending_callout_tracks_pending_to_ready(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"unrequested\"",
        "data-pdf-initial-status=\"unrequested\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [
            {"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
            {"type": "tick"},
        ],
        [
            {"status": "pending", "can_generate": False, "ready": False},
            _ready_payload(application_with_agreement, local_agreement),
        ],
    )

    assert result["pendingCalloutHidden"] is True, (
        "a ready result must remove the pending callout"
    )
    assert result["statusText"] == "Sagatavots"


def test_timeout_recovery_does_not_offer_a_blind_retry(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"unrequested\"",
        "data-pdf-initial-status=\"unrequested\""
        " data-pdf-poll-interval=\"1\" data-pdf-max-attempts=\"1\"",
    )

    result = _run(
        body,
        [
            {"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
            {"type": "tick"},
            {"type": "tick"},
        ],
        [
            {"status": "pending", "can_generate": False, "ready": False},
            {"status": "pending", "can_generate": False, "ready": False},
            {"status": "pending", "can_generate": False, "ready": False},
        ],
    )

    assert result["timeoutHidden"] is False
    assert result["pendingTimers"] == 0
    # Status is unknown, so neither action may be presented as a safe retry.
    assert result["generateHidden"] is True
    assert result["retryHidden"] in (None, True)
    assert result["pendingCalloutHidden"] is True


def test_generate_click_posts_the_action_field_the_endpoint_dispatches_on(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """A real submit must reach the endpoint with the dispatch field.

    Two browser facts combine here:

    * ``form.action`` is shadowed by the form's ``name="action"`` submit
      button (form named property access), so reading ``form.action`` yields
      an element, not the endpoint URL;
    * ``new FormData(form)`` never includes the submitter, so the same button
      is missing from the body.

    Either defect leaves the endpoint without an ``action`` value, and it then
    answers with its HTML change-page redirect. The fetch sees HTML, the panel
    reports a failed status check, and nothing is ever requested.
    """
    body = _page(client, acting_reviewer, application_with_agreement)
    assert 'value="generate_pdf"' in body, "the fixture must offer generate"

    result = _run(
        body,
        [{"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'}],
        [{"status": "pending", "can_generate": False, "can_retry": False,
          "ready": False}],
    )

    url, fields = _posted_body(result)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "generate_pdf"
    assert fields.get("agreement_id") == str(local_agreement.pk)
    assert fields.get("csrfmiddlewaretoken"), "the CSRF token must still be sent"

    response = _replay(client, url, fields)

    assert response.status_code == 200, response.content[:400]
    assert response.json()["status"] == "pending"
    assert (
        GeneratedAgreementDocument.objects.filter(agreement=local_agreement).count()
        == 1
    )


def test_keyboard_submit_also_posts_the_action_field(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """Enter-key submission may arrive without a submitter element.

    Chromium and Firefox set ``submitter`` to the default button, but the
    action must survive the path where the event carries none.
    """
    body = _page(client, acting_reviewer, application_with_agreement)

    result = _run(
        body,
        [
            {
                "type": "submit",
                "selector": '[data-pdf-action="generate_pdf"]',
                "submitter": None,
            }
        ],
        [{"status": "pending", "can_generate": False, "can_retry": False,
          "ready": False}],
    )

    url, fields = _posted_body(result)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "generate_pdf"

    response = _replay(client, url, fields)

    assert response.status_code == 200, response.content[:400]
    assert response.json()["status"] == "pending"


def test_retry_click_posts_the_retry_action_field(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    _document(
        local_agreement,
        status=GeneratedAgreementDocument.Status.FAILED,
    )
    body = _page(client, acting_reviewer, application_with_agreement)
    assert 'data-pdf-action="retry_pdf"' in body, "the fixture must offer retry"

    result = _run(
        body,
        [{"type": "submit", "selector": '[data-pdf-action="retry_pdf"]'}],
        [{"status": "pending", "can_generate": False, "can_retry": False,
          "ready": False}],
    )

    url, fields = _posted_body(result)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "retry_pdf"
    assert fields.get("agreement_id") == str(local_agreement.pk)

    response = _replay(client, url, fields)

    assert response.status_code == 200, response.content[:400]
    assert response.json()["status"] == "pending"
    document = GeneratedAgreementDocument.objects.get(agreement=local_agreement)
    assert document.status == GeneratedAgreementDocument.Status.PENDING


def test_promoted_retry_control_posts_the_retry_action_not_generate(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """After a failed poll the generate form becomes the retry control.

    The promoted control must submit ``retry_pdf``; re-sending
    ``generate_pdf`` would be refused by the service it now points at.
    """
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"unrequested\"",
        "data-pdf-initial-status=\"unrequested\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [
            {"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
            {"type": "tick"},
            {"type": "submit", "selector": '[data-pdf-action="retry_pdf"]'},
        ],
        [
            {"status": "pending", "can_generate": False, "can_retry": False,
             "ready": False},
            {"status": "failed", "can_generate": False, "can_retry": True,
             "ready": False},
            {"status": "pending", "can_generate": False, "can_retry": False,
             "ready": False},
        ],
    )

    assert result["postCount"] == 2, "two clicks must post exactly twice"
    url, fields = _posted_body(result, index=1)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "retry_pdf"


def test_promoted_retry_control_survives_a_submitter_less_submit(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """The promoted control must resolve ``retry_pdf`` without a submitter.

    The fallback cannot rely on the original button value: promotion rewrites
    it, so a keyboard submit of the promoted control must still send
    ``retry_pdf`` and not the stale ``generate_pdf``.
    """
    body = _page(client, acting_reviewer, application_with_agreement)
    body = body.replace(
        "data-pdf-initial-status=\"unrequested\"",
        "data-pdf-initial-status=\"unrequested\" data-pdf-poll-interval=\"1\"",
    )

    result = _run(
        body,
        [
            {"type": "submit", "selector": '[data-pdf-action="generate_pdf"]'},
            {"type": "tick"},
            {
                "type": "submit",
                "selector": '[data-pdf-action="retry_pdf"]',
                "submitter": None,
            },
        ],
        [
            {"status": "pending", "can_generate": False, "can_retry": False,
             "ready": False},
            {"status": "failed", "can_generate": False, "can_retry": True,
             "ready": False},
            {"status": "pending", "can_generate": False, "can_retry": False,
             "ready": False},
        ],
    )

    assert result["postCount"] == 2
    url, fields = _posted_body(result, index=1)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "retry_pdf"


def test_input_submit_control_still_posts_the_action_field(
    client, acting_reviewer, application_with_agreement, local_agreement
):
    """An ``<input type="submit">`` is not a successful control either.

    Serializing the form never includes it, so treating it as an existing
    field would drop the action again. The fallback must also find it when the
    submit arrives without a submitter element.
    """
    body = _page(client, acting_reviewer, application_with_agreement)
    button = (
        '<button type="submit" name="action" value="generate_pdf" '
        'class="btn btn-secondary">Sagatavot PDF</button>'
    )
    assert button in body, "the fixture markup changed; update this test"
    body = body.replace(
        button,
        '<input type="submit" name="action" value="generate_pdf" '
        'class="btn btn-secondary">',
    )

    result = _run(
        body,
        [
            {
                "type": "submit",
                "selector": '[data-pdf-action="generate_pdf"]',
                "submitter": None,
            }
        ],
        [{"status": "pending", "can_generate": False, "can_retry": False,
          "ready": False}],
    )

    url, fields = _posted_body(result)
    assert url == _review_action_path(application_with_agreement)
    assert fields.get("action") == "generate_pdf"

    response = _replay(client, url, fields)

    assert response.status_code == 200, response.content[:400]
    assert response.json()["status"] == "pending"
