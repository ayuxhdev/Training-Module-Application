from datetime import date
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from .delivery_services import calendar_events


class CalendarDateBoundaryTests(SimpleTestCase):
    @patch("training.delivery_services.website_account_is_eligible", return_value=True)
    def test_unsupported_dates_and_ranges_are_rejected_before_querying(self, _eligible):
        dates = [
            (date.min, date.min), (date.max, date.max),
            (date(2026, 12, 31), date(2026, 12, 1)), (date(2026, 1, 1), date(2026, 12, 1)),
        ]
        for start, end in dates:
            with self.subTest(start=start, end=end), self.assertRaises(ValidationError):
                calendar_events(object(), start=start, end=end)
