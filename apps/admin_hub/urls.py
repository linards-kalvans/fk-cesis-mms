from django.urls import path

from apps.admin_hub import (
    delivery_views,
    discount_views,
    member_import_views,
    native_views,
    reconciliation_views,
    season_renewal_views,
    register_views,
    statement_import_views,
    views,
)

app_name = "admin_hub"

urlpatterns = [
    path("", views.hub_index_view, name="index"),
    path("dalibnieki/imports/", member_import_views.member_import, name="member-import"),
    path("dalibnieki/imports/veidne/", member_import_views.csv_template, name="member-import-template"),
    path(
        "dalibnieki/sezonas-atjaunosana/",
        season_renewal_views.season_renewal,
        name="season-renewal",
    ),
    path("pieteikumi/", views.queue_view, name="queue"),
    path("pieteikumi/<int:pk>/", views.cockpit_view, name="cockpit"),
    path(
        "pieteikumi/<int:pk>/zinojumi/",
        views.correction_messages_view,
        name="correction-messages",
    ),
    path("pieteikumi/<int:pk>/ligums/", views.agreement_view, name="agreement"),
    path(
        "pieteikumi/<int:pk>/ligums/pdf/<int:agreement_id>/",
        views.agreement_pdf_status_view,
        name="agreement_pdf_status",
    ),
    path("pieteikumi/<int:pk>/maksajumi/", views.billing_view, name="billing"),
    # Local TEST-only native invoicing (single installment per record). The
    # application id scopes every route; the billing services own the workflow.
    path(
        "pieteikumi/<int:application_pk>/native/rekins/<int:record_pk>/prieksskatijums/",
        native_views.native_preview,
        name="native-preview",
    ),
    path(
        "pieteikumi/<int:application_pk>/native/rekins/<int:record_pk>/apstiprinat/",
        native_views.native_confirm,
        name="native-confirm",
    ),
    path(
        "pieteikumi/<int:application_pk>/native/dokuments/<int:document_pk>/lejupielade/",
        native_views.native_download,
        name="native-download",
    ),
    path(
        "pieteikumi/<int:application_pk>/native/dokuments/<int:document_pk>/piegade/",
        native_views.native_delivery,
        name="native-delivery",
    ),
    # W2 D4 — application and family entry points share correction services.
    path(
        "rekini/gimene/<int:guardian_pk>/dokuments/<int:document_pk>/korekcija/",
        native_views.family_correction,
        name="family-correction",
    ),
    path(
        "rekini/gimene/<int:guardian_pk>/sezona/<int:record_pk>/partrauksana/",
        native_views.family_termination_correction,
        name="family-termination-correction",
    ),
    path(
        "pieteikumi/<int:application_pk>/native/dokuments/<int:document_pk>/korekcija/",
        native_views.native_correction,
        name="native-correction",
    ),
    path(
        "pieteikumi/<int:application_pk>/native/rekins/<int:record_pk>/partrauksana/",
        native_views.native_termination_correction,
        name="native-termination-correction",
    ),
    path(
        "rekini/piegade/",
        delivery_views.delivery_batch,
        name="native-delivery-batch",
    ),
    path("rekini/atlaides/", discount_views.local_discounts, name="local-discounts"),
    path(
        "rekini/piegade/apstiprinat/",
        delivery_views.confirm_delivery_batch,
        name="native-delivery-batch-confirm",
    ),
    # Staff-confirmed native TEST batch: covered period, explicitly selected
    # billing records. The preview is read-only; the confirmation revalidates
    # every row and delegates to the existing single writer.
    path(
        "rekini/partija/prieksskatijums/",
        native_views.native_batch_preview,
        name="native-batch-preview",
    ),
    path(
        "rekini/partija/apstiprinat/",
        native_views.native_batch_confirm,
        name="native-batch-confirm",
    ),
    path(
        "rekini/samaksa/",
        reconciliation_views.native_reconciliation,
        name="native-reconciliation",
    ),
    # W2 D6 — read-only TEST financial register and its private CSV export.
    path(
        "registrs/",
        register_views.native_register,
        name="native-register",
    ),
    path(
        "registrs/eksports/",
        register_views.native_register_export,
        name="native-register-export",
    ),
    path(
        "registrs/izraksts/<int:pk>/",
        statement_import_views.original_download,
        name="native-statement-original",
    ),
    path("registrs/izraksts/karantina/<int:pk>/", statement_import_views.quarantine_review, name="quarantine-review"),
    # W2 D7 — local TEST Swedbank Latvia camt.053 statement import.
    path(
        "registrs/izraksts/",
        statement_import_views.native_statement_import,
        name="native-statement-import",
    ),
    path("rekini/", views.invoices_view, name="invoices"),
    path("eksporti/", views.exports_view, name="exports"),
]
