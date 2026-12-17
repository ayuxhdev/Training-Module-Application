from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.language_models import LanguagePreference
from config.model_test_utils import CurriculumTestCase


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
