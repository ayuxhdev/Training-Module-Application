from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from config.model_utils import TimestampedModel, protect_delete, require
from training.models import Lesson, TrainingAssignment, VersionContent

DRAFT_QUESTION_PLACEHOLDER = "draft question"
LEGACY_OBJECTIVE_TYPES = ("SINGLE_CHOICE", "TRUE_FALSE")
OBJECTIVE_TYPES = (*LEGACY_OBJECTIVE_TYPES, "MULTIPLE_CHOICE")
WRITTEN_TYPES = ("BEHAVIORAL", "DESCRIPTIVE")
MAX_RESPONSE_LENGTH = 4000


def validate_freezable_options(question_type, options):
    options = list(options)
    if question_type in WRITTEN_TYPES:
        require(not options, "Written questions cannot contain answer options.")
        return
    require(all(option.text.strip() for option in options), "Answer options must have labels.")
    correct = sum(option.is_correct for option in options)
    if question_type == "MULTIPLE_CHOICE":
        require(2 <= correct < len(options),
                "A multiple-answer question needs at least two correct and one incorrect option.")
    else:
        require(len(options) >= 2 and correct == 1,
                "A frozen question needs at least two options and exactly one correct option.")
    if question_type == "TRUE_FALSE":
        require({option.text.strip().lower() for option in options} == {"true", "false"} and len(options) == 2,
                "True/false questions require exactly the True and False options.")


def validate_freezable_prompt(prompt):
    cleaned = " ".join((prompt or "").split())
    if not cleaned:
        raise ValidationError({"prompt": ["Question prompt cannot be blank when freezing a revision."]})
    if cleaned.lower() == DRAFT_QUESTION_PLACEHOLDER:
        raise ValidationError({"prompt": ["Question prompt must be updated from the default placeholder before freezing."]})



class Question(TimestampedModel):
    code = models.CharField(max_length=40, unique=True)
    topic = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_questions")

    class Meta:
        indexes = [models.Index(fields=["topic", "is_active"], name="question_topic_active_idx")]

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate question-bank entries instead of deleting history.")

    def __str__(self):
        return f"{self.code} ({self.topic})" if self.topic else self.code


class QuestionRevision(TimestampedModel):
    class QuestionType(models.TextChoices):
        SINGLE_CHOICE = "SINGLE_CHOICE", "Single choice"
        TRUE_FALSE = "TRUE_FALSE", "True or false"
        MULTIPLE_CHOICE = "MULTIPLE_CHOICE", "Multiple answers"
        BEHAVIORAL = "BEHAVIORAL", "Behavioural response"
        DESCRIPTIVE = "DESCRIPTIVE", "Descriptive response"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        FROZEN = "FROZEN", "Frozen"

    question = models.ForeignKey(Question, on_delete=models.PROTECT, related_name="revisions")
    revision_number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    question_type = models.CharField(max_length=15, choices=QuestionType, default=QuestionType.SINGLE_CHOICE)
    prompt = models.TextField()
    explanation = models.TextField(blank=True)
    status = models.CharField(max_length=6, choices=Status, default=Status.DRAFT)
    frozen_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_question_revisions")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["question", "revision_number"], name="unique_question_revision"),
            models.CheckConstraint(condition=Q(revision_number__gte=1), name="question_revision_positive"),
            models.CheckConstraint(condition=(Q(status="DRAFT", frozen_at__isnull=True) | Q(status="FROZEN", frozen_at__isnull=False)), name="question_revision_freeze_date"),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["question_id", "revision_number"])
        if old and old.status == self.Status.FROZEN:
            self.require_frozen(old)
        elif self.status == self.Status.FROZEN:
            validate_freezable_prompt(self.prompt)
            require(self.pk is not None, "Create a draft question before freezing it.")
            validate_freezable_options(self.question_type, self.options.all())

    def validate_delete(self):
        require(self.original().status == self.Status.DRAFT, "Frozen question revisions cannot be deleted.")

    def __str__(self):
        prompt_clean = " ".join(self.prompt.split())
        prompt_excerpt = (prompt_clean[:65] + "…") if len(prompt_clean) > 65 else prompt_clean
        return f"{self.question.code} — {prompt_excerpt} (rev {self.revision_number})"


class QuestionOption(TimestampedModel):
    question_revision = models.ForeignKey(QuestionRevision, on_delete=models.PROTECT, related_name="options")
    text = models.TextField()
    position = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    is_correct = models.BooleanField(default=False)

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["question_revision", "position"], name="unique_question_option_order"),
                       models.CheckConstraint(condition=Q(position__gte=1), name="question_option_order_positive")]

    def lock_parents(self, using):
        QuestionRevision.objects.using(using).select_for_update().get(pk=self.question_revision_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["question_revision_id"])
        require(QuestionRevision.objects.get(pk=self.question_revision_id).status == QuestionRevision.Status.DRAFT,
                "Frozen question options cannot be changed.")

    def validate_delete(self):
        require(QuestionRevision.objects.get(pk=self.question_revision_id).status == QuestionRevision.Status.DRAFT,
                "Frozen question options cannot be deleted.")


class Assessment(VersionContent):
    class Kind(models.TextChoices):
        QUIZ = "QUIZ", "Module quiz"
        FINAL = "FINAL", "Final assessment"

    training_version = models.ForeignKey("training.TrainingVersion", on_delete=models.PROTECT, related_name="assessments")
    module = models.ForeignKey("training.Module", on_delete=models.PROTECT, null=True, blank=True, related_name="quizzes")
    kind = models.CharField(max_length=5, choices=Kind)
    title = models.CharField(max_length=200)
    sequence = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    pass_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("80.00"),
                                         validators=[MinValueValidator(0), MaxValueValidator(100)])
    max_attempts = models.PositiveIntegerField(default=3, validators=[MinValueValidator(1)])
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    is_required = models.BooleanField(default=True)
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    question_revisions = models.ManyToManyField(QuestionRevision, through="AssessmentQuestion", related_name="assessments")

    class Meta:
        permissions = [
            ("evaluate_descriptive", "Can evaluate descriptive examination responses"),
            ("evaluate_company_exams", "Can evaluate examinations across the company"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["training_version", "kind", "sequence"], name="unique_version_assessment_seq"),
            models.CheckConstraint(condition=(Q(kind="FINAL", sequence=1, module__isnull=True, is_required=True) |
                                              Q(kind="QUIZ", module__isnull=False)), name="assessment_kind_scope"),
            models.CheckConstraint(condition=Q(sequence__gte=1, max_attempts__gte=1), name="assessment_positive_limits"),
            models.CheckConstraint(condition=Q(pass_percentage__gte=0, pass_percentage__lte=100), name="assessment_pass_percent_range"),
            models.CheckConstraint(condition=Q(time_limit_minutes__isnull=True) | Q(time_limit_minutes__gte=1), name="assessment_time_limit_positive"),
        ]

    def get_version_id(self):
        return self.training_version_id

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["training_version_id"])
        if self.module_id:
            from training.models import Module
            require(Module.objects.get(pk=self.module_id).training_version_id == self.training_version_id,
                    "Quiz module and assessment versions must match.")

    @property
    def is_revised_final(self):
        return self.kind == self.Kind.FINAL and self.training_version.revised_final

    @property
    def attempt_limit(self):
        return min(self.max_attempts, 3) if self.is_revised_final else self.max_attempts

    def validate_for_publication(self, *, advanced=False, before_freeze=False):
        self.full_clean()
        if advanced and self.kind == self.Kind.QUIZ:
            require(not self.is_required, "Module quizzes are optional in revised training.")
        advanced = advanced and self.kind == self.Kind.FINAL
        if advanced:
            require(self.is_required, _("The final assessment must be required."))
            require(self.time_limit_minutes is not None, "Set an examination duration for the final assessment.")
            require(self.time_limit_minutes <= 2_147_483_647, "The examination duration is out of range.")
            require(1 <= self.max_attempts <= 3, "The final assessment allows at most three attempts.")
            require(self.pass_percentage == 100 and self.shuffle_questions and self.shuffle_options,
                    "Final assessments require 100% objective accuracy and shuffled questions and options.")
        items = list(self.questions.select_related("question_revision__question").prefetch_related("question_revision__options"))
        require(items, "Published assessments require questions.")
        permitted = (*OBJECTIVE_TYPES, *WRITTEN_TYPES) if advanced else LEGACY_OBJECTIVE_TYPES
        for item in items:
            item.full_clean()
            revision = item.question_revision
            require(revision.question_type in permitted, "This assessment cannot use that question type.")
            if before_freeze and revision.status == QuestionRevision.Status.DRAFT:
                validate_freezable_prompt(revision.prompt)
                validate_freezable_options(revision.question_type, revision.options.all())
            else:
                require(revision.status == QuestionRevision.Status.FROZEN, "Published assessments require frozen question revisions.")
            require(revision.question.is_active, "New publications cannot use inactive questions.")
            if advanced:
                validate_freezable_options(revision.question_type, revision.options.all())
            if advanced and revision.question_type == "DESCRIPTIVE":
                require(
                    bool(item.evaluation_criteria.strip()) and item.minimum_passing_points is not None,
                    "Set descriptive grading criteria and required passing marks.",
                )
        if advanced:
            require(
                any(item.question_revision.question_type in OBJECTIVE_TYPES for item in items),
                "The final assessment requires at least one objective question.",
            )


class AssessmentQuestion(VersionContent):
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="questions")
    question_revision = models.ForeignKey(QuestionRevision, on_delete=models.PROTECT, related_name="assessment_questions")
    position = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    points = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("1.00"), validators=[MinValueValidator(Decimal("0.01"))])
    evaluation_criteria = models.TextField(blank=True)
    minimum_passing_points = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["assessment", "position"], name="unique_assessment_question_pos"),
            models.UniqueConstraint(fields=["assessment", "question_revision"], name="unique_assessment_question_rev"),
            models.CheckConstraint(condition=Q(position__gte=1, points__gt=0), name="assessment_question_positive"),
        ]

    def get_version_id(self):
        return Assessment.objects.values_list("training_version_id", flat=True).get(pk=self.assessment_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["assessment_id"])
        require(not AssessmentQuestion.objects.filter(assessment_id=self.assessment_id,
                question_revision__question_id=self.question_revision.question_id).exclude(pk=self.pk).exists(),
                "An assessment cannot contain multiple revisions of the same question.")
        if self.evaluation_criteria.strip() or self.minimum_passing_points is not None:
            require(self.question_revision.question_type == QuestionRevision.QuestionType.DESCRIPTIVE,
                    "Only descriptive questions may have manual grading criteria.")
        if self.minimum_passing_points is not None:
            require(self.points is not None and 0 < self.minimum_passing_points <= self.points,
                    "Descriptive passing marks must be positive and cannot exceed the question marks.")


def revised_result(answers):
    """Read final grades without counting behavioural answers or rounding an objective pass."""
    points = Decimal(0)
    passed = True
    pending = False
    for answer in answers:
        question = answer.assessment_question
        question_type = question.question_revision.question_type
        if question_type in OBJECTIVE_TYPES:
            passed = passed and answer.is_correct is True
        elif question_type == "DESCRIPTIVE":
            if answer.reviewed_at is None:
                pending = True
            else:
                passed = passed and bool(answer.response_text) and answer.points_awarded >= question.minimum_passing_points
        points += answer.points_awarded or Decimal(0)
    return (None, None) if pending else (points, passed)


class AssessmentAttempt(TimestampedModel):
    class Status(models.TextChoices):
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        SUBMITTED = "SUBMITTED", "Submitted"
        EXPIRED = "EXPIRED", "Expired"
        ABANDONED = "ABANDONED", "Abandoned"
        PENDING_REVIEW = "PENDING_REVIEW", "Pending evaluation"

    class FinalizationReason(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Learner submission"
        DEADLINE = "DEADLINE", "Time expired"
        UNAVAILABLE = "UNAVAILABLE", "Assignment no longer eligible"

    assignment = models.ForeignKey(TrainingAssignment, on_delete=models.PROTECT, related_name="attempts")
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT, related_name="attempts")
    attempt_number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    status = models.CharField(max_length=14, choices=Status, default=Status.IN_PROGRESS)
    started_at = models.DateTimeField(default=timezone.now)
    deadline_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    score_points = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    maximum_points = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    pass_percentage_snapshot = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)])
    passed = models.BooleanField(null=True, blank=True)
    question_order = models.JSONField(default=list, blank=True)
    option_order = models.JSONField(default=dict, blank=True)
    saved_answers = models.JSONField(default=dict, blank=True)
    response_version = models.PositiveIntegerField(default=0)
    answers_saved_at = models.DateTimeField(null=True, blank=True)
    finalization_reason = models.CharField(max_length=12, choices=FinalizationReason, blank=True)
    content_language = models.CharField(max_length=2, choices=[("en", "English"), ("hi", "Hindi")], default="en", editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["assignment", "assessment", "attempt_number"], name="unique_assessment_attempt_no"),
            models.CheckConstraint(condition=Q(attempt_number__gte=1, maximum_points__gt=0), name="attempt_positive_values"),
            models.CheckConstraint(condition=Q(content_language__in=["en", "hi"]), name="attempt_language_supported"),
            models.CheckConstraint(condition=Q(score_points__isnull=True) | Q(score_points__gte=0, score_points__lte=F("maximum_points")), name="attempt_score_range"),
            models.CheckConstraint(condition=Q(pass_percentage_snapshot__gte=0, pass_percentage_snapshot__lte=100), name="attempt_pass_percent_range"),
            models.CheckConstraint(condition=Q(deadline_at__isnull=True) | Q(deadline_at__gte=F("started_at")), name="attempt_deadline_order"),
            models.CheckConstraint(condition=Q(submitted_at__isnull=True) | Q(submitted_at__gte=F("started_at")), name="attempt_submission_order"),
            models.CheckConstraint(condition=(Q(status="IN_PROGRESS", submitted_at__isnull=True, score_points__isnull=True, passed__isnull=True) |
                Q(status__in=["SUBMITTED", "EXPIRED"], submitted_at__isnull=False, score_points__isnull=False, passed__isnull=False) |
                Q(status__in=["ABANDONED", "PENDING_REVIEW"], submitted_at__isnull=False, score_points__isnull=True,
                  passed__isnull=True)), name="attempt_result_fields"),
        ]
        indexes = [models.Index(fields=["assignment", "assessment", "status"], name="attempt_assignment_status_idx")]

    def lock_parents(self, using):
        TrainingAssignment.objects.using(using).select_for_update().get(pk=self.assignment_id)

    def clean(self):
        super().clean()
        old = self.original()
        self.assessment = Assessment.objects.get(pk=self.assessment_id)
        self.require_unchanged(old, ["assignment_id", "assessment_id", "attempt_number", "started_at", "deadline_at",
                                     "maximum_points", "pass_percentage_snapshot", "question_order", "option_order", "content_language"])
        revised = self.assessment.is_revised_final
        require(revised or self.content_language == "en", "Historical assessment attempts retain the original language.")
        if old and old.status != self.Status.IN_PROGRESS:
            if revised and old.status == self.Status.PENDING_REVIEW:
                self.require_frozen(old, except_fields=["status", "score_points", "passed"])
                require(self.status in (self.Status.SUBMITTED, self.Status.EXPIRED),
                        "A pending review may only become a final result.")
            else:
                self.require_frozen(old)
                return
        assignment = TrainingAssignment.objects.select_related("employee").get(pk=self.assignment_id)
        require(self.assessment.training_version_id == assignment.training_version_id, "Attempt and assignment training versions must match.")
        if not old:
            require(self.status == self.Status.IN_PROGRESS, "Create an ongoing attempt before recording results.")
            require(assignment.employee.is_active and assignment.status in [TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS],
                    "Attempts require an active employee and open assignment.")
            previous = AssessmentAttempt.objects.filter(assignment_id=self.assignment_id, assessment_id=self.assessment_id)
            require(not previous.filter(status__in=[self.Status.IN_PROGRESS, self.Status.PENDING_REVIEW]).exists(),
                    "An existing attempt is still open or pending review.")
            count = previous.count()
            require(count < self.assessment.attempt_limit and self.attempt_number == count + 1,
                    "Attempt number must be sequential and within the allowed limit.")
            questions = self.assessment.questions.all()
            if revised:
                require(not previous.filter(passed=True).exists(), "This assessment has already been passed.")
                self._validate_presentation(questions)
                questions = questions.exclude(question_revision__question_type="BEHAVIORAL")
            total = sum(questions.values_list("points", flat=True), Decimal(0))
            require(self.maximum_points == total and self.pass_percentage_snapshot == self.assessment.pass_percentage,
                    "Attempt scoring snapshots must match the published assessment.")
            expected_deadline = self.started_at + timedelta(minutes=self.assessment.time_limit_minutes) if self.assessment.time_limit_minutes else None
            require(self.deadline_at == expected_deadline, "Deadline must match the published time limit.")
            if self.assessment.kind == Assessment.Kind.FINAL:
                lessons = Lesson.objects.filter(module__training_version_id=assignment.training_version_id, is_required=True)
                require(not lessons.exclude(pk__in=assignment.lesson_progress.filter(completed_at__isnull=False).values("lesson_id")).exists(),
                        "Complete required lessons before the final assessment.")
                quizzes = assignment.training_version.assessments.filter(kind=Assessment.Kind.QUIZ, is_required=True)
                require(not quizzes.exclude(pk__in=assignment.attempts.filter(status=self.Status.SUBMITTED, passed=True).values("assessment_id")).exists(),
                        "Pass required quizzes before the final assessment.")
        if revised:
            self._validate_revised_result(old)
            return
        if self.status in [self.Status.SUBMITTED, self.Status.EXPIRED]:
            require(assignment.employee.is_active or self.status == self.Status.EXPIRED, "Inactive employees cannot submit assessments.")
            require(assignment.status in [TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS], "Assignment must be open.")
            require(self.pk is not None, "Save an attempt before submitting it.")
            answers = list(self.answers.all())
            require(len(answers) == self.assessment.questions.count(), "Preserve an answer row for every presented question, including unanswered questions.")
            require(all(answer.points_awarded is not None and answer.is_correct is not None for answer in answers), "Grade every answer before submission.")
            total = sum((answer.points_awarded for answer in answers), Decimal(0))
            require(self.score_points == total, "Attempt score must equal the stored answer grades.")
            expected_pass = total * 100 >= self.maximum_points * self.pass_percentage_snapshot
            require(self.passed == (expected_pass and self.status == self.Status.SUBMITTED), "Pass result must match the stored score and status.")
            if self.deadline_at and self.submitted_at:
                if self.status == self.Status.SUBMITTED:
                    require(self.submitted_at <= self.deadline_at, "Late submissions must be expired.")
                else:
                    require(self.submitted_at >= self.deadline_at, "Attempts cannot expire before their deadline.")
            if self.status == self.Status.EXPIRED:
                require(self.deadline_at is not None, "Only timed attempts can expire.")

    def _validate_presentation(self, questions):
        questions = list(questions.select_related("question_revision").prefetch_related("question_revision__options"))
        ids = {question.pk for question in questions}
        require(
            isinstance(self.question_order, list)
            and all(type(value) is int for value in self.question_order)
            and len(self.question_order) == len(ids) and set(self.question_order) == ids,
            "Present every published question exactly once.",
        )
        require(isinstance(self.option_order, dict) and set(self.option_order) == {str(pk) for pk in ids},
                "Persist the option order for every presented question.")
        for question in questions:
            order = self.option_order[str(question.pk)]
            options = {option.pk for option in question.question_revision.options.all()}
            require(
                isinstance(order, list) and all(type(value) is int for value in order)
                and len(order) == len(options) and set(order) == options,
                "Present every published option exactly once.",
            )
        require(self.deadline_at is not None and not self.saved_answers and self.response_version == 0
                and self.answers_saved_at is None, "An examination starts with a deadline and no saved answers.")

    def _validate_revised_result(self, old):
        require(isinstance(self.saved_answers, dict), "Answer snapshots must be stored as an object.")
        if old:
            fields = ("saved_answers", "response_version", "answers_saved_at")
            if self.status != self.Status.IN_PROGRESS or self.saved_answers == old.saved_answers:
                self.require_unchanged(old, fields)
            else:
                require(
                    self.response_version == old.response_version + 1 and self.answers_saved_at is not None
                    and self.started_at <= self.answers_saved_at < self.deadline_at
                    and (old.answers_saved_at is None or self.answers_saved_at >= old.answers_saved_at),
                    "Accept new answer snapshots only within the examination window.",
                )
        if self.status == self.Status.IN_PROGRESS:
            require(not self.finalization_reason, "An active examination cannot have a finalization reason.")
            return
        if self.status == self.Status.ABANDONED:
            require(self.finalization_reason == self.FinalizationReason.UNAVAILABLE,
                    "A revised examination can only be abandoned when the assignment becomes unavailable.")
            return
        require(self.submitted_at is not None and self.deadline_at is not None, "Record examination finalization times.")
        if self.finalization_reason == self.FinalizationReason.DEADLINE:
            require(self.submitted_at >= self.deadline_at and self.status in (self.Status.EXPIRED, self.Status.PENDING_REVIEW),
                    "A deadline finalization must close at or after the deadline.")
        else:
            require(self.finalization_reason == self.FinalizationReason.SUBMITTED and self.submitted_at < self.deadline_at
                    and self.status in (self.Status.SUBMITTED, self.Status.PENDING_REVIEW),
                    "A learner submission must close before the deadline.")
        answers = list(self.answers.select_related("assessment_question__question_revision"))
        require(len(answers) == len(self.question_order), "Preserve a response record for every presented question.")
        total, passed = revised_result(answers)
        require((self.status == self.Status.PENDING_REVIEW) == (passed is None),
                "Only examinations still requiring manual grades may be pending review.")
        require(self.score_points == total and self.passed == passed, "Result must match the stored examination grades.")

    def delete(self, *args, **kwargs):
        protect_delete("Assessment attempts are permanent history.")


class AttemptAnswer(TimestampedModel):
    attempt = models.ForeignKey(AssessmentAttempt, on_delete=models.PROTECT, related_name="answers")
    assessment_question = models.ForeignKey(AssessmentQuestion, on_delete=models.PROTECT, related_name="attempt_answers")
    selected_option = models.ForeignKey(QuestionOption, on_delete=models.PROTECT, null=True, blank=True, related_name="attempt_answers")
    presented_position = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    answered_at = models.DateTimeField(null=True, blank=True)
    points_possible = models.DecimalField(max_digits=8, decimal_places=2)
    points_awarded = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    is_correct = models.BooleanField(null=True, blank=True)
    selected_option_ids = models.JSONField(default=list, blank=True)
    response_text = models.TextField(blank=True)
    review_remarks = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="reviewed_exam_answers",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["attempt", "assessment_question"], name="unique_attempt_question_answer"),
            models.UniqueConstraint(fields=["attempt", "presented_position"], name="unique_attempt_answer_position"),
            models.CheckConstraint(condition=Q(presented_position__gte=1, points_possible__gt=0), name="answer_positive_values"),
            models.CheckConstraint(condition=Q(points_awarded__isnull=True) | Q(points_awarded__gte=0, points_awarded__lte=F("points_possible")), name="answer_awarded_range"),
            models.CheckConstraint(
                condition=Q(selected_option__isnull=True) | Q(answered_at__isnull=False),
                name="answer_response_fields",
            ),
            models.CheckConstraint(
                condition=(Q(reviewed_at__isnull=True, reviewed_by__isnull=True)
                           | Q(reviewed_at__isnull=False, reviewed_by__isnull=False, points_awarded__isnull=False)),
                name="answer_review_fields",
            ),
        ]

    def lock_parents(self, using):
        assignment_id = AssessmentAttempt.objects.using(using).values_list("assignment_id", flat=True).get(pk=self.attempt_id)
        TrainingAssignment.objects.using(using).select_for_update().get(pk=assignment_id)
        AssessmentAttempt.objects.using(using).select_for_update().get(pk=self.attempt_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["attempt_id", "assessment_question_id", "presented_position", "points_possible"])
        self.assessment_question = AssessmentQuestion.objects.get(pk=self.assessment_question_id)
        if self.selected_option_id:
            self.selected_option = QuestionOption.objects.get(pk=self.selected_option_id)
        attempt = AssessmentAttempt.objects.select_related("assignment__employee").get(pk=self.attempt_id)
        if attempt.assessment.is_revised_final:
            self._validate_revised_response(attempt)
            return
        require(attempt.status == AssessmentAttempt.Status.IN_PROGRESS, "Answers on closed attempts are immutable.")
        require(bool(self.selected_option_id) == bool(self.answered_at), "Answer time requires a selected option.")
        require((self.points_awarded is None) == (self.is_correct is None), "Legacy answers require complete grading fields.")
        require(not (self.selected_option_ids or self.response_text or self.reviewed_at or self.reviewed_by_id or self.review_remarks),
                "Legacy answers do not support revised examination responses.")
        require(attempt.assignment.employee.is_active, "Inactive employees cannot answer assessments.")
        require(attempt.assignment.status in [TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS],
                "Answers require an open assignment.")
        require(self.assessment_question.assessment_id == attempt.assessment_id, "Question must belong to the attempted assessment.")
        require(self.points_possible == self.assessment_question.points, "Possible marks must match the published question.")
        if self.selected_option_id:
            require(self.selected_option.question_revision_id == self.assessment_question.question_revision_id,
                    "Selected option must belong to the exact question revision.")
        if self.answered_at:
            require(self.answered_at >= attempt.started_at and (not attempt.deadline_at or self.answered_at <= attempt.deadline_at),
                    "Answer time must fall within the attempt window.")
        if self.points_awarded is not None:
            correct = bool(self.selected_option_id and self.selected_option.is_correct)
            require(self.is_correct == correct and self.points_awarded == (self.points_possible if correct else 0),
                    "Grade must match the frozen single-choice answer key.")

    def _validate_revised_response(self, attempt):
        old = self.original()
        question = self.assessment_question
        question_type = question.question_revision.question_type
        require(question.assessment_id == attempt.assessment_id and self.points_possible == question.points,
                "Record only published questions and marks from the attempted examination.")
        require(attempt.question_order[self.presented_position - 1:self.presented_position] == [question.pk],
                "The recorded position must match the persisted examination order.")
        require(attempt.assignment.employee.is_active and attempt.assignment.status in (
            TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
        ), "Examination results require an active employee with an open assignment.")
        if old:
            require(attempt.status == attempt.Status.PENDING_REVIEW and question_type == "DESCRIPTIVE"
                    and old.reviewed_at is None, "Only unreviewed descriptive answers can be graded.")
            self.require_frozen(old, except_fields=["points_awarded", "review_remarks", "reviewed_by", "reviewed_at"])
            require(self.reviewed_by_id is not None and self.reviewed_at is not None
                    and self.reviewed_at >= attempt.submitted_at, "Record the examiner and review time.")
            require(self.reviewed_by_id != attempt.assignment.employee.user_id, "Learners cannot grade their own examination.")
            require(self.points_awarded is not None and (bool(self.response_text) or self.points_awarded == 0),
                    "Record marks and award zero for an unanswered descriptive question.")
            return

        require(attempt.status == attempt.Status.IN_PROGRESS, "Answers on closed attempts are immutable.")
        value = attempt.saved_answers.get(str(question.pk))
        require(self.answered_at == (attempt.answers_saved_at if value is not None else None),
                "Answer timestamps must match persisted examination snapshots.")
        require(not (self.reviewed_by_id or self.reviewed_at or self.review_remarks),
                "Evaluate descriptive answers only after finalization.")
        if question_type in OBJECTIVE_TYPES:
            selected = value if isinstance(value, list) else [value] if value is not None else []
            require(self.selected_option_ids == selected and not self.response_text,
                    "Store only the options accepted before the deadline.")
            require(self.selected_option_id == (selected[0] if len(selected) == 1 else None),
                    "The legacy selection field must agree with the accepted options.")
            correct = set(selected) == set(question.question_revision.options.filter(is_correct=True).values_list("pk", flat=True))
            require(self.is_correct == correct and self.points_awarded == (self.points_possible if correct else 0),
                    "A response is correct only when its options exactly match the frozen answer key.")
        else:
            require(question_type in WRITTEN_TYPES and not self.selected_option_id and not self.selected_option_ids
                    and self.response_text == (value or "") and len(self.response_text) <= MAX_RESPONSE_LENGTH
                    and self.is_correct is None and self.points_awarded is None,
                    "Store the accepted written response without automatic grading.")

    def delete(self, *args, **kwargs):
        protect_delete("Presented questions and answers are permanent history.")
