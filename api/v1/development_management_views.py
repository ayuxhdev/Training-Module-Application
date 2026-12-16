"""Scoped REST adapters for F16.10 competency configuration, observations, IDPs, learning paths and follow-ups."""

from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _, override
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from accounts.website_access import website_account_is_eligible
from organization import competency_services as competency
from organization import development_services as development
from organization import performance_services as performance
from organization.competency_models import TrainingCompetencyObservation
from organization.development_access import scoped_employees
from organization.development_forms import MilestoneDraftForm, MilestoneProgressForm
from organization.development_models import (
    DevelopmentMilestone, DevelopmentPlan, LearningPath, LearningPathEnrollment, TrainingPrerequisite,
)
from organization.models import Department, Employee, JobRole
from organization.performance_forms import (
    CompetencyForm, CompetencyTargetForm, RatingLevelForm, RatingScaleForm, TrainingMappingForm,
)
from organization.performance_models import (
    Competency, JobRoleCompetencyTarget, RatingLevel, RatingScale, TrainingCompetencyMapping, TrainingNeed,
)
from organization.performance_views import CONFIG_SECTIONS
from training.models import Training, TrainingAssignment, TrainingVersion, latest_published_version_ids
from training.prerequisites import configure_prerequisite

from .development_serializers import (
    CompetencyConfigSerializer, ConfigSearchSerializer, EmployeeFilterSerializer, FollowUpCreateSerializer,
    MilestoneProgressSerializer, MilestoneRemoveSerializer, MilestoneWriteSerializer, ObservationCreateSerializer,
    OptionSearchSerializer, PathCatalogFilterSerializer, PathDraftEditSerializer, PathDraftSerializer, PathEnrollSerializer,
    PathStepRemoveSerializer, PathStepWriteSerializer, PathTransitionSerializer, PlanCreateSerializer,
    PlanDraftEditSerializer, PlanTransitionSerializer, PrerequisiteCreateSerializer, RatingLevelConfigSerializer,
    RatingScaleConfigSerializer, RoleTargetConfigSerializer, TrainingMappingConfigSerializer,
)
from .development_views import DevelopmentAPIView, _validated
from .assignment_monitoring_views import can_monitor_employee


CONFIG_INPUT_SERIALIZERS = {
    "rating-scales": RatingScaleConfigSerializer,
    "rating-levels": RatingLevelConfigSerializer,
    "competencies": CompetencyConfigSerializer,
    "role-targets": RoleTargetConfigSerializer,
    "training-mappings": TrainingMappingConfigSerializer,
}


def _require_performance_config(actor):
    if not website_account_is_eligible(actor) or not actor.has_perm(performance.CONFIGURE):
        raise PermissionDenied


def _require_path_configure(actor):
    if not website_account_is_eligible(actor) or not actor.has_perm(development.CONFIGURE):
        raise PermissionDenied


def _require_observation_author(actor):
    if not website_account_is_eligible(actor) or not actor.has_perms((
        performance.EVALUATE, performance.VIEW_EVALUATIONS, competency.VIEW,
    )):
        raise PermissionDenied


def _config_section_or_404(section):
    if section not in CONFIG_SECTIONS:
        from django.http import Http404

        raise Http404
    return CONFIG_SECTIONS[section]


def _serialize_config_record(section, record):
    title, form_class, _related, _ordering = _config_section_or_404(section)
    base = {
        "id": record.pk,
        "section": section,
        "section_title": str(title),
        "fixed_fields": list(getattr(form_class, "fixed_fields", ())),
        "version_token": performance.configuration_version_token(record),
    }
    if section == "rating-scales":
        return {**base, "name": record.name, "description": record.description, "is_active": record.is_active}
    if section == "rating-levels":
        return {
            **base,
            "scale_id": record.scale_id,
            "scale_name": record.scale.name,
            "scale_is_active": record.scale.is_active,
            "value": record.value,
            "label": record.label,
        }
    if section == "competencies":
        return {**base, "name": record.name, "description": record.description, "is_active": record.is_active}
    if section == "role-targets":
        return {
            **base,
            "job_role_id": record.job_role_id,
            "job_role_name": record.job_role.name,
            "competency_id": record.competency_id,
            "competency_name": record.competency.name,
            "expected_level_id": record.expected_level_id,
            "expected_level_label": str(record.expected_level),
            "scale_id": record.expected_level.scale_id,
            "value": record.expected_level.value,
            "is_active": record.is_active,
        }
    return {
        **base,
        "training_id": record.training_id,
        "training_title": record.training.catalog_title,
        "training_code": record.training.code,
        "competency_id": record.competency_id,
        "competency_name": record.competency.name,
        "is_active": record.is_active,
    }


def _config_form_payload(section, data, record):
    if section == "rating-scales":
        return {"name": data["name"], "description": data.get("description", ""), "is_active": data["is_active"]}
    if section == "rating-levels":
        if record is not None:
            if data.get("scale_id") is not None and data["scale_id"] != record.scale_id:
                raise performance.ValidationError({"scale_id": _("Scale cannot be changed after creation.")})
            if data.get("value") is not None and data["value"] != record.value:
                raise performance.ValidationError({"value": _("Numeric value cannot be changed after creation.")})
            return {"label": data["label"]}
        if data.get("scale_id") is None or data.get("value") is None:
            raise performance.ValidationError(_("Select a rating scale and numeric value."))
        return {"scale": str(data["scale_id"]), "value": str(data["value"]), "label": data["label"]}
    if section == "competencies":
        return {"name": data["name"], "description": data.get("description", ""), "is_active": data["is_active"]}
    if section == "role-targets":
        if record is not None:
            if data.get("job_role_id") is not None and data["job_role_id"] != record.job_role_id:
                raise performance.ValidationError({"job_role_id": _("Job role cannot be changed after creation.")})
            if data.get("competency_id") is not None and data["competency_id"] != record.competency_id:
                raise performance.ValidationError({"competency_id": _("Competency cannot be changed after creation.")})
            return {"expected_level": str(data["expected_level_id"]), "is_active": data["is_active"]}
        if data.get("job_role_id") is None or data.get("competency_id") is None:
            raise performance.ValidationError(_("Select a job role and competency."))
        return {
            "job_role": str(data["job_role_id"]),
            "competency": str(data["competency_id"]),
            "expected_level": str(data["expected_level_id"]),
            "is_active": data["is_active"],
        }
    if record is not None:
        if data.get("training_id") is not None and data["training_id"] != record.training_id:
            raise performance.ValidationError({"training_id": _("Training course cannot be changed after creation.")})
        if data.get("competency_id") is not None and data["competency_id"] != record.competency_id:
            raise performance.ValidationError({"competency_id": _("Competency cannot be changed after creation.")})
        return {"is_active": data["is_active"]}
    if data.get("training_id") is None or data.get("competency_id") is None:
        raise performance.ValidationError(_("Select a training course and competency."))
    return {
        "training": str(data["training_id"]),
        "competency": str(data["competency_id"]),
        "is_active": data["is_active"],
    }


def _apply_config_search(section, queryset, search):
    if not search:
        return queryset
    if section == "rating-scales":
        return queryset.filter(Q(name__icontains=search) | Q(description__icontains=search))
    if section == "rating-levels":
        return queryset.filter(Q(scale__name__icontains=search) | Q(label__icontains=search))
    if section == "competencies":
        return queryset.filter(Q(name__icontains=search) | Q(description__icontains=search))
    if section == "role-targets":
        return queryset.filter(
            Q(job_role__name__icontains=search)
            | Q(competency__name__icontains=search)
            | Q(expected_level__label__icontains=search)
        )
    return queryset.filter(
        Q(training__catalog_title__icontains=search)
        | Q(training__code__icontains=search)
        | Q(competency__name__icontains=search)
    )


def _plan_transitions(actor, plan):
    if not website_account_is_eligible(actor):
        return []
    if not scoped_employees(actor, development.COMPANY, own=False).filter(pk=plan.employee_id).exists():
        return []
    company = actor.has_perm(development.COMPANY)
    is_owner = actor.pk == plan.owner_id
    is_reviewer = actor.pk == plan.reviewer_id
    can_manage = actor.has_perm(development.MANAGE) and (is_owner or company)
    can_review = (
        actor.has_perm(development.REVIEW_PLAN)
        and actor.pk != plan.owner_id
        and (is_reviewer or company)
    )
    actions = []
    if can_manage and plan.status == DevelopmentPlan.Status.DRAFT:
        actions.append("submit")
    if can_review and plan.status == DevelopmentPlan.Status.REVIEW:
        actions.extend(("approve", "return"))
    if can_manage and plan.status == DevelopmentPlan.Status.APPROVED:
        actions.append("activate")
    if can_manage and plan.status == DevelopmentPlan.Status.ACTIVE:
        actions.append("complete")
    if can_review and plan.status not in (
        DevelopmentPlan.Status.COMPLETED, DevelopmentPlan.Status.CANCELLED,
    ):
        actions.append("cancel")
    return actions


def _may_manage_plan(actor, plan):
    return (
        website_account_is_eligible(actor)
        and actor.has_perm(development.MANAGE)
        and (actor.has_perm(development.COMPANY) or plan.owner_id == actor.pk)
        and scoped_employees(actor, development.COMPANY, own=False).filter(pk=plan.employee_id).exists()
    )


def plan_detail_payload(actor, plan):
    token = development.plan_version_token(plan)
    milestones = list(plan.milestones.select_related("competency", "training"))
    payload = development.plan_payload(plan, milestones=milestones)
    in_staff_scope = _may_manage_plan(actor, plan)
    need_ids = {row.training_need_id for row in milestones if row.training_need_id}
    visible_needs = set()
    if need_ids:
        visible_needs = set(performance.visible_training_needs(actor).filter(
            pk__in=need_ids, evaluation_item__evaluation__employee_id=plan.employee_id,
        ).values_list("pk", flat=True))
    enriched = []
    may_open_assignment = any(row.assignment_id for row in milestones) and can_monitor_employee(actor, plan.employee_id)
    for item, row in zip(payload["milestones"], milestones, strict=True):
        need_visible = row.training_need_id in visible_needs
        enriched.append({
            **item,
            "competency_id": row.competency_id,
            "training_id": row.training_id,
            "training_need_id": row.training_need_id if need_visible else None,
            "management_assignment_id": row.assignment_id if may_open_assignment else None,
            "may_edit": (
                in_staff_scope and plan.status == DevelopmentPlan.Status.DRAFT
                and (not row.training_need_id or need_visible)
            ),
            "may_remove": in_staff_scope and plan.status == DevelopmentPlan.Status.DRAFT,
            "may_update_progress": (
                in_staff_scope and plan.status == DevelopmentPlan.Status.ACTIVE
                and row.status != DevelopmentMilestone.Status.COMPLETED
            ),
        })
    return {
        **payload,
        "version_token": token,
        "owner_id": plan.owner_id,
        "owner": plan.owner.get_username(),
        "reviewer_id": plan.reviewer_id,
        "reviewer": plan.reviewer.get_username(),
        "may_edit": in_staff_scope and plan.status == DevelopmentPlan.Status.DRAFT,
        "may_add_milestone": in_staff_scope and plan.status == DevelopmentPlan.Status.DRAFT,
        "available_transitions": _plan_transitions(actor, plan),
        "milestones": enriched,
    }


def _path_card_payload(actor, path, language):
    token = development.path_version_token(path)
    can_configure = website_account_is_eligible(actor) and actor.has_perm(development.CONFIGURE)
    can_enroll = (
        website_account_is_eligible(actor)
        and actor.has_perm(development.ENROLL)
        and path.status == LearningPath.Status.PUBLISHED
        and _eligible_enroll_subjects(actor, path).exists()
    )
    use_hi = language == "hi" and bool(path.title_hi)
    steps = list(path.steps.all())
    return {
        "id": path.pk,
        "title": path.title_hi if use_hi else path.title,
        "description": development.localized_path_description(path, language),
        "raw_title": path.title,
        "raw_description": path.description,
        "title_hi": path.title_hi,
        "description_hi": path.description_hi,
        "status": path.status,
        "eligible_role_id": path.eligible_role_id,
        "eligible_role": path.eligible_role.name if path.eligible_role_id else None,
        "previous_revision_id": path.previous_revision_id,
        "previous_revision_title": path.previous_revision.title if path.previous_revision_id else None,
        "step_count": len(steps),
        "required_step_count": sum(1 for step in steps if step.is_required),
        "version_token": token,
        "may_edit": can_configure and path.status == LearningPath.Status.DRAFT,
        "may_publish": can_configure and path.status == LearningPath.Status.DRAFT,
        "may_retire": can_configure and path.status == LearningPath.Status.PUBLISHED,
        "may_enroll": can_enroll,
    }


def _path_detail_payload(actor, path, language):
    card = _path_card_payload(actor, path, language)
    steps = []
    for step in path.steps.select_related("training_version__training", "training_version__hindi_translation"):
        version = step.training_version
        steps.append({
            "id": step.pk,
            "position": step.position,
            "is_required": step.is_required,
            "training_version_id": version.pk,
            "training_id": version.training_id,
            "training_title": version.training.catalog_title,
            "training_code": version.training.code,
            "version_number": version.version_number,
            "version_title": version.title,
            "version_status": version.status,
        })
    enrollments = [
        {
            "id": row.pk,
            "employee_id": row.employee_id,
            "employee": row.employee.display_name,
            "employee_code": row.employee.employee_code,
            "enrolled_at": row.created_at.isoformat(),
        }
        for row in development.visible_enrollments(actor).filter(path=path).select_related("employee")[:25]
    ]
    return {
        **card,
        "steps": steps,
        "enrollments": enrollments,
    }


def _eligible_enroll_subjects(actor, path):
    employees = development.enrollment_subjects(actor)
    if path.eligible_role_id:
        employees = employees.filter(job_role_id=path.eligible_role_id)
    return employees


def observation_detail_payload(actor, item):
    is_latest = not hasattr(item, "correction")
    if hasattr(item, "has_correction"):
        is_latest = not item.has_correction
    may_correct = bool(
        is_latest
        and website_account_is_eligible(actor)
        and actor.has_perms((performance.EVALUATE, performance.VIEW_EVALUATIONS, competency.VIEW))
        and competency.evaluable_assignments(actor).filter(pk=item.assignment_id).exists()
    )
    payload = competency.observation_payload(actor, item)
    return {
        **payload,
        "expected_value": item.expected_value,
        "scale_id": item.scale_id,
        "corrects_id": item.corrects_id,
        "is_latest": is_latest,
        "may_correct": may_correct,
        "rating_options": item.rating_options if may_correct else [],
    }


class CompetencyFilterOptionsView(DevelopmentAPIView):
    def get(self, request):
        employees = competency.matrix_employees(request.user)
        query = _validated(OptionSearchSerializer, request.query_params)
        if query.get("kind") == "employees":
            search = query.get("search", "").strip()
            if search:
                employees = employees.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
            return self.page(employees.order_by("display_name", "pk"), lambda row: {
                "id": row.pk, "title": row.display_name, "code": row.employee_code,
            })
        departments = Department.objects.filter(pk__in=employees.values("department_id")).order_by("name", "pk")
        job_roles = JobRole.objects.filter(pk__in=employees.values("job_role_id")).order_by("name", "pk")
        competencies = Competency.objects.order_by("name", "pk")
        return Response({
            "departments": [{"id": row.pk, "name": row.name} for row in departments],
            "job_roles": [{"id": row.pk, "name": row.name} for row in job_roles],
            "competencies": [{"id": row.pk, "name": row.name, "is_active": row.is_active} for row in competencies],
            "may_filter_employees": employees.exists(),
            "gap_statuses": ["GAP", "MET", "NO_TARGET", "NO_EVIDENCE", "INCOMPARABLE"],
        })


class CompetencyHistoryView(DevelopmentAPIView):
    def get(self, request, employee_id, competency_id):
        employee = get_object_or_404(
            competency.matrix_employees(request.user).select_related("department", "job_role"),
            pk=employee_id,
        )
        comp = get_object_or_404(Competency, pk=competency_id)
        summary_rows = competency.competency_matrix(
            request.user, employee_id=employee.pk, competency_id=comp.pk,
        )
        ratings = competency.competency_history(
            request.user, employee_id=employee.pk, competency_id=comp.pk,
        )
        observations = competency.visible_training_observations(request.user).filter(
            assignment__employee_id=employee.pk, competency_id=comp.pk,
        ).select_related("assignment__employee", "assignment__training_version", "evaluator").annotate(
            has_correction=Exists(
                TrainingCompetencyObservation.objects.filter(corrects_id=OuterRef("pk"))
            ),
        ).order_by("-evaluated_on", "-revision", "-pk")
        number = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
        try:
            page = number.run_validation(request.query_params.get("page", 1))
        except serializers.ValidationError as exc:
            raise NotFound(_("Invalid page."), code="invalid_page") from exc
        size = self.pagination_class.page_size
        start = (page - 1) * size
        rating_rows = list(ratings[start:start + size + 1])
        observation_rows = list(observations[start:start + size + 1])
        if page > 1 and not (rating_rows or observation_rows):
            raise NotFound(_("Invalid page."), code="invalid_page")
        return Response({
            "employee": {
                "id": employee.pk,
                "name": employee.display_name,
                "code": employee.employee_code,
                "department": employee.department.name,
                "job_role": employee.job_role.name,
            },
            "competency": {"id": comp.pk, "name": comp.name, "description": comp.description},
            "summary": summary_rows[0] if summary_rows else None,
            "evaluations": [competency.rating_payload(request.user, row) for row in rating_rows[:size]],
            "observations": [observation_detail_payload(request.user, row) for row in observation_rows[:size]],
            "previous": page - 1 if page > 1 else None,
            "next": page + 1 if max(len(rating_rows), len(observation_rows)) > size else None,
        })


class ObservationTargetsView(DevelopmentAPIView):
    def get(self, request):
        _require_observation_author(request.user)
        search = _validated(OptionSearchSerializer, request.query_params).get("search", "").strip()
        rows = competency.evaluable_assignments(request.user).select_related(
            "employee", "job_role_at_assignment", "training_version", "training_version__training",
        ).order_by("employee__display_name", "training_version__title", "pk")
        if search:
            rows = rows.filter(
                Q(employee__display_name__icontains=search)
                | Q(employee__employee_code__icontains=search)
                | Q(training_version__title__icontains=search)
                | Q(training_version__training__catalog_title__icontains=search)
            )
        page = list(self.paginate_queryset(rows))
        role_ids = {item.job_role_at_assignment_id for item in page}
        targets = JobRoleCompetencyTarget.objects.filter(
            job_role_id__in=role_ids, is_active=True,
            competency__is_active=True, expected_level__scale__is_active=True,
        ).select_related("competency", "expected_level", "expected_level__scale").order_by("competency__name", "pk")
        scale_ids = {target.expected_level.scale_id for target in targets}
        levels_by_scale = {}
        for scale_id, value, label in RatingLevel.objects.filter(scale_id__in=scale_ids).order_by(
            "scale_id", "value", "pk",
        ).values_list("scale_id", "value", "label"):
            levels_by_scale.setdefault(scale_id, []).append({"value": value, "label": label})
        targets_by_role = {}
        for target in targets:
            targets_by_role.setdefault(target.job_role_id, []).append({
                "id": target.competency_id,
                "name": target.competency.name,
                "expected_value": target.expected_level.value,
                "expected_level": target.expected_level.label,
                "scale_id": target.expected_level.scale_id,
                "scale_name": target.expected_level.scale.name,
                "rating_options": levels_by_scale.get(target.expected_level.scale_id, []),
            })
        return self.get_paginated_response([
            {
                "id": item.pk,
                "employee_id": item.employee_id,
                "employee": item.employee.display_name,
                "employee_code": item.employee.employee_code,
                "training_title": item.training_version.title,
                "job_role_id": item.job_role_at_assignment_id,
                "job_role": item.job_role_at_assignment.name,
                "status": item.status,
                "started_at": item.started_at.isoformat() if item.started_at else None,
                "completed_at": item.completed_at.isoformat() if item.completed_at else None,
                "eligible_competencies": targets_by_role.get(item.job_role_at_assignment_id, []),
            }
            for item in page
        ])


class CompetencyConfigListView(DevelopmentAPIView):
    def get(self, request, section):
        _require_performance_config(request.user)
        _title, form_class, related, ordering = _config_section_or_404(section)
        search = _validated(ConfigSearchSerializer, request.query_params).get("search", "").strip()
        records = form_class._meta.model.objects.select_related(*related).order_by(*ordering)
        records = _apply_config_search(section, records, search)
        return self.page(records, lambda row: _serialize_config_record(section, row))

    def post(self, request, section):
        _require_performance_config(request.user)
        _title, form_class, _related, _ordering = _config_section_or_404(section)
        contract = CONFIG_INPUT_SERIALIZERS[section]
        with override(self.language):
            values = _validated(contract, request.data)

        def save():
            form_data = _config_form_payload(section, values, None)
            form = form_class(form_data)
            if not form.is_valid():
                raise performance.ValidationError(form.errors)
            return performance.save_configuration(request.user, form)

        instance = self.operation(save)
        return Response(_serialize_config_record(section, instance))


class CompetencyConfigDetailView(DevelopmentAPIView):
    def get(self, request, section, pk):
        _require_performance_config(request.user)
        _title, form_class, related, _ordering = _config_section_or_404(section)
        record = get_object_or_404(form_class._meta.model.objects.select_related(*related), pk=pk)
        return Response(_serialize_config_record(section, record))

    def post(self, request, section, pk):
        _require_performance_config(request.user)
        _title, form_class, related, _ordering = _config_section_or_404(section)
        record = get_object_or_404(form_class._meta.model.objects.select_related(*related), pk=pk)
        contract = CONFIG_INPUT_SERIALIZERS[section]
        with override(self.language):
            values = _validated(contract, request.data)
            if "version_token" not in values:
                raise serializers.ValidationError({"version_token": [_("This field is required.")]})

        def save():
            form_data = _config_form_payload(section, values, record)
            form = form_class(form_data, instance=record)
            if not form.is_valid():
                raise performance.ValidationError(form.errors)
            return performance.save_configuration(request.user, form, expected_token=values["version_token"])

        instance = self.operation(save)
        return Response(_serialize_config_record(section, instance))


class CompetencyConfigOptionsView(DevelopmentAPIView):
    def get(self, request):
        _require_performance_config(request.user)
        query = _validated(OptionSearchSerializer, request.query_params)
        kind = query.get("kind", "competencies") or "competencies"
        search = query.get("search", "").strip()
        if kind == "scales":
            rows = RatingScale.objects.filter(is_active=True).order_by("name", "pk")
            if search:
                rows = rows.filter(name__icontains=search)
            return self.page(rows, lambda row: {"id": row.pk, "title": row.name, "subtitle": row.description})
        if kind == "levels":
            rows = RatingLevel.objects.filter(scale__is_active=True).select_related("scale").order_by(
                "scale__name", "value", "pk",
            )
            if search:
                rows = rows.filter(Q(label__icontains=search) | Q(scale__name__icontains=search))
            return self.page(rows, lambda row: {
                "id": row.pk,
                "title": f"{row.scale.name}: {row.label} ({row.value})",
                "scale_id": row.scale_id,
                "value": row.value,
                "label": row.label,
            })
        if kind == "job_roles":
            rows = JobRole.objects.filter(is_active=True).order_by("name", "pk")
            if search:
                rows = rows.filter(name__icontains=search)
            return self.page(rows, lambda row: {"id": row.pk, "title": row.name})
        if kind == "trainings":
            rows = Training.objects.filter(is_active=True).order_by("catalog_title", "pk")
            if search:
                rows = rows.filter(Q(catalog_title__icontains=search) | Q(code__icontains=search))
            return self.page(rows, lambda row: {"id": row.pk, "title": row.catalog_title, "code": row.code})
        rows = Competency.objects.filter(is_active=True).order_by("name", "pk")
        if search:
            rows = rows.filter(name__icontains=search)
        return self.page(rows, lambda row: {"id": row.pk, "title": row.name})


class PlanSubjectsView(DevelopmentAPIView):
    def get(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(development.MANAGE):
            raise PermissionDenied
        rows = development.plan_subjects(request.user).select_related("department", "job_role")
        search = _validated(OptionSearchSerializer, request.query_params).get("search", "").strip()
        if search:
            rows = rows.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
        return self.page(rows.order_by("display_name", "pk"), lambda row: {
            "id": row.pk,
            "title": row.display_name,
            "code": row.employee_code,
            "department": row.department.name,
            "job_role": row.job_role.name,
        })


class PlanReviewersView(DevelopmentAPIView):
    def get(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(development.MANAGE):
            raise PermissionDenied
        query = _validated(OptionSearchSerializer, request.query_params)
        employee_id = query.get("employee_id")
        employee = (
            get_object_or_404(development.plan_subjects(request.user), pk=employee_id)
            if employee_id is not None else None
        )
        rows = development.eligible_reviewers(request.user, employee)
        search = query.get("search", "").strip()
        if search:
            rows = rows.filter(username__icontains=search)
        return self.page(rows, lambda row: {"id": row.pk, "title": row.get_username()})


class PlanTransitionView(DevelopmentAPIView):
    def post(self, request, pk):
        get_object_or_404(development.visible_plans(request.user), pk=pk)
        with override(self.language):
            values = _validated(PlanTransitionSerializer, request.data)
        token = values.pop("version_token")
        plan = self.operation(
            lambda: development.transition_plan(request.user, pk, values["action"], notes=values.get("notes", ""),
                                                expected_token=token),
        )
        return Response(plan_detail_payload(request.user, plan))


class PlanMilestoneOptionsView(DevelopmentAPIView):
    def get(self, request, pk):
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        if not _may_manage_plan(request.user, plan):
            raise PermissionDenied
        query = _validated(OptionSearchSerializer, request.query_params)
        kind = query.get("kind", "needs") or "needs"
        search = query.get("search", "").strip()
        if kind == "competencies":
            rows = Competency.objects.filter(is_active=True).order_by("name", "pk")
            if search:
                rows = rows.filter(name__icontains=search)
            return self.page(rows, lambda row: {"id": row.pk, "title": row.name})
        if kind == "trainings":
            rows = Training.objects.filter(is_active=True).order_by("catalog_title", "pk")
            if search:
                rows = rows.filter(Q(catalog_title__icontains=search) | Q(code__icontains=search))
            return self.page(rows, lambda row: {"id": row.pk, "title": row.catalog_title, "code": row.code})
        if kind == "assignments":
            milestone = get_object_or_404(plan.milestones, pk=query.get("milestone_id"))
            if plan.status != DevelopmentPlan.Status.ACTIVE or milestone.status == DevelopmentMilestone.Status.COMPLETED:
                raise PermissionDenied
            rows = TrainingAssignment.objects.filter(
                employee_id=plan.employee_id, training_version__training_id=milestone.training_id,
            ).exclude(
                status=TrainingAssignment.Status.CANCELLED,
            ).select_related("training_version__training").order_by("-assigned_at", "-pk")
            if search:
                rows = rows.filter(
                    Q(training_version__title__icontains=search)
                    | Q(training_version__training__catalog_title__icontains=search)
                )
            return self.page(rows, lambda row: {
                "id": row.pk,
                "title": f"{row.training_version.training.catalog_title} (v{row.training_version.version_number})",
                "training_id": row.training_version.training_id,
                "status": row.status,
            })
        rows = performance.visible_training_needs(request.user).filter(
            evaluation_item__evaluation__employee_id=plan.employee_id,
        ).select_related("training", "evaluation_item__competency").order_by("-pk")
        if search:
            rows = rows.filter(
                Q(training__catalog_title__icontains=search)
                | Q(evaluation_item__competency_name_snapshot__icontains=search)
            )
        return self.page(rows, lambda row: {
            "id": row.pk,
            "title": row.training.catalog_title,
            "subtitle": row.evaluation_item.competency_name_snapshot,
            "training_id": row.training_id,
            "competency_id": row.evaluation_item.competency_id,
            "status": row.status,
        })


class PlanMilestoneSaveView(DevelopmentAPIView):
    def post(self, request, pk):
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        if not _may_manage_plan(request.user, plan):
            raise PermissionDenied
        with override(self.language):
            values = _validated(MilestoneWriteSerializer, request.data)
            token = values.pop("version_token")
            form = MilestoneDraftForm({
                **values,
                "competency": values.get("competency_id"),
                "training": values.get("training_id"),
                "training_need": values.get("training_need_id"),
            }, actor=request.user, plan=plan)
            if not form.is_valid():
                raise serializers.ValidationError(form.errors)
        self.operation(lambda: development.save_milestone(request.user, pk, expected_token=token, **values))
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        return Response(plan_detail_payload(request.user, plan))


class PlanMilestoneRemoveView(DevelopmentAPIView):
    def post(self, request, pk, milestone_id):
        get_object_or_404(development.visible_plans(request.user), pk=pk)
        with override(self.language):
            values = _validated(MilestoneRemoveSerializer, request.data)
        token = values["version_token"]
        self.operation(lambda: development.remove_milestone(request.user, pk, milestone_id, expected_token=token))
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        return Response(plan_detail_payload(request.user, plan))


class PlanMilestoneProgressView(DevelopmentAPIView):
    def post(self, request, pk, milestone_id):
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        if not _may_manage_plan(request.user, plan):
            raise PermissionDenied
        milestone = get_object_or_404(plan.milestones, pk=milestone_id)
        with override(self.language):
            values = _validated(MilestoneProgressSerializer, request.data)
            token = values.pop("version_token")
            form = MilestoneProgressForm(
                {**values, "assignment": values.get("assignment_id")}, plan=plan, milestone=milestone,
            )
            if not form.is_valid():
                raise serializers.ValidationError(form.errors)
        self.operation(
            lambda: development.update_milestone_progress(request.user, pk, milestone_id, expected_token=token, **values),
        )
        plan = get_object_or_404(development.visible_plans(request.user), pk=pk)
        return Response(plan_detail_payload(request.user, plan))


class LearningPathCatalogView(DevelopmentAPIView):
    def get(self, request):
        actor = request.user
        if not website_account_is_eligible(actor) or not (
            actor.has_perm(development.CONFIGURE)
            or actor.has_perm(development.ENROLL)
            or development.visible_enrollments(actor).exists()
        ):
            raise PermissionDenied
        filters = _validated(PathCatalogFilterSerializer, request.query_params)
        rows = development.visible_paths(actor).select_related("eligible_role", "previous_revision").prefetch_related("steps")
        if filters.get("status"):
            rows = rows.filter(status=filters["status"])
        search = (filters.get("search") or "").strip()
        if search:
            rows = rows.filter(Q(title__icontains=search) | Q(title_hi__icontains=search))
        return self.page(rows.order_by("title", "pk"), lambda row: _path_card_payload(actor, row, self.language))

    def post(self, request):
        _require_path_configure(request.user)
        with override(self.language):
            values = _validated(PathDraftSerializer, request.data)
        values.pop("version_token", None)

        def save():
            role_id = values.get("eligible_role_id")
            if role_id is not None and not JobRole.objects.filter(pk=role_id, is_active=True).exists():
                raise development.ValidationError({"eligible_role": _("Choose an active job role.")})
            return development.save_path(request.user, **values)

        path = self.operation(save)
        return Response(_path_detail_payload(request.user, path, self.language))


class LearningPathCatalogDetailView(DevelopmentAPIView):
    def get(self, request, pk):
        path = get_object_or_404(
            development.visible_paths(request.user).select_related("eligible_role", "previous_revision"),
            pk=pk,
        )
        return Response(_path_detail_payload(request.user, path, self.language))

    def post(self, request, pk):
        _require_path_configure(request.user)
        path = get_object_or_404(development.visible_paths(request.user), pk=pk)
        with override(self.language):
            values = _validated(PathDraftEditSerializer, request.data)
        token = values.pop("version_token")
        previous_revision_id = values.pop("previous_revision_id", None)

        def save():
            if previous_revision_id is not None and previous_revision_id != path.previous_revision_id:
                raise development.ValidationError({"previous_revision_id": _("Previous revision cannot be changed.")})
            role_id = values.get("eligible_role_id")
            if (
                role_id is not None
                and role_id != path.eligible_role_id
                and not JobRole.objects.filter(pk=role_id, is_active=True).exists()
            ):
                raise development.ValidationError({"eligible_role": _("Choose an active job role.")})
            return development.save_path(request.user, path_id=pk, expected_token=token, **values)

        updated = self.operation(save)
        return Response(_path_detail_payload(request.user, updated, self.language))


class LearningPathOptionsView(DevelopmentAPIView):
    def get(self, request):
        _require_path_configure(request.user)
        query = _validated(OptionSearchSerializer, request.query_params)
        kind = query.get("kind", "versions") or "versions"
        search = query.get("search", "").strip()
        if kind == "roles":
            rows = JobRole.objects.filter(is_active=True).order_by("name", "pk")
            if search:
                rows = rows.filter(name__icontains=search)
            return self.page(rows, lambda row: {"id": row.pk, "title": row.name})
        if kind == "revisions":
            rows = LearningPath.objects.exclude(status=LearningPath.Status.DRAFT).filter(
                next_revision__isnull=True,
            ).order_by("title", "pk")
            if search:
                rows = rows.filter(Q(title__icontains=search) | Q(title_hi__icontains=search))
            return self.page(rows, lambda row: {"id": row.pk, "title": row.title, "status": row.status})
        eligible = TrainingVersion.objects.filter(
            status=TrainingVersion.Status.PUBLISHED, training__is_active=True,
        )
        rows = eligible.select_related("training").order_by("training__catalog_title", "training_id", "-version_number", "-pk")
        if search:
            rows = rows.filter(
                Q(training__catalog_title__icontains=search)
                | Q(training__code__icontains=search)
                | Q(title__icontains=search)
            )
        page = list(self.paginate_queryset(rows))
        latest_ids = latest_published_version_ids(eligible.filter(training_id__in={item.training_id for item in page}))
        return self.get_paginated_response([
            {
                "id": item.pk,
                "training_id": item.training_id,
                "training_title": item.training.catalog_title,
                "version_number": item.version_number,
                "title": f"{item.training.catalog_title} · v{item.version_number}",
                "version_title": item.title,
                "is_latest": item.pk in latest_ids,
            }
            for item in page
        ])


class LearningPathStepSaveView(DevelopmentAPIView):
    def post(self, request, pk):
        _require_path_configure(request.user)
        get_object_or_404(development.visible_paths(request.user), pk=pk)
        with override(self.language):
            values = _validated(PathStepWriteSerializer, request.data)
        token = values.pop("version_token")
        self.operation(lambda: development.save_path_step(request.user, pk, expected_token=token, **values))
        path = get_object_or_404(
            development.visible_paths(request.user).select_related("eligible_role", "previous_revision"),
            pk=pk,
        )
        return Response(_path_detail_payload(request.user, path, self.language))


class LearningPathStepRemoveView(DevelopmentAPIView):
    def post(self, request, pk, step_id):
        _require_path_configure(request.user)
        get_object_or_404(development.visible_paths(request.user), pk=pk)
        with override(self.language):
            values = _validated(PathStepRemoveSerializer, request.data)
        token = values["version_token"]
        self.operation(lambda: development.remove_path_step(request.user, pk, step_id, expected_token=token))
        path = get_object_or_404(
            development.visible_paths(request.user).select_related("eligible_role", "previous_revision"),
            pk=pk,
        )
        return Response(_path_detail_payload(request.user, path, self.language))


class LearningPathTransitionView(DevelopmentAPIView):
    def post(self, request, pk):
        _require_path_configure(request.user)
        get_object_or_404(development.visible_paths(request.user), pk=pk)
        with override(self.language):
            values = _validated(PathTransitionSerializer, request.data)
        token = values["version_token"]
        path = self.operation(lambda: development.transition_path(
            request.user, pk, publish=values["action"] == "publish", expected_token=token,
        ))
        return Response(_path_detail_payload(request.user, path, self.language))


class LearningPathEnrollSubjectsView(DevelopmentAPIView):
    def get(self, request, pk):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(development.ENROLL):
            raise PermissionDenied
        path = get_object_or_404(development.visible_paths(request.user), pk=pk)
        if path.status != LearningPath.Status.PUBLISHED:
            self.operation(lambda: (_ for _ in ()).throw(
                development.ValidationError(_("Choose a published learning path.")),
            ))
        rows = _eligible_enroll_subjects(request.user, path).select_related("job_role", "department")
        search = _validated(OptionSearchSerializer, request.query_params).get("search", "").strip()
        if search:
            rows = rows.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
        enrolled_ids = set(
            LearningPathEnrollment.objects.filter(path=path, employee_id__in=rows.values("pk")).values_list(
                "employee_id", flat=True,
            ),
        )
        return self.page(rows.order_by("display_name", "pk"), lambda row: {
            "id": row.pk,
            "title": row.display_name,
            "code": row.employee_code,
            "job_role": row.job_role.name,
            "already_enrolled": row.pk in enrolled_ids,
        })


class LearningPathEnrollView(DevelopmentAPIView):
    def post(self, request, pk):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(development.ENROLL):
            raise PermissionDenied
        get_object_or_404(development.visible_paths(request.user), pk=pk)
        with override(self.language):
            values = _validated(PathEnrollSerializer, request.data)
        enrollment = self.operation(lambda: development.enroll_path(request.user, pk, values["employee_id"]))
        return Response(development.path_progress(enrollment, language=self.language))


class PrerequisiteListView(DevelopmentAPIView):
    def get(self, request):
        _require_path_configure(request.user)
        search = _validated(OptionSearchSerializer, request.query_params).get("search", "").strip()
        rows = TrainingPrerequisite.objects.select_related("training", "required_training").order_by(
            "training__catalog_title", "required_training__catalog_title", "pk",
        )
        if search:
            rows = rows.filter(
                Q(training__catalog_title__icontains=search)
                | Q(required_training__catalog_title__icontains=search)
            )
        return self.page(rows, lambda row: {
            "id": row.pk,
            "training_id": row.training_id,
            "training": row.training.catalog_title,
            "required_training_id": row.required_training_id,
            "required_training": row.required_training.catalog_title,
            "is_active": row.is_active,
        })

    def post(self, request):
        _require_path_configure(request.user)
        with override(self.language):
            values = _validated(PrerequisiteCreateSerializer, request.data)
        edge = self.operation(
            lambda: configure_prerequisite(
                request.user, values["training_id"], values["required_training_id"], active=True,
            ),
        )
        return Response({
            "id": edge.pk,
            "training_id": edge.training_id,
            "training": edge.training.catalog_title,
            "required_training_id": edge.required_training_id,
            "required_training": edge.required_training.catalog_title,
            "is_active": edge.is_active,
        })


class PrerequisiteDisableView(DevelopmentAPIView):
    def post(self, request, pk):
        _require_path_configure(request.user)
        edge = get_object_or_404(TrainingPrerequisite, pk=pk)
        updated = self.operation(
            lambda: configure_prerequisite(
                request.user, edge.training_id, edge.required_training_id, active=False,
            ),
        )
        return Response({
            "id": updated.pk,
            "training_id": updated.training_id,
            "training": updated.training.catalog_title,
            "required_training_id": updated.required_training_id,
            "required_training": updated.required_training.catalog_title,
            "is_active": updated.is_active,
        })


class PrerequisiteOptionsView(DevelopmentAPIView):
    def get(self, request):
        _require_path_configure(request.user)
        query = _validated(OptionSearchSerializer, request.query_params)
        kind = query.get("kind", "trainings") or "trainings"
        search = query.get("search", "").strip()
        rows = Training.objects.filter(is_active=True).order_by("catalog_title", "pk")
        if kind == "required_trainings":
            rows = rows.filter(versions__status=TrainingVersion.Status.PUBLISHED).distinct()
        if search:
            rows = rows.filter(Q(catalog_title__icontains=search) | Q(code__icontains=search))
        return self.page(rows, lambda row: {"id": row.pk, "title": row.catalog_title, "code": row.code})


class FollowupSubjectsView(DevelopmentAPIView):
    def get(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(competency.PLAN):
            raise PermissionDenied
        rows = competency.followup_subjects(request.user).select_related("department", "job_role")
        search = _validated(OptionSearchSerializer, request.query_params).get("search", "").strip()
        if search:
            rows = rows.filter(Q(display_name__icontains=search) | Q(employee_code__icontains=search))
        return self.page(rows.order_by("display_name", "pk"), lambda row: {
            "id": row.pk,
            "title": row.display_name,
            "code": row.employee_code,
            "department": row.department.name,
            "job_role": row.job_role.name,
        })


class FollowupReviewersView(DevelopmentAPIView):
    def get(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(competency.PLAN):
            raise PermissionDenied
        query = _validated(OptionSearchSerializer, request.query_params)
        employee_id = query.get("employee_id")
        if employee_id is None:
            raise PermissionDenied
        employee = get_object_or_404(competency.followup_subjects(request.user), pk=employee_id)
        rows = competency.followup_reviewers(request.user, employee)
        search = query.get("search", "").strip()
        if search:
            rows = rows.filter(username__icontains=search)
        return self.page(rows, lambda row: {"id": row.pk, "title": row.get_username()})


class FollowupOptionsView(DevelopmentAPIView):
    def get(self, request):
        if not website_account_is_eligible(request.user) or not request.user.has_perm(competency.PLAN):
            raise PermissionDenied
        query = _validated(OptionSearchSerializer, request.query_params)
        kind = query.get("kind", "competencies") or "competencies"
        search = query.get("search", "").strip()
        if kind == "assignments":
            employee_id = query.get("employee_id")
            if employee_id is None:
                raise PermissionDenied
            employee = get_object_or_404(competency.followup_subjects(request.user), pk=employee_id)
            rows = TrainingAssignment.objects.filter(employee=employee).exclude(
                status=TrainingAssignment.Status.CANCELLED,
            ).select_related("training_version__training").order_by("-assigned_at", "-pk")
            if search:
                rows = rows.filter(
                    Q(training_version__title__icontains=search)
                    | Q(training_version__training__catalog_title__icontains=search)
                )
            return self.page(rows, lambda row: {
                "id": row.pk,
                "title": f"{row.training_version.training.catalog_title} (v{row.training_version.version_number})",
                "status": row.status,
            })
        rows = Competency.objects.filter(is_active=True).order_by("name", "pk")
        if search:
            rows = rows.filter(name__icontains=search)
        return self.page(rows, lambda row: {"id": row.pk, "title": row.name})
