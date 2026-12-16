"""Website inputs for performance evaluations and training-need review."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext as gettext_now
from django.utils.translation import gettext_lazy as _

from training.models import Training

from .models import Employee, JobRole
from .performance_models import (
    Competency,
    JobRoleCompetencyTarget,
    RatingLevel,
    RatingScale,
    TrainingCompetencyMapping,
)
from .performance_services import eligible_reviewers, evaluation_employees


class EvaluationCreateForm(forms.Form):
    employee = forms.ModelChoiceField(queryset=Employee.objects.none())
    period_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    period_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    reviewer = forms.ModelChoiceField(
        queryset=get_user_model().objects.none(),
        required=False,
        help_text=_("Optional. A reviewer must be different from the evaluator."),
    )
    remarks = forms.CharField(required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, actor, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = evaluation_employees(actor).order_by("display_name", "pk")
        self.fields["reviewer"].queryset = eligible_reviewers(actor, employee).order_by("username", "pk")


class EvaluationObservationsForm(forms.Form):
    draft_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput())
    remarks = forms.CharField(required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    action = forms.ChoiceField(choices=(("save", _("Save draft")), ("finalize", _("Finalize evaluation"))))


class ObservationForm(forms.Form):
    observed_value = forms.TypedChoiceField(
        label=_("Observed level"), required=False, coerce=int, empty_value=None,
    )
    evidence = forms.CharField(required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 2}))
    remarks = forms.CharField(required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, item, **kwargs):
        super().__init__(
            *args, prefix=f"competency-{item.pk}",
            initial={field: getattr(item, field) for field in self.base_fields}, **kwargs,
        )
        self.fields["observed_value"].choices = [
            ("", gettext_now("Not yet rated")),
            *((option["value"], option["label"]) for option in item.rating_options),
        ]


class TrainingNeedReviewForm(forms.Form):
    action = forms.ChoiceField(choices=(("approve", _("Approve and assign")), ("reject", _("Reject"))))
    remarks = forms.CharField(
        label=_("Review remarks"), required=False, max_length=4000, widget=forms.Textarea(attrs={"rows": 3}),
    )
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text=_("Optional for approval. Leave blank when rejecting."),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "reject":
            if not cleaned.get("remarks"):
                self.add_error("remarks", gettext_now("Enter a reason for rejecting this training need."))
            if cleaned.get("due_date") is not None:
                self.add_error("due_date", gettext_now("A rejected training need has no assignment deadline."))
        return cleaned


class PerformanceConfigForm(forms.ModelForm):
    fixed_fields = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            for name in self.fixed_fields:
                self.fields[name].disabled = True


class RatingScaleForm(PerformanceConfigForm):
    class Meta:
        model = RatingScale
        fields = ("name", "description", "is_active")


class RatingLevelForm(PerformanceConfigForm):
    fixed_fields = ("scale", "value")

    class Meta:
        model = RatingLevel
        fields = ("scale", "value", "label")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["scale"].queryset = RatingScale.objects.filter(is_active=True).order_by("name", "pk")


class CompetencyForm(PerformanceConfigForm):
    class Meta:
        model = Competency
        fields = ("name", "description", "is_active")


class CompetencyTargetForm(PerformanceConfigForm):
    fixed_fields = ("job_role", "competency")

    class Meta:
        model = JobRoleCompetencyTarget
        fields = ("job_role", "competency", "expected_level", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["job_role"].queryset = JobRole.objects.filter(is_active=True).order_by("name", "pk")
            self.fields["competency"].queryset = Competency.objects.filter(is_active=True).order_by("name", "pk")
        levels = RatingLevel.objects.filter(scale__is_active=True)
        if self.instance.pk:
            # An inactive scale can remain on an existing target. New choices are active only.
            levels = levels | RatingLevel.objects.filter(pk=self.instance.expected_level_id)
        self.fields["expected_level"].queryset = levels.select_related("scale").order_by("scale__name", "value", "pk")


class TrainingMappingForm(PerformanceConfigForm):
    fixed_fields = ("training", "competency")

    class Meta:
        model = TrainingCompetencyMapping
        fields = ("training", "competency", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["training"].queryset = Training.objects.filter(is_active=True).order_by("catalog_title", "pk")
            self.fields["competency"].queryset = Competency.objects.filter(is_active=True).order_by("name", "pk")
