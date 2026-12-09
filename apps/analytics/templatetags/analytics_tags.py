"""Template tags for analytics injection and consent controls (P10 + consent).

`{% analytics_browser %}` renders the parent-only analytics partial. It is
the only sanctioned entry point: it short-circuits to an empty string when
the configured provider is not properly set up, the browser channel is
disabled, or the visitor has not accepted analytics. Consumers can include
the tag unconditionally.

When the request is in context (the common case for the parent base
template) and consent is granted, the tag also reads the pending referral
code from the session so the browser tracker can attach `referral_code` to
early events before the application exists server-side. The value is
sanitised through `sanitize_referral_code`; an empty result is omitted from
the partial so no bootstrap script is emitted.

`{% analytics_consent_banner %}` renders the first-visit opt-in prompt and
`{% analytics_consent_footer %}` renders the always-available change control.
Both are plain server-rendered forms, so no JavaScript is required.

Both also expose the validated return target (`analytics_consent_next`) and the
policy link carrying it (`analytics_consent_policy_url`), so opening the policy
from either place and then choosing returns the visitor to their own page
rather than leaving them on the policy page.
"""

from __future__ import annotations

from django import template

from apps.analytics.consent import has_analytics_consent, read_consent_choice
from apps.analytics.config import (
    analytics_browser_configured,
    analytics_server_configured,
    browser_template_context,
)
from apps.analytics.sanitize import sanitize_referral_code
from apps.analytics.targets import (
    consent_return_target,
    policy_path,
    policy_url_with_return_target,
)

register = template.Library()


@register.inclusion_tag("analytics/browser.html", takes_context=True)
def analytics_browser(context: template.Context) -> dict[str, object]:
    ctx = browser_template_context()
    request = context.get("request")
    if not has_analytics_consent(request):
        # Deny by default: no provider script, no event tracker, and no
        # referral bootstrap until the visitor explicitly accepts.
        ctx["analytics_browser_enabled"] = False
        return ctx
    if request is not None and request.path == policy_path():
        # The policy page URL carries the page of origin (including its query
        # string) in its own ``next`` parameter, and a browser provider sends
        # the visited URL. Keeping the policy page untracked stops that origin
        # data reaching the provider; the accept/withdraw forms are plain POST
        # forms and keep working without any script.
        ctx["analytics_browser_enabled"] = False
        return ctx
    if request is not None:
        referral = sanitize_referral_code(
            request.session.get("registration_referral_code", "")
        )
        if referral:
            ctx["analytics_referral_code"] = referral
    return ctx


def _consent_context(context: template.Context) -> dict[str, object]:
    request = context.get("request")
    choice = read_consent_choice(request)
    analytics_available = analytics_browser_configured() or analytics_server_configured()
    on_policy_page = False
    if request is not None:
        on_policy_page = request.path == policy_path()
    return {
        "request": request,
        "analytics_consent_choice": choice,
        "analytics_consent_denied": choice == "denied",
        "analytics_consent_on_policy_page": on_policy_page,
        # Where a choice must return to, and the policy link that carries it.
        # Both are validated local targets; see apps.analytics.targets.
        "analytics_consent_next": consent_return_target(request),
        "analytics_consent_policy_url": policy_url_with_return_target(request),
        # The policy page carries the same controls in its body, so the prompt
        # is not repeated above them.
        "analytics_consent_prompt_needed": bool(
            analytics_available and not choice and not on_policy_page
        ),
    }


@register.inclusion_tag(
    "parent_ui/includes/analytics_consent_banner.html", takes_context=True
)
def analytics_consent_banner(context: template.Context) -> dict[str, object]:
    return _consent_context(context)


@register.inclusion_tag(
    "parent_ui/includes/analytics_consent_footer.html", takes_context=True
)
def analytics_consent_footer(context: template.Context) -> dict[str, object]:
    return _consent_context(context)
