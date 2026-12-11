from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from api.v1.assessment_serializers import AssessmentOverviewSerializer


class AssessmentOverviewLocalizationTests(SimpleTestCase):
    def assessment(self):
        return SimpleNamespace(
            pk=4,
            kind="FINAL",
            module_id=None,
            title="Safety exam",
            sequence=1,
            is_required=True,
            pass_percentage=Decimal("100"),
            time_limit_minutes=30,
            attempt_limit=3,
            is_revised_final=True,
        )

    def serialize(self, *, supported=True):
        return AssessmentOverviewSerializer(
            {
                "assessment": self.assessment(),
                "attempts": [],
                "ongoing": None,
                "passed": False,
                "completed": False,
                "can_start": False,
                "can_resume": False,
                "unavailable_reason": "An attempt is already in progress.",
            },
            context={
                "include_language_metadata": True,
                "language": "hi",
                "hindi_translation": None,
                "exam_supported": supported,
            },
        ).data

    def test_api_blocking_reason_follows_the_requested_language(self):
        self.assertEqual(
            self.serialize()["blocking_reason"],
            "एक प्रयास पहले से जारी है।",
        )

    def test_unsupported_client_message_is_localized_too(self):
        self.assertEqual(
            self.serialize(supported=False)["blocking_reason"],
            "इस अंतिम आकलन को खोलने के लिए Android ऐप अपडेट करें।",
        )
