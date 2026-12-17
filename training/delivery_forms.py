"""Forms for P03 workflows. Services revalidate every write."""

from calendar import monthrange

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from organization.development_access import scoped_employees
from organization.models import Department, Employee
from organization.performance_models import Competency

from .delivery_services import CALENDAR_COMPANY, DIRECTORY_COMPANY, calendar_sessions, trainer_candidates
from .models import Training, TrainingVersion


class CalendarFilters(forms.Form):
    view = forms.ChoiceField(label=_("View"), required=False, choices=(("month", _("Month")), ("agenda", _("Agenda"))))
    start = forms.DateField(label=_("From"), required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(label=_("Through"), required=False, widget=forms.DateInput(attrs={"type": "date"}))
    employee = forms.ModelChoiceField(queryset=Employee.objects.none(), label=_("Employee"), required=False)
    department = forms.ModelChoiceField(queryset=Department.objects.none(), label=_("Department"), required=False)
    trainer = forms.ModelChoiceField(queryset=Employee.objects.none(), label=_("Trainer"), required=False)
    training = forms.ModelChoiceField(queryset=Training.objects.none(), label=_("Training"), required=False)
    status = forms.ChoiceField(label=_("Status"), required=False, choices=(
        ("", _("All")),
        ("SCHEDULED", _("Scheduled")),
        ("ASSIGNED", _("Assigned")),
        ("IN_PROGRESS", _("In progress")),
        ("PENDING", _("Pending")),
        ("COMPLETED", _("Completed")),
        ("CANCELLED", _("Cancelled")),
    ))

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        employees = scoped_employees(actor, CALENDAR_COMPANY)
        sessions = calendar_sessions(actor, employees)
        self.fields["employee"].queryset = employees.order_by("display_name", "pk")
        self.fields["department"].queryset = Department.objects.filter(employees__in=employees).distinct()
        self.fields["trainer"].queryset = trainer_candidates().filter(user__physical_training_sessions__in=sessions).distinct()
        self.fields["training"].queryset = Training.objects.filter(
            Q(versions__assignments__employee__in=employees) | Q(versions__physical_sessions__in=sessions),
        ).distinct()

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start") or timezone.localdate()
        view = cleaned.get("view") or "month"
        if view == "month":
            start = start.replace(day=1)
        end = cleaned.get("end") or start.replace(day=monthrange(start.year, start.month)[1])
        if view == "month":
            end = start.replace(day=monthrange(start.year, start.month)[1])
        if start.year < 1000 or start.year >= 9999 or end.year >= 9999:
            raise forms.ValidationError(_("Choose a supported calendar date."))
        cleaned.update(start=start, end=end, view=view)
        return cleaned


class TrainerProfileForm(forms.Form):
    employee = forms.ModelChoiceField(queryset=trainer_candidates().none(), label=_("Trainer"))
    specializations = forms.CharField(label=_("Specializations"), max_length=250, required=False)
    competencies = forms.ModelMultipleChoiceField(
        queryset=Competency.objects.filter(is_active=True), label=_("Competencies"), required=False,
    )
    availability = forms.CharField(label=_("Availability"), max_length=300, required=False)
    is_listed = forms.BooleanField(label=_("List in trainer directory"), required=False, initial=True)

    def __init__(self, *args, actor, profile=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = trainer_candidates().filter(pk__in=scoped_employees(actor, DIRECTORY_COMPANY))
        if profile:
            self.fields["employee"].disabled = True
            self.initial.update(
                employee=profile.employee_id, specializations=profile.specializations,
                competencies=list(profile.competencies.values_list("pk", flat=True)),
                availability=profile.availability, is_listed=profile.is_listed,
            )


def draft_versions(mode):
    versions = TrainingVersion.objects.filter(status=TrainingVersion.Status.DRAFT)
    if mode == "checklists":
        versions = versions.filter(practical_maximum_marks__isnull=False)
    return versions.select_related("training")


class VersionQuestionForm(forms.ModelForm):
    def __init__(self, *args, mode, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["training_version"].label = _("Draft training version")
        self.fields["training_version"].queryset = draft_versions(mode)
        if self.instance.pk:
            self.fields["training_version"].disabled = True


def attach_response_fields(form, questions, *, existing=None, feedback=False):
    existing = existing or {}
    for question in questions:
        key = str(question["id"])
        initial = existing.get(key)
        options = {
            "label": question["prompt"],
            "required": question["required"] and feedback,
            "initial": initial,
        }
        if question["kind"] == "COMPLETION":
            field = forms.TypedChoiceField(
                choices=(("", _("Not recorded")), ("yes", _("Completed")), ("no", _("Not completed"))),
                coerce=lambda value: value == "yes", empty_value=None,
                **{**options, "initial": "" if initial is None else "yes" if initial else "no"},
            )
        elif question["kind"] == "RATING":
            field = forms.IntegerField(min_value=1 if feedback else 0, max_value=question["maximum_rating"], **options)
        else:
            field = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 3}), **options)
        if question["required"] and not feedback:
            field.help_text = _("A response is required before finalizing this evaluation.")
        form.fields[f"response_{key}"] = field


def response_values(form):
    return {
        key.removeprefix("response_"): value
        for key, value in form.cleaned_data.items()
        if key.startswith("response_") and value is not None and value != ""
    }


class FeedbackForm(forms.Form):
    def __init__(self, *args, questions, **kwargs):
        super().__init__(*args, **kwargs)
        attach_response_fields(self, questions, feedback=True)
