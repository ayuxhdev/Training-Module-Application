from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.language_models import LanguagePreference
from config.model_test_utils import CurriculumTestCase


class LanguagePreferenceLocalizationTests(SimpleTestCase):
    def test_invalid_choice_preserves_field_error_and_negotiated_language(self):
        self.client = APIClient()
        self.client.force_authenticate(SimpleNamespace(is_authenticated=True))
        with (
            patch("api.permissions.can_use_mobile", return_value=True),
            patch("api.v1.language_views.store_language") as store,
        ):
            for language, expected in (("en", '"fr" is not a valid choice.'),
                                       ("hi", '"fr" मान्य विकल्प नहीं है।')):
                with self.subTest(language=language):
                    response = self.client.put(
                        "/api/v1/language-preference/", {"language": "fr"},
                        format="json", HTTP_ACCEPT_LANGUAGE=language,
                    )
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.headers["Content-Language"], language)
                    error = response.json()["error"]
                    self.assertEqual(set(error), {"code", "message", "fields"})
                    self.assertEqual(error["code"], "validation_error")
                    self.assertEqual(error["fields"], {"language": [expected]})
                    self.assertEqual(response.data["error"]["fields"]["language"][0].code, "invalid_choice")
            store.assert_not_called()


class LanguagePreferenceAPITests(CurriculumTestCase):
    url = "/api/v1/language-preference/"

    def setUp(self):
        self.client = APIClient()
        token = RefreshToken.for_user(self.employee_user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_language_choice_persists_across_requests(self):
        initial = self.client.get(self.url)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.data, {"language": "en"})

        updated = self.client.put(self.url, {"language": "hi"}, format="json")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data, {"language": "hi"})
        self.assertEqual(self.client.get(self.url).data, {"language": "hi"})
        self.assertEqual(
            LanguagePreference.objects.get(user=self.employee_user).language,
            "hi",
        )

    def test_invalid_language_does_not_replace_the_saved_preference(self):
        self.client.put(self.url, {"language": "hi"}, format="json")

        invalid = self.client.put(self.url, {"language": "fr"}, format="json")

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.get(self.url).data, {"language": "hi"})
