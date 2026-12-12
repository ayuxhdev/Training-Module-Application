"""Database-free review contracts and MySQL-backed review lifecycle coverage."""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.cache.backends.locmem import LocMemCache
from django.test import SimpleTestCase, TestCase
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from api.capabilities import mobile_capabilities
from assessments import exam_services
from assessments.models import AssessmentQuestion, QuestionRevision
from assessments.test_exam_engine import ExamFixtures
from audit.models import AuditLog
from certifications.services import assignment_certificate_status
from organization.models import Employee
from training.models import TrainingVersion
from .exam_review_serializers import ReviewFinalizeSerializer
from .exam_review_views import (
    ExaminationReviewDetailView, ExaminationReviewFinalizeView, ExaminationReviewListView,
)


class ExaminationReviewContractTests(SimpleTestCase):
    def test_permissions_are_declared_for_django_initialization(self):
        from assessments.models import Assessment

        declared = {f"assessments.{codename}" for codename, _ in Assessment._meta.permissions}
        self.assertEqual(declared, {exam_services.EVALUATE_DESCRIPTIVE, exam_services.EVALUATE_COMPANY_EXAMS})

    def test_registered_urls_resolve_to_the_review_views(self):
        for name, suffix, view, kwargs in (
            ("management-exam-reviews", "", ExaminationReviewListView, {}),
            ("management-exam-review-detail", "7/", ExaminationReviewDetailView, {"pk": 7}),
            ("management-exam-review-finalize", "7/finalize/", ExaminationReviewFinalizeView, {"pk": 7}),
        ):
            path = reverse(f"api:v1:{name}", kwargs=kwargs)
            self.assertEqual(path, "/api/v1/management/exam-reviews/" + suffix)
            self.assertIs(resolve(path).func.cls, view)

    def test_grades_reject_duplicates_wrong_types_and_client_outcomes(self):
        row = {"answer_id": 7, "marks": "1.25"}
        valid = ReviewFinalizeSerializer(data={"grades": [row]})
        self.assertTrue(valid.is_valid(), valid.errors)
        self.assertEqual(valid.validated_data["grades"], [{**row, "marks": Decimal("1.25"), "remarks": ""}])
        for data in ({"grades": [row, row]}, {"grades": [{**row, "remarks": 99}]},
                     {"grades": [{**row, "marks": "0.001"}]}, {"grades": [row], "passed": True}):
            self.assertFalse(ReviewFinalizeSerializer(data=data).is_valid())


class ExaminationReviewAPITests(ExamFixtures, TestCase):
    def question(self, code, kind, position):
        result = super().question(code, kind, position)
        if kind == QuestionRevision.QuestionType.BEHAVIORAL:
            self.written = []
            for index in (3, 4):
                item, _, _ = super().question(f"REVIEW-{index}", QuestionRevision.QuestionType.DESCRIPTIVE, index)
                item.evaluation_criteria = f"Private criterion {index}"
                item.minimum_passing_points = Decimal("1.00")
                item.save()
                self.written.append(item)
        return result

    def setUp(self):
        self.prepare_exam()
        self.factory = APIRequestFactory()
        self.reviewer = self.evaluator("reviewer")
        self.attempt, _ = self.start()
        self.submit()

    def evaluator(self, name, *, group=False, company=True):
        user = get_user_model().objects.create_user(username=name)
        codenames = [exam_services.EVALUATE_DESCRIPTIVE.split(".")[1]]
        if company:
            codenames.append(exam_services.EVALUATE_COMPANY_EXAMS.split(".")[1])
        permissions = [Permission.objects.get(content_type__app_label="assessments",
                       content_type__model="assessment", codename=codename) for codename in codenames]
        if group:
            grant = Group.objects.create(name=f"Review grant {name}")
            grant.permissions.add(*permissions)
            user.groups.add(grant)
        else:
            user.user_permissions.add(*permissions)
        return user

    def submit(self, *, wrong=False):
        saved = self.save(self.attempt, 0, {
            str(self.objective.pk): [self.wrong] if wrong else self.correct,
            str(self.behaviour.pk): "Private behavioral response",
            **{str(item.pk): "Private descriptive response" for item in self.written},
        })
        self.attempt = exam_services.submit_attempt(self.learner, self.attempt.pk, revision=saved.response_version)

    def request(self, view, *, user=None, pk=None, payload=None, query=None):
        request = (self.factory.post("/unregistered-exam-review/", payload, format="json")
                   if payload is not None else self.factory.get("/unregistered-exam-review/", query or {}))
        if user is not None:
            force_authenticate(request, user=user)
        return view.as_view()(request, **({"pk": pk} if pk is not None else {}))

    def grades(self, marks="1.00"):
        return [{"answer_id": answer.pk, "marks": marks, "remarks": "Evaluated"}
                for answer in self.attempt.answers.filter(
                    assessment_question__question_revision__question_type="DESCRIPTIVE",
                ).order_by("presented_position")]

    def finalize(self, grades=None, user=None):
        return self.request(ExaminationReviewFinalizeView, user=user or self.reviewer,
                            pk=self.attempt.pk, payload={"grades": self.grades() if grades is None else grades})

    def test_registered_endpoints_and_mobile_login_for_direct_and_group_grants(self):
        cache = LocMemCache("exam-review-admission-tests", {})
        self.addCleanup(cache.clear)
        for user in (self.reviewer, self.evaluator("login-group-reviewer", group=True)):
            self.assertIn("exam_reviews", mobile_capabilities(user))
            self.assertNotIn("personal_learning", mobile_capabilities(user))
            user.set_password("review-test-password")
            user.save(update_fields=["password"])
            client = APIClient()
            with patch("api.v1.auth_views.LoginThrottle.cache", cache), patch(
                "accounts.login_rate_limit.reserve_login_source", return_value=0,
            ), patch("accounts.login_rate_limit.reserve_login_account", return_value=0):
                token = client.post(reverse("api:v1:auth-login"), {
                    "username": user.username, "password": "review-test-password",
                })
            self.assertEqual(token.status_code, 200)
            client.credentials(HTTP_AUTHORIZATION="Bearer " + token.data["access"])
            identity = client.get(reverse("api:v1:auth-me"))
            self.assertEqual(identity.status_code, 200)
            self.assertIn("exam_reviews", identity.data["capabilities"])
            self.assertEqual(client.get(reverse("api:v1:management-exam-reviews")).data["count"], 1)
            path = reverse("api:v1:management-exam-review-detail", args=[self.attempt.pk])
            self.assertEqual(client.get(path).status_code, 200)
            finalize_path = reverse("api:v1:management-exam-review-finalize", args=[self.attempt.pk])
            self.assertEqual(client.get(finalize_path).status_code, 405)
            self.assertEqual(client.post(finalize_path, {"grades": []}, format="json").status_code, 400)
            user.groups.clear()
            user.user_permissions.clear()
            self.assertEqual(client.get(path).status_code, 403)
            self.assertEqual(client.post(finalize_path, {"grades": self.grades()}, format="json").status_code, 403)

    def test_direct_and_group_granted_review_queue_and_private_detail(self):
        for user in (self.reviewer, self.evaluator("group-reviewer", group=True)):
            queue = self.request(ExaminationReviewListView, user=user)
            self.assertEqual(queue.status_code, 200)
            self.assertEqual(queue.data["count"], 1)
            self.assertNotIn("answers", queue.data["results"][0])
            detail = self.request(ExaminationReviewDetailView, user=user, pk=self.attempt.pk)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.data["assignment_id"], self.assignment.pk)
            self.assertEqual(detail.data["employee"]["id"], self.employee.pk)
            self.assertEqual(detail.data["training_version"]["id"], self.version.pk)
            self.assertTrue(detail.data["can_finalize"])
            written = [row for row in detail.data["answers"] if row["type"] == "DESCRIPTIVE"]
            self.assertEqual(len(written), 2)
            self.assertTrue(all(row["evaluation_criteria"].startswith("Private criterion") for row in written))
            self.assertTrue(all(Decimal(row["minimum_passing_points"]) == 1 for row in written))
            self.assertNotIn("correct_option_ids", str(detail.data))
            self.assertIn("no-store", detail["Cache-Control"])

    def test_unauthenticated_unprivileged_self_and_out_of_scope_are_denied(self):
        self.assertEqual(self.request(ExaminationReviewListView).status_code, 401)
        self.assertEqual(self.request(ExaminationReviewListView, user=self.other).status_code, 403)
        for invalid_pk in (0, -1, "invalid"):
            self.assertEqual(self.request(ExaminationReviewDetailView, user=self.reviewer, pk=invalid_pk).status_code, 404)
        scoped = self.evaluator("scoped", company=False)
        self.assertEqual(self.request(ExaminationReviewListView, user=scoped).data["count"], 0)
        self.assertEqual(self.request(ExaminationReviewDetailView, user=scoped, pk=self.attempt.pk).status_code, 404)
        self.assertEqual(self.finalize(user=scoped).status_code, 404)
        self.learner.user_permissions.add(*self.reviewer.user_permissions.all())
        self.learner = get_user_model().objects.get(pk=self.learner.pk)
        self.assertEqual(self.request(ExaminationReviewDetailView, user=self.learner, pk=self.attempt.pk).status_code, 404)
        self.assertEqual(self.finalize(user=self.learner).status_code, 404)

    def test_manager_review_remains_within_reporting_hierarchy(self):
        manager = self.evaluator("manager-reviewer", company=False)
        manager.groups.add(Group.objects.get(name="Manager"))
        root = Employee.objects.create(user=manager, employee_code="REVIEW-MGR", display_name="Reviewer",
            department=self.employee.department, job_role=self.employee.job_role, date_joined=timezone.localdate())
        self.employee.reporting_manager = root
        self.employee.save()
        self.assertEqual(self.request(ExaminationReviewListView, user=manager).data["count"], 1)
        self.employee.reporting_manager = None
        self.employee.save()
        self.assertEqual(self.finalize(user=manager).status_code, 404)

    def test_success_is_atomic_non_scoring_behavior_and_preserves_pinning(self):
        self.assertEqual(assignment_certificate_status(self.assignment)["status"], "not_eligible")
        version_before = TrainingVersion.objects.values().get(pk=self.version.pk)
        questions_before = list(AssessmentQuestion.objects.filter(assessment=self.assessment).values())
        result = self.finalize()
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.data["passed"])
        self.assertEqual(Decimal(result.data["score_points"]), self.objective.points + Decimal(2))
        behavior = next(row for row in result.data["answers"] if row["type"] == "BEHAVIORAL")
        self.assertFalse(behavior["is_scoring"])
        self.assertIsNone(behavior["points_awarded"])
        self.assertIsNone(behavior["maximum_points"])
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, "COMPLETED")  # Authoritative certificate prerequisite.
        self.assertEqual(self.assignment.training_version_id, self.version.pk)
        self.assertIn(assignment_certificate_status(self.assignment)["status"],
                      ("pending_configuration", "ready", "issued"))
        self.assertEqual(TrainingVersion.objects.values().get(pk=self.version.pk), version_before)
        self.assertEqual(list(AssessmentQuestion.objects.filter(assessment=self.assessment).values()), questions_before)
        audit = AuditLog.objects.get(action="assessments.exam.reviewed", entity_id=str(self.attempt.pk))
        self.assertEqual(audit.actor_id, self.reviewer.pk)
        self.assertNotIn("Private descriptive response", str(audit.after_data))
        self.assertEqual(self.finalize().status_code, 409)
        self.assertEqual(AuditLog.objects.filter(action="assessments.exam.reviewed", entity_id=str(self.attempt.pk)).count(), 1)
        self.assertFalse(self.request(ExaminationReviewListView, user=self.reviewer).data["results"])
        self.assertEqual(self.request(ExaminationReviewListView, user=self.reviewer, query={"status": "recorded"}).data["count"], 1)

    def test_missing_duplicate_foreign_and_invalid_grades_do_not_write(self):
        valid = self.grades()
        behavior_id = self.attempt.answers.get(assessment_question=self.behaviour).pk
        cases = [[], valid[:1], valid + valid[:1],
                 valid + [{"answer_id": behavior_id, "marks": "1.00"}],
                 [{**row, "marks": "NaN"} for row in valid],
                 [{**row, "marks": "0.001"} for row in valid],
                 [{**valid[0], "answer_id": 999999}, valid[1]],
                 [valid[0], {**valid[1], "marks": "2.00"}],
                 [{**row, "remarks": "x" * 4001} for row in valid]]
        for grades in cases:
            with self.subTest(grades=grades):
                self.assertEqual(self.finalize(grades).status_code, 400)
                self.assertFalse(self.attempt.answers.filter(reviewed_at__isnull=False).exists())
                self.assertFalse(AuditLog.objects.filter(action="assessments.exam.reviewed").exists())
        self.assertEqual(self.finalize([{**row, "marks": "0.00"} for row in valid]).status_code, 200)
        self.assignment.refresh_from_db()
        self.assertNotEqual(self.assignment.status, "COMPLETED")

    def test_client_outcome_fields_are_rejected(self):
        response = self.request(ExaminationReviewFinalizeView, user=self.reviewer, pk=self.attempt.pk,
                                payload={"grades": self.grades(), "passed": True, "score_points": "999"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.attempt.answers.filter(reviewed_at__isnull=False).exists())

    def test_audit_failure_rolls_back_grades_and_completion(self):
        with patch("assessments.exam_services.record_event", side_effect=RuntimeError("Audit unavailable")):
            with self.assertRaises(RuntimeError):
                self.finalize()
        self.attempt.refresh_from_db()
        self.assignment.refresh_from_db()
        self.assertEqual(self.attempt.status, "PENDING_REVIEW")
        self.assertFalse(self.attempt.answers.filter(reviewed_at__isnull=False).exists())
        self.assertNotEqual(self.assignment.status, "COMPLETED")

    def test_objective_error_cannot_be_overridden_by_full_descriptive_marks(self):
        self.assertEqual(self.finalize(self.grades("0.00")).status_code, 200)
        self.attempt, _ = self.start()
        self.submit(wrong=True)
        response = self.finalize()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["passed"])
        self.assertEqual(Decimal(response.data["score_points"]), Decimal("2.00"))
        self.assignment.refresh_from_db()
        self.assertEqual(assignment_certificate_status(self.assignment)["status"], "not_eligible")

    def test_publication_still_rejects_changes(self):
        self.version.title = "Tampered"
        with self.assertRaises(ValidationError):
            self.version.save()
