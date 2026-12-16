from collections.abc import Mapping

from django.utils.translation import gettext as _
from rest_framework import serializers

from organization.forms import employee_profile_revision, may_manage_linked_user
from organization.models import Department, Employee, JobRole

from .employee_private_profiles import PrivateProfileInput


class ReferenceSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class OrganizationReferenceSerializer(ReferenceSummarySerializer):
    description = serializers.CharField()
    is_active = serializers.BooleanField()


class OrganizationReferenceWriteSerializer(serializers.ModelSerializer):
    class Meta:
        fields = ("id", "code", "name", "description", "is_active")
        read_only_fields = ("id",)

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unexpected = set(data) - {"code", "name", "description", "is_active"}
            if unexpected:
                raise serializers.ValidationError({field: ["This field is not writable."] for field in sorted(unexpected)})
        return super().to_internal_value(data)


class DepartmentWriteSerializer(OrganizationReferenceWriteSerializer):
    class Meta(OrganizationReferenceWriteSerializer.Meta):
        model = Department


class JobRoleWriteSerializer(OrganizationReferenceWriteSerializer):
    class Meta(OrganizationReferenceWriteSerializer.Meta):
        model = JobRole


class EmployeeDirectorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee_code = serializers.CharField()
    display_name = serializers.CharField()
    department = ReferenceSummarySerializer()
    job_role = ReferenceSummarySerializer()
    # The portal shows this relationship's name, not access to the manager's record.
    reporting_manager = serializers.CharField(source="reporting_manager.display_name", default=None)
    is_active = serializers.BooleanField()


class EmployeeDirectoryDetailSerializer(EmployeeDirectorySerializer):
    designation = serializers.CharField(read_only=True, allow_blank=True)
    reporting_manager_id = serializers.IntegerField(read_only=True, allow_null=True)
    date_joined = serializers.DateField()
    login_status = serializers.SerializerMethodField()
    profile_revision = serializers.SerializerMethodField()

    def get_profile_revision(self, employee):
        return employee_profile_revision(employee)

    def get_login_status(self, employee):
        if employee.user_id is None:
            return "NOT_LINKED"
        return "ACTIVE" if employee.user.is_active else "INACTIVE"


class EmployeeDirectoryProfileSerializer(EmployeeDirectoryDetailSerializer):
    initials = serializers.CharField(read_only=True)
    profile = serializers.SerializerMethodField()

    def get_profile(self, employee):
        request = self.context.get("request")
        if request is None:
            return None

        from organization.profile_history import employee_profile_data

        data = employee_profile_data(request.user, employee)
        learning = data["learning"]
        private = data["private_profile"]
        return {
            "private_profile": (
                {
                    "date_of_birth": private["date_of_birth"].isoformat() if private["date_of_birth"] else None,
                    "age": private["age"],
                    "personal_email": private["personal_email"],
                    "personal_phone": private["personal_phone"],
                    "qualifications": [
                        {
                            "id": item.pk,
                            "kind": item.kind,
                            "title": item.title,
                            "institution": item.institution,
                            "year_awarded": item.year_awarded,
                        }
                        for item in private["qualifications"]
                    ],
                    "experiences": [
                        {
                            "id": item.pk,
                            "employer": item.employer,
                            "job_title": item.job_title,
                            "started_on": item.started_on.isoformat(),
                            "ended_on": item.ended_on.isoformat() if item.ended_on else None,
                            "description": item.description,
                        }
                        for item in private["experiences"]
                    ],
                }
                if private is not None else None
            ),
            "can_view_assignments": learning["can_view_assignments"],
            "assignments": [
                {
                    "id": item.pk,
                    "training": item.training_version.training.catalog_title,
                    "version_title": item.training_version.title,
                    "version_number": item.training_version.version_number,
                    "status": item.status,
                    "assigned_at": item.assigned_at.isoformat(),
                    "due_at": item.due_at.isoformat() if item.due_at else None,
                    "completed_at": item.completed_at.isoformat() if item.completed_at else None,
                }
                for item in learning["assignments"]
            ],
            "assessments": [
                {
                    "title": item.assessment.title,
                    "status": item.status,
                    "passed": item.passed,
                    "score_points": str(item.score_points) if item.score_points is not None else None,
                    "maximum_points": str(item.maximum_points),
                    "submitted_at": item.submitted_at.isoformat(),
                    "finalization_reason": item.finalization_reason,
                }
                for item in learning["attempts"]
            ],
            "practical_evaluations": [
                {
                    "training": item["training"],
                    "training_version": item["training_version"],
                    "scheduled_at": item["scheduled_at"].isoformat(),
                    "status": item["status"],
                    "passed": item["passed"],
                    "attendance": item["attendance"],
                }
                for item in learning["practical_evaluations"]
            ],
            "can_view_certificates": learning["can_view_certificates"],
            "certificates": [
                {
                    "id": item["pk"],
                    "number": item["number"],
                    "title": item["title"],
                    "issued_at": item["issued_at"].isoformat(),
                    "revoked_at": item["revoked_at"].isoformat() if item["revoked_at"] else None,
                }
                for item in learning["certificates"]
            ],
            "can_view_competencies": data["competencies_visible"],
            "competencies": [
                {
                    "name": item["competency"],
                    "expected_level": item["expected_level"],
                    "observed_level": item["observed"]["observed_level"] if item["observed"] else None,
                    "status": item["status"],
                }
                for item in data["competencies"]
            ],
            "can_view_performance": data["performance_visible"],
            "performance": [
                {
                    "period_start": item.period_start.isoformat(),
                    "period_end": item.period_end.isoformat(),
                    "status": item.status,
                }
                for item in data["performance_history"]
            ],
        }


class EmployeeDirectoryFilterSerializer(serializers.Serializer):
    search = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=150,
        trim_whitespace=True,
    )
    department_id = serializers.IntegerField(
        required=False,
        min_value=1,
    )
    job_role_id = serializers.IntegerField(
        required=False,
        min_value=1,
    )
    is_active = serializers.BooleanField(
        required=False,
    )


class EmployeeProfileWriteSerializer(serializers.ModelSerializer):
    private_profile = PrivateProfileInput(required=False, write_only=True)
    profile_revision = serializers.RegexField(r"\A[a-f0-9]{64}\Z", write_only=True, trim_whitespace=False)

    class Meta:
        model = Employee
        fields = ("display_name", "department", "job_role", "reporting_manager", "date_joined", "designation", "private_profile", "profile_revision")

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            if "profile_revision" in data and "profile_revision" in self.fields and not isinstance(data["profile_revision"], str):
                raise serializers.ValidationError({"profile_revision": [_("Not a valid string.")]})
            unexpected = set(data) - set(self.Meta.fields)
            if unexpected:
                raise serializers.ValidationError({field: ["This field is not writable."] for field in sorted(unexpected)})
        return super().to_internal_value(data)


class EmployeeCreateSerializer(EmployeeProfileWriteSerializer):
    class Meta(EmployeeProfileWriteSerializer.Meta):
        fields = (
            "employee_code", "display_name", "user", "department", "job_role", "reporting_manager", "date_joined",
            "designation", "private_profile",
        )

    def validate_user(self, user):
        actor = getattr(self.context.get("request"), "user", None)
        if not may_manage_linked_user(actor, user):
            raise serializers.ValidationError(_("You cannot link a privileged login account."))
        return user


class EmployeeDeactivationSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unexpected = set(data) - {"reason"}
            if unexpected:
                raise serializers.ValidationError({field: [_("This field is not writable.")] for field in sorted(unexpected)})
            if "reason" in data and not isinstance(data["reason"], str):
                raise serializers.ValidationError({"reason": [_("Enter a deactivation reason.")]})
        return super().to_internal_value(data)


class ManagementMetricsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    assigned = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    completed = serializers.IntegerField()
    cancelled = serializers.IntegerField()
    overdue = serializers.IntegerField()
    eligible = serializers.IntegerField()
    completion_percent = serializers.FloatField()


class RecentFailureSerializer(serializers.Serializer):
    assessment_title = serializers.CharField(source="assessment.title")
    employee_name = serializers.CharField(source="assignment.employee.display_name")
    score_points = serializers.DecimalField(max_digits=12, decimal_places=2)
    maximum_points = serializers.DecimalField(max_digits=12, decimal_places=2)
    submitted_at = serializers.DateTimeField()


class IncompleteEmployeeSerializer(serializers.Serializer):
    employee_id = serializers.IntegerField(source="pk")
    employee_name = serializers.CharField(source="display_name")
    incomplete_assignment_count = serializers.IntegerField()
    overdue_assignment_count = serializers.IntegerField()


class ManagementDashboardSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=("company", "team"))
    dashboard_mode = serializers.ChoiceField(choices=("executive", "operational", "team"))
    can_view_detailed_reports = serializers.BooleanField()
    can_export_reports = serializers.BooleanField()
    can_export_summary = serializers.BooleanField()
    can_view_org_chart = serializers.BooleanField()
    metrics = ManagementMetricsSerializer()
    summary = serializers.DictField(child=serializers.IntegerField())
    department_summaries = serializers.ListField(child=serializers.DictField())
    recent_failures = RecentFailureSerializer(many=True)
    incomplete_employees = IncompleteEmployeeSerializer(many=True)


class DashboardPeriodQuerySerializer(serializers.Serializer):
    date_basis = serializers.ChoiceField(choices=("assigned_at", "due_at", "completed_at"), required=False)
    period = serializers.ChoiceField(choices=("", "7d", "30d", "90d", "ytd", "custom"), required=False, allow_blank=True)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)

    def validate(self, values):
        date_from = values.get("date_from")
        date_to = values.get("date_to")
        if date_from is not None and date_to is not None and date_from > date_to:
            raise serializers.ValidationError({"date_to": _("End date cannot precede start date.")})
        return values


class OrganizationChartQuerySerializer(serializers.Serializer):
    department = serializers.IntegerField(min_value=1, required=False)
    include_inactive = serializers.BooleanField(required=False)
