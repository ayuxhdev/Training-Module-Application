from hashlib import sha256

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.translation import gettext_lazy as _

from .models import Department, Employee, EmployeeExperience, EmployeeQualification, JobRole


PRIVATE_EMPLOYEE_FIELDS = ("date_of_birth", "personal_email", "personal_phone")
PRIVATE_EMPLOYEE_FORMSETS = ("qualifications", "experiences")


def may_manage_linked_user(actor, target):
    if target is None:
        return True
    if target.is_superuser:
        return bool(actor and actor.is_superuser)
    if target.is_staff or target.groups.filter(name="Administrator").exists():
        return bool(actor and (actor.is_superuser or actor.groups.filter(name="Administrator").exists()))
    return True


def employee_profile_revision(employee):
    """Revision for the employee fields and the records edited with them."""
    parts = [str(employee.pk), employee.updated_at.isoformat()]
    for relation in PRIVATE_EMPLOYEE_FORMSETS:
        rows = getattr(employee, relation).order_by("pk").values_list("pk", "updated_at")
        parts.extend(f"{relation}:{pk}:{updated_at.isoformat()}" for pk, updated_at in rows)
    return sha256("|".join(parts).encode()).hexdigest()


class EmployeeForm(forms.ModelForm):
    profile_revision = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def clean_profile_revision(self):
        revision = self.cleaned_data["profile_revision"]
        if revision != employee_profile_revision(self.instance):
            raise forms.ValidationError(_("This employee profile changed. Reload it before saving."), code="stale")
        return revision

    def __init__(self, *args, **kwargs):
        self.actor = kwargs.pop("actor", None)
        self.private_profile = kwargs.pop("private_profile", False)
        check_profile_revision = kwargs.pop("check_profile_revision", False)
        super().__init__(*args, **kwargs)
        if check_profile_revision:
            if not self.is_bound:
                self.initial["profile_revision"] = employee_profile_revision(self.instance)
        else:
            self.fields.pop("profile_revision")
        if self.is_bound and self.add_prefix("designation") not in self.data:
            # Legacy edit posts omit the new optional field.
            self.fields.pop("designation")
        for field in PRIVATE_EMPLOYEE_FIELDS:
            if not self.private_profile or (self.is_bound and self.add_prefix(field) not in self.data):
                self.fields.pop(field)
        if "user" in self.fields:
            self.fields["user"].help_text = (
                _("Optional login account. Linking does not activate an account or assign password or business privileges.")
            )

    def clean_user(self):
        user = self.cleaned_data["user"]
        if user and self.instance.pk and self.instance.user_id == user.pk:
            return user
        if not may_manage_linked_user(self.actor, user):
            raise forms.ValidationError(_("You cannot link a privileged login account."))
        return user

    class Meta:
        model = Employee
        fields = [
            "employee_code", "display_name", "user", "department", "job_role",
            "reporting_manager", "date_joined", "designation", *PRIVATE_EMPLOYEE_FIELDS,
        ]
        widgets = {
            "date_joined": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "date_of_birth": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "personal_phone": forms.TextInput(attrs={"type": "tel"}),
        }


class EmployeeRecordFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        # Reject forged hidden record identifiers, including on rows marked for
        # deletion. Django's instance lookup alone can silently ignore them.
        allowed_ids = {record.pk for record in self.get_queryset()}
        seen = set()
        for index, form in enumerate(self.forms):
            pk_name = self.model._meta.pk.name
            raw_id = form.data.get(form.add_prefix(pk_name))
            try:
                record_id = int(raw_id) if raw_id else None
            except (TypeError, ValueError):
                raise forms.ValidationError(_("An existing profile record is invalid. Reload the form.")) from None
            if index < self.initial_form_count():
                if record_id not in allowed_ids or record_id in seen:
                    raise forms.ValidationError(_("An existing profile record is invalid. Reload the form."))
                seen.add(record_id)
            elif record_id is not None:
                raise forms.ValidationError(_("An existing profile record is invalid. Reload the form."))


EmployeeQualificationFormSet = inlineformset_factory(
    Employee, EmployeeQualification, formset=EmployeeRecordFormSet,
    fields=("kind", "title", "institution", "year_awarded"),
    extra=1, max_num=100, absolute_max=101, validate_max=True,
)
EmployeeExperienceFormSet = inlineformset_factory(
    Employee, EmployeeExperience, formset=EmployeeRecordFormSet,
    fields=("employer", "job_title", "started_on", "ended_on", "description"),
    widgets={
        "started_on": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        "ended_on": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        "description": forms.Textarea(attrs={"rows": 3}),
    },
    extra=1, max_num=100, absolute_max=101, validate_max=True,
)


class EmployeeDirectoryFilterForm(forms.Form):
    q = forms.CharField(
        label=_("Search employees"),
        required=False,
        max_length=150,
        widget=forms.SearchInput(attrs={"autocomplete": "off"}),
    )
    department = forms.ModelChoiceField(
        label=_("Department"),
        queryset=Department.objects.none(),
        required=False,
        empty_label=_("All departments"),
    )
    job_role = forms.ModelChoiceField(
        label=_("Job role"),
        queryset=JobRole.objects.none(),
        required=False,
        empty_label=_("All job roles"),
    )
    status = forms.ChoiceField(
        label=_("Employment status"),
        required=False,
        choices=(("", _("All statuses")), ("active", _("Active")), ("inactive", _("Inactive"))),
    )

    def __init__(self, *args, employees_queryset, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(
            employees__in=employees_queryset,
        ).distinct().order_by("name", "pk")
        self.fields["job_role"].queryset = JobRole.objects.filter(
            employees__in=employees_queryset,
        ).distinct().order_by("name", "pk")


class EmployeeDeactivateForm(forms.Form):
    reason = forms.CharField(
        max_length=1000,
        required=True,
        strip=True,
        widget=forms.Textarea,
    )


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["code", "name", "description", "is_active"]


class JobRoleForm(forms.ModelForm):
    class Meta:
        model = JobRole
        fields = ["code", "name", "description", "is_active"]
