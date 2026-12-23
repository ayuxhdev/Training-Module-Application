"""Authoritative prerequisites for the pinned digital curriculum."""

from django.db.models import Exists, OuterRef
from django.utils.translation import gettext_noop

from assessments.models import Assessment, AssessmentAttempt
from assessments.qualification import qualifying_attempts
from training.models import Lesson, LessonProgress, Module, TrainingAssignment


class ModuleProgression:
    def __init__(self, rows):
        self.module_reasons = {}
        self.missing_lessons = set()
        self.missing_quizzes = set()
        earlier_reason = None
        for module_id, missing_lessons, missing_quizzes in rows:
            self.module_reasons[module_id] = earlier_reason
            if missing_lessons:
                self.missing_lessons.add(module_id)
            if missing_quizzes:
                self.missing_quizzes.add(module_id)
            if earlier_reason is None:
                if missing_lessons:
                    earlier_reason = gettext_noop("Complete the required lessons in earlier modules.")
                elif missing_quizzes:
                    earlier_reason = gettext_noop("Pass the required quizzes in earlier modules.")

    @classmethod
    def for_assignment(cls, assignment):
        if (assignment.status == TrainingAssignment.Status.COMPLETED
                or not assignment.training_version.uses_digital_delivery):
            return cls([])
        completed = LessonProgress.objects.filter(
            assignment_id=assignment.pk, completed_at__isnull=False,
        ).values("lesson_id")
        passed = qualifying_attempts(AssessmentAttempt.objects.filter(
            assignment_id=assignment.pk,
        )).values("assessment_id")
        missing_lessons = Lesson.objects.filter(
            module_id=OuterRef("pk"), is_required=True,
        ).exclude(pk__in=completed)
        missing_quizzes = Assessment.objects.filter(
            training_version_id=assignment.training_version_id,
            module_id=OuterRef("pk"), kind=Assessment.Kind.QUIZ, is_required=True,
        ).exclude(pk__in=passed)
        rows = Module.objects.filter(
            training_version_id=assignment.training_version_id,
        ).order_by("position", "pk").annotate(
            missing_lessons=Exists(missing_lessons),
            missing_quizzes=Exists(missing_quizzes),
        ).values_list("pk", "missing_lessons", "missing_quizzes")
        return cls(rows)

    def module_reason(self, module_id):
        return self.module_reasons.get(module_id)

    def lesson_reason(self, lesson, progress):
        if progress and progress.completed_at:
            return None
        return self.module_reason(lesson.module_id)

    def assessment_reason(self, assessment):
        if assessment.kind == Assessment.Kind.QUIZ:
            reason = self.module_reason(assessment.module_id)
            if reason:
                return reason
            if assessment.module_id in self.missing_lessons:
                return gettext_noop("Complete the required module lessons before starting this quiz.")
        elif assessment.kind == Assessment.Kind.FINAL:
            if self.missing_lessons:
                return gettext_noop("Complete required lessons before the final assessment.")
            if self.missing_quizzes:
                return gettext_noop("Pass required quizzes before the final assessment.")
        return None
