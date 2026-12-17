from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from api.v1.notification_serializers import NotificationSerializer
from .localization import localized_notification_copy


class NotificationLocalizationTests(SimpleTestCase):
    def notification(self, event_type, title, message):
        return SimpleNamespace(
            pk=7,
            event_type=event_type,
            title=title,
            message=message,
            assignment_id=11,
            created_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
            read_at=None,
        )

    def test_hindi_event_copy_preserves_stored_business_values(self):
        notification = self.notification(
            "ASSIGNED",
            "New training assigned",
            'You have been assigned "Safety Basics" (version 4).',
        )

        title, message = localized_notification_copy(notification, "hi")

        self.assertEqual(title, "नया प्रशिक्षण निर्धारित")
        self.assertEqual(
            message,
            'आपको "Safety Basics" (संस्करण 4) निर्धारित किया गया है।',
        )
        self.assertEqual(notification.title, "New training assigned")
        self.assertEqual(
            notification.message,
            'You have been assigned "Safety Basics" (version 4).',
        )

    def test_hindi_deadline_copy_preserves_the_recorded_deadline(self):
        deadline = "2026-12-11T09:30:00+00:00"
        notification = self.notification(
            "APPROACHING",
            "Training due soon",
            f'"Field Safety" (version 2) is due at {deadline}.',
        )

        title, message = localized_notification_copy(notification, "hi")

        self.assertEqual(title, "प्रशिक्षण की समय सीमा निकट है")
        self.assertIn('"Field Safety" (संस्करण 2)', message)
        self.assertIn(deadline, message)

    def test_unknown_or_unrecognized_copy_falls_back_to_stored_english(self):
        notification = self.notification(
            "ASSIGNED",
            "Existing title",
            "A legacy message format.",
        )

        self.assertEqual(
            localized_notification_copy(notification, "hi"),
            ("Existing title", "A legacy message format."),
        )
        self.assertEqual(
            localized_notification_copy(notification, "fr"),
            ("Existing title", "A legacy message format."),
        )

    def test_api_serializer_uses_localized_copy_when_requested(self):
        notification = self.notification(
            "FOLLOW_UP",
            "Development follow-up",
            "A development follow-up was scheduled. Open Development to see the details.",
        )

        serialized = NotificationSerializer(
            notification,
            context={"language": "hi"},
        ).data

        self.assertEqual(serialized["title"], "विकास की अनुवर्ती समीक्षा")
        self.assertEqual(
            serialized["message"],
            "विकास की अनुवर्ती समीक्षा निर्धारित की गई है। विवरण के लिए विकास अनुभाग खोलें।",
        )
