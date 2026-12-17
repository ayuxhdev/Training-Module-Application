from decimal import Decimal

from django import template
from django.utils.translation import gettext, gettext_noop


register = template.Library()

# Keep non-{% translate %} literal template strings extractable by makemessages
# without doubling '%' in the compiled PO/MO msgid format.
LITERAL_TRANSLATE_MESSAGES = (
    gettext_noop("Completion (%)"),
)


@register.filter
def points_plural_count(value):
    # gettext needs an integer count. Fractional points use the plural form.
    points = Decimal(value)
    return int(points) if points == points.to_integral_value() else 2


@register.simple_tag
def training_text(content, entity, pk, field, fallback):
    if field in ("evaluation_criteria", "practical_evaluation_criteria"):
        return ""
    if not isinstance(content, dict):
        return fallback
    key = f"{entity}.{pk}.{field}" if pk else f"{entity}.{field}"
    return content.get(key) or fallback


@register.simple_tag
def literal_translate(message):
    # Django's {% translate %} doubles '%' to '%%' before gettext lookup, while
    # this project's PO/MO catalogs store single-percent UI strings verbatim.
    return gettext(message)
