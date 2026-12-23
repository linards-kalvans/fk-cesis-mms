"""Restrict image revision metadata to staff Hub pages."""

import pytest
from django.urls import reverse

from apps.core import context_processors

pytestmark = pytest.mark.django_db

REVISION = "deadc0de0123456789abcdef0123456789abcdef"


@pytest.fixture
def revision_path(tmp_path, monkeypatch):
    path = tmp_path / ".build-revision"
    monkeypatch.setattr(context_processors, "BUILD_REVISION_FILE", path)
    return path


def test_staff_hub_displays_image_revision(admin_client, revision_path):
    revision_path.write_text(REVISION + "\n", encoding="ascii")
    response = admin_client.get(reverse("admin_hub:queue"))
    assert response.status_code == 200
    assert f"<code>{REVISION}</code>" in response.content.decode()


@pytest.mark.parametrize(
    "contents",
    [None, "staff-only-invalid-value", REVISION + "extra", REVISION + "\n" * 10000],
)
def test_staff_hub_hides_missing_or_invalid_revision(admin_client, revision_path, contents):
    if contents is not None:
        revision_path.write_text(contents, encoding="ascii")
    response = admin_client.get(reverse("admin_hub:queue"))
    assert response.status_code == 200
    assert "Versija" not in response.content.decode()
    assert REVISION not in response.content.decode()


@pytest.mark.parametrize("role", ["anonymous", "nonstaff", "inactive"])
def test_hub_revision_is_unavailable_without_active_staff(
    client, django_user_model, revision_path, role,
):
    revision_path.write_text(REVISION, encoding="ascii")
    if role != "anonymous":
        client.force_login(django_user_model.objects.create_user(
            username=role, is_staff=role == "inactive", is_active=role != "inactive",
        ))
    response = client.get(reverse("admin_hub:queue"), follow=True)
    assert response.redirect_chain
    assert REVISION not in response.content.decode()
