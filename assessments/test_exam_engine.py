"""Focused A7 exam behavior and guarded MySQL lock races."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Event
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, transaction
from django.http import Http404
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, ngettext, override

from accounts.language_preferences import store_language
from audit.models import AuditLog
from config.role_requirement_test_config import ENGINE, IntegrationConfig, validate_settings
from config.role_requirement_test_runner import require_authorized_connection
from organization.models import Department, Employee, JobRole
from training.models import Lesson, LessonProgress, Module, Training, TrainingAssignment, TrainingVersion

from .exam_services import (
    ExamConflict, _randomize_attempt_orders, attempt_payload, expire_due_attempts, get_attempt,
    save_answers, start_attempt, submit_attempt,
)
from .models import Assessment, AssessmentAttempt, AssessmentQuestion, Question, QuestionOption, QuestionRevision


class ExamFixtures:
    def prepare_exam(self, *, lower_limit=3, final_required=True):
        users = get_user_model().objects
        self.author = users.create_user(username="revised-author")
        self.learner = users.create_user(username="revised-learner")
        self.other = users.create_user(username="revised-other")
        department = Department.objects.create(code="A7", name="Revised exams")
        role = JobRole.objects.create(code="A7", name="Technician")
        self.employee = Employee.objects.create(
            employee_code="A7", display_name="Revised learner", user=self.learner,
            department=department, job_role=role, date_joined=timezone.localdate(),
        )
        training = Training.objects.create(code="A7", catalog_title="Safety", created_by=self.author)
        self.version = TrainingVersion.objects.create(
            training=training, title="Safety", version_number=1, created_by=self.author,
        )
        module = Module.objects.create(training_version=self.version, title="Safety", position=1)
        lesson = Lesson.objects.create(module=module, title="Instructions", body="Read this.",
                                       content_type=Lesson.ContentType.TEXT, position=1)
        self.assessment = Assessment.objects.create(
            training_version=self.version, kind=Assessment.Kind.FINAL, title="Exam",
            time_limit_minutes=10, max_attempts=lower_limit, pass_percentage=Decimal("100"),
            shuffle_questions=True, shuffle_options=True, is_required=final_required,
        )
        self.objective, self.correct, self.wrong = self.question(
            "A7-OBJ", QuestionRevision.QuestionType.MULTIPLE_CHOICE, 1,
        )
        self.behaviour, _, _ = self.question("A7-BEH", QuestionRevision.QuestionType.BEHAVIORAL, 2)
        self.version.status = TrainingVersion.Status.PUBLISHED
        self.version.published_at = timezone.now()
        self.version.published_by = self.author
        self.version.save()
        self.assignment = TrainingAssignment.objects.create(
            employee=self.employee, training_version=self.version, assigned_by=self.author,
            department_at_assignment=department, job_role_at_assignment=role,
        )
        now = timezone.now()
        LessonProgress.objects.create(
            assignment=self.assignment, lesson=lesson, started_at=now, last_accessed_at=now, completed_at=now,
        )

    def question(self, code, kind, position):
        topic = Question.objects.create(code=code, created_by=self.author)
        revision = QuestionRevision.objects.create(
            question=topic, revision_number=1, question_type=kind, prompt=f"Respond to {code}.", created_by=self.author,
        )
        correct = []
        wrong = None
        if kind == QuestionRevision.QuestionType.MULTIPLE_CHOICE:
            for position_option in (1, 2, 3):
                option = QuestionOption.objects.create(
                    question_revision=revision, text=f"Option {position_option}", position=position_option,
                    is_correct=position_option < 3,
                )
                if option.is_correct:
                    correct.append(option.pk)
                else:
                    wrong = option.pk
        revision.status = QuestionRevision.Status.FROZEN
        revision.frozen_at = timezone.now()
        revision.save()
        item = AssessmentQuestion.objects.create(assessment=self.assessment, question_revision=revision, position=position)
        return item, correct, wrong

    def start(self):
        return start_attempt(self.learner, self.assignment.pk, self.assessment.pk)

    def save(self, attempt, revision, answers):
        return save_answers(self.learner, attempt.pk, revision=revision, answers=answers)


class FixedOrderShuffler:
    def __init__(self, transforms):
        self.transforms = list(transforms)
        self.calls = 0

    def shuffle(self, values):
        values[:] = self.transforms[self.calls](list(values))
        self.calls += 1


class AttemptOrderRandomizationTests(SimpleTestCase):
    def test_fixed_shufflers_produce_valid_independent_question_and_option_orders(self):
        question_ids = [11, 22, 33]
        options_by_question = {11: [101, 102, 103], 22: [201, 202]}
        reverse = lambda values: list(reversed(values))
        unchanged = lambda values: list(values)
        first_shuffler = FixedOrderShuffler([reverse, reverse, unchanged])
        second_shuffler = FixedOrderShuffler([unchanged, unchanged, unchanged])

        first = _randomize_attempt_orders(
            question_ids, options_by_question, shuffler=first_shuffler,
        )
        second = _randomize_attempt_orders(
            question_ids, options_by_question, shuffler=second_shuffler,
        )

        self.assertEqual(first, (
            [33, 22, 11],
            {"11": [103, 102, 101], "22": [201, 202]},
        ))
        self.assertEqual(second, (
            [11, 22, 33],
            {"11": [101, 102, 103], "22": [201, 202]},
        ))
        self.assertCountEqual(first[0], question_ids)
        for question_id, option_ids in options_by_question.items():
            self.assertCountEqual(first[1][str(question_id)], option_ids)
            self.assertCountEqual(second[1][str(question_id)], option_ids)


class RevisedExamPublicationTests(ExamFixtures, TestCase):
    def test_optional_final_draft_cannot_publish_until_final_is_required(self):
        # Wrap in atomic so failed optional-FINAL fixture creation rolls back before preparing v1.
        with transaction.atomic():
            with self.assertRaisesMessage(ValidationError, "assessment_kind_scope"):
                self.prepare_exam(final_required=False)
            transaction.set_rollback(True)
        self.assertFalse(Assessment.objects.filter(kind=Assessment.Kind.FINAL, is_required=False).exists())

        self.prepare_exam(final_required=True)
        draft = TrainingVersion.objects.create(
            training=self.version.training, title="Draft v2", version_number=2, created_by=self.author,
        )
        draft_module = Module.objects.create(training_version=draft, title="Draft module", position=1)
        Lesson.objects.create(
            module=draft_module, title="Draft text", position=1,
            content_type=Lesson.ContentType.TEXT, body="Read carefully.",
        )
        optional_final = Assessment(
            training_version=draft, kind=Assessment.Kind.FINAL, title="Draft Exam",
            time_limit_minutes=10, max_attempts=3, pass_percentage=Decimal("100"),
            shuffle_questions=True, shuffle_options=True, is_required=False,
        )
        with self.assertRaisesMessage(ValidationError, "assessment_kind_scope"):
            optional_final.validate_for_publication(advanced=True)
        draft.refresh_from_db()
        self.assertEqual(draft.status, TrainingVersion.Status.DRAFT)

        draft_final = Assessment.objects.create(
            training_version=draft, kind=Assessment.Kind.FINAL, title="Draft Exam",
            time_limit_minutes=10, max_attempts=3, pass_percentage=Decimal("100"),
            shuffle_questions=True, shuffle_options=True, is_required=True,
        )
        AssessmentQuestion.objects.create(
            assessment=draft_final, question_revision=self.objective.question_revision, position=1,
        )
        draft.status = TrainingVersion.Status.PUBLISHED
        draft.published_at = timezone.now()
        draft.published_by = self.author
        draft.save()
        draft.refresh_from_db()
        self.assertEqual(draft.status, TrainingVersion.Status.PUBLISHED)
        self.assertTrue(draft.revised_final)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, TrainingVersion.Status.PUBLISHED)
        self.assertTrue(self.version.revised_final)


class RevisedExamEngineTests(ExamFixtures, TestCase):
    def setUp(self):
        self.prepare_exam()

    def test_learner_overview_localizes_rules_and_duration_for_hindi_preference(self):
        store_language(self.learner, "hi")
        self.client.force_login(self.learner)
        response = self.client.get(reverse("assessments:learner-overview", args=[
            self.assignment.pk, self.assessment.pk,
        ]))
        with override("hi"):
            rule = gettext("100% objective accuracy")
            duration = ngettext("%(minutes)s minute", "%(minutes)s minutes", 10) % {"minutes": 10}
        self.assertEqual(response.headers["Content-Language"], "hi")
        self.assertNotEqual(rule, "100% objective accuracy")
        self.assertNotEqual(duration, "10 minutes")
        self.assertContains(response, rule)
        self.assertContains(response, duration)

    def test_partial_multiple_answer_and_behavioural_response_never_pass(self):
        attempt, _ = self.start()
        saved = self.save(attempt, 0, {
            str(self.objective.pk): self.correct[:1],
            str(self.behaviour.pk): "  Discuss the situation with my team.  ",
        })
        closed = submit_attempt(self.learner, attempt.pk, revision=saved.response_version)
        self.assertIs(closed.passed, False)
        self.assertEqual(closed.score_points, Decimal("0"))
        answer = closed.answers.get(assessment_question=self.behaviour)
        self.assertEqual(answer.response_text, "  Discuss the situation with my team.  ")
        self.assertIsNone(answer.is_correct)

    def test_persisted_order_and_answers_survive_retry_and_reject_cross_employee(self):
        attempt, created = self.start()
        self.assertTrue(created)
        first = attempt_payload(attempt)["questions"]
        saved = self.save(attempt, 0, {str(self.objective.pk): self.correct})
        resumed, created = self.start()
        self.assertFalse(created)
        self.assertEqual(resumed.pk, attempt.pk)
        resumed_payload = attempt_payload(resumed)
        self.assertEqual(resumed_payload["questions"], first)
        self.assertEqual(resumed_payload["saved_answers"], {str(self.objective.pk): self.correct})
        self.assertNotIn("is_correct", resumed_payload["questions"][0])
        self.assertEqual(self.save(attempt, 0, saved.saved_answers).response_version, 1)
        with self.assertRaises(ExamConflict):
            self.save(attempt, 0, {str(self.objective.pk): [self.wrong]})
        with self.assertRaises(Http404):
            get_attempt(self.other, attempt.pk)
        with self.assertRaises(ValidationError):
            self.save(attempt, 1, {str(self.behaviour.pk): self.wrong})

    def test_deadline_ignores_new_answers_and_grades_only_the_accepted_snapshot(self):
        attempt, _ = self.start()
        with patch("assessments.exam_services.timezone.now", return_value=attempt.deadline_at - timedelta(microseconds=1)):
            self.save(attempt, 0, {str(self.objective.pk): self.correct})
        with patch("assessments.exam_services.timezone.now", return_value=attempt.deadline_at):
            closed = self.save(attempt, 1, {str(self.objective.pk): [self.wrong]})
            self.assertEqual(expire_due_attempts(assignment_id=self.assignment.pk), 0)
        self.assertEqual(closed.status, AssessmentAttempt.Status.EXPIRED)
        self.assertIs(closed.passed, True)
        self.assertEqual(closed.answers.get(assessment_question=self.objective).selected_option_ids, self.correct)

    def test_three_consumed_attempts_block_the_fourth(self):
        for number in range(1, 4):
            attempt, created = self.start()
            self.assertTrue(created)
            self.assertEqual(attempt.attempt_number, number)
            if number == 2:
                with patch("assessments.exam_services.timezone.now", return_value=attempt.deadline_at):
                    result = get_attempt(self.learner, attempt.pk)
            else:
                result = submit_attempt(self.learner, attempt.pk, revision=0)
            self.assertIs(result.passed, False)
        with self.assertRaises(ExamConflict):
            self.start()


class RevisedExamShuffleRegressionTests(ExamFixtures, TestCase):
    def setUp(self):
        self.prepare_exam()

    def test_language_switch_while_resuming_keeps_attempt_language_order_and_scoring(self):
        attempt, created = self.start()
        self.assertTrue(created)
        english_payload = attempt_payload(attempt)
        question_ids = [question["id"] for question in english_payload["questions"]]
        option_ids = {
            question["id"]: [option["id"] for option in question["options"]]
            for question in english_payload["questions"]
        }

        resumed, created = start_attempt(
            self.learner,
            self.assignment.pk,
            self.assessment.pk,
            content_language="hi",
        )

        self.assertFalse(created)
        self.assertEqual(resumed.pk, attempt.pk)
        self.assertEqual(resumed.content_language, "en")
        resumed_payload = attempt_payload(resumed)
        self.assertEqual(
            [question["id"] for question in resumed_payload["questions"]],
            question_ids,
        )
        self.assertEqual(
            {
                question["id"]: [option["id"] for option in question["options"]]
                for question in resumed_payload["questions"]
            },
            option_ids,
        )
        saved = self.save(resumed, resumed.response_version, {
            str(self.objective.pk): self.correct,
        })
        result = submit_attempt(
            self.learner,
            resumed.pk,
            revision=saved.response_version,
        )
        self.assertTrue(result.passed)
        self.assertEqual(result.score_points, self.objective.points)

    def test_shuffled_orders_persist_and_stable_option_ids_score_across_new_attempts(self):
        original_question_order = list(
            self.assessment.questions.order_by("position").values_list("pk", flat=True)
        )
        original_option_order = list(
            self.objective.question_revision.options.order_by("position").values_list("pk", flat=True)
        )
        reverse = lambda values: list(reversed(values))
        unchanged = lambda values: list(values)
        first_shuffler = FixedOrderShuffler([reverse, reverse, unchanged])
        second_shuffler = FixedOrderShuffler([unchanged, reverse, unchanged])

        with patch(
            "assessments.exam_services.SystemRandom",
            side_effect=[first_shuffler, second_shuffler],
        ) as randomizer:
            first, created = self.start()
            self.assertTrue(created)
            self.assertEqual(first.attempt_number, 1)
            self.assertEqual(first.question_order, list(reversed(original_question_order)))
            first_payload = attempt_payload(first)
            first_questions = first_payload["questions"]
            self.assertEqual(
                [option["id"] for question in first_questions for option in question["options"]],
                list(reversed(original_option_order)),
            )

            resumed, created = self.start()
            self.assertFalse(created)
            self.assertEqual(resumed.pk, first.pk)
            self.assertEqual(attempt_payload(resumed)["questions"], first_questions)
            self.assertEqual(randomizer.call_count, 1)
            self.assertEqual(
                first.deadline_at - first.started_at,
                timedelta(minutes=self.assessment.time_limit_minutes),
            )
            failed = submit_attempt(self.learner, first.pk, revision=0)
            self.assertFalse(failed.passed)

            second, created = self.start()
            self.assertTrue(created)
            self.assertEqual(second.attempt_number, 2)
            self.assertEqual(second.question_order, original_question_order)
            second_payload = attempt_payload(second)
            questions_by_id = {question["id"]: question for question in second_payload["questions"]}
            objective_options = questions_by_id[self.objective.pk]["options"]
            self.assertEqual(
                [option["id"] for option in objective_options],
                list(reversed(original_option_order)),
            )
            self.assertEqual(
                second.deadline_at - second.started_at,
                timedelta(minutes=self.assessment.time_limit_minutes),
            )
            self.assertEqual(self.assessment.max_attempts, 3)

            saved = self.save(second, second_payload["response_version"], {
                str(self.objective.pk): self.correct,
            })
            passed = submit_attempt(self.learner, second.pk, revision=saved.response_version)

        self.assertTrue(passed.passed)
        self.assertEqual(passed.score_points, self.objective.points)
        self.assertEqual(randomizer.call_count, 2)


@skipUnless(
    settings.DATABASES.get("default", {}).get("ENGINE") == ENGINE
    and hasattr(settings, "INTEGRATION_TEST_CONFIG"),
    "Requires the isolated guarded MySQL profile.",
)
class RevisedExamConcurrencyTests(ExamFixtures, TransactionTestCase):
    @classmethod
    def _pre_setup(cls):
        if type(validate_settings(settings)) is not IntegrationConfig:
            raise RuntimeError("These tests require the guarded integration profile.")
        require_authorized_connection(connection)
        super()._pre_setup()

    def setUp(self):
        self.prepare_exam()

    def race(self, first, second):
        first_ready, second_at_lock, release = Event(), Event(), Event()
        employee_table = connection.ops.quote_name(Employee._meta.db_table)

        def observe(execute, sql, params, many, context):
            if employee_table in sql and "FOR UPDATE" in sql.upper():
                second_at_lock.set()
            return execute(sql, params, many, context)

        def worker(operation, hold):
            close_old_connections()
            try:
                require_authorized_connection(connection)
                with connection.cursor() as cursor:
                    cursor.execute("SET SESSION innodb_lock_wait_timeout = 8")
                if not hold:
                    with connection.execute_wrapper(observe):
                        return operation()
                with transaction.atomic():
                    Employee.objects.select_for_update().get(pk=self.employee.pk)
                    outcome = operation()
                    first_ready.set()
                    if not release.wait(10):
                        raise AssertionError("The first exam operation was not released.")
                    return outcome
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            first_result = executor.submit(worker, first, True)
            try:
                self.assertTrue(first_ready.wait(10))
                second_result = executor.submit(worker, second, False)
                self.assertTrue(second_at_lock.wait(10))
            finally:
                release.set()
            return first_result.result(timeout=12), second_result.result(timeout=12)

    def test_simultaneous_start_and_resume_share_one_attempt(self):
        first, second = self.race(self.start, self.start)
        self.assertEqual(first[0].pk, second[0].pk)
        self.assertTrue(first[1])
        self.assertFalse(second[1])
        self.assertEqual(self.assignment.attempts.count(), 1)

    def test_expiry_and_submission_grade_once_at_the_boundary(self):
        attempt, _ = self.start()
        with patch("assessments.exam_services.timezone.now", return_value=attempt.deadline_at):
            expired, submitted = self.race(
                lambda: expire_due_attempts(assignment_id=self.assignment.pk),
                lambda: submit_attempt(self.learner, attempt.pk, revision=0),
            )
        self.assertEqual(expired, 1)
        self.assertEqual(submitted.status, AssessmentAttempt.Status.EXPIRED)
        self.assertEqual(attempt.answers.count(), 2)
        self.assertEqual(AuditLog.objects.filter(action="assessments.exam.finalized").count(), 1)
