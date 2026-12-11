import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from assessments.models import Assessment, AssessmentAttempt, AssessmentQuestion, Question, QuestionRevision
from certifications.models import Certificate
from config.model_test_utils import CurriculumTestCase
from training.models import Lesson, LessonProgress, Module, TrainingAssignment, TrainingVersion


class RevisedExamWebsiteTests(CurriculumTestCase):
    def setUp(self):
        self.client.force_login(self.employee_user)
        self.version = self.new_version()
        module = Module.objects.create(training_version=self.version, title="Instructions", position=1)
        lesson = Lesson.objects.create(
            module=module, title="Read the directions", position=1, content_type=Lesson.ContentType.TEXT, body="Safety rules.",
        )
        self.assessment = Assessment.objects.create(
            training_version=self.version, kind=Assessment.Kind.FINAL, title="Revised final",
            time_limit_minutes=10, pass_percentage=Decimal("100"), max_attempts=2,
            shuffle_questions=True, shuffle_options=True,
        )
        self.objective = AssessmentQuestion.objects.create(
            assessment=self.assessment, question_revision=self.revision, position=1, points=1,
        )
        question = Question.objects.create(code="REVISED-WEB-WRITTEN", created_by=self.user)
        written = QuestionRevision.objects.create(
            question=question, revision_number=1, question_type=QuestionRevision.QuestionType.DESCRIPTIVE,
            prompt="Describe the safety check.", created_by=self.user,
        )
        written.status, written.frozen_at = QuestionRevision.Status.FROZEN, timezone.now()
        written.save()
        self.descriptive = AssessmentQuestion.objects.create(
            assessment=self.assessment, question_revision=written, position=2, points=2,
            evaluation_criteria="Private evaluation criteria.", minimum_passing_points=1,
        )
        self.version.status, self.version.published_at, self.version.published_by = "PUBLISHED", timezone.now(), self.user
        self.version.save()
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.version, assigned_by=self.user,
            department_at_assignment=self.department, job_role_at_assignment=self.role,
        )
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=self.assignment, lesson=lesson, started_at=now, last_accessed_at=now, completed_at=now,
        )
        self.start_url = reverse("assessments:attempt-start", args=(self.assignment.pk, self.assessment.pk))
        self.overview_url = reverse("assessments:learner-overview", args=(self.assignment.pk, self.assessment.pk))

    def begin(self):
        response = self.client.post(self.start_url)
        self.attempt = AssessmentAttempt.objects.get(assignment=self.assignment)
        self.detail_url = reverse("assessments:attempt-detail", args=(self.attempt.pk,))
        self.state_url = reverse("assessments:exam-state", args=(self.attempt.pk,))
        self.submit_url = reverse("assessments:attempt-submit", args=(self.attempt.pk,))
        self.assertRedirects(response, self.detail_url, fetch_redirect_response=False)

    def save(self, revision, answers):
        return self.client.post(self.state_url, {"revision": revision, "answers": answers}, content_type="application/json")

    def test_resume_restores_order_and_answers_without_revealing_review_data(self):
        self.begin()
        state = self.client.get(self.state_url).json()
        answers = {str(self.objective.pk): self.correct_option.pk, str(self.descriptive.pk): "Kept for review."}
        self.assertEqual(self.save(state["response_version"], answers).status_code, 200)

        self.assertRedirects(self.client.post(self.start_url), self.detail_url, fetch_redirect_response=False)
        resumed = self.client.get(self.detail_url)
        self.assertContains(resumed, "Kept for review.")
        self.assertNotContains(resumed, "Private evaluation criteria.")
        self.assertNotContains(resumed, '"is_correct"')
        self.assertIn("no-store", resumed.headers["Cache-Control"])
        self.assertEqual(resumed.context["state"]["questions"], state["questions"])
        self.assertEqual(resumed.context["state"]["saved_answers"], answers)
        self.assertEqual(AssessmentAttempt.objects.filter(assignment=self.assignment).count(), 1)

    def test_stale_answers_and_legacy_submit_cannot_overwrite_saved_exam(self):
        self.begin()
        revision = self.client.get(self.state_url).json()["response_version"]
        original = {str(self.objective.pk): self.correct_option.pk}
        self.assertEqual(self.save(revision, original).status_code, 200)
        self.assertEqual(self.save(revision, {str(self.objective.pk): self.wrong_option.pk}).status_code, 409)
        legacy = self.client.post(self.submit_url, {f"answer_{self.objective.pk}": self.wrong_option.pk})
        self.assertEqual(legacy.status_code, 400)
        self.assertEqual(self.client.get(self.state_url).json()["saved_answers"], original)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.employee_user)
        forbidden = csrf_client.post(self.state_url, json.dumps({"revision": 1, "answers": {}}), content_type="application/json")
        self.assertEqual(forbidden.status_code, 403)

    def test_expiry_evaluation_and_learner_result_use_authoritative_saved_answers(self):
        self.begin()
        revision = self.client.get(self.state_url).json()["response_version"]
        answers = {str(self.objective.pk): self.correct_option.pk, str(self.descriptive.pk): "Saved written response."}
        self.assertEqual(self.save(revision, answers).status_code, 200)
        with patch("assessments.exam_services.timezone.now", return_value=self.attempt.deadline_at):
            self.assertContains(self.client.get(self.overview_url), "pending evaluation")
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.status, AssessmentAttempt.Status.PENDING_REVIEW)
        self.assertFalse(Certificate.objects.filter(assignment=self.assignment).exists())
        self.assertContains(self.client.get(self.detail_url), "server submitted your saved answers")
        review_url = reverse("assessments:exam-review", args=(self.attempt.pk,))
        self.assertEqual(self.client.get(review_url).status_code, 403)

        reviewer = get_user_model().objects.create_superuser(username="a7-website-reviewer")
        self.client.force_login(reviewer)
        self.assertEqual(self.client.get(self.state_url).status_code, 404)
        self.assertContains(self.client.get(review_url), "Saved written response.")
        answer = self.attempt.answers.get(assessment_question=self.descriptive)
        with patch("assessments.exam_services.timezone.now", return_value=self.attempt.deadline_at + timedelta(seconds=1)):
            result = self.client.post(review_url, {f"grade-{answer.pk}-marks": "2", f"grade-{answer.pk}-remarks": "Confirmed."})
        self.assertRedirects(result, review_url, fetch_redirect_response=False)

    def test_behavioral_response_renders_persists_and_is_reviewable_without_affecting_score(self):
        version = TrainingVersion.objects.create(
            training=self.training,
            version_number=self.training.versions.count() + 1,
            title="Behavioral safety",
            created_by=self.user,
        )
        module = Module.objects.create(training_version=version, title="Behavioral instructions", position=1)
        lesson = Lesson.objects.create(
            module=module, title="Read the directions", position=1,
            content_type=Lesson.ContentType.TEXT, body="Follow the safe process.",
        )
        assessment = Assessment.objects.create(
            training_version=version, kind=Assessment.Kind.FINAL, title="Objective and behavioral",
            time_limit_minutes=10, pass_percentage=Decimal("100"), max_attempts=3,
            shuffle_questions=True, shuffle_options=True,
        )
        objective = AssessmentQuestion.objects.create(
            assessment=assessment, question_revision=self.revision, position=1, points=1,
        )
        behavioral_question = Question.objects.create(
            code="REVISED-WEB-BEHAVIORAL", created_by=self.user,
        )
        behavioral_revision = QuestionRevision.objects.create(
            question=behavioral_question,
            revision_number=1,
            question_type=QuestionRevision.QuestionType.BEHAVIORAL,
            prompt="Describe how you would report a hazard.",
            created_by=self.user,
        )
        behavioral_revision.status = QuestionRevision.Status.FROZEN
        behavioral_revision.frozen_at = timezone.now()
        behavioral_revision.save()
        behavioral = AssessmentQuestion.objects.create(
            assessment=assessment, question_revision=behavioral_revision, position=2, points=5,
        )
        version.status = TrainingVersion.Status.PUBLISHED
        version.published_at = timezone.now()
        version.published_by = self.user
        version.save()

        assignment = TrainingAssignment.objects.create(
            employee=self.employee,
            training_version=version,
            assigned_by=self.user,
            department_at_assignment=self.department,
            job_role_at_assignment=self.role,
        )
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=assignment,
            lesson=lesson,
            started_at=now,
            last_accessed_at=now,
            completed_at=now,
        )
        start_url = reverse("assessments:attempt-start", args=(assignment.pk, assessment.pk))
        self.assertEqual(self.client.post(start_url).status_code, 302)
        attempt = AssessmentAttempt.objects.get(assignment=assignment)
        detail_url = reverse("assessments:attempt-detail", args=(attempt.pk,))
        state_url = reverse("assessments:exam-state", args=(attempt.pk,))
        submit_url = reverse("assessments:attempt-submit", args=(attempt.pk,))
        self.assertContains(self.client.get(detail_url), "Describe how you would report a hazard.")

        state = self.client.get(state_url).json()
        answers = {
            str(objective.pk): self.correct_option.pk,
            str(behavioral.pk): "I would secure the area and report the hazard to my supervisor.",
        }
        saved = self.client.post(
            state_url,
            json.dumps({"revision": state["response_version"], "answers": answers}),
            content_type="application/json",
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        submitted = self.client.post(
            submit_url,
            json.dumps({"revision": saved.json()["response_version"]}),
            content_type="application/json",
        )
        self.assertEqual(submitted.status_code, 200, submitted.content)

        attempt.refresh_from_db()
        behavioral_answer = attempt.answers.get(assessment_question=behavioral)
        self.assertEqual(attempt.status, AssessmentAttempt.Status.SUBMITTED)
        self.assertIs(attempt.passed, True)
        self.assertEqual(attempt.score_points, objective.points)
        self.assertEqual(attempt.maximum_points, objective.points)
        self.assertEqual(
            behavioral_answer.response_text,
            answers[str(behavioral.pk)],
        )
        self.assertIsNone(behavioral_answer.points_awarded)
        self.assertIsNone(behavioral_answer.is_correct)
        self.assertContains(self.client.get(detail_url), "Passed")

        review_url = reverse("assessments:exam-review", args=(attempt.pk,))
        unauthorized = get_user_model().objects.create_user(username="behavioral-unprivileged-reviewer")
        self.client.force_login(unauthorized)
        self.assertEqual(self.client.get(review_url).status_code, 403)

        reviewer = get_user_model().objects.create_superuser(username="behavioral-authorized-reviewer")
        self.client.force_login(reviewer)
        reviewer_response = self.client.get(review_url)
        self.assertEqual(reviewer_response.status_code, 200)
        self.assertContains(
            reviewer_response,
            "I would secure the area and report the hazard to my supervisor.",
        )

        self.client.force_login(self.employee_user)
        outcome = self.client.get(self.detail_url)
        self.assertContains(outcome, "Passed")
        self.assertNotContains(outcome, "Private evaluation criteria.")
        self.assertNotContains(outcome, "Saved written response.")
