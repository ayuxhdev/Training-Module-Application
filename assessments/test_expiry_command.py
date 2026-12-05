from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase


class ExpiryCommandTests(SimpleTestCase):
    @patch("assessments.management.commands.expire_assessment_attempts.expire_due_attempts", return_value=3)
    def test_settles_one_bounded_batch(self, expire):
        output = StringIO()
        call_command("expire_assessment_attempts", "--limit", "25", stdout=output, skip_checks=True)

        expire.assert_called_once_with(limit=25)
        self.assertIn("Settled 3 due assessment attempts.", output.getvalue())

    @patch("assessments.management.commands.expire_assessment_attempts.expire_due_attempts")
    def test_rejects_invalid_limit_before_invoking_service(self, expire):
        for limit in ("0", "1001"):
            with self.subTest(limit=limit), self.assertRaises(CommandError):
                call_command("expire_assessment_attempts", "--limit", limit, skip_checks=True)

        expire.assert_not_called()
