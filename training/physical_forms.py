from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import PhysicalTrainingParticipant, PhysicalTrainingSession, TrainingAssignment, TrainingVersion
from .physical_services import RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION


class PhysicalSessionForm(forms.Form):
    version = forms.ModelChoiceField(queryset=TrainingVersion.objects.none(), label="Training version")
    scheduled_at = forms.DateTimeField(
        label="Starts at",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    location = forms.CharField(max_length=200)
    trainer = forms.ModelChoiceField(queryset=get_user_model().objects.none())
    instructions = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    remarks = forms.CharField(
        label="Staff remarks", required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["version"].queryset = TrainingVersion.objects.filter(
            delivery_type__in=(TrainingVersion.DeliveryType.PHYSICAL, TrainingVersion.DeliveryType.HYBRID),
            status__in=(TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED),
        ).select_related("training").order_by("training__catalog_title", "-version_number", "pk")
        permissions = [item.split(".")[1] for item in (RECORD_PHYSICAL_ATTENDANCE, RECORD_PRACTICAL_EVALUATION)]
        self.fields["trainer"].queryset = get_user_model().objects.filter(
            is_active=True,
        ).exclude(employee__is_active=False).filter(
            Q(is_superuser=True)
            | Q(user_permissions__content_type__app_label="training", user_permissions__codename__in=permissions)
            | Q(groups__permissions__content_type__app_label="training", groups__permissions__codename__in=permissions),
        ).distinct().order_by("username", "pk")
        if session is not None:
            del self.fields["version"]
            self.initial.update({
                "scheduled_at": session.scheduled_at, "location": session.location, "trainer": session.trainer_id,
                "instructions": session.instructions, "remarks": session.remarks,
            })

    @property
    def session_values(self):
        return {
            "scheduled_at": self.cleaned_data["scheduled_at"],
            "location": self.cleaned_data["location"],
            "trainer_id": self.cleaned_data["trainer"].pk,
            "instructions": self.cleaned_data["instructions"],
            "remarks": self.cleaned_data["remarks"],
        }


class AssignmentChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, assignment):
        return f"{assignment.employee.display_name} ({assignment.employee.employee_code})"


class PhysicalParticipantForm(forms.Form):
    assignment = AssignmentChoiceField(queryset=TrainingAssignment.objects.none(), label="Employee assignment")

    def __init__(self, *args, session, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignment"].queryset = TrainingAssignment.objects.filter(
            training_version_id=session.training_version_id, employee__is_active=True,
            status__in=(TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS),
        ).exclude(employee__user_id=actor.pk).exclude(
            physical_participations__session=session,
        ).select_related("employee", "training_version").order_by("employee__display_name", "pk")


class PhysicalAttendanceForm(forms.Form):
    attendance = forms.ChoiceField(choices=(
        (PhysicalTrainingParticipant.Attendance.PRESENT, "Present"),
        (PhysicalTrainingParticipant.Attendance.ABSENT, "Absent"),
    ))


class PracticalEvaluationForm(forms.Form):
    marks_obtained = forms.DecimalField(label="Marks obtained", min_value=0, max_digits=7, decimal_places=2, required=False)
    remarks = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    action = forms.ChoiceField(choices=(("pending", "Save as pending"), ("finalized", "Finalize evaluation")))

    def __init__(self, *args, participant, **kwargs):
        super().__init__(*args, **kwargs)
        evaluation = getattr(participant, "practical_evaluation", None)
        if evaluation is not None:
            self.initial.update(marks_obtained=evaluation.marks_obtained, remarks=evaluation.remarks)
            if evaluation.status == evaluation.Status.FINALIZED:
                self.fields["action"].choices = (("finalized", "Save correction"),)
                self.initial["action"] = "finalized"
        version = participant.session.training_version
        self.fields["marks_obtained"].help_text = (
            f"Maximum {version.practical_maximum_marks}; passing mark {version.practical_passing_marks}."
        )


class SessionStatusForm(forms.Form):
    status = forms.ChoiceField(choices=(
        (PhysicalTrainingSession.Status.COMPLETED, "Completed"),
        (PhysicalTrainingSession.Status.CANCELLED, "Cancelled"),
    ))
