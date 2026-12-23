"""pytest-django configuration — point to the project settings module."""

import os

import pytest
from django.test import Client

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fk_cesis_mms.settings")
# Run django-q2 jobs in-process during tests so OCR-after-upload tests
# (which used to exercise a synchronous code path) keep their existing
# observable behavior under the Phase 1 async refactor.
os.environ.setdefault("Q_CLUSTER_SYNC", "1")
# Tests must never hit live external providers from a developer's .env.
# settings.py loads .env with override=False, so these defaults (set before
# settings import) win over any real-provider values in .env. Tests that need a
# real-provider code path opt in explicitly via @override_settings(...).
os.environ.setdefault("INVOICE_PROVIDER_MODE", "stub")
os.environ.setdefault("LOCAL_BILLING_ENABLED", "false")
os.environ.setdefault("LOCAL_INVOICE_AUTO_ENABLED", "false")
os.environ.setdefault("AGREEMENT_PROVIDER_MODE", "stub")
os.environ.setdefault("OCR_PROVIDER_MODE", "stub")
# Analytics is opt-in and disabled by default; a developer's .env must not
# change which UI (consent banner) appears or make tests depend on provider
# settings. Tests that need an enabled channel opt in via override_settings.
os.environ.setdefault("ANALYTICS_PROVIDER", "stub")
os.environ.setdefault("ANALYTICS_BROWSER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_SERVER_ENABLED", "false")


@pytest.fixture(autouse=True)
def _pin_legacy_agreement_document_mode(settings):
    """Keep ordinary fixtures on the legacy backend they were written for.

    Before the local-PDF default, an unset ``AGREEMENT_DOCUMENT_MODE`` meant
    DocuSeal; hundreds of fixtures build agreements implicitly and assert the
    provider-era lifecycle. Pinning that setup here avoids rewriting unrelated
    tests. Local-mode behaviour is covered by tests that set the mode, seed a
    ``document_backend=local`` row, or read the production default through the
    isolated settings snapshot subprocess.
    """
    settings.AGREEMENT_DOCUMENT_MODE = "docuseal"


def pytest_configure(config):
    import django

    django.setup()

    # Patch Django 6.0 test client file upload regression.
    # Client.post passes `files` via **extra but RequestFactory.post
    # (the parent class) ignores it — files never get encoded into
    # the multipart request body.  Merge files into data before the
    # parent processes the request.
    from django.test.client import RequestFactory, MULTIPART_CONTENT

    _original_rf_post = RequestFactory.post

    def _patched_rf_post(
        self,
        path,
        data=None,
        content_type=MULTIPART_CONTENT,
        secure=False,
        *,
        headers=None,
        query_params=None,
        **extra,
    ):
        files = extra.pop("files", None)
        if data is None:
            data = {}
        if files and isinstance(data, dict):
            data = dict(data)
            data.update(files)
        post_data = self._encode_data(data, content_type)
        return self.generic(
            "POST",
            path,
            post_data,
            content_type,
            secure=secure,
            headers=headers,
            query_params=query_params,
            **extra,
        )

    RequestFactory.post = _patched_rf_post


# ---------------------------------------------------------------------------
# Shared fixtures — added 2026-05-24 during test-suite consolidation.
# These replace per-test bootstrap repeated across tests/registrations/.
# ---------------------------------------------------------------------------


@pytest.fixture
def parent_account(db):
    """A fresh ParentAccount with a deterministic email."""
    from apps.accounts.models import ParentAccount

    return ParentAccount.objects.create(email="parent@example.com")


@pytest.fixture
def other_parent_account(db):
    """A second ParentAccount for cross-account isolation tests."""
    from apps.accounts.models import ParentAccount

    return ParentAccount.objects.create(email="other@example.com")


@pytest.fixture
def verified_client(parent_account):
    """A django test Client logged in via magic link as parent_account."""
    from apps.accounts.services import issue_magic_link

    client = Client()
    raw = issue_magic_link(parent_account)
    client.get(f"/accounts/verify/{raw}/")
    return client


@pytest.fixture
def other_verified_client(other_parent_account):
    """A second logged-in Client for cross-account assertions."""
    from apps.accounts.services import issue_magic_link

    client = Client()
    raw = issue_magic_link(other_parent_account)
    client.get(f"/accounts/verify/{raw}/")
    return client


def _verified_login(client, account):
    """Log ``client`` in as ``account`` via the magic-link verify route.

    Shared helper for tests that build ad-hoc accounts (P23 medical-permit
    ownership matrix); mirrors the ``verified_client`` fixture behaviour.
    """
    from apps.accounts.services import issue_magic_link

    raw = issue_magic_link(account)
    client.get(f"/accounts/verify/{raw}/")


@pytest.fixture
def staff_client(db):
    """A django test Client logged in as a staff superuser."""
    from django.contrib.auth.models import User

    staff = User.objects.create_superuser(username="staff", email="staff@example.com")
    client = Client()
    client.force_login(staff)
    return client


@pytest.fixture
def make_guardian(db):
    """Create a Guardian linked to a ParentAccount with a populated profile.

    Use in tests that previously set guardian_* columns on RegistrationApplication
    and assert guardian values through the read accessors.
    """
    from tests.support import make_guardian as _support_make_guardian

    def _make(
        account,
        *,
        full_name="",
        first_name="",
        family_name="",
        personal_id="",
        phone="",
        address="",
    ):
        # phone lives on the account (Guardian.phone is a proxy). When the
        # caller passes a phone with an explicit account, apply it to the account
        # so make_guardian(account, phone=...) is not silently dropped.
        if phone and account.phone != phone:
            account.phone = phone
            account.save(update_fields=["phone", "updated_at"])
        return _support_make_guardian(
            account=account,
            full_name=full_name,
            first_name=first_name,
            family_name=family_name,
            personal_id=personal_id,
            address=address,
        )

    return _make


@pytest.fixture
def default_membership_plan(db):
    """A single active default ``MembershipPlan`` (P9 preselection).

    P9: ``create_agreement_for_member`` picks the active default plan, and
    ``mark_agreement_signed`` refuses to mutate state without one. Tests that
    drive an agreement through the generated/sent → signed transition request
    this fixture so the production guard does not bite.

    Uses ``get_or_create`` keyed on the unique default constraint; the
    ``is_default=True`` row is fetched (any name) when one already exists so
    the fixture composes with sibling fixtures that mint their own default
    plan.
    """
    from decimal import Decimal

    from apps.billing.models import MembershipPlan

    existing = MembershipPlan.objects.filter(
        is_default=True, is_active=True
    ).first()
    if existing is not None:
        return existing
    return MembershipPlan.objects.create(
        name="Test Default Membership Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        is_active=True,
        is_default=True,
        billing_start_cutoff_day=20,
    )


@pytest.fixture(scope="session", autouse=True)
def _worker_storage(request, tmp_path_factory):
    """pytest-django suffixes each worker DB. Isolate its file roots too."""
    if not hasattr(request.config, "workerinput"):
        yield
        return

    from django.test import override_settings

    root = tmp_path_factory.mktemp("storage")
    with override_settings(
        PRIVATE_DOCUMENTS_ROOT=root / "private-uploads", MEDIA_ROOT=root / "uploads"
    ):
        yield
