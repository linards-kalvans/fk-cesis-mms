"""URL routing for analytics consent and the parent cookie policy."""

from django.urls import path

from apps.analytics import views

app_name = "analytics"

urlpatterns = [
    path("sikdatnu-politika/", views.privacy_policy, name="privacy-policy"),
    path("sikdatnu-izvele/", views.set_consent, name="set-consent"),
]
