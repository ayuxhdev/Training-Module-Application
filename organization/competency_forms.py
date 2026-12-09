"""Scoped website inputs for competency development."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from training.models import TrainingAssignment

from . import competency_services as services
from .competency_models import TrainingCompetencyObservation
from .models import Department, Employee, JobRole
from .performance_models import Competency


GAP_LABELS = {
    "NO_EVIDENCE": _("No evaluation"),
    "INCOMPARABLE": _("Rating scales are not comparable"),
    "NO_TARGET": _("No current target"),
    "GAP": _("Development gap"),
    "MET": _("Meets target"),
}


class MatrixFilterForm(forms.Form):
    department = forms.ModelChoiceField(label=_("Department"), queryset=Department.objects.none(), required=False)
    job_role = forms.ModelChoiceField(label=_("Job role"), queryset=JobRole.objects.none(), required=False)
    employee = forms.ModelChoiceField(label=_("Employee"), queryset=Employee.objects.none(), required=False)
    competency = forms.ModelChoiceField(label=_("Competency"), queryset=Competency.objects.all(), required=False)
    gap_status = forms.ChoiceField(label=_("Gap status"), choices=[("", _("All")), *GAP_LABELS.items()], required=False)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        employees = services.matrix_employees(actor)
        self.fields["employee"].queryset = employees
        self.fields["department"].queryset = Department.objects.filter(pk__in=employees.values("department_id"))
        self.fields["job_role"].queryset = JobRole.objects.filter(pk__in=employees.values("job_role_id"))


class ObservationTargetForm(forms.Form):
    assignment = forms.ModelChoiceField(label=_("Training assignment"), queryset=TrainingAssignment.objects.none())
    competency = forms.ModelChoiceField(label=_("Competency"), queryset=Competency.objects.filter(is_active=True))

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignment"].queryset = services.evaluable_assignments(actor).select_related(
            "employee", "training_version",
        ).order_by("employee__display_name", "training_version__title", "pk")


class TrainingObservationForm(forms.Form):
    phase = forms.ChoiceField(label=_("Evaluation stage"), choices=TrainingCompetencyObservation.Phase.choices)
    rating = forms.TypedChoiceField(label=_("Observed level"), coerce=int)
    evaluated_on = forms.DateField(label=_("Evaluation date"), widget=forms.DateInput(attrs={"type": "date"}))
    observations = forms.CharField(
        label=_("Supporting observations"), max_length=4000, required=False, widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, rating_options, correction=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rating"].choices = [(option["value"], option["label"]) for option in rating_options]
        self.initial["evaluated_on"] = timezone.localdate()
        if correction:
            self.initial.update({
                "phase": correction.phase, "rating": correction.observed_value,
                "evaluated_on": correction.evaluated_on, "observations": correction.observations,
            })
            self.fields["phase"].disabled = True


class FollowUpSubjectForm(forms.Form):
    employee = forms.ModelChoiceField(label=_("Employee"), queryset=Employee.objects.none())

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = services.followup_subjects(actor).order_by("display_name", "pk")


class FollowUpForm(forms.Form):
    title = forms.CharField(label=_("Follow-up subject"), max_length=160)
    objective = forms.CharField(label=_("Objective"), max_length=4000, widget=forms.Textarea(attrs={"rows": 3}))
    reviewer = forms.ModelChoiceField(label=_("Reviewer"), queryset=get_user_model().objects.none())
    competency = forms.ModelChoiceField(
        label=_("Competency"), queryset=Competency.objects.filter(is_active=True), required=False,
    )
    assignment = forms.ModelChoiceField(
        label=_("Training assignment"), queryset=TrainingAssignment.objects.none(), required=False,
    )
    scheduled_for = forms.DateField(
        label=_("Review date"), widget=forms.DateInput(attrs={"type": "date"}), required=False,
    )
    interval_days = forms.IntegerField(
        label=_("Days until review"), min_value=1, max_value=3650, required=False,
        help_text=_("Alternatively enter a date. For example, choose 30, 60 or 90 days."),
    )

    def __init__(self, *args, actor, employee, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reviewer"].queryset = services.followup_reviewers(actor, employee)
        self.fields["assignment"].queryset = employee.training_assignments.exclude(
            status=TrainingAssignment.Status.CANCELLED,
        ).select_related("training_version")


class FollowUpOutcomeForm(forms.Form):
    action = forms.ChoiceField(label=_("Action"))
    observations = forms.CharField(
        label=_("Review observations or cancellation reason"), max_length=4000, widget=forms.Textarea(attrs={"rows": 3}),
    )
    recommendation = forms.CharField(
        label=_("Further development recommendations"), max_length=4000, required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, may_complete, may_cancel, **kwargs):
        super().__init__(*args, **kwargs)
        choices = []
        if may_complete:
            choices.append(("complete", _("Complete follow-up")))
        if may_cancel:
            choices.append(("cancel", _("Cancel follow-up")))
        self.fields["action"].choices = choices
