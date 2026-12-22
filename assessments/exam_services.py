"""Server-owned examination lifecycle for revised final assessments."""

from datetime import timedelta
from decimal import Decimal, InvalidOperation
from random import SystemRandom

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission, share_locked_first
from accounts.website_access import website_account_is_eligible
from audit.services import record_event
from organization.models import Employee
from organization.scopes import employee_scope
from training.completion import reconcile_assignment
from training.localization import ENGLISH_EXAM_INSTRUCTIONS, approved_hindi_content
from training.models import TrainingAssignment, TrainingVersion
from training.progression import ModuleProgression

from .models import (
    MAX_RESPONSE_LENGTH,
    OBJECTIVE_TYPES,
    WRITTEN_TYPES,
    Assessment,
    AssessmentAttempt,
    AttemptAnswer,
    revised_result,
)

EVALUATE_DESCRIPTIVE = "assessments.evaluate_descriptive"
EVALUATE_COMPANY_EXAMS = "assessments.evaluate_company_exams"
OPEN_ASSIGNMENTS = (TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS)
PUBLISHED_VERSIONS = (TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED)


class ExamConflict(ValidationError):
    """The operation is blocked by a newer answer revision or closed state."""


def _assignment_locked(assignment_id, *, owner=None):
    references = TrainingAssignment.objects.filter(pk=assignment_id)
    if owner is not None:
        references = references.filter(employee__user_id=owner.pk, employee__is_active=True)
    reference = references.values("employee_id", "training_version_id").first()
    if reference is None:
        raise Http404
    employee = Employee.objects.select_for_update().get(pk=reference["employee_id"])
    version = TrainingVersion.objects.select_for_update().get(pk=reference["training_version_id"])
    assignment = TrainingAssignment.objects.select_for_update().get(pk=assignment_id)
    if owner is not None and (not employee.is_active or employee.user_id != owner.pk):
        raise Http404
    assignment.employee = employee
    assignment.training_version = version
    return assignment


def _owner_user(actor):
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    if share_locked_first(get_user_model().objects.filter(pk=actor.pk, is_active=True)) is None:
        raise PermissionDenied


def _eligible(assignment):
    return (
        assignment.employee.is_active
        and assignment.status in OPEN_ASSIGNMENTS
        and assignment.training_version.status in PUBLISHED_VERSIONS
    )


def _require_progression(assignment, assessment):
    reason = ModuleProgression.for_assignment(assignment).assessment_reason(assessment)
    if reason:
        raise ExamConflict(_(reason))


def _locked_attempt(attempt_id, *, owner=None):
    references = AssessmentAttempt.objects.filter(
        pk=attempt_id, assessment__kind=Assessment.Kind.FINAL, assessment__training_version__revised_final=True,
    )
    if owner is not None:
        if not owner.is_authenticated or not owner.is_active:
            raise PermissionDenied
        references = references.filter(assignment__employee__user_id=owner.pk, assignment__employee__is_active=True)
    assignment_id = references.values_list("assignment_id", flat=True).first()
    if assignment_id is None:
        raise Http404
    assignment = _assignment_locked(assignment_id, owner=owner)
    attempt = AssessmentAttempt.objects.select_for_update().get(pk=attempt_id)
    attempt.assignment = assignment
    if owner is not None:
        _owner_user(owner)
    return attempt


def _questions(assessment):
    return {
        question.pk: question
        for question in assessment.questions.select_related("question_revision").prefetch_related("question_revision__options")
    }


def _hindi_exam_content(assessment, questions):
    content = approved_hindi_content(assessment.training_version)
    if not content:
        return None
    keys = {f"assessment.{assessment.pk}.title", f"assessment.{assessment.pk}.instructions"}
    for question in questions:
        keys.add(f"question.{question.pk}.prompt")
        keys.update(f"option.{option.pk}.text" for option in question.question_revision.options.all())
    return content if all(isinstance(content.get(key), str) and content[key].strip() for key in keys) else None


def _randomize_attempt_orders(question_ids, options_by_question, *, shuffler=None):
    randomizer = SystemRandom() if shuffler is None else shuffler
    question_order = list(question_ids)
    randomizer.shuffle(question_order)
    option_order = {}
    for question_id, option_ids in options_by_question.items():
        shuffled_options = list(option_ids)
        randomizer.shuffle(shuffled_options)
        option_order[str(question_id)] = shuffled_options
    return question_order, option_order


@transaction.atomic
def start_attempt(actor, assignment_id, assessment_id, *, content_language="en"):
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    assignment = _assignment_locked(assignment_id, owner=actor)
    assessment = Assessment.objects.filter(
        pk=assessment_id, training_version_id=assignment.training_version_id, kind=Assessment.Kind.FINAL,
    ).first()
    if assessment is None or not assignment.training_version.revised_final:
        raise Http404
    assessment.training_version = assignment.training_version
    attempts = AssessmentAttempt.objects.filter(assignment=assignment, assessment=assessment)
    ongoing = attempts.select_for_update().filter(status=AssessmentAttempt.Status.IN_PROGRESS).first()
    _owner_user(actor)
    if ongoing:
        ongoing.assignment = assignment
        if not _settle_locked(ongoing, actor=actor):
            _require_progression(assignment, assessment)
        return ongoing, False
    if not _eligible(assignment):
        raise ExamConflict(_("This assignment no longer accepts examination attempts."))
    if attempts.filter(status=AssessmentAttempt.Status.PENDING_REVIEW).exists():
        raise ExamConflict(_("Your previous attempt is pending evaluation."))
    if attempts.filter(passed=True).exists():
        raise ExamConflict(_("You have already passed this examination."))
    attempt_number = attempts.count() + 1
    if attempt_number > assessment.attempt_limit:
        raise ExamConflict(_("The examination attempt limit has been reached."))
    _require_progression(assignment, assessment)

    if content_language not in ("en", "hi"):
        raise ExamConflict(_("Select English or Hindi for this examination."))
    questions = _questions(assessment)
    if content_language == "hi" and _hindi_exam_content(assessment, questions.values()) is None:
        raise ExamConflict(_("Hindi is unavailable for this examination. Select English to continue."))
    options_by_question = {
        question_id: [option.pk for option in question.question_revision.options.all()]
        for question_id, question in questions.items()
    }
    question_order, option_order = _randomize_attempt_orders(tuple(questions), options_by_question)
    now = timezone.now()
    attempt = AssessmentAttempt.objects.create(
        assignment=assignment,
        assessment=assessment,
        attempt_number=attempt_number,
        question_order=question_order,
        option_order=option_order,
        content_language=content_language,
        started_at=now,
        deadline_at=now + timedelta(minutes=assessment.time_limit_minutes),
        maximum_points=sum(
            (question.points for question in questions.values() if question.question_revision.question_type != "BEHAVIORAL"),
            Decimal(0),
        ),
        pass_percentage_snapshot=assessment.pass_percentage,
    )
    if assignment.status == TrainingAssignment.Status.ASSIGNED:
        assignment.status = TrainingAssignment.Status.IN_PROGRESS
        assignment.started_at = assignment.started_at or now
        assignment.save()
    record_event(actor, "assessments.attempt.started", attempt, after={"attempt_number": attempt_number})
    return attempt, True


def _normalize_answers(attempt, answers):
    if not isinstance(answers, dict) or len(answers) > len(attempt.question_order):
        raise ValidationError(_("Save answers as an object keyed by presented question ID."))
    questions = _questions(attempt.assessment)
    normalized = {}
    for key, value in answers.items():
        if type(key) is not str or key not in attempt.option_order:
            raise ValidationError(_("An answer refers to a question outside this attempt."))
        if value is None:
            continue
        question = questions[int(key)]
        question_type = question.question_revision.question_type
        allowed = set(attempt.option_order[key])
        if question_type == "MULTIPLE_CHOICE":
            if not isinstance(value, list) or len(value) > len(allowed) or any(
                type(item) is not int or item not in allowed for item in value
            ) or len(set(value)) != len(value):
                raise ValidationError(_("Select distinct options from the presented question."))
            if not value:
                continue
            value = sorted(value)
        elif question_type in OBJECTIVE_TYPES:
            if type(value) is not int or value not in allowed:
                raise ValidationError(_("Select one option from the presented question."))
        elif question_type in WRITTEN_TYPES:
            if type(value) is not str or len(value) > MAX_RESPONSE_LENGTH:
                raise ValidationError(_("Written answers must be at most %(limit)s characters.") % {"limit": MAX_RESPONSE_LENGTH})
            if not value.strip():
                continue
        else:
            raise ValidationError(_("This question type cannot be answered."))
        normalized[key] = value
    return normalized


def _require_revision(revision):
    if type(revision) is not int or revision < 0:
        raise ValidationError(_("Supply the last saved answer revision."))


@transaction.atomic
def get_attempt(actor, attempt_id):
    attempt = _locked_attempt(attempt_id, owner=actor)
    if not _settle_locked(attempt, actor=actor):
        _require_progression(attempt.assignment, attempt.assessment)
    return attempt


@transaction.atomic
def save_answers(actor, attempt_id, *, revision, answers):
    _require_revision(revision)
    attempt = _locked_attempt(attempt_id, owner=actor)
    if _settle_locked(attempt, actor=actor):
        return attempt
    _require_progression(attempt.assignment, attempt.assessment)
    normalized = _normalize_answers(attempt, answers)
    now = timezone.now()
    if _settle_locked(attempt, actor=actor, now=now):
        return attempt
    if revision > attempt.response_version or (
        revision != attempt.response_version and normalized != attempt.saved_answers
    ):
        raise ExamConflict(_("Answers changed on another page or device. Reload the saved attempt."))
    if normalized != attempt.saved_answers:
        attempt.saved_answers = normalized
        attempt.response_version += 1
        attempt.answers_saved_at = now
        attempt.save()
    return attempt


@transaction.atomic
def submit_attempt(actor, attempt_id, *, revision):
    _require_revision(revision)
    attempt = _locked_attempt(attempt_id, owner=actor)
    now = timezone.now()
    if _settle_locked(attempt, actor=actor, now=now):
        return attempt
    if revision != attempt.response_version:
        raise ExamConflict(_("Answers changed on another page or device. Reload before submitting."))
    _require_progression(attempt.assignment, attempt.assessment)
    _finalize_locked(attempt, now=now, actor=actor, reason=attempt.FinalizationReason.SUBMITTED)
    return attempt


def _settle_locked(attempt, *, actor=None, now=None):
    """Return true only when the attempt no longer accepts changes."""
    if attempt.status != attempt.Status.IN_PROGRESS:
        return True
    now = now or timezone.now()
    if not _eligible(attempt.assignment):
        attempt.status = attempt.Status.ABANDONED
        attempt.finalization_reason = attempt.FinalizationReason.UNAVAILABLE
        attempt.submitted_at = now
        attempt.save()
        record_event(actor, "assessments.attempt.abandoned", attempt, after={"reason": attempt.finalization_reason})
        return True
    if now >= attempt.deadline_at:
        _finalize_locked(attempt, now=now, actor=actor, reason=attempt.FinalizationReason.DEADLINE)
        return True
    return False


def _closed_status(attempt):
    return attempt.Status.EXPIRED if attempt.finalization_reason == attempt.FinalizationReason.DEADLINE else attempt.Status.SUBMITTED


def _finalize_locked(attempt, *, now, actor, reason):
    questions = _questions(attempt.assessment)
    rows = []
    for position, question_id in enumerate(attempt.question_order, 1):
        question = questions[question_id]
        revision = question.question_revision
        value = attempt.saved_answers.get(str(question_id))
        ids = value if isinstance(value, list) else [value] if type(value) is int else []
        correct = None
        if revision.question_type in OBJECTIVE_TYPES:
            correct = set(ids) == {option.pk for option in revision.options.all() if option.is_correct}
        rows.append(AttemptAnswer.objects.create(
            attempt=attempt,
            assessment_question=question,
            presented_position=position,
            selected_option_id=ids[0] if len(ids) == 1 else None,
            selected_option_ids=ids,
            response_text=value if isinstance(value, str) else "",
            answered_at=attempt.answers_saved_at if value is not None else None,
            points_possible=question.points,
            points_awarded=None if correct is None else question.points if correct else Decimal(0),
            is_correct=correct,
        ))
    attempt.submitted_at = now
    attempt.finalization_reason = reason
    _write_result(attempt, rows)
    record_event(actor, "assessments.exam.finalized", attempt, after={
        "status": attempt.status,
        "reason": attempt.finalization_reason,
        "passed": attempt.passed,
    })
    _reconcile_pass(attempt, actor)


def _write_result(attempt, rows):
    attempt.score_points, attempt.passed = revised_result(rows)
    attempt.status = attempt.Status.PENDING_REVIEW if attempt.passed is None else _closed_status(attempt)
    attempt.save()


def _reconcile_pass(attempt, actor):
    if attempt.passed:
        reconcile_assignment(attempt.assignment_id, actor=actor)
        attempt.assignment.refresh_from_db()


def attempt_payload(attempt):
    questions = []
    saved = {}
    assessment = attempt.assessment
    active = attempt.status == attempt.Status.IN_PROGRESS
    by_id = _questions(assessment) if active else {}
    translations = None
    if attempt.content_language == "hi":
        translations = _hindi_exam_content(assessment, by_id.values())
        if translations is None:
            # Never render English instructional text into a running Hindi attempt.
            raise Http404
    if active:
        saved = attempt.saved_answers
        for position, question_id in enumerate(attempt.question_order, 1):
            question = by_id[question_id]
            revision = question.question_revision
            options = {option.pk: option for option in revision.options.all()}
            questions.append({
                "id": question_id,
                "position": position,
                "prompt": translations[f"question.{question_id}.prompt"] if translations else revision.prompt,
                "type": revision.question_type,
                "options": [
                    {
                        "id": option_id,
                        "text": translations[f"option.{option_id}.text"] if translations else options[option_id].text,
                        "position": index,
                    }
                    for index, option_id in enumerate(attempt.option_order[str(question_id)], 1)
                ],
            })
    return {
        "id": attempt.pk,
        "response_version": attempt.response_version,
        "saved_answers": saved,
        "server_now": timezone.now().isoformat(),
        "finalization_reason": attempt.finalization_reason,
        "content_language": attempt.content_language,
        "assessment_title": translations[f"assessment.{assessment.pk}.title"] if translations else assessment.title,
        "instructions": (
            translations[f"assessment.{assessment.pk}.instructions"] if translations else ENGLISH_EXAM_INSTRUCTIONS
        ),
        "questions": questions,
    }


def expire_due_attempts(*, assignment_id=None, limit=100):
    """Process up to a bounded batch of due, revised attempts using idempotent transactions."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValidationError(_("Expiry batch limit must be between 1 and 1000."))
    due = AssessmentAttempt.objects.filter(
        status=AssessmentAttempt.Status.IN_PROGRESS, deadline_at__lte=timezone.now(),
        assessment__kind=Assessment.Kind.FINAL, assessment__training_version__revised_final=True,
    )
    if assignment_id is not None:
        due = due.filter(assignment_id=assignment_id)
    ids = list(due.order_by("deadline_at", "pk").values_list("pk", flat=True)[:limit])
    expired = 0
    for attempt_id in ids:
        with transaction.atomic():
            attempt = _locked_attempt(attempt_id)
            if attempt.status == attempt.Status.IN_PROGRESS and _settle_locked(attempt):
                expired += 1
    return expired


def reviewable_attempts(actor):
    attempts = AssessmentAttempt.objects.filter(
        status__in=(
            AssessmentAttempt.Status.PENDING_REVIEW, AssessmentAttempt.Status.SUBMITTED, AssessmentAttempt.Status.EXPIRED,
        ),
        assessment__kind=Assessment.Kind.FINAL,
        assessment__training_version__revised_final=True,
        assessment__questions__question_revision__question_type__in=WRITTEN_TYPES,
    ).distinct()
    if not website_account_is_eligible(actor) or not actor.has_perm(EVALUATE_DESCRIPTIVE):
        return attempts.none()
    attempts = attempts.exclude(assignment__employee__user_id=actor.pk)
    if not actor.has_perm(EVALUATE_COMPANY_EXAMS):
        attempts = attempts.filter(assignment__employee__in=employee_scope(actor))
    return attempts


def _review_grade(answer, grade, reviewer, now):
    if not isinstance(grade, dict) or set(grade) - {"marks", "remarks"} or "marks" not in grade:
        raise ValidationError(_("Enter marks for each descriptive response."))
    try:
        marks = Decimal(str(grade["marks"]))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(_("Enter valid descriptive marks.")) from exc
    if (
        not marks.is_finite() or not 0 <= marks <= answer.points_possible
        or marks != marks.quantize(Decimal("0.01"))
        or (not answer.response_text and marks != 0)
    ):
        raise ValidationError(_("Enter marks within the configured bounds, with zero for unanswered responses."))
    remarks = grade.get("remarks", "")
    if type(remarks) is not str or len(remarks) > MAX_RESPONSE_LENGTH:
        raise ValidationError(_("Evaluation remarks must be at most %(limit)s characters.") % {"limit": MAX_RESPONSE_LENGTH})
    answer.points_awarded = marks
    answer.review_remarks = remarks
    answer.reviewed_at = now
    answer.reviewed_by = reviewer
    answer.save()


@transaction.atomic
def finalize_review(actor, attempt_id, *, grades):
    if not reviewable_attempts(actor).filter(pk=attempt_id).exists():
        raise Http404
    if not actor.has_perm(EVALUATE_COMPANY_EXAMS):
        # This is the ordering used by transfers in the organization service.
        list(Employee.objects.select_for_update().order_by("pk").values_list("pk", flat=True))
    attempt = _locked_attempt(attempt_id)
    using = attempt._state.db
    reviewer = require_lifecycle_permission(actor, EVALUATE_DESCRIPTIVE, using=using)
    if not website_account_is_eligible(reviewer) or attempt.assignment.employee.user_id == reviewer.pk:
        raise PermissionDenied
    if actor.has_perm(EVALUATE_COMPANY_EXAMS):
        require_lifecycle_permission(reviewer, EVALUATE_COMPANY_EXAMS, using=using)
    elif share_locked_first(reviewer.groups.filter(name="Manager")) is None or not employee_scope(reviewer).filter(
        pk=attempt.assignment.employee_id,
    ).exists():
        raise PermissionDenied
    if attempt.status != attempt.Status.PENDING_REVIEW or not _eligible(attempt.assignment):
        raise ExamConflict(_("This examination no longer accepts evaluation."))
    rows = list(attempt.answers.select_related("assessment_question__question_revision").order_by("presented_position"))
    written = [answer for answer in rows if answer.assessment_question.question_revision.question_type == "DESCRIPTIVE"]
    if not isinstance(grades, dict) or any(type(key) is not int for key in grades) or set(grades) != {answer.pk for answer in written}:
        raise ValidationError(_("Provide grades for every descriptive response in this examination."))
    now = timezone.now()
    for answer in written:
        _review_grade(answer, grades[answer.pk], reviewer, now)
    _write_result(attempt, rows)
    record_event(reviewer, "assessments.exam.reviewed", attempt, after={
        "status": attempt.status,
        "graded_count": len(written),
        "passed": attempt.passed,
    })
    _reconcile_pass(attempt, reviewer)
    return attempt
