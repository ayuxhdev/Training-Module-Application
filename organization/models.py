from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from config.model_utils import TimestampedModel, protect_delete, require

# Import the separate performance models for Django app discovery.
from . import performance_models  # noqa: F401


def validate_birth_date(value):
    if value > timezone.localdate():
        raise ValidationError(_("Date of birth cannot be in the future."))


def validate_award_year(value):
    if value > timezone.localdate().year:
        raise ValidationError(_("Award year cannot be in the future."))


class Department(TimestampedModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120, db_index=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate departments instead of deleting them.")


class JobRole(TimestampedModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate job roles instead of deleting them.")


class Employee(TimestampedModel):
    employee_code = models.CharField(max_length=30, unique=True)
    display_name = models.CharField(max_length=150)
    designation = models.CharField(max_length=150, blank=True, default="", db_default="")
    date_of_birth = models.DateField(null=True, blank=True, validators=[validate_birth_date])
    personal_email = models.EmailField(blank=True, default="", db_default="")
    personal_phone = models.CharField(max_length=40, blank=True, default="", db_default="")
    # Reserved for a future private storage key. No upload or URL handling.
    photo_key = models.CharField(max_length=255, blank=True, default="", db_default="", editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                               null=True, blank=True, related_name="employee")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="employees")
    job_role = models.ForeignKey(JobRole, on_delete=models.PROTECT, related_name="employees")
    reporting_manager = models.ForeignKey("self", on_delete=models.PROTECT, null=True,
                                          blank=True, related_name="direct_reports")
    date_joined = models.DateField()
    is_active = models.BooleanField(default=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    deactivation_reason = models.TextField(blank=True)

    class Meta:
        permissions = [
            ("view_employee_private_profile", "Can view private employee profile fields"),
            ("change_employee_private_profile", "Can change private employee profile fields"),
            ("view_company_employee_directory", "Can view company-wide employee directory"),
            ("view_organization_chart", "Can view visual organization chart"),
        ]
        constraints = [
            # MySQL CHECK expressions cannot reference the auto-increment PK.
            # Self-reporting and longer cycles are validated in clean().
            models.CheckConstraint(condition=(Q(is_active=True, deactivated_at__isnull=True) |
                                              Q(is_active=False, deactivated_at__isnull=False)),
                                   name="employee_active_dates"),
        ]
        indexes = [models.Index(fields=["department", "is_active"], name="employee_dept_active_idx"),
                   models.Index(fields=["job_role", "is_active"], name="employee_role_active_idx")]

    @property
    def age(self):
        if self.date_of_birth is None:
            return None
        birthday = self.date_of_birth
        today = timezone.localdate()
        anniversary_pending = (today.month, today.day) < (birthday.month, birthday.day)
        return today.year - birthday.year - anniversary_pending

    @property
    def initials(self):
        return "".join(part[0] for part in self.display_name.split()[:2]).upper()

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["employee_code"])
        if old and old.user_id:
            self.require_unchanged(old, ["user_id"])
        visited = {self.pk} if self.pk else set()
        manager_id = self.reporting_manager_id
        while manager_id:
            require(manager_id not in visited, "Reporting relationships cannot contain a cycle.")
            visited.add(manager_id)
            manager_id = Employee.objects.filter(pk=manager_id).values_list("reporting_manager_id", flat=True).first()
        require(self.is_active or bool(self.deactivation_reason.strip()), "Deactivation requires a reason.")

    def lock_parents(self, using):
        old = self.original()
        if self.reporting_manager_id and (not old or old.reporting_manager_id != self.reporting_manager_id):
            # Hierarchy edits are rare in this single-factory V1. Serialize them
            # to prevent two concurrent individually-valid edits forming a cycle.
            list(Employee.objects.using(using).order_by("pk").select_for_update().values_list("pk", flat=True))

    def save(self, *args, **kwargs):
        # An inactive employee must never retain an enabled linked login.
        with transaction.atomic(using=kwargs.get("using") or self._state.db):
            if not self.is_active and self.deactivated_at is None:
                self.deactivated_at = timezone.now()
            result = super().save(*args, **kwargs)
            if not self.is_active and self.user_id:
                get_user_model().objects.using(self._state.db).filter(pk=self.user_id).update(is_active=False)
            return result

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate employees instead of deleting their history.")

    def __str__(self):
        return f"{self.employee_code} - {self.display_name}"


class EmployeeQualification(TimestampedModel):
    class Kind(models.TextChoices):
        EDUCATION = "EDUCATION", "Education"
        PROFESSIONAL = "PROFESSIONAL", "Professional qualification"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="qualifications")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    title = models.CharField(max_length=150)
    institution = models.CharField(max_length=150, blank=True)
    year_awarded = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(9999), validate_award_year],
    )

    class Meta:
        ordering = ["kind", "-year_awarded", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=("EDUCATION", "PROFESSIONAL")),
                name="employee_qualification_kind",
            ),
            models.CheckConstraint(
                condition=Q(year_awarded__isnull=True) | Q(year_awarded__range=(1, 9999)),
                name="employee_qualification_year",
            ),
        ]

    def lock_parents(self, using):
        Employee.objects.using(using).select_for_update().get(pk=self.employee_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["employee_id"])
        if isinstance(self.title, str) and not self.title.strip():
            raise ValidationError({"title": _("Enter a qualification title.")})


class EmployeeExperience(TimestampedModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="experiences")
    employer = models.CharField(max_length=150)
    job_title = models.CharField(max_length=150)
    started_on = models.DateField()
    ended_on = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_on", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(ended_on__isnull=True) | Q(ended_on__gte=F("started_on")),
                name="employee_experience_date_order",
            ),
        ]

    def lock_parents(self, using):
        Employee.objects.using(using).select_for_update().get(pk=self.employee_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["employee_id"])
        errors = {}
        if isinstance(self.employer, str) and not self.employer.strip():
            errors["employer"] = "Enter an employer name."
        if isinstance(self.job_title, str) and not self.job_title.strip():
            errors["job_title"] = "Enter a job title."
        if (
            isinstance(self.started_on, date)
            and isinstance(self.ended_on, date)
            and self.ended_on < self.started_on
        ):
            errors["ended_on"] = "End date must be on or after the start date."
        if errors:
            raise ValidationError(errors)


# Register employee development extensions with the existing application.
from . import competency_models, development_models  # noqa: E402, F401
