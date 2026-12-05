"""Planned A9.2 API regressions. These require the isolated test profile."""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from config.model_test_utils import CurriculumTestCase
from organization.development_models import TrainingRequest
from organization.models import Employee

from .development_serializers import FeedbackSerializer, TrainingRequestSerializer


class DevelopmentPayloadTests(SimpleTestCase):
    def test_request_transport_rejects_unknown_fields_and_out_of_range_identity(self):
        valid = {"employee_id": 1, "requested_title": "Workshop", "justification": "Needed"}
        serializer = TrainingRequestSerializer(data={**valid, "status": "APPROVED"})
        self.assertFalse(serializer.is_valid())
        serializer = TrainingRequestSerializer(data={**valid, "employee_id": 2**63})
        self.assertFalse(serializer.is_valid())

    def test_feedback_transport_bounds_response_map(self):
        serializer = FeedbackSerializer(data={"answers": {str(index): "test" for index in range(41)}})
        self.assertFalse(serializer.is_valid())


class DevelopmentApiScopeTests(CurriculumTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.outsider_user = get_user_model().objects.create_user(username="a92-outsider")
        cls.outsider = Employee.objects.create(
            employee_code="A92-OTHER", display_name="Other employee", user=cls.outsider_user,
            department=cls.department, job_role=cls.role, date_joined=cls.employee.date_joined,
        )

    def authenticate(self, user):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")

    def url(self, route, *args):
        return reverse(f"api:v1:development:{route}", args=args)

    def test_auth_and_private_cache_headers(self):
        self.client = APIClient()
        self.assertEqual(self.client.get(self.url("capabilities")).status_code, 401)
        self.authenticate(self.employee_user)
        response = self.client.get(self.url("capabilities"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(response.data["may_request"])
        self.assertFalse(response.data["may_review_requests"])

    def test_repeat_personal_request_keeps_identity_and_cross_employee_is_denied(self):
        self.authenticate(self.employee_user)
        route = self.url("requests")
        data = {
            "employee_id": self.employee.pk,
            "requested_title": "Specialized workshop",
            "justification": "Development assignment",
        }
        first = self.client.post(route, data, format="json")
        self.assertEqual(first.status_code, 200)
        repeat = self.client.post(route, data, format="json")
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.data["id"], first.data["id"])
        self.assertEqual(TrainingRequest.objects.filter(employee=self.employee).count(), 1)
        self.assertEqual(self.client.post(route, {**data, "employee_id": self.outsider.pk}, format="json").status_code, 403)
        review_route = self.url("request-review", first.data["id"])
        self.assertEqual(self.client.post(review_route, {"approve": True, "reason": "Synthetic"}, format="json").status_code, 403)
        self.authenticate(self.outsider_user)
        self.assertEqual(self.client.get(review_route).status_code, 404)
        foreign = self.client.get(route, {"employee_id": self.employee.pk})
        self.assertEqual(foreign.data["results"], [])

    def test_calendar_rejects_unbounded_range(self):
        self.authenticate(self.employee_user)
        self.assertEqual(self.client.get(self.url("calendar"), {
            "start": "2026-10-01", "end": "2027-10-01",
        }).status_code, 400)
