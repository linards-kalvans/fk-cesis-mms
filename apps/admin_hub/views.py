"""Admin Hub views. Every page is staff-only and renders derived state; all
mutations POST to the existing Django admin action endpoints."""

from __future__ import annotations

from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from apps.admin_hub import correction_messages, queries
from apps.admin_hub.badges import agreement_badge_class, application_badge_class


def _application_admin_has_change_permission(request, application) -> bool:
    """Delegate the cockpit's writer capability to the registered admin.

    The Hub is a skin over the Django admin endpoints, so it must not invent
    its own permission rule: whatever ``RegistrationApplicationAdmin`` answers
    for this request and object is what the upload form reflects.
    """
    from django.contrib import admin

    from apps.registrations.models import RegistrationApplication

    model_admin = admin.site._registry.get(RegistrationApplication)
    if model_admin is None:
        return False
    return bool(model_admin.has_change_permission(request, application))


def _billing_record_admin_has_change_permission(request) -> bool:
    """Delegate the plan-change link's writer capability to the registered
    admin.

    The route ``_billing_change_route`` hands out is ``BillingRecordAdmin``'s
    own ``reassign_view``, which raises ``PermissionDenied`` without
    ``change_billingrecord``. Asking the registered admin — rather than
    restating the rule here — keeps a view-only staff account from being
    offered a link that would 403.
    """
    from django.contrib import admin

    from apps.billing.models import BillingRecord

    model_admin = admin.site._registry.get(BillingRecord)
    if model_admin is None:
        return False
    return bool(model_admin.has_change_permission(request))


def _document_viewer_panel(panel: dict[str, object]) -> dict[str, object]:
    """Add the authorized private proxy URLs to a ``build_doc_panel`` dict.

    ``build_doc_panel`` is shared with the Django admin and stays unaware of
    the Hub's viewer. Resolving the URLs here keeps every consumer of that
    builder unchanged and makes the viewer's input explicit: each panel owns
    its own preview/download pair instead of the template reversing a
    ``documents:*`` route from a document id.
    """
    from django.urls import reverse

    enriched = dict(panel)
    active = panel["active"]
    if active is None:
        enriched["preview_url"] = ""
        enriched["download_url"] = ""
    else:
        active_id = getattr(active, "pk")
        enriched["preview_url"] = reverse(
            "documents:admin-document-preview", args=[active_id]
        )
        enriched["download_url"] = reverse(
            "documents:admin-document-download", args=[active_id]
        )
    return enriched


def _medical_permit_viewer_panel(permit) -> dict[str, object]:
    """A viewer panel for a stored permit file.

    MedicalPermit is not a Document, so it never uses the ``documents:*``
    proxy. The permit id resolves through its own parent/staff-authorized
    preview and download routes.
    """
    from django.urls import reverse

    from apps.registrations.admin_panels import doc_preview_kind

    return {
        "kind": "medical_permit",
        "panel_title": "Veselības apliecība",
        "active": permit,
        "replaced": [],
        "ocr_summary": [],
        "ocr_confidence_items": [],
        "preview_kind": doc_preview_kind(permit),
        "preview_url": reverse(
            "registrations:medical-permit-preview", args=[permit.pk]
        ),
        "download_url": reverse(
            "registrations:medical-permit-download", args=[permit.pk]
        ),
    }


def _billing_is_locked(agreement) -> bool:
    """Whether the plan has stopped being an intent on the agreement and
    become the BillingRecord's own data.

    The single definition of that boundary. ``set_billing_setup`` refuses
    these states, so both the agreement page (which offers the plan inline,
    because signing cannot happen without one) and the billing page's route
    decision must agree on where the line falls — a second copy of this
    three-state tuple is exactly how the overdue flag and its tab filter
    drifted apart earlier on this branch.
    """
    from apps.agreements.models import Agreement

    return agreement is not None and agreement.state in (
        Agreement.State.SIGNED,
        Agreement.State.SUPERSEDED,
        Agreement.State.DISCONTINUED,
    )


def _plan_preview(agreement, record):
    """The plan, first billing month and installment rows to display.

    Once a BillingRecord exists it IS the billing, so a preview must reflect
    its own plan and month rather than the agreement's intent. Shared by the
    agreement page (step 5, where the plan must be set before signing can
    materialise the record) and the billing page (step 6) so the two cannot
    show different numbers for the same member.

    Two distinct states, and they must never be confused:

    * **No materialised rows** — nothing exists yet, so the grid is the
      schedule the worker would materialise. Labelled as a calculation, and the
      template says the dates shown can move: a grid entry that is already past
      due will be rolled forward to the plan's next billable date at push time.
    * **Rows exist** — the derived grid would be a restatement that past-due
      catch-up has already made untrue (a stored installment may now be due in
      a later month than the plan's grid says). The rows are therefore the
      persisted ``BillingInvoice`` records themselves: real due dates, real
      amounts, and the snapshotted covered month so a rolled-forward impact is
      visible rather than invented.

    Returns ``(plan, first_billing_month, schedule_rows, schedule_is_actual,
    schedule_has_cancelled)``. ``schedule_rows`` renders identically in the
    template for either state (``due_date`` / ``amount`` / ``covered_month`` /
    ``is_due_date_rolled``). Locally cancelled installments are no longer a
    payment schedule, so they are left out of the rows and merely counted so
    the card can say they were excluded instead of silently dropping them.
    """

    from apps.billing.services import derive_installment_schedule

    plan = record.plan if record is not None else agreement.billing_plan
    first_billing_month = (
        record.first_billing_month
        if record is not None
        else agreement.first_billing_month
    )

    if record is not None:
        stored = list(record.invoices.order_by("sequence"))
        active_rows = [row for row in stored if row.cancelled_at is None]
        if active_rows:
            return (
                plan,
                first_billing_month,
                active_rows,
                True,
                len(active_rows) != len(stored),
            )

    schedule: list[dict] = []
    # A blank month is NOT a preview-able state, even though
    # derive_installment_schedule will happily fall back to the plan's own
    # first_installment_month and the season start year. Signing refuses a
    # blank month (P15), so rendering a concrete grid of dates directly above
    # the warning that the month is still missing shows staff invented
    # deadlines for a transition that cannot happen.
    if plan is not None and first_billing_month:
        total_amount = (
            record.final_amount if record is not None else plan.annual_amount
        )
        derived = derive_installment_schedule(
            plan,
            total_amount,
            first_billing_month=first_billing_month,
        )
        schedule = [
            {
                "due_date": due_date,
                "amount": amount,
                "covered_month": due_date.replace(day=1),
                "is_due_date_rolled": False,
            }
            for due_date, amount in derived
        ]
    return plan, first_billing_month, schedule, False, False


def _billing_change_route(
    application, agreement, member, record, invoices, mismatched_record=None
) -> tuple[str, str, bool]:
    """Where the plan can be changed now, why it cannot, and whether the Hub
    should instead offer the record-recreation remedy.

    The caller is the step-5 agreement card: its read-only branch renders this
    answer for a signed agreement. Step 6 is invoices-only since
    2026-09-10 (``feat(admin-hub): make billing page invoices only``), so a
    pointer there for a locked plan is a dead end and this helper — not a
    second restatement of the rule in the template — decides the destination.

    Two endpoints own the plan, at different points in the pipeline:

    * Before signing there is no BillingRecord yet, so the plan is an
      *intent* on the agreement — ``set_billing_setup``, which deliberately
      refuses a signed/superseded/discontinued agreement ("billing is
      already realised against the locked record").
    * After signing the record exists and IS the billing, so changing it
      means reassigning that record — ``billing_billingrecord_reassign``,
      which takes the same ``billing_plan`` + ``first_billing_month`` fields.

    Which one applies depends on the *agreement's* state, never merely on
    whether a ``BillingRecord`` was matched — a signed agreement can have no
    matched record (season-matching desync in ``load_pipeline_objects``, now
    fixed going forward but not retroactively, or a record that is
    genuinely missing), and routing that case to ``set_billing_setup``
    surfaced the raw English "cannot change billing setup after signing" in
    a Latvian UI, for a change the domain in fact supports via a third
    route. Returns ``(url, blocked_reason, offer_recreate)``. Four cases:

    1. Agreement not signed/superseded/discontinued → (``set_billing_setup``
       URL, "", False) — the plan is still an intent, unconditionally,
       regardless of whether a record happens to exist. That URL is a form
       ACTION target (the review endpoint is POST-only); it must never be
       rendered as a link, which is why the step-5 card only asks this helper
       for a locked plan and renders its own form while the plan is editable.
    2. Agreement signed/superseded/discontinued, record found, reassignable
       (draft, no invoice pushed to Invoice Ninja, none e-mailed to a parent,
       no push claim in flight) → (``reassign`` URL, "", False).
    3. Same, record found, NOT reassignable → ("", <reason>, False) — the
       reviewer is told which guard bit rather than being allowed to submit
       into it. The in-flight clause matters because a record can be DRAFT
       while the worker still owns its invoices (a push claim commits
       ``external_status="pending"`` first), which is the service's own
       "cannot reassign ... while an invoice push is in flight" refusal.
    4. Agreement signed/superseded/discontinued, NO record found → neither
       plan endpoint can work. When the agreement is strictly SIGNED (not
       superseded/discontinued), carries a billing plan, and the member is
       ACTIVE — the exact guard ``recreate_missing_billing_record`` (via
       ``_signed_active_agreement`` at the POST) enforces — offering
       ``recreate_current_billing`` will actually succeed:
       ("", <explanatory reason>, True). Otherwise: ("", <blocked reason>,
       False) — the Hub must not dangle a control the POST would refuse.

       ``mismatched_record`` overrides that offer. Both the pipeline's
       season matcher and ``recreate_missing_billing_record``'s
       already-exists guard test the identical value
       (``agreement.billing_plan.season``), so a record whose season
       disagrees with it is invisible to *both*: the recreate does not
       refuse, it succeeds, and the member ends up with two records — the
       unique key is ``(member, season)`` and the seasons differ. The old
       row keeps the invoices and the new one is empty, with nothing on
       screen saying so. Where the domain cannot tell the two apart, the
       Hub refuses the shortcut and names the two seasons instead: the
       repair is re-pointing the link, never a second record.

       Detection is deliberately narrow — a record created for *this*
       agreement. A member's genuinely older seasons also sort below the
       current one, and blocking on those would break the ordinary renewal
       this remedy exists for. The material-amendment variant (record left
       pointing at the superseded agreement) therefore still slips through;
       it is tracked separately.

    ``invoices`` is the already-materialised list for ``record`` (from
    ``load_pipeline_objects``, which prefetches it) — checked in Python
    rather than with two fresh ``record.invoices.exists()`` queries against
    rows the caller already fetched. Pass ``[]`` when ``record`` is None.
    """
    from django.urls import reverse

    from apps.agreements.models import Agreement
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    review_action_url = reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[application.pk],
    )

    if not _billing_is_locked(agreement):
        return (review_action_url, "", False)

    if record is not None:
        if str(record.status) != str(BillingRecord.Status.DRAFT):
            # The single wording for a confirmed record: the Hub renders this
            # string directly, so there is no second copy to drift from it.
            return "", (
                "Maksājumu ieraksts ir apstiprināts un bloķēts — plānu mainīt "
                "nevar. Ja plāns ir nepareizs, neizrakstiet rēķinus un "
                "vērsieties pie sistēmas uzturētāja."
            ), False
        if any(invoice.external_invoice_id for invoice in invoices):
            return "", (
                "Rēķini jau ir izrakstīti Invoice Ninja — plānu vairs nevar "
                "mainīt, neatsaucot tos."
            ), False
        if any(invoice.sent_at is not None for invoice in invoices):
            return "", (
                "Rēķini jau ir nosūtīti vecākam — plānu vairs nevar mainīt, "
                "neatsaucot tos."
            ), False
        # A committed push claim is the service's own refusal ("cannot reassign
        # ... while an invoice push is in flight"): a record can be draft while
        # the worker still owns its invoices, so draft status alone is not
        # enough to offer the form.
        if record.external_status == "pending":
            return "", (
                "Rēķinu izrakstīšana jau notiek, tāpēc plānu pagaidām mainīt "
                "nevar. Uzgaidiet tās pabeigšanu."
            ), False
        return (
            reverse("admin:billing_billingrecord_reassign", args=[record.pk]),
            "",
            False,
        )

    # No record. set_billing_setup refuses (locked state); there is nothing
    # to reassign. recreate_missing_billing_record can rebuild one, but only
    # under the same guard the POST enforces (_signed_active_agreement) —
    # mirror it exactly rather than offering a control guaranteed to fail.
    if mismatched_record is not None:
        plan_season = (
            agreement.billing_plan.season
            if agreement.billing_plan_id is not None
            else "—"
        )
        return "", (
            f"Līgumam ir piesaistīts norēķinu ieraksts par sezonu "
            f"{mismatched_record.season}, bet līguma plāns ir sezonai "
            f"{plan_season}. Atjaunošana izveidotu otru ierakstu, tāpēc tā "
            f"nav pieejama — vispirms saskaņojiet līguma plāna sezonu ar "
            f"esošo ierakstu pilnajā administrācijā."
        ), False

    if (
        agreement.state == Agreement.State.SIGNED
        and agreement.billing_plan_id is not None
        and member is not None
        and member.status == Member.Status.ACTIVE
    ):
        return "", (
            "Šai sezonai nav norēķinu ieraksta, lai gan līgums ir "
            "parakstīts. To var atjaunot no līguma — apstipriniet zemāk, "
            "ka Invoice Ninja nav atbilstoša rēķina."
        ), True
    return "", (
        "Šai sezonai nav norēķinu ieraksta, un to pašlaik nevar atjaunot no "
        "Admin Hub — pārbaudiet līguma un dalībnieka stāvokli pilnajā "
        "administrācijā."
    ), False


def _step_urls(application, objects) -> dict[str, str]:
    """Which Hub page owns each pipeline step.

    The step rail is the only place the eight steps appear together, so it is
    also the natural way to move between them — an earlier ruling made it a
    non-clickable status display on the grounds that each page's own buttons
    would navigate, and those buttons were never built, leaving steps 3-8
    reachable only by typing a URL. A step with no entry here renders as plain
    text, which is what an unreachable step should look like."""
    from django.urls import reverse

    cockpit = reverse("admin_hub:cockpit", args=[application.pk])
    urls = {"verify": cockpit, "approve": cockpit}
    if objects.agreement is not None:
        agreement = reverse("admin_hub:agreement", args=[application.pk])
        billing = reverse("admin_hub:billing", args=[application.pk])
        for key in ("agreement", "handover", "signed"):
            urls[key] = agreement
        for key in ("plan", "invoices", "next_season"):
            urls[key] = billing
    return urls


def _step_is_actionable(steps, key: str) -> bool:
    """Whether one pipeline step's own transition can be performed right now.

    Distinct from ``_step_is_done``: a step is actionable while its guard
    would accept the POST, and stops being actionable the moment it succeeds.
    ``build_pipeline`` already derives this — step "signed" is available
    exactly for ``GENERATED`` and ``SENT``, which is ``mark_agreement_signed``'s
    own state guard — so reading it here keeps the Hub from offering a button
    the endpoint refuses, without restating the state set."""
    from apps.admin_hub.pipeline import AVAILABLE, CURRENT

    return any(
        step.key == key and step.state in (CURRENT, AVAILABLE) for step in steps
    )


def hub_index_view(request):
    """/hub/ entry point: permanent redirect to the queue.

    No auth gate here on purpose — the queue view owns its staff-only
    authorization — and query parameters are deliberately dropped."""
    return redirect("admin_hub:queue", permanent=True)


@staff_member_required
def queue_view(request):
    """Queue page: one normalized tab + search drives list, counts and links.

    ``q`` is normalized here for the template (retained value, encoded link
    parameters) and again inside ``queries`` so direct callers cannot bypass
    the same matching. It is deliberately not logged or sent to analytics.
    """
    tab = queries.normalize_tab(request.GET.get("tab"))
    q = queries.normalize_search(request.GET.get("q"))
    rows, page_obj = queries.queue_page(tab, request.GET.get("page"), q=q)
    return render(
        request,
        "admin_hub/queue.html",
        {
            "hub_section": "queue",
            "tab": tab,
            "q": q,
            "tabs": queries.QUEUE_TABS,
            "tab_counts": queries.tab_counts(q=q),
            "rows": rows,
            "page_obj": page_obj,
        },
    )


@staff_member_required
@require_GET
def correction_messages_view(request, pk: int):
    """Chronological correction-request history, staff-only and read-only.

    The same URL serves two representations: an XMLHttpRequest gets the bare
    escaped fragment for the shared dialog, while a normal navigation gets a
    page the staff member can use without JavaScript. GET performs no
    mutation. The response is private correspondence and must never be
    cached by a shared proxy.
    """
    from django.shortcuts import get_object_or_404

    from apps.registrations.models import RegistrationApplication

    application = get_object_or_404(RegistrationApplication, pk=pk)
    page_obj, summary = correction_messages.correction_history_page(
        application, request.GET.get("page")
    )
    is_fragment = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    response = render(
        request,
        (
            "admin_hub/_correction_messages.html"
            if is_fragment
            else "admin_hub/correction_messages.html"
        ),
        {
            "hub_section": "queue",
            "application": application,
            "page_obj": page_obj,
            "correction_summary": summary,
            "awaiting_parent": (
                application.status
                == RegistrationApplication.Status.FIX_REQUESTED
            ),
        },
    )
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


@staff_member_required
def cockpit_view(request, pk: int):
    from django.shortcuts import get_object_or_404

    from apps.admin_hub.fields import build_field_groups, checkable_keys
    from apps.admin_hub.pipeline import (
        build_pipeline,
        load_pipeline_objects,
        pipeline_progress,
    )
    from apps.documents.models import Document
    from apps.documents.medical_permits import (
        medical_permit_status,
        medical_permit_status_label,
    )
    from apps.members.models import TrainingGroup
    from django.urls import reverse

    from apps.registrations.admin_panels import build_doc_panel
    from apps.registrations.imported_members import (
        ImportedMemberMatchError,
        imported_member_candidate,
    )
    from apps.registrations.models import RegistrationApplication

    application = get_object_or_404(RegistrationApplication, pk=pk)
    objects = load_pipeline_objects(application)
    steps = build_pipeline(objects)
    done, total = pipeline_progress(steps)
    groups = build_field_groups(application)
    keys = checkable_keys(groups)
    default_checked = [
        field.key
        for group in groups
        for field in group.fields
        if field.default_checked
    ]

    # Zipped in the view: Django templates cannot walk two parallel lists
    # together, and the label belongs beside its panel.
    viewer_tabs = list(
        zip(
            ["Bērna ID", "Aizmugure", "Vecāka ID", "Portrets"],
            [
                _document_viewer_panel(
                    build_doc_panel(application, str(Document.Kind.MEMBER_IDENTITY))
                ),
                _document_viewer_panel(
                    build_doc_panel(
                        application, str(Document.Kind.MEMBER_IDENTITY_BACK)
                    )
                ),
                _document_viewer_panel(
                    build_doc_panel(application, str(Document.Kind.GUARDIAN_IDENTITY))
                ),
                _document_viewer_panel(
                    build_doc_panel(application, str(Document.Kind.MEMBER_PORTRAIT))
                ),
            ],
        )
    )
    medical_permit = getattr(application, "medical_permit", None)
    medical_permit_has_file = bool(
        medical_permit is not None and medical_permit.file
    )
    # One capability decides every medical-permit affordance in the Hub: the
    # admin change permission the staff writer endpoint and the permit proxy
    # both enforce. Status and validity stay readable regardless.
    can_change_application = _application_admin_has_change_permission(
        request, application
    )
    imported_candidate = None
    imported_conflict = False
    if can_change_application and application.status == RegistrationApplication.Status.SUBMITTED:
        try:
            imported_candidate = imported_member_candidate(application)
        except ImportedMemberMatchError:
            imported_conflict = True
    # A confirmation-only permit has no stored file, so there is nothing for a
    # viewer tab to open; its status and validity still render in the cockpit.
    if medical_permit_has_file and can_change_application:
        viewer_tabs.append(
            ("Veselības apliecība", _medical_permit_viewer_panel(medical_permit))
        )
    # The first tab with an active file is the deliberate initial selection in
    # both the rendered markup and viewer.js. None means every kind is missing.
    viewer_initial_index = next(
        (
            index
            for index, (_label, panel) in enumerate(viewer_tabs)
            if panel["active"]
        ),
        None,
    )
    medical_permit_status_value = medical_permit_status(medical_permit)
    correction_summary = correction_messages.correction_summaries(
        [application.pk]
    ).get(application.pk, correction_messages.empty_summary())
    medical_permit_context = {
        "status": medical_permit_status_value,
        "status_label": medical_permit_status_label(medical_permit_status_value),
        "valid_until": (
            medical_permit.valid_until if medical_permit is not None else None
        ),
        "permit_id": medical_permit.pk if medical_permit is not None else None,
        "has_file": medical_permit_has_file,
        "filename": (
            medical_permit.original_filename
            if medical_permit is not None and medical_permit_has_file
            else ""
        ),
        "confirmed": bool(
            medical_permit is not None and medical_permit.confirmed_by_id
        ),
        # The same capability gates the file links, the viewer tab and the
        # upload form; the proxy enforces it again server-side.
        "can_view_file": can_change_application,
        "can_upload": can_change_application,
        "upload_url": reverse(
            "admin:registrations_registrationapplication_review-action",
            args=[application.pk],
        ),
    }

    return render(
        request,
        "admin_hub/cockpit.html",
        {
            "hub_section": "queue",
            "application": application,
            "status_badge_class": application_badge_class(application.status),
            "step_urls": _step_urls(application, objects),
            # approve_application itself refuses anything but a submitted
            # application, so the button must not offer it otherwise.
            "can_approve": (
                str(application.status)
                == str(RegistrationApplication.Status.SUBMITTED)
            ),
            "imported_candidate": imported_candidate,
            "imported_conflict": imported_conflict,
            # The template must not compare against a domain enum literal.
            "is_approved": (
                str(application.status)
                == str(RegistrationApplication.Status.APPROVED)
            ),
            "agreement_url": (
                reverse("admin_hub:agreement", args=[application.pk])
                if objects.agreement is not None
                else ""
            ),
            # Approval always lands on the agreement page. A submitted
            # application has no agreement yet, but approve_application
            # creates it before redirecting, so the destination is known
            # unconditionally here — unlike agreement_url above.
            "approval_next_url": reverse("admin_hub:agreement", args=[application.pk]),
            "objects": objects,
            "steps": steps,
            "steps_done": done,
            "steps_total": total,
            "groups": groups,
            "checkable_total": len(keys),
            "default_checked_count": len(default_checked),
            "viewer_tabs": viewer_tabs,
            "viewer_initial_index": viewer_initial_index,
            "medical_permit": medical_permit_context,
            "correction_summary": correction_summary,
            "awaiting_parent": (
                application.status
                == RegistrationApplication.Status.FIX_REQUESTED
            ),
            "can_resolve_corrections": (
                application.status
                == RegistrationApplication.Status.FIX_REQUESTED
                and can_change_application
            ),
            # Rejection and fix requests are both submitted-only review
            # actions. The Hub already knows the change capability, so the
            # secondary disclosures can reflect the writer's own gates.
            "can_request_fix": (
                application.status
                == RegistrationApplication.Status.SUBMITTED
                and can_change_application
            ),
            "can_reject": (
                application.status
                == RegistrationApplication.Status.SUBMITTED
                and can_change_application
            ),
            "correction_history_url": reverse(
                "admin_hub:correction-messages", args=[application.pk]
            ),
            "active_training_groups": list(
                TrainingGroup.objects.filter(is_active=True).order_by("name")
            ),
        },
    )


@staff_member_required
def agreement_view(request, pk: int):
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from django.urls import reverse

    from apps.agreements.models import Agreement
    from apps.admin_hub.pipeline import (
        build_pipeline,
        load_pipeline_objects,
        pipeline_progress,
    )
    from apps.admin_hub.timeline import build_agreement_timeline
    from apps.billing.models import MembershipPlan
    from apps.members.models import Member
    from apps.registrations.admin_panels import discontinuation_candidates
    from apps.registrations.models import RegistrationApplication

    application = get_object_or_404(RegistrationApplication, pk=pk)
    objects = load_pipeline_objects(application)
    if objects.agreement is None:
        raise Http404("Šim pieteikumam vēl nav līguma.")

    steps = build_pipeline(objects)
    done, total = pipeline_progress(steps)
    agreement = objects.agreement
    # Destructive lifecycle choices are gated by the registered admin's
    # change permission plus the agreement's own domain state. These flags
    # are presentation only - the endpoint and services still validate.
    can_change = _application_admin_has_change_permission(request, application)
    agreement_state = agreement.state
    terminal_agreement_states = (
        Agreement.State.VOID,
        Agreement.State.SUPERSEDED,
        Agreement.State.DISCONTINUED,
    )
    can_void_document = can_change and agreement_state in (
        Agreement.State.GENERATED,
        Agreement.State.SENT,
        Agreement.State.SIGNED,
    )
    can_discontinue = (
        can_change
        and agreement_state == Agreement.State.SIGNED
        and objects.member is not None
        and objects.member.status == Member.Status.ACTIVE
    )
    can_regenerate = can_change and agreement_state == Agreement.State.VOID
    can_set_signing_path = (
        can_change and agreement_state not in terminal_agreement_states
    )
    # The selectable form disappears once the lifecycle action succeeds, but
    # staff still need to see what happened to the invoices they selected.
    # Keep a read-only outcome list for the persisted terminal states instead
    # of dropping the table from the page.
    discontinuation_invoices = []
    discontinuation_outcomes = []
    if objects.member is not None:
        if can_discontinue:
            discontinuation_invoices = discontinuation_candidates(objects.member)
        elif (
            agreement_state == Agreement.State.DISCONTINUED
            or objects.member.status == Member.Status.DISCONTINUED
        ):
            discontinuation_outcomes = [
                invoice
                for invoice in discontinuation_candidates(objects.member)
                if invoice.cancelled_at is not None
            ]
    # Step 6's plan is a precondition of step 5's signing, not a successor to
    # it: mark_agreement_signed raises "billing plan required" (P9) and
    # "first billing month required" (P15) before it will move the state. The
    # rail numbering follows the club's own description of the workflow, so
    # the fix is to bring the control to where it is needed rather than to
    # renumber - otherwise the reviewer has to leave for step 6 and come back
    # for every single agreement. Terminal lifecycle states stop offering an
    # editable plan, even though the global service still permits it for void.
    plan_editable = (
        not _billing_is_locked(agreement)
        and agreement_state not in terminal_agreement_states
    )
    (
        plan,
        first_billing_month,
        schedule,
        schedule_is_actual,
        schedule_has_cancelled,
    ) = _plan_preview(agreement, objects.billing_record)
    # A confirmed record's plan is fixed in it and reopening it is not
    # supported: `_billing_change_route` returns that reason — the single copy
    # of that wording — so the card needs no separate confirmed flag.
    # Step 6 is invoices-only since 2026-09-10, so a locked plan cannot be
    # changed there. For that branch ``_billing_change_route`` decides which
    # endpoint owns it now (the record's own reassignment form), why it cannot
    # be changed, and whether the recreate remedy applies; the read-only card
    # below renders exactly that instead of a pointer to a page with no plan
    # control. While the plan is still an intent the card renders its own
    # editable form, so none of these values apply.
    plan_change_url = ""
    plan_change_blocked_reason = ""
    plan_change_recreate_url = ""
    if not plan_editable and agreement_state != Agreement.State.SIGNED:
        # Void / superseded / discontinued: the plan answers to a lifecycle that
        # has ended, and none of the plan endpoints applies. Falling through to
        # ``_billing_change_route`` here was the review's blocker — its
        # "not locked yet" case returns the POST-only review-action endpoint,
        # which then rendered as a GET anchor under a sentence claiming the
        # agreement was signed. State the truth and offer nothing.
        plan_change_blocked_reason = {
            Agreement.State.VOID: (
                "Līgums ir atcelts, tāpēc plānu mainīt nevar. Ja nepieciešams "
                "jauns līgums, sagatavojiet to no jauna."
            ),
            Agreement.State.SUPERSEDED: (
                "Šis līgums ir aizstāts ar jaunāku līgumu, tāpēc tā plānu "
                "mainīt nevar. Plānu mainiet aktuālajā līgumā."
            ),
            Agreement.State.DISCONTINUED: (
                "Dalība ir pārtraukta, tāpēc plānu mainīt nevar."
            ),
        }[agreement_state]
    elif not plan_editable:
        (
            plan_change_url,
            plan_change_blocked_reason,
            plan_change_recreate_offer,
        ) = _billing_change_route(
            application,
            agreement,
            objects.member,
            objects.billing_record,
            objects.invoices,
            objects.mismatched_record,
        )
        if plan_change_url:
            if _billing_record_admin_has_change_permission(request):
                # The reassignment form has no action attribute, so the
                # browser reposts to this URL including the query string — the
                # endpoint's own ``_safe_redirect`` then returns the reviewer
                # to step 5.
                from django.utils.http import urlencode

                plan_change_url = "{}{}".format(
                    plan_change_url,
                    "?" + urlencode(
                        {
                            "next": request.build_absolute_uri(
                                reverse(
                                    "admin_hub:agreement", args=[application.pk]
                                )
                            )
                        }
                    ),
                )
            else:
                # ``reassign_view`` raises PermissionDenied for this account,
                # so the skin must not render a control it would refuse.
                plan_change_url = ""
                plan_change_blocked_reason = (
                    "Jums nav tiesību mainīt norēķinu ierakstu, tāpēc plānu "
                    "šeit mainīt nevar. Lūdziet administratoru ar norēķinu "
                    "tiesībām."
                )
        elif plan_change_recreate_offer:
            # The recreate control lives on the review page; nothing exists to
            # reassign, so send staff to the surface that can rebuild it — but
            # only when that surface would accept them. ``recreate_current_billing``
            # is a review action gated on the RegistrationApplication's own
            # change permission, so a staff account without it must see the
            # reason instead of a link into a refusal.
            if can_change:
                plan_change_recreate_url = reverse(
                    "admin:registrations_registrationapplication_change",
                    args=[application.pk],
                )
            else:
                plan_change_blocked_reason = (
                    "Jums nav tiesību atjaunot norēķinu ierakstu, tāpēc to "
                    "jāveic administratoram ar pieteikuma labošanas tiesībām."
                )

    # Local generation status is read-only here; every mutation stays on the
    # registered admin review-action endpoint (the Hub is a skin, not a second
    # business-logic layer).
    from apps.agreements.models import GeneratedAgreementDocument
    from apps.agreements.document_generation import local_document_status

    local_document = GeneratedAgreementDocument.objects.filter(
        agreement=agreement
    ).first()
    local_status = local_document_status(agreement, local_document)
    local_ready = bool(local_status["ready"])
    is_local = (
        agreement.document_backend == Agreement.DocumentBackend.LOCAL
    )
    has_signed_artifact = bool(agreement.signed_artifact)
    can_mark_signed = _step_is_actionable(steps, "signed")
    has_billing_plan = plan is not None and bool(first_billing_month)
    # A local signature confirmation must match the service's own guards: the
    # verified ready PDF and a real uploaded artifact. Legacy rows keep the
    # existing contract, where the scan may be filed after signing.
    can_confirm_signed = (
        can_change
        and can_mark_signed
        and has_billing_plan
        and (
            not is_local
            or (local_ready and has_signed_artifact)
        )
    )

    return render(
        request,
        "admin_hub/agreement.html",
        {
            "hub_section": "queue",
            "application": application,
            "member": objects.member,
            "agreement": agreement,
            "state_badge_class": agreement_badge_class(agreement.state),
            "step_urls": _step_urls(application, objects),
            "steps": steps,
            "steps_done": done,
            "steps_total": total,
            # Legacy DocuSeal writes external_id asynchronously, so it is blank
            # whenever the worker is behind or the submission failed. Local
            # rows instead need their own ready generated document; a stray
            # legacy id on a local row is not evidence of a downloadable
            # artifact. Without the backend's own signal the download view
            # redirects instead of serving a file.
            "agreement_document_ready": (
                local_ready
                if agreement.document_backend
                == Agreement.DocumentBackend.LOCAL
                else bool(agreement.external_id)
            ),
            "local_document": local_document,
            "local_status": local_status,
            # Every local mutation is permission-gated at the endpoint; the
            # render must not offer a control a view-only staff account would
            # only be refused.
            "local_can_generate": (
                local_status["can_generate"] and can_change
            ),
            "local_can_retry": local_status["can_retry"] and can_change,
            # A local row's step-4 marker follows the ready PDF, not a manual
            # send; only a genuinely pending job shows the waiting callout.
            "show_pdf_pending_callout": (
                local_status["status"] == "pending"
                if is_local
                else not bool(agreement.external_id)
            ),
            "local_signing_artifact_required": is_local,
            "has_signed_artifact": has_signed_artifact,
            # Read step 6's own state rather than recomputing its rule here.
            # The seven-step pipeline no longer has a standalone plan step;
            # signing still requires this saved plan and first month.
            "has_billing_plan": has_billing_plan,
            # mark_agreement_signed refuses any state but GENERATED/SENT, and
            # raises a raw English ValueError the admin has no Latvian mapping
            # for. Keep the state gate separate from the billing and local-PDF
            # clauses so each disabled reason stays independently testable.
            "can_change": can_change,
            "can_mark_signed": can_mark_signed,
            "can_confirm_signed": can_confirm_signed,
            # Step 6's controls, surfaced here because signing needs them.
            # Editable only while the plan is still an intent on the
            # agreement; once locked, the record owns it and its reassignment
            # form is the control — see plan_change_url below.
            "plan_editable": plan_editable,
            # Where a locked plan can still be changed (the record's own
            # reassignment form), or why it cannot, or where the recreate
            # remedy lives when no record exists at all.
            "plan_change_url": plan_change_url,
            "plan_change_blocked_reason": plan_change_blocked_reason,
            "plan_change_recreate_url": plan_change_recreate_url,
            "plan": plan,
            "first_billing_month": first_billing_month,
            "schedule": schedule,
            "schedule_is_actual": schedule_is_actual,
            "schedule_has_cancelled": schedule_has_cancelled,
            "can_void_document": can_void_document,
            "can_discontinue": can_discontinue,
            "can_regenerate": can_regenerate,
            "can_set_signing_path": can_set_signing_path,
            "discontinuation_invoices": discontinuation_invoices,
            "discontinuation_outcomes": discontinuation_outcomes,
            "active_plans": (
                list(
                    MembershipPlan.objects.filter(is_active=True).order_by(
                        "season", "name"
                    )
                )
                if plan_editable
                else []
            ),
            "lifecycle_events": build_agreement_timeline(agreement)[:20],
        },
    )


@staff_member_required
@require_GET
def agreement_pdf_status_view(request, pk: int, agreement_id: int):
    """Private status/control GET for the current local agreement's PDF.

    Same permission rule as the review-action endpoints that start and retry
    generation: a staff account without ``change_registrationapplication``
    gets 403, exactly as a POST would. The response carries no PDF bytes,
    snapshot or file metadata, and is explicitly non-cacheable.
    """
    from django.core.exceptions import PermissionDenied
    from django.http import Http404, JsonResponse
    from django.shortcuts import get_object_or_404

    from apps.agreements.document_generation import local_document_status
    from apps.agreements.models import Agreement, GeneratedAgreementDocument
    from apps.registrations.models import RegistrationApplication

    application = get_object_or_404(RegistrationApplication, pk=pk)
    if not _application_admin_has_change_permission(request, application):
        raise PermissionDenied
    agreement = Agreement.objects.filter(
        pk=agreement_id,
        member_id=application.approved_member_id,
        is_current=True,
        document_backend=Agreement.DocumentBackend.LOCAL,
    ).first()
    if agreement is None:
        raise Http404("Lokālais līgums nav atrasts.")
    document = GeneratedAgreementDocument.objects.filter(
        agreement=agreement
    ).first()
    payload = local_document_status(agreement, document)
    if payload["ready"]:
        from urllib.parse import urlencode

        from django.urls import reverse

        download_url = reverse(
            "admin:registrations_registrationapplication_docuseal_document",
            args=[application.pk, agreement.pk],
        )
        next_url = reverse("admin_hub:agreement", args=[application.pk])
        payload["download_url"] = (
            f"{download_url}?{urlencode({'next': next_url})}"
        )
    response = JsonResponse(payload, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "private, no-store"
    return response


@staff_member_required
def billing_view(request, pk: int):
    from decimal import Decimal

    from django.http import Http404
    from django.shortcuts import get_object_or_404

    from apps.admin_hub import invoices as invoice_queries
    from apps.admin_hub.native import native_panel
    from apps.integrations.invoice_platform import legacy_billing_blocked
    from apps.admin_hub.pipeline import (
        build_pipeline,
        load_pipeline_objects,
        pipeline_progress,
    )
    from apps.billing.models import BillingRecord, MembershipPlan
    from apps.billing.services import derive_installment_schedule
    from apps.registrations.models import RegistrationApplication

    application = get_object_or_404(RegistrationApplication, pk=pk)
    objects = load_pipeline_objects(application)
    if objects.agreement is None:
        raise Http404("Šim pieteikumam vēl nav līguma.")

    steps = build_pipeline(objects)
    done, total = pipeline_progress(steps)
    agreement = objects.agreement
    record = objects.billing_record

    # Read-only preview of the installments the worker would materialise.
    # Mirrors materialize_installments exactly: zero-value records have no
    # rows, the snapshot count caps the schedule, and upfront collapses to
    # one row for the full total on the first due date. Never persisted —
    # creating rows here would falsely imply invoices exist and interfere
    # with the worker's idempotency contract.
    invoice_preview: list = []
    if record is not None and not objects.invoices and record.final_amount != Decimal("0.00"):
        schedule = derive_installment_schedule(
            record.plan,
            record.final_amount,
            first_billing_month=record.first_billing_month,
            installment_count=record.scheduled_installment_count,
        )
        if record.payment_mode == BillingRecord.PaymentMode.UPFRONT:
            invoice_preview = [(schedule[0][0], record.final_amount)]
        else:
            invoice_preview = schedule

    return render(
        request,
        "admin_hub/billing.html",
        {
            "hub_section": "queue",
            "application": application,
            "member": objects.member,
            "agreement": agreement,
            "record": record,
            "step_urls": _step_urls(application, objects),
            # The template must not compare against a domain enum literal.
            "record_confirmed": (
                record is not None
                and str(record.status) == str(BillingRecord.Status.CONFIRMED)
            ),
            "invoices": objects.invoices,
            "invoice_preview": invoice_preview,
            "payment_badge_classes": invoice_queries.PAYMENT_BADGE_CLASSES,
            "next_season_record": objects.next_season_record,
            "steps": steps,
            "steps_done": done,
            "steps_total": total,
            "active_plans": list(
                MembershipPlan.objects.filter(is_active=True).order_by("season", "name")
            ),
            # Local TEST-only native invoicing: discoverable on the surface
            # staff already use for this member's invoices. The block renders
            # only with the issuance capability and a configured TEST series.
            "legacy_billing_blocked": legacy_billing_blocked(),
            **native_panel(request, application, record),
        },
    )


@staff_member_required
def invoices_view(request):
    from django.conf import settings

    from django.urls import reverse

    from apps.admin_hub import invoices as invoice_queries
    from apps.billing import native_issuance

    native = settings.W2_NATIVE_ONLY
    if native:
        from django.core.exceptions import PermissionDenied

        if not native_issuance.user_can_issue(request.user):
            raise PermissionDenied
        from apps.billing.controls import allocation_scope_conflict
        from apps.billing.staff_responses import staff_error

        if allocation_scope_conflict():
            return staff_error(request, "allocation_scope_conflict", 409)
        tab, totals, rows, page_obj = invoice_queries.native_list(
            request.GET.get("tab"), request.GET.get("page")
        )
    else:
        tab = invoice_queries.normalize_invoice_tab(request.GET.get("tab"))
        queryset = invoice_queries.invoice_queryset(tab)
        # Totals come from the unpaged queryset on purpose: they report money owed,
        # so a figure describing only the current page would understate it.
        totals = invoice_queries.invoice_totals(queryset)
        rows, page_obj = invoice_queries.invoice_page(queryset, request.GET.get("page"))
    # The batch entry needs both the issuance capability and an explicit TEST
    # series; without either the confirmation endpoint 404s, so the link hides
    # rather than leading to a dead end.
    native_batch_url = (
        reverse("admin_hub:native-batch-preview")
        if native_issuance.configured_series()
        and native_issuance.user_can_issue(request.user)
        else ""
    )
    response = render(
        request,
        "admin_hub/invoices.html",
        {
            "hub_section": "invoices",
            "tab": tab,
            "native": native,
            "tabs": invoice_queries.NATIVE_TABS if native else invoice_queries.INVOICE_TABS,
            "totals": totals,
            "rows": rows,
            "page_obj": page_obj,
            "payment_badge_classes": invoice_queries.PAYMENT_BADGE_CLASSES,
            # Drives the conditional Latvian note on the "Nav izrakstīti" tab.
            # It is NOT a promise: autosend only considers invoices that were
            # already pushed (external_status="created"), only while enabled,
            # and a past-month invoice is emailed by a later sweep only if its
            # processing succeeds.
            "autosend_enabled": bool(
                getattr(settings, "BILLING_AUTOSEND_ENABLED", False)
            ),
            "native_batch_url": native_batch_url,
        },
    )
    if native:
        response["Cache-Control"] = "private, no-store"
    return response


@staff_member_required
def exports_view(request):
    """Run-only member export runner (``/hub/eksporti/``, 2026-09-11).

    One staff-only endpoint over the shared P17 machinery: GET renders the
    template chooser and a selected template's stored filters; POST parses
    ``HubMemberExportRunForm`` and dispatches preview (never audited) versus
    download (exactly one ``MEMBER_EXPORT_RUN`` event with structural-only
    effective-filter metadata). Everything below the form boundary — the
    query, the columns, the writers — is P17 canonical: the Hub passes its
    temporary effective filters as explicit keyword overrides and renders
    preview cells through the same pure readers the download uses, so the
    two can never disagree. The Hub creates, edits, defaults, or persists
    nothing here — no template mutation, no stored output, no jobs.
    """
    from django.conf import settings as django_settings
    from django.core.exceptions import ValidationError
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from django.urls import reverse

    from apps.admin_hub.forms import HubMemberExportRunForm
    from apps.agreements.models import Agreement
    from apps.core.audit import record_audit_event
    from apps.core.models import AuditEvent
    from apps.members.export_templates import (
        build_template_member_queryset,
        render_member_export,
    )
    from apps.members.exports import COLUMN_REGISTRY, SENSITIVE_KEYS
    from apps.members.models import MemberExportTemplate, TrainingGroup

    def _annotate(template: MemberExportTemplate) -> MemberExportTemplate:
        """Presentation metadata computed once per template in Python — the
        template must not derive sensitivity or column labels itself."""
        keys = list(template.column_keys or [])
        template.column_count = len(keys)
        template.has_sensitive = any(key in SENSITIVE_KEYS for key in keys)
        template.column_labels = [
            COLUMN_REGISTRY[key].label for key in keys if key in COLUMN_REGISTRY
        ]
        return template

    def _resolve_selected(raw_pk: object) -> MemberExportTemplate | None:
        """Best-effort template resolution for re-rendering (chooser page +
        form errors keep the runner visible). Annotated when found — every
        render path must carry the same presentation metadata, an invalid
        POST included. Never 404s here — the strict contract (404 on unknown
        id) runs only for a validated form."""
        try:
            pk = int(str(raw_pk))
        except (TypeError, ValueError):
            return None
        selected: MemberExportTemplate | None = (
            MemberExportTemplate.objects.filter(pk=pk).first()
        )
        return _annotate(selected) if selected is not None else None

    templates = [_annotate(t) for t in MemberExportTemplate.objects.all()]
    context: dict[str, object] = {
        "hub_section": "exports",
        "templates": templates,
        "all_groups": list(TrainingGroup.objects.order_by("name", "pk")),
        "agreement_state_options": Agreement.State.choices,
        "repair_url": reverse(
            "admin:members_memberexporttemplate_changelist"
        ),
        "selected_template": None,
        "selected_agreement_states": [],
        "selected_group_ids": [],
        "fmt": "xlsx",
        "form": None,
        "template_error": "",
        "preview": None,
    }

    def _render_page() -> object:
        return render(request, "admin_hub/exports.html", context)

    if request.method == "POST":
        form = HubMemberExportRunForm(request.POST)
        context["form"] = form
        context["selected_template"] = _resolve_selected(
            form.data.get("template_id")
        )
        # Carry the submitted selections back into the controls so an
        # invalid POST never silently resets staff work.
        context["selected_agreement_states"] = list(
            form.data.getlist("agreement_states")
        )
        context["selected_group_ids"] = [
            int(v) for v in form.data.getlist("group_ids") if str(v).isdigit()
        ]
        raw_fmt = form.data.get("fmt") or ""
        context["fmt"] = raw_fmt if raw_fmt in {"xlsx", "csv"} else "xlsx"
        if not form.is_valid():
            # Errors only: no P17 query, no output, no audit.
            return _render_page()

        selected = _annotate(
            get_object_or_404(
                MemberExportTemplate, pk=form.cleaned_data["template_id"]
            )
        )
        context["selected_template"] = selected
        states: list[str] = list(form.cleaned_data["agreement_states"])
        group_ids: list[int] = form.effective_group_ids
        fmt: str = form.cleaned_data["fmt"]
        context["selected_agreement_states"] = states
        context["selected_group_ids"] = group_ids
        context["fmt"] = fmt

        try:
            selected.full_clean()
        except ValidationError:
            # Persisted-invalid template (validation bypass elsewhere): the
            # Hub refuses to run it and repairs only via Django admin.
            context["template_error"] = (
                "Šablons ir nederīgs — labojiet kolonnas un statusus "
                "pilnajā administrācijā."
            )
            return _render_page()

        if form.cleaned_data["action"] == "preview":
            qs = build_template_member_queryset(
                selected, agreement_states=states, group_ids=group_ids
            )
            limit = int(django_settings.EXPORT_PREVIEW_ROW_LIMIT)
            keys = list(selected.column_keys or [])
            # Exact total count, capped rows — same queryset, same effective
            # filters the download would use. Readers ride the P17
            # select_related/prefetch; the loop below must stay query-free.
            context["preview"] = {
                "count": qs.count(),
                "limit": limit,
                "headers": [COLUMN_REGISTRY[k].label for k in keys],
                "rows": [
                    [COLUMN_REGISTRY[k].reader(member) for k in keys]
                    for member in qs[:limit]
                ],
            }
            return _render_page()

        rendered = render_member_export(
            selected, fmt, agreement_states=states, group_ids=group_ids
        )
        record_audit_event(
            action=str(AuditEvent.Action.MEMBER_EXPORT_RUN),
            actor=request.user,
            request=request,
            target_type="member_export_template",
            target_id=str(selected.pk),
            target_repr="Member export template",
            metadata={
                "template_id": selected.pk,
                "column_keys": list(selected.column_keys or []),
                "agreement_status_filters": states,
                # Deterministic ascending pks: the form carries (name, pk)
                # display order, which a rename could silently reshuffle.
                "training_group_ids": sorted(group_ids),
                "row_count": rendered.row_count,
                "format": fmt,
                "sensitive": rendered.sensitive,
            },
        )
        return rendered.response

    raw = request.GET.get("template")
    if raw is not None:
        selected = _resolve_selected(raw)
        if raw.isdigit() and selected is not None:
            # Annotated inside _resolve_selected — the only strict-id path.
            context["selected_template"] = selected
            context["selected_agreement_states"] = [
                s
                for s in (selected.agreement_status_filters or [])
                if isinstance(s, str)
            ]
            context["selected_group_ids"] = list(
                selected.training_groups.values_list("pk", flat=True)
            )
        else:
            # Non-integer or unknown pk — same 404 contract as the admin run
            # page for a missing template.
            raise Http404("Šablons nav atrasts.")
    return _render_page()
