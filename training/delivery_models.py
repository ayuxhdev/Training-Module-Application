"""Version-pinned practical checklists and feedback, and internal trainer profiles."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from config.model_utils import TimestampedModel, protect_delete, require


class TrainerProfile(TimestampedModel):
    employee = models.OneToOneField(
        "organization.Employee", on_delete=models.PROTECT, related_name="trainer_profile",
    )
    specializations = models.CharField(_("Specializations"), max_length=250, blank=True)
    competencies = models.ManyToManyField("organization.Competency", blank=True, verbose_name=_("Competencies"))
    availability = models.CharField(_("Availability"), max_length=300, blank=True)
    is_listed = models.BooleanField(_("List in trainer directory"), default=True)

    class Meta:
        permissions = [
            ("manage_trainer_directory", "Can manage internal trainer directory profiles"),
            ("view_company_trainer_directory", "Can view company-wide internal trainer directory"),
            ("view_company_training_calendar", "Can view the company-wide training calendar"),
        ]

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["employee_id"])

    def delete(self, *args, **kwargs):
        protect_delete(_("Unlist this profile to preserve trainer history."))


class VersionQuestion(TimestampedModel):
    """Author-supplied text for a draft version. Publishing freezes the definition."""

    training_version = models.ForeignKey("training.TrainingVersion", on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField(_("Position"))
    prompt = models.CharField(_("Prompt"), max_length=250)
    prompt_hi = models.CharField(_("Hindi prompt"), max_length=250, blank=True)
    required = models.BooleanField(_("Required response"), default=False)

    class Meta:
        abstract = True
        ordering = ("position", "pk")

    def lock_parents(self, using):
        from .models import TrainingVersion

        self.training_version = TrainingVersion.objects.using(using).select_for_update().get(
            pk=self.training_version_id,
        )

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["training_version_id"])
        require(self.position is not None and self.position > 0, _("Enter a positive position."))
        require(bool(self.prompt and self.prompt.strip()), _("Enter a prompt."))
        self._require_draft()

    def _require_draft(self):
        if self.training_version_id:
            require(
                self.training_version.status == self.training_version.Status.DRAFT,
                _("Published checklist and feedback definitions cannot be changed."),
            )

    def validate_delete(self):
        self._require_draft()

    def __str__(self):
        return self.prompt


class PracticalChecklistCriterion(VersionQuestion):
    class Kind(models.TextChoices):
        COMPLETION = "COMPLETION", _("Completed or not completed")
        RATING = "RATING", _("Configured rating")
        OBSERVATION = "OBSERVATION", _("Evaluator observation")

    training_version = models.ForeignKey(
        "training.TrainingVersion", on_delete=models.PROTECT, related_name="practical_checklist",
    )
    kind = models.CharField(_("Response type"), max_length=11, choices=Kind)
    maximum_rating = models.PositiveSmallIntegerField(_("Maximum rating"), null=True, blank=True)
    minimum_rating = models.PositiveSmallIntegerField(_("Minimum qualifying rating"), null=True, blank=True)

    class Meta(VersionQuestion.Meta):
        permissions = [("configure_practical_checklists", "Can configure draft version practical checklists")]
        constraints = [
            models.UniqueConstraint(fields=["training_version", "position"], name="practical_checklist_position"),
        ]

    def clean(self):
        super().clean()
        if self.training_version_id:
            require(self.training_version.requires_practical_evaluation,
                    _("Enable practical evaluation for this draft version first."))
        if self.kind == self.Kind.RATING:
            require(self.maximum_rating is not None and 1 <= self.maximum_rating <= 100,
                    _("Enter a maximum rating between 1 and 100."))
            if self.minimum_rating is not None:
                require(self.required and self.minimum_rating <= self.maximum_rating,
                        _("A minimum rating requires a mandatory criterion and must not exceed the maximum."))
        else:
            require(self.maximum_rating is None and self.minimum_rating is None,
                    _("Rating limits apply only to configured ratings."))


class TrainingFeedbackQuestion(VersionQuestion):
    class Kind(models.TextChoices):
        RATING = "RATING", _("Rating")
        OBSERVATION = "OBSERVATION", _("Written response")

    training_version = models.ForeignKey(
        "training.TrainingVersion", on_delete=models.PROTECT, related_name="feedback_questions",
    )
    kind = models.CharField(_("Response type"), max_length=11, choices=Kind)
    maximum_rating = models.PositiveSmallIntegerField(_("Maximum rating"), null=True, blank=True)

    class Meta(VersionQuestion.Meta):
        permissions = [("configure_training_feedback", "Can configure draft version feedback questions")]
        constraints = [
            models.UniqueConstraint(fields=["training_version", "position"], name="training_feedback_question_position"),
        ]

    def clean(self):
        super().clean()
        if self.kind == self.Kind.RATING:
            require(self.maximum_rating is not None and 2 <= self.maximum_rating <= 10,
                    _("Enter a maximum rating between 2 and 10."))
        else:
            require(self.maximum_rating is None, _("Rating limits apply only to configured ratings."))


class TrainingFeedbackSubmission(TimestampedModel):
    assignment = models.OneToOneField("training.TrainingAssignment", on_delete=models.PROTECT, related_name="feedback")
    answers = models.JSONField()
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="submitted_training_feedback",
    )

    class Meta:
        ordering = ("-created_at", "-pk")
        permissions = [
            ("review_training_feedback", "Can review training feedback within reporting scope"),
            ("view_company_training_feedback", "Can review company-wide training feedback"),
        ]

    def lock_parents(self, using):
        from .physical_models import lock_physical_assignment

        self.assignment = lock_physical_assignment(self.assignment_id, using)

    def clean(self):
        super().clean()
        old = self.original()
        if old:
            self.require_frozen(old)
            return
        if self.assignment_id:
            employee = self.assignment.employee
            require(employee.is_active and employee.user_id == self.submitted_by_id
                    and self.assignment.status == self.assignment.Status.COMPLETED,
                    _("Feedback requires your own completed assignment."))
            questions = list(self.assignment.training_version.feedback_questions.all())
            require(bool(questions), _("Feedback is unavailable for this training version."))
            convert_responses(questions, self.answers, require_complete=True, feedback=True)

    def delete(self, *args, **kwargs):
        protect_delete(_("Training feedback cannot be deleted."))


def convert_responses(questions, answers, *, require_complete, feedback=False):
    """Validate stable published criterion IDs and derive the mandatory checklist gate."""
    require(isinstance(answers, dict), _("Send responses keyed by question."))
    by_id = {str(question.pk): question for question in questions}
    require(not answers.keys() - by_id.keys(), _("A response refers to an unavailable question."))
    qualifies = True
    for question_id, question in by_id.items():
        if question_id not in answers:
            require(not (require_complete and question.required), _("Answer every required question."))
            qualifies = qualifies and not question.required
            continue
        value = answers[question_id]
        if question.kind == "COMPLETION":
            require(type(value) is bool, _("Choose completed or not completed."))
            qualifies = qualifies and (not question.required or value)
        elif question.kind == "RATING":
            lower_bound = 1 if feedback else 0
            require(type(value) is int and lower_bound <= value <= question.maximum_rating,
                    _("Choose a rating within this question's configured range."))
            minimum = getattr(question, "minimum_rating", None)
            qualifies = qualifies and (minimum is None or value >= minimum)
        else:
            require(isinstance(value, str) and 0 < len(value.strip()) <= 2000,
                    _("Enter a response of at most 2,000 characters."))
    return qualifies
