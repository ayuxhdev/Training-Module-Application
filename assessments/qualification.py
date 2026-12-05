"""Shared qualification rules for learning completion and certificate evidence."""

from django.db.models import Q


def qualifying_attempts(queryset):
    return queryset.filter(
        Q(status="SUBMITTED") | Q(
            status="EXPIRED",
            finalization_reason="DEADLINE",
            assessment__kind="FINAL",
            assessment__training_version__revised_final=True,
        ),
        passed=True,
    )
