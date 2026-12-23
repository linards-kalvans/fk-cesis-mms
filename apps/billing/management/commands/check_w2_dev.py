"""Deployment preflight shared by the persistent TEST web and worker entrypoints."""

import os
import stat
from pathlib import Path

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.billing import native_delivery
from apps.billing.controls import public_roots, under_public_root
from apps.billing.models import RecoveryHold
from apps.billing.w2_history import W2HistoryError, verify_history
from fk_cesis_mms.w2_config import validate_dev_config


def check_profile(expected_mode: str) -> None:
    held = expected_mode == "held"
    enabled = expected_mode == "test"
    if (
        expected_mode not in ("held", "test")
        or settings.W2_NATIVE_ONLY is not True
        or settings.W2_RECOVERY_REQUIRED is not held
        or settings.W2_FINANCIAL_PAUSED is not held
        or settings.W2_OPERATIONS_READY is not enabled
        or settings.W2_ISSUANCE_ENABLED is not enabled
        or settings.W2_DELIVERY_ENABLED is not enabled
        or settings.INVOICE_PROVIDER_MODE != "stub"
        or settings.INVOICE_NINJA_API_KEY != ""
        or settings.INVOICE_NINJA_API_URL != ""
        or settings.BILLING_AUTOSEND_ENABLED is not False
    ):
        raise CommandError("W2 mode or legacy provider fence mismatch")
    validate_dev_config(settings)
    native_delivery.site_origin()
    if settings.W2_DEV_SMTP_VERIFIED_FROM and not native_delivery.dev_smtp_configured():
        raise CommandError("Invalid TEST-DEV invoice SMTP configuration")
    if (
        settings.DEBUG
        or settings.SECRET_KEY.startswith("django-insecure-")
        or len(settings.SECRET_KEY.strip()) < 50
        or settings.SECRET_KEY
        in (
            settings.W2_PAYER_KEY,
            *settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS.values(),
        )
    ):
        raise CommandError("W2 requires debug off and an independent Django secret")
    Fernet(settings.OCR_ENCRYPTION_KEY)


def check_storage() -> None:
    root = Path(settings.PRIVATE_DOCUMENTS_ROOT)
    mail = root / "w2-mail"
    if (
        root != root.resolve(strict=True)
        or under_public_root(root)
        or any(public.is_relative_to(root) for public in public_roots())
        or under_public_root(Path(settings.W2_TEST_CONFIG_FILE))
        or str(mail) != settings.W2_TEST_MAIL_DIRECTORY
    ):
        raise CommandError("Invalid W2 private storage location")
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
            or os.fstatvfs(fd).f_flag & os.ST_RDONLY
        ):
            raise CommandError("Unsafe W2 private root")
        try:
            os.mkdir(mail.name, mode=0o700, dir_fd=fd)
        except FileExistsError:
            pass  # A concurrent startup may have created it. Always verify.
        if native_delivery._synthetic_mail_directory() != mail:
            raise CommandError("Unsafe W2 mail directory")
    finally:
        os.close(fd)


def check_database(expected_mode: str) -> None:
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise CommandError("Pending migrations prevent W2 startup")
    verify_history()
    if RecoveryHold.objects.exists() and expected_mode == "test":
        raise CommandError("Database recovery hold prevents W2 TEST startup")


class Command(BaseCommand):
    help = "Check persistent W2 TEST startup without releasing holds or changing data."
    requires_system_checks: list[str] = []

    def add_arguments(self, parser):
        parser.add_argument("--expected-mode", required=True, choices=["held", "test"])
        parser.add_argument("--pre-migrate", action="store_true")

    def handle(self, expected_mode, pre_migrate, **options):
        stage = "configuration"
        try:
            check_profile(expected_mode)
            stage = "private storage"
            check_storage()
            if not pre_migrate:
                stage = "database and evidence"
                check_database(expected_mode)
        except CommandError:
            raise
        except W2HistoryError as error:
            raise CommandError(str(error)) from None
        except Exception:
            # Parser, filesystem and DB exceptions may contain private values.
            raise CommandError(f"W2 {stage} verification failed") from None
        scope = "pre-migration" if pre_migrate else "complete"
        self.stdout.write(f"W2 {expected_mode} {scope} checks passed")
