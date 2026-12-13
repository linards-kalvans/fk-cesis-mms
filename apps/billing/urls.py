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
    # W2 D3 — synthetic test delivery (staff confirmation + POST) and the
    # private, ownership-scoped parent download of the delivered document.
    path(
        "native/invoices/documents/<int:document_id>/delivery/",
        native_views.native_invoice_delivery,
        name="native-delivery",
    ),
    path(
        "native/invoices/documents/<int:document_id>/parent-download/",
        native_views.native_parent_download,
        name="native-parent-download",
    ),
]
