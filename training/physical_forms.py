from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _, gettext_lazy

from .delivery_forms import attach_response_fields
from .delivery_services import question_payload
from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from .physical_services import eligible_physical_trainers


def physical_session_version_queryset():
    return TrainingVersion.objects.filter(
        delivery_type__in=(TrainingVersion.DeliveryType.PHYSICAL, TrainingVersion.DeliveryType.HYBRID),
        status__in=(TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
    ).select_related("training").order_by("training__catalog_title", "-version_number", "pk")


class PhysicalSessionForm(forms.Form):
    version = forms.ModelChoiceField(queryset=TrainingVersion.objects.none(), label=gettext_lazy("Training version"))
    scheduled_at = forms.DateTimeField(
        label=gettext_lazy("Starts at"),
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    ends_at = forms.DateTimeField(
        label=gettext_lazy("Ends at"), required=False,
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    location = forms.CharField(label=gettext_lazy("Location"), max_length=200)
    trainer = forms.ModelChoiceField(
        queryset=get_user_model().objects.none(),
        label=gettext_lazy("Trainer"),
        error_messages={
            "invalid_choice": gettext_lazy(
                "Choose an active trainer authorized for all requirements of this training version."
            ),
        },
    )
    instructions = forms.CharField(
        label=gettext_lazy("Instructions"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )
    remarks = forms.CharField(
        label=gettext_lazy("Staff remarks"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["version"].queryset = physical_session_version_queryset()
        version = session.training_version if session is not None else None
        if version is None and self.is_bound:
            try:
                version = self.fields["version"].clean(self.data.get(self.add_prefix("version")))
            except ValidationError:
                pass
        self.fields["trainer"].queryset = (
            eligible_physical_trainers(version) if version is not None else get_user_model().objects.none()
        )
        if version is None:
            self.fields["trainer"].help_text = gettext_lazy(
                "Select a training version to load its eligible trainers. Without JavaScript, save once after selecting the version."
            )
        else:
            if not self.fields["trainer"].queryset.exists():
                self.fields["trainer"].help_text = gettext_lazy(
                    "No active trainer has all required permissions for this version."
                )
            else:
                self.fields["trainer"].help_text = gettext_lazy(
                    "Only trainers with all requirements for this training version are listed."
                )
        if session is not None:
            del self.fields["version"]
            self.initial.update({
                "scheduled_at": session.scheduled_at, "ends_at": session.ends_at,
                "location": session.location, "trainer": session.trainer_id,
                "instructions": session.instructions, "remarks": session.remarks,
            })

    @property
    def session_values(self):
        return {
            "scheduled_at": self.cleaned_data["scheduled_at"],
            "ends_at": self.cleaned_data["ends_at"],
            "location": self.cleaned_data["location"],
            "trainer_id": self.cleaned_data["trainer"].pk,
            "instructions": self.cleaned_data["instructions"],
            "remarks": self.cleaned_data["remarks"],
        }


class AssignmentChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, assignment):
        return f"{assignment.employee.display_name} ({assignment.employee.employee_code})"


class PhysicalParticipantForm(forms.Form):
    assignment = AssignmentChoiceField(
        queryset=TrainingAssignment.objects.none(), label=gettext_lazy("Employee assignment"),
    )

    def __init__(self, *args, session, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignment"].queryset = TrainingAssignment.objects.filter(
            training_version_id=session.training_version_id, employee__is_active=True,
            status__in=(TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
        ).exclude(employee__user_id=actor.pk).exclude(
            physical_participations__session=session,
        ).select_related("employee", "training_version").order_by("employee__display_name", "pk")
        if not self.fields["assignment"].queryset.exists():
            self.fields["assignment"].help_text = gettext_lazy(
                "No eligible assigned employees are available for this exact training version."
            )


class PhysicalAttendanceForm(forms.Form):
    attendance = forms.ChoiceField(label=gettext_lazy("Attendance"), choices=(
        (PhysicalTrainingParticipant.Attendance.PRESENT, gettext_lazy("Present")),
        (PhysicalTrainingParticipant.Attendance.ABSENT, gettext_lazy("Absent")),
    ))


class PracticalEvaluationForm(forms.Form):
    marks_obtained = forms.DecimalField(
        label=gettext_lazy("Marks obtained"), min_value=0, max_digits=7, decimal_places=2, required=False,
    )
    remarks = forms.CharField(
        label=gettext_lazy("Remarks"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )
    action = forms.ChoiceField(label=gettext_lazy("Action"), choices=(
        ("pending", gettext_lazy("Save as pending")),
        ("finalized", gettext_lazy("Finalize evaluation")),
    ))

    def __init__(self, *args, participant, **kwargs):
        super().__init__(*args, **kwargs)
        evaluation = getattr(participant, "practical_evaluation", None)
        if evaluation is not None:
            self.initial.update(marks_obtained=evaluation.marks_obtained, remarks=evaluation.remarks)
            if evaluation.status == evaluation.Status.PENDING:
                self.fields["action"].help_text = gettext_lazy(
                    "Draft evaluation — save for later or finalize when evidence is complete."
                )
            if evaluation.status == evaluation.Status.FINALIZED:
                self.fields["action"].choices = (("finalized", _("Save correction")),)
                self.initial["action"] = "finalized"
                self.fields["action"].help_text = gettext_lazy(
                    "Finalized evaluation — this correction remains subject to passing marks and checklist rules."
                )
        version = participant.session.training_version
        self.criteria = [question_payload(criterion) for criterion in version.practical_checklist.all()]
        attach_response_fields(self, self.criteria, existing=evaluation.checklist_answers if evaluation else None)
        if evaluation and evaluation.status == evaluation.Status.FINALIZED:
            for name, field in self.fields.items():
                if name.startswith("response_"):
                    field.disabled = True
        self.fields["marks_obtained"].help_text = (
            _("Maximum %(maximum)s; passing mark %(passing)s.") % {
                "maximum": version.practical_maximum_marks,
                "passing": version.practical_passing_marks,
            }
        )


class SessionStatusForm(forms.Form):
    status = forms.ChoiceField(label=gettext_lazy("Status"), choices=(
        (PhysicalTrainingSession.Status.COMPLETED, gettext_lazy("Completed")),
        (PhysicalTrainingSession.Status.CANCELLED, gettext_lazy("Cancelled")),
    ))
