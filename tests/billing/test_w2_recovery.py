import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


@pytest.mark.django_db
def test_checkpoint_and_hold(settings, tmp_path):
    from apps.billing.models import RecoveryHold

    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir()
    settings.MEDIA_ROOT.mkdir()
    private = settings.PRIVATE_DOCUMENTS_ROOT / "fixture"
    private.write_bytes(b"synthetic")
    settings.W2_NATIVE_ONLY = True
    settings.W2_RECOVERY_REQUIRED = True
    settings.INVOICE_NINJA_API_URL = settings.INVOICE_NINJA_API_KEY = ""
    checkpoint = str(tmp_path / "evidence")
    call_command("w2_recovery", "checkpoint", checkpoint)
    with pytest.raises(CommandError):
        call_command("w2_recovery", "verify", checkpoint)
    RecoveryHold.objects.create()
    call_command("w2_recovery", "verify", checkpoint)
    private.write_bytes(b"changed")
    with pytest.raises(CommandError):
        call_command("w2_recovery", "verify", checkpoint)
    assert RecoveryHold.objects.exists()


@pytest.mark.parametrize("value", ["maybe", "", "2"])
def test_invalid_switch_rejected(monkeypatch, value):
    from django.core.exceptions import ImproperlyConfigured
    from fk_cesis_mms.settings import _w2_switch

    monkeypatch.setenv("W2_NATIVE_ONLY", value)
    with pytest.raises(ImproperlyConfigured):
        _w2_switch("W2_NATIVE_ONLY")


@pytest.mark.django_db
def test_retention_maintenance_stays_available_while_closed(settings):
    from apps.billing.models import RecoveryHold

    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = False
    RecoveryHold.objects.create()
    call_command("purge_statement_originals")
    assert RecoveryHold.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_hold_waits_for_admitted_transaction():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import connection, connections, transaction

    from apps.billing.controls import blocked_reason

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL table locks")

    entered = Event()

    def hold():
        try:
            connection.ensure_connection()
            entered.set()
            call_command("w2_recovery", "hold")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            assert not blocked_reason()
            result = pool.submit(hold)
            assert entered.wait(5)
            with pytest.raises(TimeoutError):
                result.result(timeout=0.5)
        result.result(timeout=5)
    assert blocked_reason() == "recovery_required"


@pytest.mark.django_db
def test_changed_identity_or_key_fails_closed(settings, tmp_path):
    from django.contrib.auth import get_user_model
    from apps.billing.models import RecoveryHold

    settings.W2_NATIVE_ONLY = True
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT.mkdir()
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir()
    checkpoint = str(tmp_path / "evidence")
    settings.W2_PAYER_KEY = "synthetic-fingerprint-key"
    call_command("w2_recovery", "checkpoint", checkpoint)
    assert "synthetic-fingerprint-key" not in (tmp_path / "evidence").read_text()
    call_command("w2_recovery", "hold")
    settings.W2_PAYER_KEY = ""
    with pytest.raises(CommandError, match="mismatch"):
        call_command("w2_recovery", "verify", checkpoint)
    settings.W2_PAYER_KEY = "synthetic-fingerprint-key"
    get_user_model().objects.create(username="changed", is_staff=True)
    with pytest.raises(CommandError, match="mismatch"):
        call_command("w2_recovery", "verify", checkpoint)
    assert RecoveryHold.objects.count() == 1


@pytest.mark.django_db
def test_grant_content_type_change_invalidates_evidence(settings, tmp_path):
    from django.contrib.contenttypes.models import ContentType

    settings.W2_NATIVE_ONLY = True
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT.mkdir()
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir()
    row = ContentType.objects.create(app_label="synthetic", model="fixture")
    checkpoint = str(tmp_path / "evidence")
    call_command("w2_recovery", "checkpoint", checkpoint)
    call_command("w2_recovery", "hold")
    row.app_label = "other"
    row.save()
    with pytest.raises(CommandError, match="mismatch"):
        call_command("w2_recovery", "verify", checkpoint)


@pytest.mark.django_db
def test_checkpoint_refuses_symlink_below_public_storage(settings, tmp_path):
    settings.W2_NATIVE_ONLY = True
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT.mkdir()
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = settings.MEDIA_ROOT / "linked"
    linked.symlink_to(outside, target_is_directory=True)
    with pytest.raises(CommandError, match="outside application storage"):
        call_command("w2_recovery", "checkpoint", str(linked / "evidence"))
    assert not (outside / "evidence").exists()
