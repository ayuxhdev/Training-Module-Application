from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from organization.models import Department, JobRole
from training.models import Training, TrainingAssignment, TrainingVersion

from .queries import DATE_BASIS_CHOICES, PERIOD_CHOICES, resolve_period_bounds


class PeriodFilterForm(forms.Form):
    date_basis = forms.ChoiceField(
        label=_("Date basis"),
        choices=DATE_BASIS_CHOICES,
        required=False,
    )
    period = forms.ChoiceField(
        label=_("Period"),
        choices=PERIOD_CHOICES,
        required=False,
    )
    date_from = forms.DateField(
        label=_("From date"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        label=_("To date"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        date_basis = cleaned.get("date_basis") or "assigned_at"
        period = cleaned.get("period") or ""
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        try:
            bounds = resolve_period_bounds(
                period=period,
                date_from=date_from,
                date_to=date_to,
                date_basis=date_basis,
            )
        except ValidationError as exc:
            for field, messages in exc.message_dict.items():
                for message in messages:
                    self.add_error(field if field in self.fields else None, message)
            return cleaned
        cleaned["date_basis"] = bounds["date_basis"]
        cleaned["period"] = bounds["period"]
        cleaned["date_from"] = bounds["date_from"]
        cleaned["date_to"] = bounds["date_to"]
        return cleaned


class AssignmentReportFilterForm(PeriodFilterForm):
    status = forms.ChoiceField(label=_("Status"), required=False)
    department = forms.ModelChoiceField(
        label=_("Department"), queryset=Department.objects.none(), required=False,
    )
    job_role = forms.ModelChoiceField(
        label=_("Job role"), queryset=JobRole.objects.none(), required=False,
    )
    training = forms.ModelChoiceField(
        label=_("Training"), queryset=Training.objects.none(), required=False,
    )
    training_version = forms.ModelChoiceField(
        label=_("Training version"), queryset=TrainingVersion.objects.none(), required=False,
    )
    overdue_only = forms.BooleanField(label=_("Overdue only"), required=False)

    field_order = (
        "status",
        "department",
        "job_role",
        "training",
        "training_version",
        "date_basis",
        "period",
        "date_from",
        "date_to",
        "overdue_only",
    )

    def __init__(self, *args, assignment_queryset, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(self.field_order)
        self.fields["status"].choices = [
            ("", _("All statuses")),
            *((value, _(label)) for value, label in TrainingAssignment.Status.choices),
        ]
        scoped_assignments = assignment_queryset.order_by()
        self.fields["department"].queryset = Department.objects.filter(
            pk__in=scoped_assignments.values("department_at_assignment_id"),
        ).order_by("name", "pk")
        self.fields["job_role"].queryset = JobRole.objects.filter(
            pk__in=scoped_assignments.values("job_role_at_assignment_id"),
        ).order_by("name", "pk")
        self.fields["training"].queryset = Training.objects.filter(
            pk__in=scoped_assignments.values("training_version__training_id"),
        ).order_by("catalog_title", "pk")
        self.fields["training_version"].queryset = TrainingVersion.objects.filter(
            pk__in=scoped_assignments.values("training_version_id"),
        ).select_related("training").order_by("training__catalog_title", "version_number")
