"""Render the real calendar for the offline Chromium layout regression."""

import sys
from calendar import Calendar
from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import django
from django.conf import settings

from config import isolated_test_defaults


def render_calendar(language):
    from django import forms
    from django.template.loader import render_to_string
    from django.utils.translation import gettext, override

    from training.delivery_forms import CalendarFilters

    month = date(2026, 12, 1)
    with override(language):
        title = (
            "इंजेक्शन मोल्डिंग मशीन का सुरक्षित संचालन और गुणवत्ता निरीक्षण"
            if language == "hi"
            else "Injection moulding machine operation and quality inspection"
        )
        events = [
            {"title": title, "kind_label": gettext("Assignment deadline"),
             "status_label": gettext("In progress")},
            {"title": "MachineSafetyInspectionWithoutSpaces" * 2,
             "kind_label": gettext("Training session"), "status_label": gettext("Scheduled")},
        ]
        weeks = [
            [{"date": day, "in_month": day.month == month.month,
              "events": events if day == date(2026, 12, 31) else []} for day in week]
            for week in Calendar().monthdatescalendar(month.year, month.month)
        ]
        # Reuse the filter fields with empty choices so rendering needs no ORM queries.
        form = forms.Form(initial={"view": "month", "start": month, "end": date(2026, 12, 31)})
        form.fields = deepcopy(CalendarFilters.base_fields)
        for field in form.fields.values():
            if isinstance(field, forms.ModelChoiceField):
                field.choices = [("", field.empty_label)]
        return render_to_string("training/delivery/calendar.html", {
            "month": month, "weeks": weeks, "events": events, "form": form,
            "user": SimpleNamespace(is_authenticated=True, is_active=True, get_username="Calendar fixture"),
            "shell_has_active_employee": True,
        })


if __name__ == "__main__":
    # Standalone test settings deliberately exclude .env and database access.
    settings.configure(
        **{name: value for name, value in vars(isolated_test_defaults).items() if name.isupper()},
        SECRET_KEY="calendar-layout-fixture",
        DATABASES={"default": {"ENGINE": "django.db.backends.dummy"}},
    )
    django.setup()
    sys.stdout.buffer.write(render_calendar(sys.argv[1]).encode("utf-8"))
