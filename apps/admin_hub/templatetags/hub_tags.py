"""Template filters for the Admin Hub."""

from django import template

register = template.Library()


@register.filter
def get_item(mapping, key):
    """Dict lookup by a variable key - Django templates cannot do this."""
    if not hasattr(mapping, "get"):
        return ""
    return mapping.get(key, "")


@register.simple_tag(takes_context=True)
def d5_reconciliation_visible(context):
    """Whether this staff user may discover the D5 reconciliation Hub link."""
    request = context.get("request")
    if request is None:
        return False
    from apps.billing import native_reconciliation

    return native_reconciliation.can_discover_reconciliation(
        getattr(request, "user", None)
    )


@register.simple_tag(takes_context=True)
def d6_register_visible(context):
    """Whether this staff user may discover the D6 financial-register link."""
    request = context.get("request")
    if request is None:
        return False
    from apps.billing import native_financial_register

    return bool(
        native_financial_register.register_enabled()
        and native_financial_register.user_can_view(getattr(request, "user", None))
    )


@register.simple_tag(takes_context=True)
def d7_statement_import_visible(context):
    """Whether the Hub navigation may expose the D7 statement import link."""
    request = context.get("request")
    if request is None:
        return False
    from apps.billing import native_statement_import

    return bool(
        native_statement_import.statement_boundary_open()
        and native_statement_import.user_can_open(getattr(request, "user", None))
    )


@register.simple_tag(takes_context=True)
def open_quarantine_count(context):
    from apps.billing.quarantine_review import queue

    return queue(context["request"].user).count()


@register.simple_tag(takes_context=True)
def invoices_visible(context):
    from django.conf import settings
    from apps.billing import native_issuance

    return not settings.W2_NATIVE_ONLY or native_issuance.user_can_issue(
        getattr(context.get("request"), "user", None)
    )


@register.simple_tag(takes_context=True)
def delivery_batch_visible(context):
    from apps.billing.native_delivery_batch import can_access

    return can_access(getattr(context.get("request"), "user", None))


@register.simple_tag(takes_context=True)
def member_import_visible(context):
    from apps.admin_hub.member_import_views import can_import_members

    return can_import_members(getattr(context.get("request"), "user", None))


@register.simple_tag(takes_context=True)
def discounts_visible(context):
    from apps.billing.discounts import can_manage

    user = getattr(context.get("request"), "user", None)
    return user is not None and can_manage(user)


@register.simple_tag(takes_context=True)
def season_renewal_visible(context):
    from apps.admin_hub.season_renewal_views import season_renewal_visible

    return season_renewal_visible(getattr(context.get("request"), "user", None))
