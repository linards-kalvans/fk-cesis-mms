"""Shared fixtures for tests/analytics/.

Re-exports registrations-scoped fixtures that browser-hook tests need, and
provides the consent helpers introduced with the opt-in gate (2026-12-08).
"""

import pytest

from apps.analytics.consent import (
    CONSENT_COOKIE_NAME,
    CONSENT_GRANTED,
    encode_consent_choice,
)
from tests.registrations.conftest import (  # noqa: F401
    draft_application,
    draft_with_documents,
    guardian_identity_file,
    kit_sizes,
    member_identity_file,
    member_portrait_file,
    submit_payload,
)


def grant_analytics_consent(client, choice: str = CONSENT_GRANTED):
    """Attach a signed consent cookie to a Django test client."""
    client.cookies[CONSENT_COOKIE_NAME] = encode_consent_choice(choice)
    return client


@pytest.fixture
def consenting_client(client):
    """Anonymous client whose browser has accepted analytics."""
    return grant_analytics_consent(client)


@pytest.fixture
def consenting_verified_client(verified_client):
    """Verified parent client whose browser has accepted analytics."""
    return grant_analytics_consent(verified_client)
