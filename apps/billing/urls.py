"""Native invoice issuance staff routes."""

from django.urls import path

from apps.billing import native_views

app_name = "billing"

urlpatterns = [
    path(
        "native/invoices/<int:record_id>/preview/",
        native_views.native_invoice_preview,
        name="native-preview",
    ),
    path(
        "native/invoices/<int:record_id>/confirm/",
        native_views.native_invoice_confirm,
        name="native-confirm",
    ),
    path(
        "native/invoices/documents/<int:document_id>/download/",
        native_views.native_invoice_download,
        name="native-download",
    ),
]
