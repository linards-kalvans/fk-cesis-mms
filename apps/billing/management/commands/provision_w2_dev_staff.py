"""Grant explicitly selected W2 permissions to one existing synthetic staff user."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction

W2_PERMISSIONS = (
    "allocate_native_payment_receipt",
    "correct_native_invoice",
    "deliver_native_invoice",
    "export_native_financial_register",
    "import_native_statement",
    "issue_native_invoice",
    "record_native_payment_receipt",
    "recover_native_invoice_delivery",
    "retain_native_statement",
    "reverse_native_payment_allocation",
    "view_native_financial_register",
    "view_native_statement_bank_details",
    "view_native_statement_import",
    "view_nativepaymentreceipt",
)


class Command(BaseCommand):
    help = "Preview or apply selected billing permissions for one synthetic W2 TEST-DEV staff user."

    def add_arguments(self, parser):
        parser.add_argument("username", help="Exact username of an existing synthetic staff user.")
        parser.add_argument("permissions", nargs="+", choices=W2_PERMISSIONS)
        parser.add_argument("--apply", action="store_true", help="Apply the previewed direct grants.")

    def handle(self, *args, **options):
        if settings.W2_NATIVE_ONLY is not True or settings.NATIVE_INVOICE_SERIES != "TEST-DEV":
            raise CommandError("Provisioning requires native-only TEST-DEV mode.")
        requested = set(options["permissions"])
        if not requested or requested.difference(W2_PERMISSIONS):
            raise CommandError("Select permissions from the W2 TEST-DEV matrix.")

        apply = options["apply"]
        with transaction.atomic():
            users = get_user_model().objects
            queryset = users.select_for_update() if apply else users.all()
            user = queryset.filter(username=options["username"]).first()
            if user is None or not user.is_active or not user.is_staff or user.is_superuser:
                raise CommandError("Select an existing active synthetic staff user without superuser access.")
            try:
                validate_email(user.email)
            except ValidationError:
                raise CommandError("Select an active synthetic staff user with a .invalid email address.") from None
            if not user.email.lower().rpartition("@")[2].endswith(".invalid"):
                raise CommandError("Select an active synthetic staff user with a .invalid email address.")

            permissions = list(
                Permission.objects.filter(
                    content_type__app_label="billing", codename__in=requested
                ).order_by("codename")
            )
            if len(permissions) != len(requested) or requested != {p.codename for p in permissions}:
                raise CommandError("Billing permissions are missing or ambiguous. Check migrations.")
            current = set(user.user_permissions.values_list("pk", flat=True))
            additions = [permission for permission in permissions if permission.pk not in current]
            if apply and additions:
                user.user_permissions.add(*additions)

        for permission in additions:
            self.stdout.write(f"billing.{permission.codename}")
        if apply:
            self.stdout.write(f"Applied {len(additions)} direct billing grant(s).")
        else:
            self.stdout.write(f"Dry run. {len(additions)} direct billing grant(s) would be applied.")
