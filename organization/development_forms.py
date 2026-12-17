"""Localized forms for the scoped workforce development website."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from training.models import Training, TrainingAssignment, TrainingVersion, configure_latest_version_field

from . import development_services as services
from .development_models import DevelopmentMilestone, LearningPath
from .models import Employee, JobRole
from .performance_models import Competency, TrainingNeed
from .performance_services import visible_training_needs


DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
NOTES = forms.Textarea(attrs={"rows": 4})


class PlanDraftForm(forms.Form):
    title = forms.CharField(label=_("Plan title"), max_length=160)
    objectives = forms.CharField(label=_("Development objectives"), max_length=4000, widget=NOTES)


class PlanCreateForm(PlanDraftForm):
    employee = forms.ModelChoiceField(label=_("Employee"), queryset=Employee.objects.none())
    reviewer = forms.ModelChoiceField(label=_("Reviewer"), queryset=get_user_model().objects.none())
    period_start = forms.DateField(label=_("Period start"), widget=DATE)
    period_end = forms.DateField(label=_("Period end"), widget=DATE)
    field_order = ("employee", "title", "period_start", "period_end", "objectives", "reviewer")

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = services.plan_subjects(actor).order_by("display_name", "pk")
        requested = self.data.get("employee") if self.is_bound else self.initial.get("employee")
        employee = None
        if isinstance(requested, str) and requested.isascii() and requested.isdecimal() and len(requested) < 19:
            employee = self.fields["employee"].queryset.filter(pk=requested).first()
        self.fields["reviewer"].queryset = services.eligible_reviewers(actor, employee)

    def clean(self):
        fields = super().clean()
        start, end = fields.get("period_start"), fields.get("period_end")
        if start and end and end < start:
            self.add_error("period_end", _("The end date cannot be before the start date."))
        return fields


class PlanTransitionForm(forms.Form):
    notes = forms.CharField(label=_("Review notes"), required=False, max_length=4000, widget=NOTES)


class MilestoneDraftForm(forms.Form):
    title = forms.CharField(label=_("Milestone title"), max_length=160)
    activity = forms.CharField(label=_("Planned activity"), max_length=4000, widget=NOTES)
    competency = forms.ModelChoiceField(label=_("Competency"), queryset=Competency.objects.none(), required=False)
    training_need = forms.ModelChoiceField(label=_("Training recommendation"), queryset=TrainingNeed.objects.none(), required=False)
    training = forms.ModelChoiceField(label=_("Training"), queryset=Training.objects.none(), required=False)
    target_date = forms.DateField(label=_("Target date"), widget=DATE)

    def __init__(self, *args, actor, plan, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["competency"].queryset = Competency.objects.filter(is_active=True)
        self.fields["training"].queryset = Training.objects.filter(is_active=True).order_by("catalog_title")
        self.fields["training_need"].queryset = visible_training_needs(actor).filter(
            evaluation_item__evaluation__employee_id=plan.employee_id,
        ).select_related("training")
        self.fields["training_need"].label_from_instance = lambda item: item.training.catalog_title


class MilestoneProgressForm(forms.Form):
    status = forms.ChoiceField(label=_("Status"), choices=DevelopmentMilestone.Status.choices)
    notes = forms.CharField(label=_("Progress notes"), max_length=4000, widget=NOTES, required=False)
    assignment = forms.ModelChoiceField(label=_("Assignment evidence"), queryset=TrainingAssignment.objects.none(), required=False)

    def __init__(self, *args, plan, milestone, **kwargs):
        super().__init__(*args, **kwargs)
        if milestone.training_id:
            self.fields["assignment"].queryset = TrainingAssignment.objects.filter(
                employee_id=plan.employee_id, training_version__training_id=milestone.training_id,
            ).exclude(status=TrainingAssignment.Status.CANCELLED).select_related("training_version")
            self.fields["assignment"].label_from_instance = lambda item: str(item.training_version)


class TrainingRequestForm(forms.Form):
    employee = forms.ModelChoiceField(label=_("Employee"), queryset=Employee.objects.none())
    training = forms.ModelChoiceField(label=_("Training"), queryset=Training.objects.none(), required=False)
    requested_title = forms.CharField(label=_("Describe a training need"), max_length=160, required=False)
    justification = forms.CharField(label=_("Business justification"), max_length=4000, widget=NOTES)
    competency = forms.ModelChoiceField(label=_("Competency"), queryset=Competency.objects.none(), required=False)
    milestone = forms.ModelChoiceField(label=_("Development milestone"), queryset=DevelopmentMilestone.objects.none(), required=False)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = services.request_subjects(actor).order_by("display_name", "pk")
        self.fields["employee"].initial = services.request_subjects(actor).filter(user_id=actor.pk).first()
        self.fields["training"].queryset = Training.objects.filter(
            is_active=True, versions__status=TrainingVersion.Status.PUBLISHED,
        ).distinct().order_by("catalog_title", "pk")
        self.fields["competency"].queryset = Competency.objects.filter(is_active=True)
        self.fields["milestone"].queryset = DevelopmentMilestone.objects.filter(
            plan__in=services.visible_plans(actor),
        ).select_related("plan__employee").order_by("plan__employee__display_name", "target_date")
        self.fields["milestone"].label_from_instance = lambda item: f"{item.plan.employee.display_name} · {item.title}"


class RequestDecisionForm(forms.Form):
    decision = forms.ChoiceField(label=_("Decision"), choices=(("approve", _("Approve")), ("reject", _("Reject"))))
    training = forms.ModelChoiceField(label=_("Available training"), queryset=Training.objects.none(), required=False)
    due_date = forms.DateField(label=_("Due date"), widget=DATE, required=False)
    reason = forms.CharField(label=_("Decision reason"), max_length=4000, widget=NOTES)

    def __init__(self, *args, item, **kwargs):
        super().__init__(*args, **kwargs)
        if item.training_id:
            self.fields.pop("training")
        else:
            self.fields["training"].queryset = Training.objects.filter(
                is_active=True, versions__status=TrainingVersion.Status.PUBLISHED,
            ).distinct().order_by("catalog_title", "pk")


class LearningPathForm(forms.Form):
    title = forms.CharField(label=_("English title"), max_length=160)
    description = forms.CharField(label=_("English description"), max_length=4000, widget=NOTES, required=False)
    title_hi = forms.CharField(label=_("Hindi title"), max_length=160, required=False)
    description_hi = forms.CharField(label=_("Hindi description"), max_length=4000, widget=NOTES, required=False)
    eligible_role = forms.ModelChoiceField(label=_("Eligible job role"), queryset=JobRole.objects.none(), required=False)
    previous_revision = forms.ModelChoiceField(label=_("Previous revision"), queryset=LearningPath.objects.none(), required=False)

    def __init__(self, *args, path=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["eligible_role"].queryset = JobRole.objects.filter(is_active=True).order_by("name")
        if path is not None:
            self.fields.pop("previous_revision")
        else:
            self.fields["previous_revision"].queryset = LearningPath.objects.exclude(
                status=LearningPath.Status.DRAFT,
            ).filter(next_revision__isnull=True)


class LearningStepForm(forms.Form):
    training_version = forms.ModelChoiceField(label=_("Published training version"), queryset=TrainingVersion.objects.none())
    position = forms.IntegerField(label=_("Step order"), min_value=1, max_value=2147483647)
    is_required = forms.BooleanField(label=_("Required step"), required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        versions = TrainingVersion.objects.filter(
            status=TrainingVersion.Status.PUBLISHED, training__is_active=True,
        ).select_related("training")
        configure_latest_version_field(
            self.fields["training_version"],
            versions,
            set_default=not self.is_bound and not self.initial.get("training_version"),
            include_status=False,
        )


class LearningEnrollmentForm(forms.Form):
    employee = forms.ModelChoiceField(label=_("Employee"), queryset=Employee.objects.none())

    def __init__(self, *args, actor, path, **kwargs):
        super().__init__(*args, **kwargs)
        employees = services.enrollment_subjects(actor)
        if path.eligible_role_id:
            employees = employees.filter(job_role_id=path.eligible_role_id)
        self.fields["employee"].queryset = employees.order_by("display_name", "pk")


class PrerequisiteForm(forms.Form):
    training = forms.ModelChoiceField(label=_("Training"), queryset=Training.objects.none())
    required_training = forms.ModelChoiceField(label=_("Required training"), queryset=Training.objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = Training.objects.filter(is_active=True).order_by("catalog_title", "pk")
        self.fields["training"].queryset = active
        self.fields["required_training"].queryset = active.filter(versions__status=TrainingVersion.Status.PUBLISHED).distinct()
