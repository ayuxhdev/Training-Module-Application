from datetime import datetime, time
from math import ceil

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext as gettext_now
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from accounts.lifecycle_authorization import share_locked_first

from .video_uploads import save_video_duration, video_upload_metadata

from notifications.models import Notification
from notifications.services import create_assignment_notification
from .models import (
    Lesson,
    Module,
    RoleTrainingRequirement,
    Training,
    TrainingAssignment,
    TrainingVersion,
    configure_latest_version_field,
)
from organization.models import Employee, JobRole
from .permissions import assignable_employees, can_assign_company_training
from .prerequisites import lock_prerequisite_catalog


class TrainingForm(forms.ModelForm):
    class Meta:
        model = Training
        fields = ["code", "catalog_title", "description", "is_active"]


class TrainingVersionForm(forms.ModelForm):
    class Meta:
        model = TrainingVersion
        fields = ["version_number", "title", "description", "learning_objectives", "change_summary"]

    def clean_version_number(self):
        number = self.cleaned_data["version_number"]
        if self.instance.training_id and TrainingVersion.objects.filter(
            training_id=self.instance.training_id, version_number=number
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("This training already has that version number."))
        return number


class ModuleForm(forms.ModelForm):
    position = forms.IntegerField(min_value=1, widget=forms.NumberInput(attrs={"step": "1"}))

    class Meta:
        model = Module
        fields = ["title", "description", "position"]

    def clean_position(self):
        position = self.cleaned_data["position"]
        if self.instance.training_version_id and Module.objects.filter(
            training_version_id=self.instance.training_version_id, position=position
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("This version already has a module at that position."))
        return position


class LessonForm(forms.ModelForm):
    position = forms.IntegerField(label=_("Lesson order"), min_value=1, widget=forms.NumberInput(attrs={"step": "1"}))

    class Meta:
        model = Lesson
        fields = ["title", "content_type", "video_file", "body", "position", "is_required", "minimum_watch_percent"]
        labels = {"content_type": _("Lesson type"), "video_file": _("Video file"), "body": _("Written content"), "minimum_watch_percent": _("Minimum watched (%)")}
        help_texts = {
            "video_file": _("Choose MP4, WebM or MOV, up to 2 GB. Video length and integrity information are calculated automatically."),
            "body": _("Required for written lessons."),
            "minimum_watch_percent": _("Percentage of the video a learner must watch, confirmed by the server."),
        }
        widgets = {"video_file": forms.FileInput(attrs={"accept": ".mp4,.webm,.mov"})}
        error_messages = {"video_file": {"empty": _("The selected file is empty. Choose a video file."), "invalid": _("Choose a readable MP4, WebM or MOV video file.")}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.initial["content_type"] = Lesson.ContentType.VIDEO
        if not self.instance.pk and self.instance.module_id:
            last = Lesson.objects.filter(module_id=self.instance.module_id).aggregate(last=Max("position"))["last"]
            self.initial["position"] = (last or 0) + 1

    def clean_position(self):
        position = self.cleaned_data["position"]
        if self.instance.module_id and Lesson.objects.filter(
            module_id=self.instance.module_id, position=position
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("This module already has a lesson at that position."))
        return position

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("content_type") == Lesson.ContentType.TEXT:
            if not cleaned.get("body", "").strip():
                self.add_error("body", _("Enter the written lesson content."))
            cleaned["video_file"] = ""
            self.instance.video_duration_seconds = None
            self.instance.video_checksum = ""
        elif cleaned.get("content_type") == Lesson.ContentType.VIDEO:
            uploaded = cleaned.get("video_file") if "video_file" in self.files else None
            if uploaded and "video_file" not in self.errors:
                try:
                    checksum, duration = video_upload_metadata(uploaded)
                except forms.ValidationError as exc:
                    self.add_error("video_file", exc)
                else:
                    self.instance.video_checksum = checksum
                    self.instance.video_duration_seconds = ceil(duration)
                    self._probed_duration = duration
            elif not self.instance.video_file and "video_file" not in self.errors:
                self.add_error("video_file", _("Choose a video file for this lesson."))
        return cleaned

    def save_playback_duration(self):
        if hasattr(self, "_probed_duration"):
            save_video_duration(
                self.instance.video_checksum, self._probed_duration, using=self.instance._state.db,
            )

    def _update_errors(self, errors):
        messages = {
            "Video checksum must be a lowercase SHA-256 digest.": _("The saved video's integrity information is unavailable. Upload a replacement video."),
            "Video file size could not be determined.": _("The saved video could not be read. Upload a replacement or contact your administrator."),
            "Video files cannot exceed 2GB.": _("Choose a video no larger than 2 GB."),
            "Uploaded file must be a valid video format.": _("The video could not be read as a supported format. Upload a new MP4, WebM or MOV video."),
            "Supported video formats are MP4, WebM, and MOV.": _("Choose an MP4, WebM or MOV video file."),
        }
        error_dict = errors.error_dict if hasattr(errors, "error_dict") else {NON_FIELD_ERRORS: errors.error_list}
        remaining = {}
        for field, field_errors in error_dict.items():
            for error in field_errors:
                if field == NON_FIELD_ERRORS and error.message in messages:
                    self.add_error("video_file", messages[error.message])
                else:
                    remaining.setdefault(field, []).append(error)
        if remaining:
            super()._update_errors(forms.ValidationError(remaining))

    def _post_clean(self):
        # Invalid input already has field errors; don't add secondary constraint errors.
        if not self._errors:
            super()._post_clean()


class TrainingAssignmentForm(forms.ModelForm):
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        label=_("Due date"),
        help_text=_("Optional. The assignment is due by the end of the selected day."),
    )

    class Meta:
        model = TrainingAssignment
        fields = ["employee", "training_version", "due_date"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["employee"].queryset = assignable_employees(user).select_related("department", "job_role")
        self.fields["employee"].label = _("Employee")
        self.fields["training_version"].label = _("Published training version")
        self.fields["training_version"].help_text = _(
            "The latest published version is marked for each training. Older published versions remain available when authorized."
        )
        if not can_assign_company_training(user):
            self.fields["employee"].help_text = _("Only active employees in your authorized reporting scope can be assigned training.")
        self.fields["employee"].empty_label = _("Select an employee")
        versions = TrainingVersion.objects.filter(
            status=TrainingVersion.Status.PUBLISHED, training__is_active=True,
        ).select_related("training")
        self.fields["training_version"].empty_label = _("Select a published training version")
        configure_latest_version_field(
            self.fields["training_version"],
            versions,
            set_default=not self.is_bound and not self.instance.pk and not self.initial.get("training_version"),
            include_status=True,
        )

    def _post_clean(self):
        if self._errors:
            return
        super()._post_clean()

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        version = cleaned.get("training_version")
        if employee and not assignable_employees(self.user).filter(pk=employee.pk).exists():
            self.add_error("employee", _("Choose an active employee in your authorized scope."))
        if version and version.status != TrainingVersion.Status.PUBLISHED:
            self.add_error("training_version", _("Choose a published training version."))
        if employee and version and TrainingAssignment.objects.filter(employee=employee, training_version=version).exists():
            raise forms.ValidationError(_("This employee already has an assignment for that training version."))
        due_date = cleaned.get("due_date")
        if due_date:
            due_at = timezone.make_aware(datetime.combine(due_date, time.max))
            if due_at < timezone.now():
                self.add_error("due_date", _("The due date cannot be in the past."))
        if employee:
            self.instance.department_at_assignment = employee.department
            self.instance.job_role_at_assignment = employee.job_role
        return cleaned

    def save(self, commit=True, *, assigned_by):
        if not self.user or assigned_by.pk != self.user.pk:
            raise forms.ValidationError(_("The assigning account must match the authenticated user."))
        assignment = super().save(commit=False)
        assignment.source = TrainingAssignment.Source.MANUAL
        assignment.assigned_by = assigned_by
        assignment.department_at_assignment = assignment.employee.department
        assignment.job_role_at_assignment = assignment.employee.job_role
        if self.cleaned_data.get("due_date"):
            assignment.due_at = timezone.make_aware(
                datetime.combine(self.cleaned_data["due_date"], time.max)
            )
        if commit:
            with transaction.atomic():
                company_scope = can_assign_company_training(self.user)
                if not company_scope:
                    # Match hierarchy edits: ordered Employee locks first.
                    # Recheck scope only after acquiring these locks.
                    list(Employee.objects.order_by("pk").select_for_update().values_list("pk", flat=True))
                employee = Employee.objects.select_for_update().get(pk=assignment.employee_id)
                # Existing assignment inserts lock the version before the actor's
                # User FK. Preserve that order to avoid a manual/role lock cycle.
                version = TrainingVersion.objects.select_for_update().get(pk=assignment.training_version_id)
                catalog = lock_prerequisite_catalog(version.training_id, using=version._state.db)
                if not catalog.is_active:
                    raise forms.ValidationError({"training_version": _("Choose published training from an active catalog entry.")})
                # Batch assignment locks JobRole before User. Take the role FK
                # lock in the same order, even if the batch has other employees.
                job_role = share_locked_first(JobRole.objects.using(employee._state.db).filter(pk=employee.job_role_id))
                if job_role is None:
                    raise forms.ValidationError({"employee": _("Choose an employee with a valid job role.")})
                actor = get_user_model().objects.select_for_update().filter(pk=self.user.pk).first()
                if company_scope and not can_assign_company_training(actor):
                    # Switching to team scope now would require earlier hierarchy locks.
                    raise forms.ValidationError(_("Your assignment permissions changed. Reload the page and try again."))
                if not assignable_employees(actor).filter(pk=employee.pk).exists():
                    raise forms.ValidationError({
                        "employee": _("You can no longer assign training to this employee. Reload the page and try again."),
                    })
                assignment.employee = employee
                assignment.assigned_by = actor
                assignment.department_at_assignment = employee.department
                assignment.job_role_at_assignment = job_role
                creating = assignment._state.adding
                assignment.save()
                if creating:
                    create_assignment_notification(assignment.pk, Notification.EventType.ASSIGNED)
        return assignment


class RoleTrainingAssignmentForm(forms.Form):
    role_requirement = forms.ModelChoiceField(
        queryset=RoleTrainingRequirement.objects.none(),
        empty_label=_("Select a job-role requirement"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role_requirement"].queryset = RoleTrainingRequirement.objects.filter(
            is_active=True,
            training_version__status=TrainingVersion.Status.PUBLISHED,
        ).select_related("job_role", "training_version__training")
        self.fields["role_requirement"].label_from_instance = lambda requirement: (
            f"{requirement.job_role.name} → "
            f"{requirement.training_version.training.catalog_title} / "
            f"{requirement.training_version.title} ("
            + gettext_now("v%(version)s, %(due)s") % {
                "version": requirement.training_version.version_number,
                "due": ngettext(
                    "due in %(days)s day",
                    "due in %(days)s days",
                    requirement.due_in_days,
                ) % {"days": requirement.due_in_days},
            }
            + ")"
        )


class RoleTrainingRequirementCreateForm(forms.ModelForm):
    class Meta:
        model = RoleTrainingRequirement
        fields = ["job_role", "training_version", "due_in_days", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["job_role"].queryset = JobRole.objects.filter(is_active=True).order_by("name")
        versions = TrainingVersion.objects.filter(
            status=TrainingVersion.Status.PUBLISHED,
        ).select_related("training")
        configure_latest_version_field(
            self.fields["training_version"],
            versions,
            set_default=not self.is_bound and not self.instance.pk and not self.initial.get("training_version"),
            include_status=False,
        )

    def _post_clean(self):
        if self._errors:
            return
        super()._post_clean()


class RoleTrainingRequirementUpdateForm(forms.ModelForm):
    expected_updated_at = forms.DateTimeField(widget=forms.HiddenInput)

    def __init__(self, *args, check_revision=False, **kwargs):
        super().__init__(*args, **kwargs)
        if check_revision:
            self.initial["expected_updated_at"] = self.instance.updated_at.isoformat()
        else:
            self.fields.pop("expected_updated_at")

    def clean_expected_updated_at(self):
        expected = self.cleaned_data["expected_updated_at"]
        if expected != self.instance.updated_at:
            raise forms.ValidationError(_("This role requirement changed. Refresh and review it before continuing."))
        return expected

    class Meta:
        model = RoleTrainingRequirement
        fields = ["due_in_days", "is_active"]
