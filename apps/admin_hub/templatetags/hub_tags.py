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
