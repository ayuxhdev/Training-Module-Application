"""Private employee profile transport and adapters for the website inline forms."""

from rest_framework import serializers

from audit.services import record_event
from organization.forms import EmployeeExperienceFormSet, EmployeeQualificationFormSet, PRIVATE_EMPLOYEE_FIELDS
from organization.models import EmployeeQualification, validate_birth_date

from .training_management_serializers import ExplicitInputSerializer


class ProfileRecordInput(ExplicitInputSerializer):
    id = serializers.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    delete = serializers.BooleanField(required=False)


class QualificationInput(ProfileRecordInput):
    kind = serializers.ChoiceField(choices=EmployeeQualification.Kind, required=False)
    title = serializers.CharField(max_length=150, required=False)
    institution = serializers.CharField(max_length=150, required=False, allow_blank=True)
    year_awarded = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=9999)


class ExperienceInput(ProfileRecordInput):
    employer = serializers.CharField(max_length=150, required=False)
    job_title = serializers.CharField(max_length=150, required=False)
    started_on = serializers.DateField(required=False)
    ended_on = serializers.DateField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True)


class PrivateProfileInput(ExplicitInputSerializer):
    date_of_birth = serializers.DateField(required=False, allow_null=True, validators=[validate_birth_date])
    personal_email = serializers.EmailField(required=False, allow_blank=True, max_length=254)
    personal_phone = serializers.CharField(required=False, allow_blank=True, max_length=40)
    qualifications = QualificationInput(many=True, required=False, max_length=100)
    experiences = ExperienceInput(many=True, required=False, max_length=100)


def _record_formset(employee, prefix, factory, operations):
    # The caller already holds the Employee lock. Omitted rows are kept;
    # Django receives explicit deletes and validates the final formset limit.
    existing = {row.pk: row for row in getattr(employee, prefix).all()}
    edits, additions = {}, []
    for operation in operations:
        record_id = operation.get("id")
        fields = {key: value for key, value in operation.items() if key not in {"id", "delete"}}
        if record_id is None and fields and not operation.get("delete"):
            additions.append(fields)
        elif record_id in existing and record_id not in edits:
            edits[record_id] = {**fields, "DELETE": operation.get("delete", False)}
        else:
            raise serializers.ValidationError({prefix: ["An existing profile record is invalid. Reload the form."]})

    initial = [
        {**{name: getattr(row, name) for name in factory.form.base_fields}, "id": pk, **edits.get(pk, {})}
        for pk, row in existing.items()
    ]
    data = {f"{prefix}-TOTAL_FORMS": len(initial) + len(additions), f"{prefix}-INITIAL_FORMS": len(initial)}
    for index, row in enumerate(initial + additions):
        data.update({f"{prefix}-{index}-{key}": "" if value is None else value for key, value in row.items()})
    return factory(data=data, instance=employee, prefix=prefix)


def private_inputs(serializer):
    """Move only supplied private scalars into the existing model save."""
    private = serializer.validated_data.pop("private_profile", {})
    serializer.validated_data.update({name: private[name] for name in PRIVATE_EMPLOYEE_FIELDS if name in private})
    return private


def save_private_records(actor, employee, private, changed_fields):
    sections = [name for name in PRIVATE_EMPLOYEE_FIELDS if name in changed_fields]
    for prefix, factory in (("qualifications", EmployeeQualificationFormSet), ("experiences", EmployeeExperienceFormSet)):
        if not private.get(prefix):
            continue
        formset = _record_formset(employee, prefix, factory, private[prefix])
        if not formset.is_valid():
            raise serializers.ValidationError({prefix: {
                "non_field_errors": list(formset.non_form_errors()),
                "rows": {str(index + 1): dict(form.errors) for index, form in enumerate(formset.forms) if form.errors},
            }})
        if formset.has_changed():
            formset.save()
            sections.append(prefix)
    if sections:
        record_event(actor, "organization.employee.private_profile_updated", employee, after={"changed_fields": sections})
