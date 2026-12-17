"""Focused P03 authorization, qualification and concurrent feedback regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.http import Http404
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from audit.models import AuditLog
from audit.services import AuditWriteError
from training.builder_services import BuilderPermissionError, clone_published_version_to_draft
from config.role_requirement_test_config import ENGINE, require_verified_database
from organization.models import Department, Employee, JobRole
from training.delivery_models import PracticalChecklistCriterion, TrainingFeedbackQuestion, TrainingFeedbackSubmission
from training.delivery_services import (
    calendar_events, feedback_questions, save_version_question, session_conflicts, submit_training_feedback,
    visible_feedback,
)
from training.models import Training, TrainingAssignment, TrainingVersion
from training.physical_services import (
    add_physical_participant, create_physical_session, record_physical_attendance, save_practical_evaluation,
)


def delivery_setup(*, practical=False, feedback=False):
    users = get_user_model().objects
    operator = users.create_user(username="delivery-operator", is_superuser=True)
    learner = users.create_user(username="delivery-learner")
    department = Department.objects.create(code="P03", name="Delivery")
    role = JobRole.objects.create(code="P03", name="Operator")
    employee = Employee.objects.create(
        employee_code="P03", display_name="Learner", department=department,
        job_role=role, user=learner, date_joined=timezone.localdate(),
    )
    training = Training.objects.create(code="P03", catalog_title="Physical learning", created_by=operator)
    version = TrainingVersion.objects.create(
        training=training, version_number=1, title="Physical learning", created_by=operator, delivery_type="PHYSICAL",
        physical_delivery_notes="Bring protection.", attendance_required=True,
        practical_evaluation_criteria="Demonstrate the activity." if practical else "",
        practical_maximum_marks=Decimal(20) if practical else None,
        practical_passing_marks=Decimal(12) if practical else None,
    )
    criterion = None
    question = None
    if practical:
        criterion = PracticalChecklistCriterion.objects.create(
            training_version=version, position=1, prompt="Secured the guard", kind="COMPLETION", required=True,
        )
    if feedback:
        question = TrainingFeedbackQuestion.objects.create(
            training_version=version, position=1, prompt="How useful was the session?", kind="RATING",
            maximum_rating=5, required=True,
        )
    version.status = version.Status.PUBLISHED
    version.published_at = timezone.now()
    version.published_by = operator
    version.save()
    assignment = TrainingAssignment.objects.create(
        training_version=version, employee=employee, assigned_by=operator,
        department_at_assignment=department, job_role_at_assignment=role,
    )
    scheduled_at = timezone.now() - timedelta(hours=1)
    session = create_physical_session(
        operator, version.pk, trainer_id=operator.pk, location="Training area",
        scheduled_at=scheduled_at, ends_at=scheduled_at + timedelta(hours=2),
    )
    participant = add_physical_participant(operator, session.pk, assignment_id=assignment.pk)
    return operator, learner, assignment, session, participant, criterion, question


class DeliveryWorkflowTests(TestCase):
    def test_authorized_draft_clone_preserves_delivery_requirements_without_sharing_rows(self):
        operator, learner, assignment, session, participant, criterion, question = delivery_setup(practical=True, feedback=True)
        source_id = assignment.training_version_id
        with self.assertRaises(BuilderPermissionError):
            clone_published_version_to_draft(learner, source_id)
        self.assertFalse(TrainingVersion.objects.filter(training=assignment.training_version.training, status="DRAFT").exists())

        author = get_user_model().objects.create_user(username="delivery-revision-author")
        author.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="training",
            codename__in=("add_trainingversion", "view_trainingversion"),
        ))
        client = Client()
        client.force_login(author)
        clone_response = client.post(reverse("training:builder-version-clone", args=[source_id]))
        draft = TrainingVersion.objects.get(
            training=assignment.training_version.training, status=TrainingVersion.Status.DRAFT,
        )
        self.assertRedirects(
            clone_response, reverse("training:builder-version", args=[draft.pk]),
            fetch_redirect_response=False,
        )

        copied_criterion = draft.practical_checklist.get()
        copied_question = draft.feedback_questions.get()
        self.assertNotEqual(copied_criterion.pk, criterion.pk)
        self.assertNotEqual(copied_question.pk, question.pk)
        self.assertTrue(copied_criterion.required)
        self.assertEqual(copied_criterion.kind, criterion.kind)
        self.assertEqual(copied_question.maximum_rating, question.maximum_rating)
        self.assertEqual(copied_criterion.prompt, criterion.prompt)
        self.assertEqual(copied_question.prompt, question.prompt)
        for mode, copied in (("checklists", copied_criterion), ("feedback", copied_question)):
            with self.subTest(mode=mode):
                with self.assertRaises(PermissionDenied):
                    save_version_question(author, mode=mode, version_id=draft.pk, question_id=copied.pk,
                                          prompt="Unauthorized change")
                with self.assertRaises(PermissionDenied):
                    save_version_question(author, mode=mode, version_id=draft.pk, prompt="Unauthorized addition")
        self.assertEqual(client.post(reverse(
            "delivery:question-create", args=["feedback"],
        ), {"training_version": draft.pk}).status_code, 403)
        self.assertEqual(client.post(reverse(
            "delivery:question-edit", args=["checklists", copied_criterion.pk],
        ), {"prompt": "Unauthorized direct POST"}).status_code, 403)

        save_version_question(operator, mode="checklists", version_id=draft.pk,
                              question_id=copied_criterion.pk, prompt="Draft-specific change")
        criterion.refresh_from_db()
        copied_criterion.refresh_from_db()
        self.assertNotEqual(criterion.prompt, copied_criterion.prompt)
        assignment.refresh_from_db()
        session.refresh_from_db()
        participant.refresh_from_db()
        self.assertEqual(assignment.training_version_id, source_id)
        self.assertEqual(session.training_version_id, source_id)
        self.assertEqual(participant.assignment_id, assignment.pk)

    def test_high_marks_cannot_override_mandatory_checklist(self):
        operator, _, assignment, _, participant, criterion, _ = delivery_setup(practical=True)
        with self.assertRaises(ValidationError):
            save_practical_evaluation(operator, participant.pk, marks_obtained=Decimal(19), finalize=True)
        record_physical_attendance(operator, participant.pk, attendance="PRESENT")
        evidence = save_practical_evaluation(
            operator, participant.pk, marks_obtained=Decimal(19), finalize=True,
            checklist_answers={str(criterion.pk): False},
        )
        assignment.refresh_from_db()
        self.assertFalse(evidence.passed)
        self.assertNotEqual(assignment.status, assignment.Status.COMPLETED)
        with self.assertRaises(ValidationError):
            save_practical_evaluation(
                operator, participant.pk, marks_obtained=Decimal(19), finalize=True,
                checklist_answers={str(criterion.pk): True},
            )
        criterion.prompt = "Retroactive replacement"
        with self.assertRaises(ValidationError):
            criterion.save()

    def test_calendar_uses_participation_scope_and_warns_without_blocking_schedule(self):
        operator, learner, assignment, session, _, _, _ = delivery_setup()
        overlapping = create_physical_session(
            operator, session.training_version_id, trainer_id=operator.pk, location="Another training area",
            scheduled_at=session.scheduled_at + timedelta(minutes=15),
            ends_at=session.ends_at + timedelta(minutes=15),
        )
        day = timezone.localtime(session.scheduled_at).date()
        own = calendar_events(learner, start=day, end=day)["events"]
        self.assertEqual([(event["kind"], event["id"]) for event in own], [("session", session.pk)])
        self.assertNotIn("employee_id", own[0])
        self.assertEqual(session_conflicts(overlapping), 1)
        outsider = get_user_model().objects.create_user(username="delivery-outsider")
        self.assertEqual(calendar_events(outsider, start=day, end=day)["events"], [])
        with self.assertRaises(ValidationError):
            calendar_events(learner, start=day, end=day + timedelta(days=93))

    def test_calendar_uses_only_approved_hindi_title_for_visible_training(self):
        _, learner, _, session, _, _, _ = delivery_setup()
        day = timezone.localtime(session.scheduled_at).date()
        with override("hi"), patch(
            "training.delivery_services.approved_hindi_content", return_value={"version.title": "Approved title"},
        ):
            events = calendar_events(learner, start=day, end=day)["events"]
        self.assertEqual(events[0]["title"], "Approved title")
        self.assertNotIn("_version", events[0])

    def test_feedback_is_owner_only_immutable_and_audit_atomic(self):
        operator, learner, assignment, _, participant, _, question = delivery_setup(feedback=True)
        data = {str(question.pk): 4}
        with self.assertRaises(Http404):
            submit_training_feedback(learner, assignment.pk, answers=data)
        record_physical_attendance(operator, participant.pk, attendance="PRESENT")
        with self.assertRaises(Http404):
            feedback_questions(operator, assignment.pk)
        with self.assertRaises(PermissionDenied):
            visible_feedback(learner)
        with patch("training.delivery_services.record_event", side_effect=AuditWriteError):
            with self.assertRaises(AuditWriteError):
                submit_training_feedback(learner, assignment.pk, answers=data)
        self.assertFalse(TrainingFeedbackSubmission.objects.filter(assignment=assignment).exists())
        first = submit_training_feedback(learner, assignment.pk, answers=data)
        retry = submit_training_feedback(learner, assignment.pk, answers=data)
        self.assertEqual(first.pk, retry.pk)
        with self.assertRaises(ValidationError):
            submit_training_feedback(learner, assignment.pk, answers={str(question.pk): 2})
        self.assertEqual(visible_feedback(operator).get(assignment=assignment).answers, data)


@skipUnless(
    settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE and hasattr(settings, "INTEGRATION_TEST_CONFIG"),
    "Requires the explicitly approved guarded MySQL integration profile.",
)
class FeedbackConcurrencyTests(TransactionTestCase):
    def test_duplicate_feedback_is_atomic_across_two_connections(self):
        require_verified_database(connection, settings)
        operator, learner, assignment, _, participant, _, question = delivery_setup(feedback=True)
        record_physical_attendance(operator, participant.pk, attendance="PRESENT")
        barrier = Barrier(2)
        data = {str(question.pk): 3}

        def submit():
            close_old_connections()
            try:
                require_verified_database(connection, settings)
                current = get_user_model().objects.get(pk=learner.pk)
                barrier.wait(timeout=10)
                return submit_training_feedback(current, assignment.pk, answers=data).pk
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = [executor.submit(submit) for _ in range(2)]
            self.assertEqual(first.result(timeout=20), second.result(timeout=20))
        self.assertEqual(TrainingFeedbackSubmission.objects.filter(assignment=assignment).count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="training.feedback.submitted").count(), 1)
