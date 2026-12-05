from django import template


register = template.Library()


@register.simple_tag
def training_text(content, entity, pk, field, fallback):
    if field in ("evaluation_criteria", "practical_evaluation_criteria"):
        return ""
    if not isinstance(content, dict):
        return fallback
    key = f"{entity}.{pk}.{field}" if pk else f"{entity}.{field}"
    return content.get(key) or fallback
